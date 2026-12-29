"""Command line interface: ``docuquery index``, ``status``, ``search``, ``ask`` and ``eval``."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from docuquery import __version__
from docuquery.chunking import (
    DEFAULT_CHUNK_SIZE,
    DEFAULT_OVERLAP,
    SUPPORTED_EXTENSIONS,
    validate_chunk_settings,
)
from docuquery.evaluate import EvalFormatError, EvalReport, evaluate, load_cases
from docuquery.index import (
    DEFAULT_INDEX_PATH,
    DocIndex,
    IndexFormatError,
    IndexStatus,
    IndexUpdate,
    RetrievedChunk,
    index_status,
    is_index_file,
    update_index,
)
from docuquery.llm import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT,
    TIMEOUT_ENV_VAR,
    AnthropicClient,
    ExtractiveClient,
    LLMClient,
    LLMError,
)
from docuquery.qa import Answer, ask

PREVIEW_CHARS = 160

# C0 and C1 control characters except tab and line feed, plus the Unicode
# characters that reorder text on screen.
_CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
_LINE_BREAK_RE = re.compile("[\n\u2028\u2029]")


def _escape_match(match: re.Match[str]) -> str:
    code = ord(match[0])
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def escape_control(text: str, *, single_line: bool = False) -> str:
    """Replace control characters in ``text`` with visible escapes such as ``\\x1b``.

    Text taken from documents and file names is passed through this before it
    is printed, so it cannot move the cursor, change colours, set the window
    title or hide what comes before it. Tabs and line feeds are kept, unless
    ``single_line`` is true, in which case line feeds are escaped as well.
    """
    text = _CONTROL_RE.sub(_escape_match, text)
    if single_line:
        text = _LINE_BREAK_RE.sub(_escape_match, text)
    return text



def _add_retrieval_options(command: argparse.ArgumentParser) -> None:
    """Add the options shared by ``search`` and ``ask``."""
    command.add_argument(
        "--index",
        dest="index_path",
        type=Path,
        default=DEFAULT_INDEX_PATH,
        help=f"index file to read (default: {DEFAULT_INDEX_PATH.as_posix()})",
    )
    command.add_argument(
        "--top-k", type=int, default=4, help="number of chunks to retrieve (default: 4)"
    )
    command.add_argument(
        "--source",
        dest="sources",
        action="append",
        default=[],
        metavar="GLOB",
        help="only use chunks from files matching this pattern, such as 'guides/*.md' "
        "(can be given more than once)",
    )
    command.add_argument(
        "--min-score",
        type=float,
        default=None,
        metavar="SCORE",
        help="leave out chunks with a lower BM25 score",
    )
    command.add_argument("--json", action="store_true", help="print the result as JSON")


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the ``docuquery`` command."""
    parser = argparse.ArgumentParser(
        prog="docuquery",
        description="Local retrieval-augmented Q&A over a folder of .txt and .md files.",
    )
    parser.add_argument("--version", action="version", version=f"docuquery {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    index_cmd = commands.add_parser("index", help="chunk and index a folder of documents")
    index_cmd.add_argument("directory", type=Path, help="folder containing .txt and .md files")
    index_cmd.add_argument(
        "--index",
        dest="index_path",
        type=Path,
        default=DEFAULT_INDEX_PATH,
        help=f"where to write the index (default: {DEFAULT_INDEX_PATH.as_posix()})",
    )
    index_cmd.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"maximum words per chunk (default: {DEFAULT_CHUNK_SIZE})",
    )
    index_cmd.add_argument(
        "--overlap",
        type=int,
        default=DEFAULT_OVERLAP,
        help=f"maximum words shared by neighbouring chunks (default: {DEFAULT_OVERLAP})",
    )
    index_cmd.add_argument(
        "--rebuild",
        action="store_true",
        help="chunk every file again instead of reusing unchanged files from the existing index",
    )
    index_cmd.add_argument(
        "--force",
        action="store_true",
        help="replace the file at --index even if it is not a docuquery index",
    )

    status_cmd = commands.add_parser(
        "status", help="list the files that changed since the index was built"
    )
    status_cmd.add_argument(
        "directory",
        type=Path,
        nargs="?",
        help="folder to compare with (default: the folder the index was built from)",
    )
    status_cmd.add_argument(
        "--index",
        dest="index_path",
        type=Path,
        default=DEFAULT_INDEX_PATH,
        help=f"index file to read (default: {DEFAULT_INDEX_PATH.as_posix()})",
    )
    status_cmd.add_argument("--json", action="store_true", help="print the result as JSON")

    search_cmd = commands.add_parser("search", help="show matching chunks without answering")
    search_cmd.add_argument("query", help="words to search for")
    _add_retrieval_options(search_cmd)

    ask_cmd = commands.add_parser("ask", help="answer a question from the indexed documents")
    ask_cmd.add_argument("question", help="the question to answer")
    _add_retrieval_options(ask_cmd)
    ask_cmd.add_argument(
        "--llm",
        choices=("extractive", "anthropic"),
        default="extractive",
        help="answer generator: offline 'extractive' (default) or 'anthropic'",
    )
    ask_cmd.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        metavar="N",
        help=f"longest reply to accept from --llm anthropic (default: {DEFAULT_MAX_TOKENS})",
    )
    ask_cmd.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="how long to wait for --llm anthropic (default: "
        f"${TIMEOUT_ENV_VAR}, or {DEFAULT_TIMEOUT:g})",
    )

    eval_cmd = commands.add_parser(
        "eval", help="measure retrieval quality against questions with known sources"
    )
    eval_cmd.add_argument(
        "questions",
        type=Path,
        help="JSON Lines file with a 'question' and its expected 'sources' per line",
    )
    eval_cmd.add_argument(
        "--index",
        dest="index_path",
        type=Path,
        default=DEFAULT_INDEX_PATH,
        help=f"index file to read (default: {DEFAULT_INDEX_PATH.as_posix()})",
    )
    eval_cmd.add_argument(
        "--top-k", type=int, default=4, help="number of chunks to retrieve (default: 4)"
    )
    eval_cmd.add_argument(
        "--min-score",
        type=float,
        default=None,
        metavar="SCORE",
        help="leave out chunks with a lower BM25 score",
    )
    eval_cmd.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser


def _make_client(args: argparse.Namespace) -> LLMClient:
    if args.llm == "anthropic":
        return AnthropicClient(max_tokens=args.max_tokens, timeout=args.timeout)
    return ExtractiveClient()


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= PREVIEW_CHARS:
        return flat
    return flat[: PREVIEW_CHARS - 3].rstrip() + "..."


def _line(text: str) -> str:
    """Escape ``text`` for printing on one line."""
    return escape_control(text, single_line=True)


def format_answer(answer: Answer) -> str:
    """Render an answer and its cited sources as plain text.

    Control characters are escaped, see :func:`escape_control`.
    """
    lines = [f"Question: {_line(answer.question)}", "", f"Answer ({answer.client}):"]
    lines.extend(f"  {_line(line)}" for line in answer.text.splitlines())
    if answer.sources:
        lines.extend(["", "Sources:"])
        for source in answer.sources:
            citation = _line(source.chunk.citation)
            lines.append(f"  [{source.rank}] {citation}  (score {source.score:.3f})")
            lines.append(f"      {_line(_preview(source.chunk.text))}")
    return "\n".join(lines)


def format_hits(query: str, hits: Sequence[RetrievedChunk]) -> str:
    """Render search results as plain text, best match first.

    Control characters are escaped, see :func:`escape_control`.
    """
    lines = [f"Query: {_line(query)}", ""]
    if not hits:
        lines.append("No indexed passage matches the query.")
    for hit in hits:
        section = f"  {_line(hit.chunk.heading)}" if hit.chunk.heading else ""
        citation = _line(hit.chunk.citation)
        lines.append(f"[{hit.rank}] {citation}  (score {hit.score:.3f}){section}")
        lines.append(f"    {_line(_preview(hit.chunk.text))}")
    return "\n".join(lines)


def format_status(status: IndexStatus, index: DocIndex, index_path: Path, root: Path) -> str:
    """Render the result of ``docuquery status`` as plain text."""
    lines = [
        f"Index {_line(index_path.as_posix())}, built {_line(index.built_at) or 'at an unknown time'}"
        f" from {_line(root.as_posix())}",
    ]
    groups = (("Changed", status.changed), ("Added", status.added), ("Removed", status.removed))
    for title, names in groups:
        if names:
            lines.extend(["", f"{title} ({len(names)}):"])
            lines.extend(f"  {_line(name)}" for name in names)
    lines.append("")
    if status.stale:
        lines.append(
            f"The index is out of date. Run 'docuquery index {_line(root.as_posix())}' to update it."
        )
    else:
        lines.append(f"The index is up to date ({len(status.unchanged)} files).")
    return "\n".join(lines)


def format_eval(report: EvalReport) -> str:
    """Render the result of ``docuquery eval`` as plain text."""
    lines = [f"{len(report.results)} questions, top {report.top_k} chunks each", ""]
    lines.append("rank  recall  question")
    for result in report.results:
        question = _line(result.case.question)
        if not result.case.expected:
            verdict = "fail" if result.retrieved else "pass"
            lines.append(f"   -  {verdict:>6}  {question} (no answer expected)")
            continue
        rank = str(result.first_rank) if result.first_rank else "-"
        lines.append(f"{rank:>4}  {result.recall:>6.2f}  {question}")
    lines.append("")
    if report.answerable:
        lines.extend(
            f"recall@{cutoff}: {report.recall_at(cutoff):.3f}" for cutoff in report.cutoffs
        )
        lines.append(f"MRR: {report.mrr:.3f}")
    if report.no_answer:
        lines.append(
            "no-answer questions with nothing retrieved: "
            f"{report.no_answer_correct} of {report.no_answer}"
        )
    kinds = report.by_kind()
    if kinds:
        width = max(len("kind"), *(len(_line(kind)) for kind in kinds))
        columns = [f"recall@{cutoff}" for cutoff in report.cutoffs] + ["  MRR"]
        lines.extend(["", f"{'kind':<{width}}  questions  " + "  ".join(columns)])
        for kind, part in kinds.items():
            if part.answerable:
                values = [f"{part.recall_at(cutoff):.3f}" for cutoff in report.cutoffs]
                values.append(f"{part.mrr:.3f}")
            else:
                values = ["-"] * len(columns)
            cells = "  ".join(f"{value:>{len(name)}}" for name, value in zip(columns, values))
            lines.append(f"{_line(kind):<{width}}  {len(part.results):>9}  {cells}")
    return "\n".join(lines)


def _print_json(data: Any) -> None:
    """Print ``data`` as JSON, escaping characters the output cannot encode."""
    text = json.dumps(data, indent=2, ensure_ascii=False)
    try:
        text.encode(getattr(sys.stdout, "encoding", None) or "utf-8")
    except UnicodeEncodeError:
        text = json.dumps(data, indent=2)
    print(text)


def _error(message: object) -> None:
    print(f"error: {_line(str(message))}", file=sys.stderr)


def _warn(message: str) -> None:
    print(f"warning: {_line(message)}", file=sys.stderr)


def _warn_skipped(skipped: Sequence[tuple[str, str]]) -> None:
    for source, reason in skipped:
        _warn(f"skipped {source}: {reason}")


def _is_document_path(index_path: Path, directory: Path) -> bool:
    """Whether writing the index to ``index_path`` would put it among the documents."""
    return (
        index_path.suffix.lower() in SUPPORTED_EXTENSIONS
        and directory.resolve() in index_path.resolve().parents
    )


def _load_previous(args: argparse.Namespace) -> DocIndex | None:
    """Load the index to update, or explain why all files are chunked again."""
    if args.rebuild:
        return None
    try:
        previous = DocIndex.load(args.index_path)
    except FileNotFoundError:
        return None
    except IndexFormatError as exc:
        print(f"Existing index cannot be reused: {exc}. Rebuilding it.")
        return None
    old, new = (previous.chunk_size, previous.overlap), (args.chunk_size, args.overlap)
    if old != new:
        print(
            "Existing index cannot be reused: it was built with "
            f"--chunk-size {old[0]} --overlap {old[1]}. Rebuilding it."
        )
        return None
    return previous


def _print_update(update: IndexUpdate, index_path: Path) -> None:
    index = update.index
    for source in update.undecodable:
        _warn(f"{source} is not valid UTF-8; the invalid bytes were replaced")
    print(
        f"Indexed {len(index.sources)} files into {len(index.chunks)} chunks "
        f"({len(index.bm25.postings)} distinct terms)."
    )
    if update.reused:
        print(
            f"Changes: {len(update.added)} added, {len(update.changed)} changed, "
            f"{len(update.removed)} removed, {len(update.unchanged)} unchanged."
        )
    print(f"Index written to {index_path.as_posix()}")


def _run_index(args: argparse.Namespace) -> int:
    if _is_document_path(args.index_path, args.directory):
        _error(
            f"--index {args.index_path.as_posix()} is a document path inside "
            f"{args.directory.as_posix()}; choose a name such as index.json"
        )
        return 2
    if args.index_path.is_file() and not args.force and not is_index_file(args.index_path):
        _error(
            f"{args.index_path.as_posix()} exists and is not a docuquery index; "
            "choose another --index path, or pass --force to replace the file"
        )
        return 2
    try:
        validate_chunk_settings(args.chunk_size, args.overlap)
        if not args.directory.is_dir():
            raise NotADirectoryError(f"not a directory: {args.directory.as_posix()}")
        update = update_index(
            args.directory,
            _load_previous(args),
            chunk_size=args.chunk_size,
            overlap=args.overlap,
        )
        _warn_skipped(update.skipped)
        if not update.index.chunks:
            _error(f"no .txt or .md content found under {args.directory.as_posix()}")
            if args.index_path.exists():
                print(
                    f"The existing index at {args.index_path.as_posix()} was not changed.",
                    file=sys.stderr,
                )
            return 1
        update.index.save(args.index_path)
    except (OSError, ValueError) as exc:
        _error(exc)
        return 2
    _print_update(update, args.index_path)
    return 0


def _load_for_query(args: argparse.Namespace) -> DocIndex | None:
    """Load the index for ``search`` or ``ask``; print an error and return None on failure."""
    if args.top_k <= 0:
        _error("--top-k must be a positive integer")
        return None
    min_score = getattr(args, "min_score", None)
    if min_score is not None and not math.isfinite(min_score):
        _error("--min-score must be a number")
        return None
    try:
        return DocIndex.load(args.index_path)
    except FileNotFoundError:
        _error(f"no index at {args.index_path.as_posix()}; run 'docuquery index <dir>' first")
    except IndexFormatError as exc:
        if is_index_file(args.index_path):
            _error(f"{exc}; run 'docuquery index <dir>' to rebuild it")
        else:
            _error(
                f"{args.index_path.as_posix()} is not a docuquery index ({exc}); if it is a "
                "damaged index, run 'docuquery index <dir> --force' to replace it"
            )
    except OSError as exc:
        _error(exc)
    return None


def _run_search(args: argparse.Namespace) -> int:
    index = _load_for_query(args)
    if index is None:
        return 2
    hits = index.search(
        args.query, top_k=args.top_k, sources=args.sources, min_score=args.min_score
    )
    if args.json:
        _print_json({"query": args.query, "results": [hit.to_dict() for hit in hits]})
    else:
        print(format_hits(args.query, hits))
    return 0


def _run_ask(args: argparse.Namespace) -> int:
    if args.max_tokens <= 0:
        _error("--max-tokens must be a positive integer")
        return 2
    if args.timeout is not None and not (math.isfinite(args.timeout) and args.timeout > 0):
        _error("--timeout must be a positive number of seconds")
        return 2
    index = _load_for_query(args)
    if index is None:
        return 2
    try:
        client = _make_client(args)
        answer = ask(
            index,
            args.question,
            client,
            top_k=args.top_k,
            sources=args.sources,
            min_score=args.min_score,
        )
    except LLMError as exc:
        _error(exc)
        return 1

    if args.json:
        _print_json(answer.to_dict())
    else:
        print(format_answer(answer))
    usage = getattr(client, "last_usage", None)
    if usage:
        print(
            f"usage: {usage['input_tokens']} input tokens, {usage['output_tokens']} output tokens",
            file=sys.stderr,
        )
    if answer.truncated:
        _warn(
            f"the answer was cut off at the limit of {args.max_tokens} tokens "
            "(stop reason: max_tokens); raise --max-tokens for a complete answer"
        )
    return 0


def _run_status(args: argparse.Namespace) -> int:
    args.top_k = 1
    index = _load_for_query(args)
    if index is None:
        return 2
    root = args.directory if args.directory is not None else Path(index.root)
    try:
        if not root.is_dir():
            raise NotADirectoryError(
                f"not a directory: {root.as_posix()}; pass the document folder, "
                "for example 'docuquery status docs'"
            )
        status = index_status(index, root)
    except OSError as exc:
        _error(exc)
        return 2
    _warn_skipped(status.skipped)
    if args.json:
        payload = {"index": args.index_path.as_posix(), "root": root.as_posix()}
        payload["built_at"] = index.built_at
        _print_json({**payload, **status.to_dict()})
    else:
        print(format_status(status, index, args.index_path, root))
    return 1 if status.stale else 0


def _run_eval(args: argparse.Namespace) -> int:
    index = _load_for_query(args)
    if index is None:
        return 2
    try:
        cases = load_cases(args.questions)
    except (OSError, EvalFormatError) as exc:
        _error(exc)
        return 2
    for case in cases:
        for source in case.expected:
            if source not in index.files:
                _warn(
                    f"{args.questions.as_posix()}:{case.line}: expected source {source} "
                    "is not in the index, so it can never be retrieved"
                )
    report = evaluate(index, cases, top_k=args.top_k, min_score=args.min_score)
    if args.json:
        _print_json(report.to_dict())
    else:
        print(format_eval(report))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``docuquery`` console script. Returns the exit code."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    if args.command == "index":
        return _run_index(args)
    if args.command == "status":
        return _run_status(args)
    if args.command == "search":
        return _run_search(args)
    if args.command == "eval":
        return _run_eval(args)
    return _run_ask(args)


if __name__ == "__main__":
    raise SystemExit(main())
