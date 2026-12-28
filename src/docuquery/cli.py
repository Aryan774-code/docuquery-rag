"""Command line interface: ``docuquery index``, ``docuquery search`` and ``docuquery ask``."""

from __future__ import annotations

import argparse
import json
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
from docuquery.index import (
    DEFAULT_INDEX_PATH,
    DocIndex,
    IndexFormatError,
    IndexUpdate,
    RetrievedChunk,
    update_index,
)
from docuquery.llm import AnthropicClient, ExtractiveClient, LLMClient, LLMError
from docuquery.qa import Answer, ask

PREVIEW_CHARS = 160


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
    return parser


def _make_client(name: str) -> LLMClient:
    if name == "anthropic":
        return AnthropicClient()
    return ExtractiveClient()


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= PREVIEW_CHARS:
        return flat
    return flat[: PREVIEW_CHARS - 3].rstrip() + "..."


def format_answer(answer: Answer) -> str:
    """Render an answer and its cited sources as plain text."""
    lines = [f"Question: {answer.question}", "", f"Answer ({answer.client}):"]
    lines.extend(f"  {line}" for line in answer.text.splitlines())
    if answer.sources:
        lines.extend(["", "Sources:"])
        for source in answer.sources:
            lines.append(f"  [{source.rank}] {source.chunk.citation}  (score {source.score:.3f})")
            lines.append(f"      {_preview(source.chunk.text)}")
    return "\n".join(lines)


def format_hits(query: str, hits: Sequence[RetrievedChunk]) -> str:
    """Render search results as plain text, best match first."""
    lines = [f"Query: {query}", ""]
    if not hits:
        lines.append("No indexed passage matches the query.")
    for hit in hits:
        section = f"  {hit.chunk.heading}" if hit.chunk.heading else ""
        lines.append(f"[{hit.rank}] {hit.chunk.citation}  (score {hit.score:.3f}){section}")
        lines.append(f"    {_preview(hit.chunk.text)}")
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
    print(f"error: {message}", file=sys.stderr)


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
        print(
            f"warning: {source} is not valid UTF-8; the invalid bytes were replaced",
            file=sys.stderr,
        )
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
    try:
        validate_chunk_settings(args.chunk_size, args.overlap)
        if not args.directory.is_dir():
            raise NotADirectoryError(f"not a directory: {args.directory}")
        update = update_index(
            args.directory,
            _load_previous(args),
            chunk_size=args.chunk_size,
            overlap=args.overlap,
        )
        if not update.index.chunks:
            _error(f"no .txt or .md content found under {args.directory}")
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
    try:
        return DocIndex.load(args.index_path)
    except FileNotFoundError:
        _error(f"no index at {args.index_path.as_posix()}; run 'docuquery index <dir>' first")
    except IndexFormatError as exc:
        _error(f"{exc}; run 'docuquery index <dir>' to rebuild it")
    except OSError as exc:
        _error(exc)
    return None


def _run_search(args: argparse.Namespace) -> int:
    index = _load_for_query(args)
    if index is None:
        return 2
    hits = index.search(args.query, top_k=args.top_k)
    if args.json:
        _print_json({"query": args.query, "results": [hit.to_dict() for hit in hits]})
    else:
        print(format_hits(args.query, hits))
    return 0


def _run_ask(args: argparse.Namespace) -> int:
    index = _load_for_query(args)
    if index is None:
        return 2
    try:
        client = _make_client(args.llm)
        answer = ask(index, args.question, client, top_k=args.top_k)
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
    if args.command == "search":
        return _run_search(args)
    return _run_ask(args)


if __name__ == "__main__":
    raise SystemExit(main())
