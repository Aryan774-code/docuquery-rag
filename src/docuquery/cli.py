"""Command line interface: ``docuquery index <dir>`` and ``docuquery ask "question"``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from docuquery import __version__
from docuquery.chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP
from docuquery.index import DEFAULT_INDEX_PATH, DocIndex, IndexFormatError, build_index
from docuquery.llm import AnthropicClient, ExtractiveClient, LLMClient, LLMError
from docuquery.qa import Answer, ask

PREVIEW_CHARS = 160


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
        help=f"words per chunk (default: {DEFAULT_CHUNK_SIZE})",
    )
    index_cmd.add_argument(
        "--overlap",
        type=int,
        default=DEFAULT_OVERLAP,
        help=f"words shared by neighbouring chunks (default: {DEFAULT_OVERLAP})",
    )

    ask_cmd = commands.add_parser("ask", help="answer a question from the indexed documents")
    ask_cmd.add_argument("question", help="the question to answer")
    ask_cmd.add_argument(
        "--index",
        dest="index_path",
        type=Path,
        default=DEFAULT_INDEX_PATH,
        help=f"index file to read (default: {DEFAULT_INDEX_PATH.as_posix()})",
    )
    ask_cmd.add_argument(
        "--top-k", type=int, default=4, help="number of chunks to retrieve (default: 4)"
    )
    ask_cmd.add_argument(
        "--llm",
        choices=("extractive", "anthropic"),
        default="extractive",
        help="answer generator: offline 'extractive' (default) or 'anthropic'",
    )
    ask_cmd.add_argument("--json", action="store_true", help="print the result as JSON")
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


def _run_index(args: argparse.Namespace) -> int:
    try:
        index = build_index(args.directory, chunk_size=args.chunk_size, overlap=args.overlap)
    except (NotADirectoryError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not index.chunks:
        print(f"error: no .txt or .md content found under {args.directory}", file=sys.stderr)
        return 1
    index.save(args.index_path)
    print(
        f"Indexed {len(index.sources)} files into {len(index.chunks)} chunks "
        f"({len(index.bm25.postings)} distinct terms)."
    )
    print(f"Index written to {args.index_path.as_posix()}")
    return 0


def _run_ask(args: argparse.Namespace) -> int:
    if args.top_k <= 0:
        print("error: --top-k must be a positive integer", file=sys.stderr)
        return 2
    try:
        index = DocIndex.load(args.index_path)
    except FileNotFoundError:
        print(
            f"error: no index at {args.index_path.as_posix()}; run 'docuquery index <dir>' first",
            file=sys.stderr,
        )
        return 2
    except IndexFormatError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        client = _make_client(args.llm)
        answer = ask(index, args.question, client, top_k=args.top_k)
    except LLMError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(answer.to_dict(), indent=2, ensure_ascii=False))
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
    return _run_ask(args)


if __name__ == "__main__":
    raise SystemExit(main())
