"""Document loading and chunking along headings, paragraphs and sentences."""

from __future__ import annotations

import os
import re
import stat
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from docuquery.htmlpage import HTML_EXTENSIONS, page_encoding
from docuquery.structure import MARKDOWN_EXTENSIONS, QUOTE_RE, Section, parse_with_code
from docuquery.text import HtmlRows, LineFacts, cells_before, split_sentences

DEFAULT_CHUNK_SIZE = 120
DEFAULT_OVERLAP = 30
# .txt and .md are chunked directly; docuquery.formats reads the others.
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".txt", ".md", ".html", ".htm", ".rst", ".jsonl")


@dataclass(frozen=True, slots=True)
class Chunk:
    """A contiguous slice of one source document.

    ``start_line`` and ``end_line`` are 1-based and inclusive, so a chunk can be
    cited as ``source:start_line-end_line``. ``heading`` is the path of Markdown
    headings the chunk sits under, such as ``Guide > Rollback``, or an empty
    string. It is context for retrieval and display, not part of ``text``.
    ``code_lines`` lists the lines of ``text`` that are fenced code or YAML
    front matter, as ``(first, last)`` ranges counted from 0 at the chunk's own
    first line, both ends included. It comes from the whole document, so it is
    right even when the chunk starts or ends in the middle of a code block.
    :func:`chunk_text` always fills it in; ``None`` means "not known", for a
    chunk that was put together by hand. ``heading_lines`` lists the lines that
    are a heading in the same way, also of a table whose rows are not in ``text``.

    The other fields too hold what ``text`` does not show. ``quote_depth`` is for a
    chunk that begins in the middle of a line of a block quote: the number of ``>`` at
    the start of that line that are missing. ``item_lines`` lists the lines that begin a
    numbered list item, or is ``None`` if that is not known. ``table_columns`` are the
    names of the columns if the chunk begins inside a table, below its header, and
    ``table_cell`` is the number of cells of its first line that are missing.
    ``html_rows`` tells which lines are the rows of an HTML table.
    """

    id: str
    source: str
    index: int
    text: str
    start_line: int
    end_line: int
    heading: str = ""
    code_lines: tuple[tuple[int, int], ...] | None = None
    heading_lines: tuple[tuple[int, int], ...] | None = None
    quote_depth: int = 0
    item_lines: tuple[tuple[int, int], ...] | None = None
    table_columns: tuple[str, ...] = ()
    table_cell: int = 0
    html_rows: tuple[HtmlRows, ...] = ()

    @property
    def citation(self) -> str:
        """Return a human-readable ``path:lines`` reference for this chunk."""
        if self.start_line == self.end_line:
            return f"{self.source}:{self.start_line}"
        return f"{self.source}:{self.start_line}-{self.end_line}"

    def to_dict(self) -> dict[str, Any]:
        """Serialise the chunk to a JSON-compatible dict."""
        data = asdict(self)
        for name in ("code_lines", "heading_lines", "item_lines"):
            if data[name] is not None:
                data[name] = [list(span) for span in data[name]]
        data["table_columns"] = list(self.table_columns)
        data["html_rows"] = [
            {
                "columns": list(table.columns),
                "rows": [[first, last, list(words)] for first, last, words in table.rows],
            }
            for table in self.html_rows
        ]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Chunk:
        """Rebuild a chunk from :meth:`to_dict` output.

        Raises:
            ValueError: if the source is not a relative path inside the document
                folder, the index or another number is negative, the line range is
                impossible, or the lines of ``code_lines``, ``heading_lines``,
                ``item_lines`` or ``html_rows`` are not ascending ranges inside the chunk.
        """
        chunk = cls(
            id=str(data["id"]),
            source=str(data["source"]),
            index=int(data["index"]),
            text=str(data["text"]),
            start_line=int(data["start_line"]),
            end_line=int(data["end_line"]),
            heading=str(data.get("heading", "")),
            code_lines=_spans_from_json(data, "code_lines"),
            heading_lines=_spans_from_json(data, "heading_lines"),
            quote_depth=int(data.get("quote_depth", 0)),  # up to 0.9.0 there was none
            item_lines=_spans_from_json(data, "item_lines"),
            table_columns=_names_from_json(data.get("table_columns", [])),
            table_cell=int(data.get("table_cell", 0)),
            html_rows=_html_rows_from_json(data.get("html_rows", [])),
        )
        if not is_safe_source(chunk.source):
            raise ValueError(f"chunk source {chunk.source!r} is not a path inside the folder")
        if chunk.index < 0:
            raise ValueError(f"chunk index {chunk.index} is negative")
        if chunk.quote_depth < 0:
            raise ValueError(f"chunk quote_depth {chunk.quote_depth} is negative")
        if chunk.table_cell < 0:
            raise ValueError(f"chunk table_cell {chunk.table_cell} is negative")
        if not 1 <= chunk.start_line <= chunk.end_line:
            raise ValueError(
                f"chunk lines {chunk.start_line}-{chunk.end_line} are not a valid range"
            )
        html_lines = [(first, last) for table in chunk.html_rows for first, last, _ in table.rows]
        # Not end_line - start_line: in HTML and JSON Lines a line of the file can give many.
        bottom = chunk.text.count("\n")
        for name, spans in (
            ("code_lines", chunk.code_lines),
            ("heading_lines", chunk.heading_lines),
            ("item_lines", chunk.item_lines),
            ("html_rows", html_lines),
        ):
            previous = -1
            for first, last in spans or ():
                if not previous < first <= last <= bottom:
                    raise ValueError(f"chunk {name} {first}-{last} are not inside the chunk")
                previous = last
        return chunk


def _spans_from_json(data: dict[str, Any], name: str) -> tuple[tuple[int, int], ...] | None:
    """Read the line ranges that :meth:`Chunk.to_dict` stored under ``name``."""
    spans = data.get(name)
    if spans is None:
        return None
    if not (isinstance(spans, list) and all(
        isinstance(span, list)
        and len(span) == 2
        and all(type(number) is int for number in span)
        for span in spans
    )):
        raise ValueError(f"chunk {name} must be a list of [first, last] line numbers")
    return tuple((span[0], span[1]) for span in spans)


def _names_from_json(names: Any) -> tuple[str, ...]:
    """Read the names of columns that :meth:`Chunk.to_dict` stored."""
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ValueError("chunk column names must be a list of strings")
    return tuple(names)


def _html_rows_from_json(tables: Any) -> tuple[HtmlRows, ...]:
    """Read the rows of HTML tables that :meth:`Chunk.to_dict` stored."""
    found = []
    for table in tables:
        rows = []
        for first, last, words in table["rows"]:
            numbers = (first, last, *words)
            if not all(type(number) is int and number >= 0 for number in numbers):
                raise ValueError("chunk html_rows must hold line numbers and word counts")
            rows.append((first, last, tuple(words)))
        found.append(HtmlRows(_names_from_json(table["columns"]), tuple(rows)))
    return tuple(found)


def _line_spans(numbers: set[int], first: int, last: int) -> tuple[tuple[int, int], ...]:
    """Return the members of ``numbers`` within ``[first, last]`` as ranges relative to ``first``."""
    spans: list[tuple[int, int]] = []
    for number in range(first, last + 1):
        if number not in numbers:
            continue
        if spans and spans[-1][1] == number - first - 1:
            spans[-1] = (spans[-1][0], number - first)
        else:
            spans.append((number - first, number - first))
    return tuple(spans)


def is_safe_source(source: str) -> bool:
    """Whether ``source`` is a relative path that stays inside the document folder."""
    parts = re.split(r"[\\/]", source)
    return (
        bool(source)
        and not source.startswith(("/", "\\"))
        and ".." not in parts
        and "\x00" not in source
    )


def validate_chunk_settings(chunk_size: int, overlap: int) -> None:
    """Raise ``ValueError`` unless ``0 <= overlap < chunk_size``."""
    if chunk_size <= 0:
        raise ValueError(f"chunk_size must be a positive integer (got {chunk_size})")
    if not 0 <= overlap < chunk_size:
        raise ValueError(
            "overlap must satisfy 0 <= overlap < chunk_size "
            f"(got overlap {overlap}, chunk_size {chunk_size})"
        )


def _last_break(breaks: list[int], lowest: int, highest: int) -> int | None:
    """Return the largest value of the sorted ``breaks`` within ``[lowest, highest]``."""
    position = bisect_right(breaks, highest) - 1
    if position >= 0 and breaks[position] >= lowest:
        return breaks[position]
    return None


def _next_window(
    section: Section, starts: list[int], covered: int, chunk_size: int
) -> tuple[int, int]:
    """Choose the next ``(start, end)`` word range of ``section``.

    ``starts`` are the allowed start positions, largest overlap first, and
    ``covered`` is where the previous window ended. In order of preference the
    window ends at the end of the section, between paragraphs, between
    sentences, and only then in the middle of a sentence. Ends that would add
    less than a quarter of a chunk are a second choice.

    At the start of a paragraph the overlap may shrink to fit the paragraph
    whole. Inside a paragraph that is already being split it does not.
    """
    ends = ([section.end], section.paragraphs, section.sentences)
    whole_paragraphs = (
        covered == section.start or _last_break(section.paragraphs, covered, covered) is not None
    )
    for least in (max(1, chunk_size // 4), 1):
        if whole_paragraphs:
            attempts = [(start, breaks) for breaks in ends for start in starts]
        else:
            attempts = [(start, breaks) for start in starts for breaks in ends]
        for start, breaks in attempts:
            lowest = covered + (1 if breaks is ends[0] else least)
            end = _last_break(breaks, lowest, start + chunk_size)
            if end is not None:
                return start, end

    # The next sentence does not fit. It may still fit without the heading.
    body = section.body
    if covered < body <= starts[0] + chunk_size:
        if _last_break([*section.sentences, section.end], body + 1, body + chunk_size) is not None:
            return starts[0], body
    return starts[0], starts[0] + chunk_size


def _windows(section: Section, chunk_size: int, overlap: int) -> Iterator[tuple[int, int]]:
    """Yield word ranges that cover ``section``, each ending later than the one before."""
    clean_starts = sorted({section.body, *section.sentences})
    starts = [section.start]
    covered = section.start
    while covered < section.end:
        start, covered = _next_window(section, starts, covered, chunk_size)
        yield start, covered
        earliest = max(covered - overlap, start + 1)
        inside = slice(bisect_left(clean_starts, earliest), bisect_right(clean_starts, covered))
        starts = clean_starts[inside] or [earliest]


def chunk_text(
    text: str,
    source: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    """Split ``text`` into chunks of at most ``chunk_size`` words.

    In Markdown sources a chunk never crosses a heading. Within a section,
    chunks start and end between paragraphs or sentences; a sentence is only
    cut when it is longer than ``chunk_size`` by itself. Neighbouring chunks of
    one section share up to ``overlap`` words, rounded down to whole sentences
    (exactly ``overlap`` words where a sentence had to be cut).

    The original text between the first and last word of each chunk is kept
    verbatim (including line breaks), so chunks read like the source file.

    Raises:
        ValueError: if ``chunk_size`` is not positive or ``overlap`` is not in
            ``[0, chunk_size)``.
    """
    validate_chunk_settings(chunk_size, overlap)
    words, sections, code, headings = parse_with_code(
        text, markdown=source.lower().endswith(MARKDOWN_EXTENSIONS)
    )
    lines = text.split("\n")
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line) + 1)
    facts = LineFacts()
    split_sentences(  # read as a whole: a chunk does not show what stands before it
        text,
        code_fences=source.lower().endswith(MARKDOWN_EXTENSIONS),
        code_lines=[(number, number) for number in code],
        heading_lines=[(number, number) for number in headings],
        facts=facts,
    )
    chunks: list[Chunk] = []
    for section in sections:
        for start, end in _windows(section, chunk_size, overlap):
            first, last = words[start], words[end - 1]
            index = len(chunks)
            shown = QUOTE_RE.match(text[first.start : last.end].partition("\n")[0])
            marks = shown[0].count(">") if shown else 0
            top, bottom = first.line - 1, last.line - 1
            begun = first.start - line_starts[top]  # where in its line the chunk begins
            whole_line = not QUOTE_RE.sub("", lines[top][:begun]).strip()
            columns = facts.columns.get(top, ())
            if sum(len(name.split()) for name in columns) > chunk_size:
                columns = ()  # it would take more room than the chunks themselves
            cut_off = {bottom} & facts.headers  # of a table that begins in the next chunk
            chunks.append(
                Chunk(
                    id=f"{source}#{index}",
                    source=source,
                    index=index,
                    text=text[first.start : last.end],
                    start_line=first.line,
                    end_line=last.line,
                    heading=section.heading,
                    code_lines=_line_spans(code, top, bottom),
                    heading_lines=_line_spans(headings | cut_off, top, bottom),
                    quote_depth=max(section.quotes.get(first.line, 0) - marks, 0),
                    item_lines=_line_spans(facts.items - (set() if whole_line else {top}), top, bottom),
                    table_columns=columns,
                    table_cell=cells_before(lines[top], begun) if columns else 0,
                )
            )
    return chunks


def decode_document(data: bytes, source: str = "") -> tuple[str, bool]:
    """Decode file contents as UTF-8 and return ``(text, is_valid)``.

    An HTML file, which is told by the extension of ``source``, that is not
    valid UTF-8 is read in the character set it declares, if that is a known
    one. A leading byte order mark is dropped and line endings become ``\\n``.
    Invalid bytes are replaced, in which case ``is_valid`` is false.
    """
    encoding = "utf-8-sig"
    try:
        text, is_valid = data.decode(encoding), True
    except UnicodeDecodeError:
        if source.lower().endswith(HTML_EXTENSIONS):
            encoding = page_encoding(data) or encoding
        try:
            text, is_valid = data.decode(encoding), True
        except UnicodeDecodeError:
            text, is_valid = data.decode(encoding, errors="replace"), False
    return text.replace("\r\n", "\n").replace("\r", "\n"), is_valid


def _is_junction(entry: os.DirEntry[str]) -> bool:
    """Whether ``entry`` is a Windows junction. ``DirEntry.is_junction`` is new in Python 3.12."""
    tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    return tag is not None and (
        getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) == tag
    )


def _entries(
    root: Path, on_error: Callable[[Path, OSError], None], on_outside: Callable[[Path], None]
) -> Iterator[Path]:
    """Yield everything under ``root`` that is not hidden, in no particular order.

    Symbolic links to folders are not followed. A junction, the other kind of
    folder link on Windows, is followed only if it leads to a folder that is not
    reached in another way, so no folder is visited twice and a junction to a
    folder above it is not a loop. Ordinary folders go first, then junctions in
    the order of their paths. ``on_error`` is called for each folder that cannot
    be listed, and ``on_outside`` for each junction that leads out of ``root``;
    nothing of them is yielded.
    """
    real_root = Path(os.path.realpath(root))
    # Each folder with its real path, which a folder in it can be told from
    # without asking the system again.
    pending = [(root, os.path.realpath(root))]
    junctions: list[Path] = []
    visited: set[str] = set()
    while pending or junctions:
        if pending:
            folder, real = pending.pop()
        else:
            junctions.sort(reverse=True)
            folder = junctions.pop()
            real = os.path.realpath(folder)
            if not Path(real).is_relative_to(real_root):
                on_outside(folder)
                continue
        if os.path.normcase(real) in visited:
            continue
        visited.add(os.path.normcase(real))
        try:
            with os.scandir(folder) as entries:
                found = [entry for entry in entries if not entry.name.startswith(".")]
        except OSError as exc:
            on_error(folder, exc)
            continue
        for entry in found:
            path = folder / entry.name
            yield path
            try:
                if _is_junction(entry):
                    junctions.append(path)
                elif entry.is_dir(follow_symlinks=False):
                    pending.append((path, os.path.join(real, entry.name)))
            except OSError:
                continue


def iter_files(
    root: Path,
    extensions: tuple[str, ...] = SUPPORTED_EXTENSIONS,
    on_skip: Callable[[str, str], None] | None = None,
) -> Iterator[tuple[str, Path]]:
    """Yield ``(relative_posix_path, path)`` for each supported file under ``root``.

    Files are visited in sorted order so indexing is deterministic. Hidden
    files and directories (names starting with a dot) are skipped.

    A symbolic link is only followed if it leads to a file inside ``root``. A
    folder that Windows junctions make reachable by several paths is visited
    once, under its own path if that is one of them.
    A link that leads anywhere else is not yielded; ``on_skip`` is called with
    its relative path and the reason instead, once for a junction to a folder,
    which is not looked into. The same goes for a folder that
    cannot be listed (``.`` is ``root`` itself) and for a file in a folder that
    may be listed but not entered.

    Raises:
        NotADirectoryError: if ``root`` is not an existing directory.
    """
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")
    real_root = root.resolve()

    def skip(path: Path, reason: str) -> None:
        if on_skip is not None:
            on_skip(path.relative_to(root).as_posix(), reason)

    def skip_folder(folder: Path, error: OSError) -> None:
        skip(folder, f"the folder cannot be listed ({error.strerror or type(error).__name__})")

    def skip_outside(junction: Path) -> None:
        skip(junction, "it resolves to a folder outside the document folder")

    for path in sorted(_entries(root, skip_folder, skip_outside)):
        if path.suffix.lower() not in extensions:
            continue
        try:
            path.stat()  # is_file() hides a refusal from Python 3.14 on
        except PermissionError as exc:
            skip(path, f"it cannot be read ({exc.strerror or type(exc).__name__})")
            continue
        except OSError:
            pass
        try:
            if not path.is_file():
                continue
            inside = path.resolve().is_relative_to(real_root)
        except (OSError, RuntimeError):  # for example a loop of links
            inside = False
        if not inside:
            skip(path, "it resolves to a file outside the document folder")
            continue
        yield path.relative_to(root).as_posix(), path


def iter_documents(
    root: Path, extensions: tuple[str, ...] = SUPPORTED_EXTENSIONS
) -> Iterator[tuple[str, str]]:
    """Yield ``(relative_posix_path, text)`` for each supported file under ``root``.

    Uses the file order of :func:`iter_files`. Bytes that cannot be decoded
    (:func:`decode_document`) are replaced rather than aborting the run.

    Raises:
        NotADirectoryError: if ``root`` is not an existing directory.
    """
    for source, path in iter_files(root, extensions):
        yield source, decode_document(path.read_bytes(), source)[0]
