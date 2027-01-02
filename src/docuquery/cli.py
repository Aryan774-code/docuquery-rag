"""Command line interface: ``docuquery index``, ``status``, ``search``, ``ask`` and ``eval``."""

from __future__ import annotations

import argparse
import json
import math
import os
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
from docuquery.api import (
    MODE_BM25,
    MODE_HYBRID,
    answer_payload,
    eval_payload,
    hybrid_retriever,
    index_payload,
    load_vectors,
    search_payload,
    status_payload,
)
from docuquery.embeddings import (
    DEFAULT_WEIGHT,
    EMBEDDINGS_KEY_ENV_VAR,
    EMBEDDINGS_URL_ENV_VAR,
    Embedder,
    EmbeddingError,
    VectorStore,
    VectorStoreError,
    VectorUpdate,
    build_vectors,
    make_embedder,
    vectors_path,
)
from docuquery.evaluate import EvalFormatError, EvalReport, evaluate, load_cases
from docuquery.formats import DEFAULT_JSONL_TITLE_FIELD, OTHER_FORMATS, JsonlFields
from docuquery.index import (
    DEFAULT_INDEX_PATH,
    DocIndex,
    IndexFormatError,
    IndexStatus,
    IndexUpdate,
    RetrievedChunk,
    choose_chunk_settings,
    choose_jsonl_fields,
    index_status,
    is_index_file,
    stored_chunk_settings,
    stored_jsonl_fields,
    update_index,
)
from docuquery.llm import (
    BASE_URL_ENV_VAR,
    DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT,
    TIMEOUT_ENV_VAR,
    AnthropicClient,
    ExtractiveClient,
    LLMClient,
    LLMError,
)
from docuquery.net import check_http_url
from docuquery.qa import Answer, Retriever, ask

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



def _add_embedder_options(command: argparse.ArgumentParser, *, building: bool) -> None:
    """Add ``--embedder`` and ``--embeddings-url``, for building or for searching."""
    command.add_argument(
        "--embedder",
        default=None,
        metavar="NAME",
        help=(
            "also store embedding vectors for hybrid search, made by http:<model> "
            "(an OpenAI-compatible server) or sentence-transformers:<model>"
            if building
            else "embedder for --hybrid (default: the one the vectors were made with)"
        ),
    )
    command.add_argument(
        "--embeddings-url",
        default=None,
        metavar="URL",
        help="address of the OpenAI-compatible embeddings server for an http: embedder "
        f"(default: ${EMBEDDINGS_URL_ENV_VAR})",
    )


def _add_hybrid_options(command: argparse.ArgumentParser) -> None:
    """Add the options that turn a BM25 search into a hybrid one."""
    command.add_argument(
        "--hybrid",
        action="store_true",
        help="combine BM25 with the embedding vectors stored by 'index --embedder'",
    )
    command.add_argument(
        "--hybrid-weight",
        type=float,
        default=DEFAULT_WEIGHT,
        metavar="W",
        help="share of the vector ranking in the combined rank, 0 to 1 "
        f"(default: {DEFAULT_WEIGHT})",
    )
    command.add_argument(
        "--min-similarity",
        type=float,
        default=None,
        metavar="COSINE",
        help="with --hybrid, leave chunks with a lower cosine similarity out of the "
        "vector ranking",
    )
    _add_embedder_options(command, building=False)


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
    _add_hybrid_options(command)
    command.add_argument("--json", action="store_true", help="print the result as JSON")


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the ``docuquery`` command."""
    parser = argparse.ArgumentParser(
        prog="docuquery",
        description="Local retrieval-augmented Q&A over a folder of text files.",
    )
    parser.add_argument("--version", action="version", version=f"docuquery {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    index_cmd = commands.add_parser("index", help="chunk and index a folder of documents")
    index_cmd.add_argument("directory", type=Path, help="folder with .txt, .md, .html, .rst or .jsonl files")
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
        default=None,
        help="maximum words per chunk (default: as in the existing index, "
        f"else {DEFAULT_CHUNK_SIZE})",
    )
    index_cmd.add_argument(
        "--overlap",
        type=int,
        default=None,
        help="maximum words shared by neighbouring chunks (default: as in the existing "
        f"index, else {DEFAULT_OVERLAP})",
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
    _add_embedder_options(index_cmd, building=True)
    index_cmd.add_argument(
        "--jsonl-text-field",
        dest="jsonl_text_fields",
        action="append",
        default=None,
        metavar="FIELD",
        help="field of a .jsonl record to index as its text; a dotted path reaches into "
        "nested objects (default: those of the existing index, else text; can be given "
        "more than once)",
    )
    index_cmd.add_argument(
        "--jsonl-title-field",
        default=None,
        metavar="FIELD",
        help="field of a .jsonl record to use as the heading of its chunks (default: "
        f"the one of the existing index, else {DEFAULT_JSONL_TITLE_FIELD}; '' for none)",
    )
    index_cmd.add_argument("--json", action="store_true", help="print the result as JSON")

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
    ask_cmd.add_argument(
        "--base-url",
        default=None,
        metavar="URL",
        help="address of the Messages API server for --llm anthropic, such as a local "
        f"gateway (default: ${BASE_URL_ENV_VAR}, or Anthropic's own)",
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
    _add_hybrid_options(eval_cmd)
    eval_cmd.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser


def _make_client(args: argparse.Namespace) -> LLMClient:
    if args.llm == "anthropic":
        return AnthropicClient(
            max_tokens=args.max_tokens, timeout=args.timeout, base_url=args.base_url
        )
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


def _index_command(directory: Path, index_path: Path, options: str = "") -> str:
    """The command that updates the index at ``index_path``, for a message."""
    where = "" if index_path == DEFAULT_INDEX_PATH else f" --index {index_path.as_posix()}"
    return f"docuquery index {directory.as_posix()}{where}{options}"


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
            f"The index is out of date. Run '{_line(_index_command(root, index_path))}' to update it."
        )
        if status.unreadable:
            lines.append(
                f"That also drops {len(status.unreadable)} indexed files that could not be read "
                "(see the warnings). Make them readable first to keep them."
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
    """Print ``data`` as JSON that a program reading the output can always decode.

    The text is written as it is only when stdout is UTF-8. With any other
    encoding (a pipe on Windows uses the ANSI code page) every non-ASCII
    character is written as a JSON escape, so the bytes mean the same in
    whatever encoding the reader assumes.
    """
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower().replace("_", "-")
    text = json.dumps(data, indent=2, ensure_ascii=encoding not in ("utf-8", "utf8"))
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate, from a file name that is not valid Unicode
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


def _note(args: argparse.Namespace, message: str) -> None:
    """Print a progress line: to stdout, or to stderr when stdout carries JSON."""
    print(message, file=sys.stderr if args.json else sys.stdout)


def _load_previous(
    args: argparse.Namespace,
) -> tuple[DocIndex | None, JsonlFields | None, tuple[int, int]]:
    """Load the index to update, or explain why all files are chunked again.

    Also returns the JSON Lines fields of the existing index, which are kept
    even when nothing else of it can be reused, and the chunk size and overlap
    for this run: the given ones, else those of the existing index.
    """
    given = (args.chunk_size, args.overlap)
    path: Path = args.index_path
    previous = fields = stored = None
    if args.rebuild:
        fields, stored = stored_jsonl_fields(path), stored_chunk_settings(path)
    else:
        try:
            previous = DocIndex.load(path)
        except FileNotFoundError:
            pass
        except IndexFormatError as exc:
            _note(args, f"Existing index cannot be reused: {exc}. Rebuilding it.")
            fields, stored = stored_jsonl_fields(path), stored_chunk_settings(path)
            if stored is None and given == (None, None):
                _note(
                    args,
                    "Its chunk settings cannot be read either; using the defaults, "
                    f"--chunk-size {DEFAULT_CHUNK_SIZE} --overlap {DEFAULT_OVERLAP}.",
                )
        else:
            fields, stored = previous.jsonl_fields, (previous.chunk_size, previous.overlap)
    settings = choose_chunk_settings(stored, *given)
    if settings != choose_chunk_settings(None, *given):
        _note(
            args,
            f"Chunk settings, as in the existing index: --chunk-size {settings[0]} "
            f"--overlap {settings[1]}.",
        )
    if previous is not None and stored is not None and stored != settings:
        _note(
            args,
            "Existing index cannot be reused: it was built with "
            f"--chunk-size {stored[0]} --overlap {stored[1]}. Rebuilding it.",
        )
        previous = None
    return previous, fields, settings


def _jsonl_fields(args: argparse.Namespace, stored: JsonlFields | None) -> JsonlFields:
    """The JSON Lines fields for this run; says so when they come from the index."""
    given = (args.jsonl_text_fields, args.jsonl_title_field)
    fields = choose_jsonl_fields(stored, *given)
    if fields != choose_jsonl_fields(None, *given):
        _note(
            args,
            f"JSON Lines fields, as in the existing index: text {', '.join(fields.text)}; "
            f"title {fields.title or '(none)'}.",
        )
    return fields


def _print_update(update: IndexUpdate, index_path: Path, vectors: VectorUpdate | None) -> None:
    index = update.index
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
    if vectors is not None:
        store = vectors.store
        print(
            f"Vectors written to {vectors_path(index_path).as_posix()} "
            f"({_line(store.embedder)}, {store.dimension} dimensions, "
            f"{vectors.embedded} embedded, {vectors.reused} reused)"
        )


def _embeddings_url(args: argparse.Namespace) -> str | None:
    return args.embeddings_url or os.environ.get(EMBEDDINGS_URL_ENV_VAR, "").strip() or None


def _embedder(name: str, args: argparse.Namespace) -> Embedder:
    """Create the embedder ``name`` from the options and the environment."""
    return make_embedder(
        name,
        url=_embeddings_url(args),
        api_key=os.environ.get(EMBEDDINGS_KEY_ENV_VAR) or None,
    )


def _old_vectors(args: argparse.Namespace) -> VectorStore | None:
    """Load the vectors beside the index, or None if there are none that can be read."""
    try:
        return VectorStore.load(vectors_path(args.index_path))
    except (OSError, VectorStoreError):
        return None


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
    if args.embeddings_url is not None and args.embedder is None:
        _error("--embeddings-url needs --embedder, for example --embedder http:<model>")
        return 2
    vectors: VectorUpdate | None = None
    try:
        validate_chunk_settings(*choose_chunk_settings(None, args.chunk_size, args.overlap))
        if not args.directory.is_dir():
            raise NotADirectoryError(f"not a directory: {args.directory.as_posix()}")
        embedder = None if args.embedder is None else _embedder(args.embedder, args)
        choose_jsonl_fields(None, args.jsonl_text_fields, args.jsonl_title_field)  # are they usable?
        previous, stored, (chunk_size, overlap) = _load_previous(args)
        update = update_index(
            args.directory,
            previous,
            chunk_size=chunk_size,
            overlap=overlap,
            jsonl_fields=_jsonl_fields(args, stored),
        )
        _warn_skipped(update.skipped)
        for source, note in update.ignored:
            _warn(f"{source}: {note}")
        for source in update.undecodable:
            _warn(f"{source} is not valid UTF-8; the invalid bytes were replaced")
        if not update.index.chunks:
            _error(
                f"no .txt or .md content found under {args.directory.as_posix()}{OTHER_FORMATS}"
            )
            if args.index_path.exists():
                print(
                    f"The existing index at {args.index_path.as_posix()} was not changed.",
                    file=sys.stderr,
                )
            return 1
        stale = _old_vectors(args)
        if embedder is not None:
            vectors = build_vectors(
                update.index, embedder, None if args.rebuild else stale
            )
        update.index.save(args.index_path)
        if vectors is not None:
            vectors.store.save(vectors_path(args.index_path))
        elif stale is not None and not stale.fits(update.index):
            _warn(
                f"the vectors in {vectors_path(args.index_path).as_posix()} no longer match "
                "the index; run '"
                + _index_command(args.directory, args.index_path, f" --embedder {stale.embedder}")
                + "' before the next --hybrid search"
            )
    except EmbeddingError as exc:
        _error(exc)
        print("Nothing was written.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        _error(exc)
        return 2
    if args.json:
        _print_json(index_payload(update, args.index_path, vectors))
    else:
        _print_update(update, args.index_path, vectors)
    return 3 if update.skipped else 0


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


class _Failure(Exception):
    """An error that was already explained to the user; carries the exit code."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _make_retriever(args: argparse.Namespace, index: DocIndex) -> Retriever | None:
    """Return the hybrid search the options ask for, or None for plain BM25.

    Raises:
        _Failure: after printing the error. Code 2 for options and vectors
            that cannot be used, 1 when the embedder itself cannot be set up.
    """
    if not args.hybrid:
        given = [
            option
            for option, used in (
                ("--hybrid-weight", args.hybrid_weight != DEFAULT_WEIGHT),
                ("--min-similarity", args.min_similarity is not None),
                ("--embedder", args.embedder is not None),
                ("--embeddings-url", args.embeddings_url is not None),
            )
            if used
        ]
        if given:
            _error(f"{given[0]} only has an effect together with --hybrid")
            raise _Failure(2)
        return None
    if not (math.isfinite(args.hybrid_weight) and 0.0 <= args.hybrid_weight <= 1.0):
        _error("--hybrid-weight must be a number between 0 and 1")
        raise _Failure(2)
    if args.min_similarity is not None and not math.isfinite(args.min_similarity):
        _error("--min-similarity must be a number")
        raise _Failure(2)
    try:
        store = load_vectors(args.index_path, index, args.embedder)
        embedder = _embedder(store.embedder, args)
    except EmbeddingError as exc:
        _error(exc)
        raise _Failure(1) from None
    except (OSError, ValueError) as exc:
        _error(exc)
        raise _Failure(2) from None
    return hybrid_retriever(
        index,
        store,
        embedder,
        sources=getattr(args, "sources", ()),
        min_score=args.min_score,
        min_similarity=args.min_similarity,
        weight=args.hybrid_weight,
    )


def _run_search(args: argparse.Namespace) -> int:
    index = _load_for_query(args)
    if index is None:
        return 2
    try:
        retriever = _make_retriever(args, index)
        if retriever is None:
            hits = index.search(
                args.query, top_k=args.top_k, sources=args.sources, min_score=args.min_score
            )
        else:
            hits = retriever(args.query, args.top_k)
    except _Failure as failure:
        return failure.code
    except EmbeddingError as exc:
        _error(exc)
        return 1
    if args.json:
        mode = MODE_BM25 if retriever is None else MODE_HYBRID
        _print_json(search_payload(args.query, hits, mode))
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
    if args.base_url is not None:
        try:
            check_http_url(args.base_url, "--base-url")
        except ValueError as exc:
            _error(exc)
            return 2
    index = _load_for_query(args)
    if index is None:
        return 2
    try:
        retriever = _make_retriever(args, index)
        client = _make_client(args)
        answer = ask(
            index,
            args.question,
            client,
            top_k=args.top_k,
            sources=args.sources,
            min_score=args.min_score,
            retriever=retriever,
            mode=MODE_BM25 if retriever is None else MODE_HYBRID,
        )
    except _Failure as failure:
        return failure.code
    except (LLMError, EmbeddingError) as exc:
        _error(exc)
        return 1

    if args.json:
        _print_json(answer_payload(answer))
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
        _print_json(status_payload(status, index, args.index_path, root))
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
    try:
        retriever = _make_retriever(args, index)
        report = evaluate(
            index, cases, top_k=args.top_k, min_score=args.min_score, retriever=retriever
        )
    except _Failure as failure:
        return failure.code
    except EmbeddingError as exc:
        _error(exc)
        return 1
    if args.json:
        _print_json(eval_payload(report, MODE_BM25 if retriever is None else MODE_HYBRID))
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
