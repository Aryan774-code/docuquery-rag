"""Documents that are not plain text or Markdown: HTML, reStructuredText, JSON Lines.

Each of these is first turned into *parts*: stretches of plain text under one
heading, with the line of the file every line of text came from. A part is then
chunked like a plain text file (:func:`docuquery.chunking.chunk_text`), so a
chunk never crosses a heading or, in a JSON Lines file, a record, and its
citation still points at lines of the file that was indexed.

- **HTML** (``.html``, ``.htm``): the text between the tags, read with the
  standard library's parser. Scripts, styles, a few other elements that
  hold no prose and elements that are hidden are dropped, ``<h1>`` to ``<h6>`` become the heading path.
- **reStructuredText** (``.rst``): section titles become the heading path;
  comments, targets, transitions and directive markers are left out. This is
  a line classifier, not docutils.
- **JSON Lines** (``.jsonl``): every line that is a JSON object is one
  document, built from the fields named by :class:`JsonlFields`.

``.txt`` and ``.md`` files do not pass through any of this.
"""

from __future__ import annotations

import json
import re
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from typing import Any

from docuquery.chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP, Chunk, chunk_text
from docuquery.htmlpage import HTML_EXTENSIONS, OpenElements
from docuquery.structure import HEADING_SEPARATOR
from docuquery.text import HtmlRows

RST_EXTENSIONS: tuple[str, ...] = (".rst",)
JSONL_EXTENSIONS: tuple[str, ...] = (".jsonl",)

DEFAULT_JSONL_TEXT_FIELDS: tuple[str, ...] = ("text",)
DEFAULT_JSONL_TITLE_FIELD = "title"

# Appended to "no .txt or .md content found under <folder>", whose first words are
# kept because the troubleshooting page and existing callers look for them.
OTHER_FORMATS = ", nor any in .html, .htm, .rst or .jsonl files"

# How many line numbers a message about left-out JSON Lines lines spells out.
_LISTED_LINES = 5


@dataclass(frozen=True, slots=True)
class JsonlFields:
    """Which fields of a JSON Lines record make up the document.

    ``text`` names one or more fields; ``title`` names the field that becomes
    the heading of the record's chunks, or is empty for no heading. A name is
    looked up as a key first and then as a dotted path, so ``page.body`` finds
    ``{"page": {"body": ...}}``.

    Raises:
        ValueError: if ``text`` is empty or a name is not a non-empty string.
    """

    text: tuple[str, ...] = DEFAULT_JSONL_TEXT_FIELDS
    title: str = DEFAULT_JSONL_TITLE_FIELD

    def __post_init__(self) -> None:
        names = self.text
        if (
            not isinstance(names, tuple)
            or not names
            or not all(isinstance(name, str) and name for name in names)
        ):
            raise ValueError(
                "the JSON Lines text fields (--jsonl-text-field) must be one or more "
                "field names that are not empty"
            )
        if not isinstance(self.title, str):
            raise ValueError("the JSON Lines title field (--jsonl-title-field) must be a name")


@dataclass(slots=True)
class RowLines:
    """The lines of a part, counted from 0, that hold one row of an HTML table.

    ``words`` has the number of words in each cell and ``columns`` the names of the
    columns, if they are known. ``is_header`` tells that the row holds these names.
    """

    first: int
    last: int
    words: tuple[int, ...]
    columns: tuple[str, ...] = ()
    is_header: bool = False


@dataclass(frozen=True, slots=True)
class Part:
    """Plain text under one heading.

    ``lines`` has one entry per line of ``text``: the 1-based line of the
    source file that line was taken from. It never decreases. ``is_heading``
    tells that the text is the heading itself, which has nothing below it. ``rows``
    are the rows of the HTML tables in it.
    """

    heading: str
    text: str
    lines: list[int]
    is_heading: bool = False
    rows: tuple[RowLines, ...] = ()


class _Sections:
    """Collects lines of text into parts, one per heading."""

    def __init__(self) -> None:
        self.parts: list[Part] = []
        self._open: list[tuple[int, str]] = []
        self._own: tuple[int, str, int] | None = None
        self._lines: list[tuple[str, int]] = []
        self._rows: list[RowLines] = []

    @property
    def has_text(self) -> bool:
        """Whether the current section has any line yet."""
        return bool(self._lines)

    def add_line(self, text: str, line: int) -> None:
        """Add a line of text; an empty one separates paragraphs and is kept once."""
        if text or (self._lines and self._lines[-1][0]):
            self._lines.append((text, line))

    @property
    def size(self) -> int:
        """How many lines the current section has."""
        return len(self._lines)

    def add_row(
        self, start: int, words: tuple[int, ...], columns: tuple[str, ...]
    ) -> RowLines | None:
        """Note that the lines from ``start`` on are a table row with so many words in its cells."""
        last = len(self._lines)
        while last > start and not self._lines[last - 1][0]:
            last -= 1
        while start < last and not self._lines[start][0]:
            start += 1
        found = " ".join(text for text, _ in self._lines[start:last]).split()
        if start == last or len(found) != sum(words):
            return None
        row = RowLines(start, last - 1, words, columns)
        self._rows.append(row)
        return row

    def heading(self, level: int, title: str, line: int) -> None:
        """Start the section of a heading found on ``line``."""
        self._close(level)
        self._open = [item for item in self._open if item[0] < level]
        self._open.append((level, title))
        self._own = (level, title, line)

    def _close(self, next_level: int | None) -> None:
        lines = self._lines
        while lines and not lines[-1][0]:
            lines.pop()
        path = HEADING_SEPARATOR.join(name for _, name in self._open)
        if lines:
            texts = [text for text, _ in lines]
            texts[0] = texts[0].lstrip()
            numbers = [number for _, number in lines]
            self.parts.append(Part(path, "\n".join(texts), numbers, rows=tuple(self._rows)))
        elif self._own is not None and (next_level is None or next_level <= self._own[0]):
            # No text below this heading and no deeper heading that would carry
            # its title: keep the title as the text, so it can still be found.
            self.parts.append(Part(path, self._own[1], [self._own[2]], is_heading=True))
        self._lines = []
        self._rows = []

    def finish(self) -> list[Part]:
        self._close(None)
        self._own = None
        return self.parts


# ---------------------------------------------------------------- HTML

# Elements whose content is not text of the page.
_SKIPPED_ELEMENTS = frozenset({"script", "style", "template", "svg", "noscript", "iframe"})
_PARAGRAPH_ELEMENTS = frozenset(
    "address article aside blockquote body caption details dialog div dl fieldset "
    "figcaption figure footer form header hgroup hr html legend main menu nav ol p pre "
    "search section summary table tbody tfoot thead ul".split()
)
_LINE_ELEMENTS = frozenset({"br", "dd", "dt", "li", "option", "tr"})
_ROW_GROUPS = frozenset({"caption", "tbody", "tfoot", "thead"})
# These also start a paragraph. A line may end anywhere in the file, so only an empty
# line shows where the next row of a table, or the next term of a list, begins.
_ROW_ELEMENTS = frozenset({"dt", "tr"})
# A word never runs on across the edge of these.
_SPACED_ELEMENTS = frozenset({"button", "select", "td", "textarea", "th"})
_HEADING_ELEMENTS = {f"h{level}": level for level in range(1, 7)}


class _CellStart(str):
    """The blank before the text of a table cell, which can be told from other blanks."""


class _Row:
    """The table row that is being read: its cells, and whether all of them are ``<th>``."""

    def __init__(self, start: int) -> None:
        self.start = start  # its first line in the section
        self.cells: list[list[str]] = [[]]  # the first one is for text outside of a cell
        self.only_names = True
        self.has_spans = False  # a cell covers more than one column or row

    def cell(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Take note of the start tag of a cell."""
        self.only_names = self.only_names and tag == "th"
        self.has_spans = self.has_spans or any(
            name in ("colspan", "rowspan") and (value or "1").strip() != "1" for name, value in attrs
        )

    def take(self, pieces: list[str], prefix: str) -> None:
        """Add the text of one line; ``prefix`` is what the reader puts before it."""
        for piece in pieces:
            if isinstance(piece, _CellStart):
                self.cells.append([])
            elif prefix and piece.strip():
                self.cells[-1].append(prefix + piece)
                prefix = ""
            else:
                self.cells[-1].append(piece)
        self.cells[-1].append(" ")

    def texts(self) -> list[str]:
        """Return the text of each cell, or nothing if there is text between them."""
        outside, *cells = (" ".join("".join(cell).split()) for cell in self.cells)
        return [] if outside else cells


class _HTMLReader(HTMLParser):
    """Turns the events of the standard library's HTML parser into parts."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections = _Sections()
        self.title = ""
        self._title: list[str] | None = None
        self._skip = ""
        self._skip_depth = 0
        self._heading: tuple[int, int] | None = None
        self._heading_text: list[str] = []
        self._buffer: list[str] = []
        self._line = 0
        self._visible = False
        self._paragraph = False
        self._prefix = ""
        self._pre = 0
        self._elements = OpenElements()
        self._tables: list[RowLines | None] = []  # the last row of names of each open table
        # What it says, by depth; None if no one can tell whose name is whose.
        self._names: dict[int, tuple[str, ...] | None] = {}
        self._row: _Row | None = None

    def _end_row(self) -> None:
        """Note which lines hold the table row that ends here, and where its cells are."""
        row, self._row = self._row, None
        cells = row.texts() if row is not None else []
        if row is None or not self._tables or sum(map(bool, cells)) < 2:
            return
        depth = len(self._tables)
        names, header = self._names.get(depth, ()) or (), self._tables[-1]
        if row.only_names or row.has_spans or len(names) != len(cells):
            names = ()
        found = self.sections.add_row(row.start, tuple(len(cell.split()) for cell in cells), names)
        if row.only_names and row.has_spans:
            self._names[depth] = None
        elif row.only_names and found is not None and self._names.get(depth, ()) is not None:
            self._tables[-1], self._names[depth] = found, tuple(cells)
        elif names and header is not None:
            header.is_header = True  # only now: in some tables every cell is a <th>

    def _flush(self, *, paragraph: bool) -> None:
        """End the current line of text; with ``paragraph``, the paragraph as well."""
        raw = "".join(self._buffer)
        if self._row is not None:
            self._row.take(self._buffer, self._prefix)
        self._buffer.clear()
        text = raw.rstrip() if self._pre else " ".join(raw.split())
        if text.strip():
            if self._paragraph and self.sections.has_text:
                self.sections.add_line("", self._line)
            self.sections.add_line(self._prefix + text, self._line)
            self._prefix = ""
            self._paragraph = False
        elif self._pre:
            self._paragraph = True  # an empty line inside <pre>
        self._visible = False
        self._paragraph = self._paragraph or paragraph

    def _end_title(self) -> None:
        if self._title is not None:
            self.title = self.title or " ".join("".join(self._title).split())
            self._title = None

    def _end_heading(self) -> None:
        if self._heading is None:
            return
        level, line = self._heading
        title = " ".join("".join(self._heading_text).split())
        self._heading = None
        self._heading_text = []
        if title:
            self.sections.heading(level, title, line)
            self._paragraph = False
            self._row = None  # it goes on in another section

    def _pass_hidden(self, tag: str) -> None:
        """End the line or paragraph where a hidden element was left out."""
        breaks = tag in _PARAGRAPH_ELEMENTS or tag in _LINE_ELEMENTS or tag in _SPACED_ELEMENTS
        if tag in _HEADING_ELEMENTS:
            self._end_heading()
        if self._heading is not None:
            self._heading_text.append(" " if breaks else "")
        elif tag in _PARAGRAPH_ELEMENTS or tag in _HEADING_ELEMENTS:
            self._flush(paragraph=True)
        elif tag in _LINE_ELEMENTS:
            self._flush(paragraph=False)
        elif tag in _SPACED_ELEMENTS:
            self._buffer.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # HTML has no <div/>: a browser reads it as <div>, which stays open.
        # That matters if it is hidden, for then the text after it is as well.
        self.handle_starttag(tag, attrs)
        if self._skip or not self._elements.hidden:
            self.handle_endtag(tag)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip:
            self._skip_depth += tag == self._skip
            return
        if tag in _SKIPPED_ELEMENTS:
            self._skip, self._skip_depth = tag, 1
            return
        breaks = tag in _PARAGRAPH_ELEMENTS or tag in _LINE_ELEMENTS or tag in _SPACED_ELEMENTS
        if tag == "title" and self._title is None and self._heading is None:
            if self.title:  # only the first title counts
                self._skip, self._skip_depth = tag, 1
            else:
                self._title = []
            return
        if self._title is not None:
            if tag in _PARAGRAPH_ELEMENTS or tag in _HEADING_ELEMENTS:
                self._end_title()  # a title that was never closed
            else:
                self._title.append(" " if breaks else "")
                return
        hidden = self._elements.hidden
        self._elements.start(tag, attrs)
        if self._elements.hidden:
            if not hidden:
                self._pass_hidden(tag)
            return
        if tag in _HEADING_ELEMENTS:
            self._end_heading()
            self._flush(paragraph=True)
            self._heading = (_HEADING_ELEMENTS[tag], self.getpos()[0])
            return
        if self._heading is not None:
            self._heading_text.append(" " if breaks else "")
            return
        if tag in _PARAGRAPH_ELEMENTS:
            self._flush(paragraph=True)
            self._pre += tag == "pre"
            if tag == "table":
                self._row = None  # a row with a table in it is there for the layout
                self._tables.append(None)
                self._names.pop(len(self._tables), None)
            elif tag in _ROW_GROUPS:
                self._end_row()
        elif tag in _LINE_ELEMENTS:
            self._flush(paragraph=tag in _ROW_ELEMENTS)
            if tag == "li":
                self._prefix = "- "
            elif tag == "tr":
                self._end_row()
                self._row = _Row(self.sections.size) if self._tables else None
        elif tag in _SPACED_ELEMENTS:
            if self._row is not None and tag in ("td", "th"):
                self._row.cell(tag, attrs)
                self._buffer.append(_CellStart(" "))
            else:
                self._buffer.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self._skip:
            self._skip_depth -= tag == self._skip
            if self._skip_depth == 0:
                self._skip = ""
            return
        if self._title is not None:
            if tag in ("title", "head"):
                self._end_title()
            return
        hidden = self._elements.hidden
        ended_hidden = self._elements.end(tag)
        if self._elements.hidden:
            return
        if hidden and ended_hidden:
            self._pass_hidden(tag)
            return
        if self._heading is not None:
            if tag in _HEADING_ELEMENTS:
                self._end_heading()
            return
        if tag in _PARAGRAPH_ELEMENTS:
            self._flush(paragraph=True)
            if tag == "pre" and self._pre:
                self._pre -= 1
            if tag == "table" and self._tables:
                self._end_row()
                self._tables.pop()
            elif tag in _ROW_GROUPS:
                self._end_row()
        elif tag in _LINE_ELEMENTS:
            self._flush(paragraph=tag == "tr")
            if tag == "li":
                self._prefix = ""
            elif tag == "tr":
                self._end_row()
        elif tag in _SPACED_ELEMENTS:
            self._buffer.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._title is not None:
            self._title.append(data)
            return
        if self._elements.hidden:
            return
        if self._heading is not None:
            self._heading_text.append(data)
            return
        line = self.getpos()[0]
        for offset, piece in enumerate(data.split("\n")):
            if offset:
                self._flush(paragraph=False)
            if not self._visible and piece.strip():
                self._visible = True
                self._line = line + offset
            self._buffer.append(piece)

    def finish(self) -> list[Part]:
        self.close()
        self._end_title()
        self._end_heading()
        self._flush(paragraph=True)
        self._end_row()
        parts = self.sections.finish()
        if not self.title:
            return parts
        return [part if part.heading else replace(part, heading=self.title) for part in parts]


def html_parts(text: str) -> list[Part]:
    """Return the text of an HTML document as parts, one per heading.

    Only text is kept: tags, comments, and everything inside ``<script>``,
    ``<style>``, ``<template>``, ``<svg>``, ``<noscript>`` and ``<iframe>`` are
    dropped, and so is an element with the ``hidden`` attribute or an inline
    ``display: none``. ``<h1>`` to ``<h6>`` start a new part and give it its heading
    path, such as ``Guide > Install``. The ``<title>`` is the heading of text
    that stands above the first heading. Block elements, table rows and
    definition terms begin a paragraph, list items a line, and line breaks of the file are kept, so a
    part's lines are lines of the file.

    Broken markup never raises: the parser reads what it can, like a browser.
    """
    reader = _HTMLReader()
    reader.feed(text)
    return reader.finish()


# ---------------------------------------------------------------- reStructuredText

_ADORNMENT_RE = re.compile(r"^([!-/:-@\[-`{-~])\1*[ \t]*$")
_EXPLICIT_RE = re.compile(r"^([ \t]*)\.\.(?:[ \t]+(.*))?$")
_DIRECTIVE_RE = re.compile(r"^([A-Za-z0-9][\w.+:-]*?)::(?:[ \t]+(.*))?$")
_OPTION_RE = re.compile(r"^[ \t]+:[^:\s][^:]*:(?:[ \t].*)?$")
_TRANSITION_LENGTH = 4

# Directives whose first line is a sentence worth keeping (".. note:: Mind the gap.").
_PROSE_DIRECTIVES = frozenset(
    "admonition attention caution danger deprecated error hint important note rubric "
    "seealso tip topic versionadded versionchanged warning".split()
)
# Directives whose indented block is not prose either.
_DROPPED_BLOCKS = frozenset({"index", "math", "meta", "raw", "toctree"})


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _block_end(lines: list[str], start: int, indent: int) -> int:
    """Return the line after the block that begins at ``start``.

    The block is that line plus the following lines that are indented deeper
    than ``indent``; blank lines inside it belong to it, those after it do not.
    """
    end = start + 1
    for number in range(start + 1, len(lines)):
        if not lines[number].strip():
            continue
        if _indent(lines[number]) <= indent:
            break
        end = number + 1
    return end


def _explicit_markup(lines: list[str], start: int, dropped: set[int]) -> int:
    """Mark what to drop of the explicit markup block at ``start``; return the next line."""
    match = _EXPLICIT_RE.match(lines[start])
    assert match is not None
    indent, rest = len(match[1]), (match[2] or "").strip()
    end = _block_end(lines, start, indent)
    directive = _DIRECTIVE_RE.match(rest)
    if rest.startswith("[") and "]" in rest:  # a footnote or a citation: text
        return start + 1
    if directive is None or rest.startswith(("_", "|")):  # a comment, target or substitution
        dropped.update(range(start, end))
        return end
    name = directive[1].lower()
    if name in _DROPPED_BLOCKS:
        dropped.update(range(start, end))
        return end
    if not (name in _PROSE_DIRECTIVES and (directive[2] or "").strip()):
        dropped.add(start)
    number = start + 1
    while number < end and _OPTION_RE.match(lines[number]):
        dropped.add(number)
        number += 1
    return number


def rst_parts(text: str) -> list[Part]:
    """Return the text of a reStructuredText document as parts, one per section.

    A section title is one line with a line of one repeated punctuation
    character below it that is at least as long, or such a line above and
    below. The first style seen is the top level, the next new one the level
    below, as in docutils. Titles become the heading path of a part and are
    left out of its text, together with transitions, comments, hyperlink
    targets, substitution definitions, directive markers such as
    ``.. code-block:: sh`` and their ``:option:`` lines. What a directive
    contains is kept, except for ``raw``, ``toctree``, ``math``, ``meta`` and
    ``index``. Every other line is kept as it is written, inline markup
    included.
    """
    lines = text.split("\n")
    total = len(lines)
    dropped: set[int] = set()
    titles: dict[int, tuple[tuple[str, bool], str, int]] = {}

    def is_adornment(number: int) -> bool:
        return 0 <= number < total and _ADORNMENT_RE.match(lines[number]) is not None

    def is_blank(number: int) -> bool:
        return not 0 <= number < total or not lines[number].strip()

    number = 0
    boundary = True  # whether a title may start here: nothing or a blank line is above
    while number < total:
        line = lines[number].rstrip()
        if not line:
            boundary = True
            number += 1
            continue
        below = lines[number + 1].rstrip() if number + 1 < total else ""
        if (
            boundary
            and is_adornment(number)
            and below.strip()
            and not is_adornment(number + 1)
            and number + 2 < total
            and lines[number + 2].rstrip() == line
            and len(line) >= len(below)
        ):
            titles[number] = ((line[0], True), below.strip(), number + 1)
            dropped.update((number, number + 1, number + 2))
            number += 3
        elif (
            boundary
            and not line[0].isspace()
            and not is_adornment(number)
            and not _EXPLICIT_RE.match(line)
            and is_adornment(number + 1)
            and len(below) >= len(line)
        ):
            titles[number] = ((below[0], False), line, number)
            dropped.update((number, number + 1))
            number += 2
        elif (
            is_adornment(number)
            and len(line) >= _TRANSITION_LENGTH
            and is_blank(number - 1)
            and is_blank(number + 1)
        ):
            dropped.add(number)
            number += 1
        elif _EXPLICIT_RE.match(line):
            following = _explicit_markup(lines, number, dropped)
            boundary = number in dropped
            number = following
            continue
        else:
            boundary = False
            number += 1
            continue
        boundary = True

    sections = _Sections()
    styles: list[tuple[str, bool]] = []
    for number, line in enumerate(lines):
        if number in titles:
            style, title, title_line = titles[number]
            if style not in styles:
                styles.append(style)
            sections.heading(styles.index(style) + 1, title, title_line + 1)
        elif number in dropped:
            sections.add_line("", number + 1)
        else:
            sections.add_line(line.rstrip(), number + 1)
    return sections.finish()


# ---------------------------------------------------------------- JSON Lines

_MISSING: Any = object()


def _field(record: dict[str, Any], name: str) -> Any:
    """Return the value of ``name`` in ``record``: a key, or else a dotted path."""
    if name in record:
        return record[name]
    value: Any = record
    for key in name.split("."):
        if not isinstance(value, dict) or key not in value:
            return _MISSING
        value = value[key]
    return value


def _scalar(value: Any) -> str | None:
    """Return a string, number or boolean as text; None for anything else."""
    if isinstance(value, str):
        return value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if isinstance(value, (bool, int, float)):
        return json.dumps(value)
    return None


def _field_text(record: dict[str, Any], name: str) -> str:
    """Return the text of one field: a scalar, or a list's scalars one per line."""
    value = _field(record, name)
    values = value if isinstance(value, list) else [value]
    texts = [text for text in map(_scalar, values) if text]
    return "\n".join(texts)


def _quoted(names: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{name}'" for name in names)
    return f"the field{'s' if len(names) > 1 else ''} {listed}"


def jsonl_parts(text: str, fields: JsonlFields) -> tuple[list[Part], list[str], list[str]]:
    """Return ``(parts, left_out, ignored)`` for a JSON Lines file.

    Every line that holds a JSON object is one document, so one part: its text
    is the value of the text field, its heading the value of the title field,
    and all its lines carry the number of the line in the file. With several
    text fields each one becomes a paragraph ``name: value``. A value may be a
    string, a number, a boolean or a list of those (one per line); anything
    else counts as no text. Blank lines are passed over.

    ``left_out`` reports lines that are not JSON objects, which makes the
    result partial. ``ignored`` reports objects that have no text in the chosen
    fields; they are empty documents, like an empty file.
    """
    parts: list[Part] = []
    bad: list[int] = []
    empty = 0
    total = 0
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        total += 1
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            record = None
        if not isinstance(record, dict):
            bad.append(number)
            continue
        if len(fields.text) == 1:
            body = _field_text(record, fields.text[0])
        else:
            pieces = ((name, _field_text(record, name)) for name in fields.text)
            body = "\n\n".join(f"{name}: {piece}" for name, piece in pieces if piece)
        if not body:
            empty += 1
            continue
        title = _field_text(record, fields.title) if fields.title else ""
        parts.append(Part(" ".join(title.split()), body, [number] * (body.count("\n") + 1)))

    left_out: list[str] = []
    ignored: list[str] = []
    if bad:
        shown = ", ".join(str(number) for number in bad[:_LISTED_LINES])
        more = f" and {len(bad) - _LISTED_LINES} more" if len(bad) > _LISTED_LINES else ""
        one = len(bad) == 1
        left_out.append(
            f"{len(bad)} of {total} lines {'is not a JSON object' if one else 'are not JSON objects'}"
            f" and {'was' if one else 'were'} left out (line{'' if one else 's'} {shown}{more})"
        )
    if empty and not parts:
        ignored.append(
            f"none of its {total} lines has text in {_quoted(fields.text)}; "
            "name the fields to index with --jsonl-text-field"
        )
    elif empty:
        ignored.append(f"{empty} of {total} lines have no text in {_quoted(fields.text)}")
    return parts, left_out, ignored


# ---------------------------------------------------------------- documents


def is_html(source: str) -> bool:
    """Whether ``source`` is read as HTML."""
    return source.lower().endswith(HTML_EXTENSIONS)


def is_jsonl(source: str) -> bool:
    """Whether ``source`` is read as JSON Lines."""
    return source.lower().endswith(JSONL_EXTENSIONS)


def _rows_in(
    piece: Chunk, rows: tuple[RowLines, ...], chunk_size: int
) -> tuple[tuple[HtmlRows, ...], list[tuple[int, int]]]:
    """Return the HTML table rows that are whole in ``piece``, and the lines with names only."""
    lines = piece.text.split("\n")
    tables: list[tuple[tuple[str, ...], list[tuple[int, int, tuple[int, ...]]]]] = []
    headers: list[tuple[int, int]] = []
    for row in rows:
        first, last = row.first - piece.start_line + 1, row.last - piece.start_line + 1
        if len(" ".join(lines[first : last + 1]).split()) != sum(row.words):
            continue  # cut by the edge of the chunk
        if row.is_header:
            headers.append((first, last))
            continue
        columns = row.columns
        if sum(len(name.split()) for name in columns) > chunk_size:
            columns = ()  # it would take more room than the chunks themselves
        if not tables or tables[-1][0] != columns:
            tables.append((columns, []))
        tables[-1][1].append((first, last, row.words))
    return tuple(HtmlRows(columns, tuple(found)) for columns, found in tables), headers


@dataclass(slots=True)
class Document:
    """One file, ready to be chunked.

    ``parts`` is ``None`` for a ``.txt`` or ``.md`` file, which the chunker
    reads directly. ``left_out`` and ``ignored`` are the messages of
    :func:`jsonl_parts`.
    """

    source: str
    text: str
    parts: list[Part] | None = None
    left_out: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)

    def chunks(
        self,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        overlap: int = DEFAULT_OVERLAP,
        **options: Any,
    ) -> list[Chunk]:
        """Split the document into chunks; see :func:`docuquery.chunking.chunk_text`.

        A chunk of an HTML, reStructuredText or JSON Lines file holds the text
        of one part only. Its ``heading`` is the part's heading and its lines
        are the lines of the file its first and last line came from.
        ``options`` are passed on to ``chunk_text``.
        """
        if self.parts is None:
            return chunk_text(self.text, self.source, chunk_size, overlap, **options)
        chunks: list[Chunk] = []
        for part in self.parts:
            row_starts = [row.first for row in part.rows]
            for piece in chunk_text(part.text, self.source, chunk_size, overlap, **options):
                index = len(chunks)
                start = part.lines[piece.start_line - 1]
                rows = part.rows[
                    bisect_left(row_starts, piece.start_line - 1) : bisect_left(
                        row_starts, piece.end_line
                    )
                ]
                html_rows, names = _rows_in(piece, rows, chunk_size)
                headings = ((0, 0),) if part.is_heading else piece.heading_lines or ()
                chunks.append(
                    replace(
                        piece,
                        id=f"{self.source}#{index}",
                        index=index,
                        start_line=start,
                        end_line=max(start, part.lines[piece.end_line - 1]),
                        heading=part.heading,
                        code_lines=(),
                        heading_lines=tuple(sorted({*headings, *names})),
                        html_rows=html_rows,
                    )
                )
        return chunks


def load_document(
    text: str, source: str, fields: JsonlFields | None = None, *, parse: bool = True
) -> Document:
    """Read the decoded ``text`` of the file ``source`` according to its extension.

    With ``parse`` false only the messages are wanted, not the chunks: HTML
    and reStructuredText are then not parsed at all, since they never produce
    a message.
    """
    name = source.lower()
    document = Document(source=source, text=text)
    if name.endswith(JSONL_EXTENSIONS):
        document.parts, document.left_out, document.ignored = jsonl_parts(
            text, fields or JsonlFields()
        )
    elif is_html(source):
        document.parts = html_parts(text) if parse else []
    elif name.endswith(RST_EXTENSIONS):
        document.parts = rst_parts(text) if parse else []
    return document
