"""Text normalisation shared by the indexer, the retriever and the extractive client.

Everything here is deliberately simple and dependency-free: a regex word
tokenizer, a short English stopword list, a plural-only suffix stripper and a
sentence splitter that shares its rules with the chunker.
"""

from __future__ import annotations

import re
import unicodedata

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from docuquery.structure import (
    BULLET_RE,
    FENCE_RE,
    QUOTE_RE,
    ListNumbers,
    ends_sentence,
    fenced_lines,
    is_comparison,
)

_WORD_RE = re.compile(r"[^\W_]+")
# What is left of a contraction, after an apostrophe that is straight or curly:
# "I've" is "i" and "isn't" is "is". The "s" of "it's" and "Paris's" is a stopword.
_NEGATED = {"can": "can", "won": "will", "shan": "shall", "ain": "is"}
_NEGATED_RE = re.compile(rf"(?<![^\W_])({'|'.join(_NEGATED)})['\u2019]t(?![^\W_])")
_CONTRACTION_END_RE = re.compile(
    r"(?<=[^\W\d_])(?:n['\u2019]t|['\u2019](?:d|ll|m|re|ve))(?![^\W_])"
)
# A table row stands between two "|". Below the header of a Markdown table is a line
# such as "| --- | :-: |", whose outer pipes may be missing. The lines "+---+" and
# "+===+", the second one below the header, belong to reStructuredText.
_ROW_RE = re.compile(r"^\s*+\|.*\|\s*$")
_BELOW_HEADER_RE = re.compile(
    r"^\s*+(?:(?=[^|]*+\|)(?=[^-]*+-)\|?(?:\s*+:?-++:?\s*+\|)*+(?:\s*+:?-++:?\s*+)?+|\+(?:=++\+)++\s*+)$"
)
_GRID_RULE_RE = re.compile(r"^\s*+\+(?:[-=]++\+)++\s*$")
_CELL_END_RE = re.compile(r"(?<!\\)\|")
_HEADING_LINE_RE = re.compile(r"^ {0,3}#{1,6}[ \t].*$")
_RULE_LINE_RE = re.compile(r"^ {0,3}(?:=+|-{2,}|\*{3,}|_{3,})[ \t]*$")
_LEADING_MARKUP_RE = re.compile(r"^\s*(?:>\s*|(?:[-*+]|#{1,6})(?:\s+|$))+")
# The same at the start of a heading or a list item, with its number. One of four
# digits or more is rather a year, as in "1998. The hall opens.", and is kept.
_ITEM_MARKUP_RE = re.compile(r"^\s*(?:>\s*|(?:[-*+]|#{1,6}|\d{1,3}[.)])(?:\s+|$))+")
_WHITESPACE_RE = re.compile(r"\s+")
# Invisible characters inside a word: the soft hyphen, the word joiner and the
# zero-width no-break space. Not the zero-width space, which separates words in
# Thai and Khmer, nor the joiners, which change a word in Persian and Hindi.
_INSIDE_WORDS = dict.fromkeys((0x00AD, 0x2060, 0xFEFF))

STOPWORDS: frozenset[str] = frozenset(
    """
    a an and are as at be been but by can could did do does for from had has have
    how i if in into is it its may me my no not of on or our s should so t than
    that the their them then there these they this to was we were what when where
    which who whom why will with would you your
    """.split()
)


_ES_PLURALS = ("ches", "shes", "sses", "xes", "uses")
_SILENT_E = ("che", "she", "xe", "use")
# Plurals that no suffix rule can fold. Every value is its own stem.
_IRREGULAR_PLURALS = {
    "analyses": "analysis",
    "appendices": "appendix",
    "children": "child",
    "criteria": "criterion",
    "indices": "index",
    "matrices": "matrix",
    "vertices": "vertex",
}
_VOWELS = "aeiou"


def stem(token: str) -> str:
    """Reduce a noun to a rough form shared by its singular and plural.

    This is not a real stemmer. It folds the common English plural endings
    ``-s``, ``-es`` and ``-ies``, and then evens out the singular endings those
    plurals can come from, so that both forms land on the same index term:
    "chunks" and "chunk" give ``chunk``, "boxes" and "box" give ``box``,
    "caches" and "cache" give ``cach``, "queries" and "query" give ``queri``,
    "movies" and "movie" give ``movi``, and "statuses" and "status" give
    ``status`` (which makes "houses" and "house" ``hous``). A few irregular
    plurals such as "indices" are looked up in a table. The result is an index
    key, not always a word. Stemming a stem again does not change it.
    """
    if len(token) <= 3:
        return token
    if token in _IRREGULAR_PLURALS:
        return _IRREGULAR_PLURALS[token]
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "i"
    if token.endswith(_ES_PLURALS) and len(token) > 4:
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
        if len(token) <= 3:
            return token
    if token.endswith("ie"):
        return token[:-1]
    if token.endswith(_SILENT_E):
        return token[:-1]
    if token.endswith("y") and token[-2] not in _VOWELS and token[-2].isalpha():
        return token[:-1] + "i"
    return token


def _find_words(text: str) -> list[str]:
    """Return runs of letters and digits, keeping combining marks inside words.

    ``\\w`` does not match combining marks, so without this Hindi or Thai words
    would fall apart into single letters.
    """
    if text.isascii():
        return _WORD_RE.findall(text)
    marks = "".join(
        sorted(
            char
            for char in set(text)
            if unicodedata.category(char) in ("Mn", "Mc") and not "\ufe00" <= char <= "\ufe0f"
        )
    )
    if not marks:
        return _WORD_RE.findall(text)
    return re.findall(rf"[^\W_](?:[^\W_]|[{re.escape(marks)}])*", text)


def _expand_contractions(text: str) -> str:
    """Reduce every contraction in case-folded ``text`` to its first word."""
    text = _NEGATED_RE.sub(lambda match: _NEGATED[match[1]], text)
    return _CONTRACTION_END_RE.sub("", text)


def tokenize(text: str, *, keep_stopwords: bool = False) -> list[str]:
    """Split ``text`` into case-folded, stemmed index terms.

    Words are runs of Unicode letters and digits, with any combining marks.
    Composed and decomposed forms of a letter give the same term, and so do
    spellings that differ only in case ("STRASSE" and "straße") or in an
    invisible character that does not end a word, such as a soft hyphen. A contraction
    counts as its first word: "I've" gives "i" and "doesn't" gives "does".
    Stopwords are dropped unless ``keep_stopwords`` is true.
    """
    tokens: list[str] = []
    if not text.isascii():
        text = text.translate(_INSIDE_WORDS)
    folded = unicodedata.normalize("NFC", text.casefold())
    for raw in _find_words(_expand_contractions(folded)):
        if not keep_stopwords and raw in STOPWORDS:
            continue
        tokens.append(stem(raw))
    return tokens


def _fence_states(lines: list[str]) -> list[bool]:
    """Return, for each line, whether it is a code fence or inside one.

    The lines are read as a whole document: the first fence line opens a block.
    """
    code = fenced_lines(lines)
    return [number in code for number in range(len(lines))]


def _is_rule(line: str) -> bool:
    """Whether ``line`` only draws a line, across the page or between table rows."""
    return bool(_RULE_LINE_RE.match(line) or _GRID_RULE_RE.match(line))


def _cells(row: str) -> list[str]:
    """Return the cells of a table row, without the pipes around them."""
    row = row.strip().removeprefix("|")
    cells = [cell.strip() for cell in _CELL_END_RE.split(row)]
    return cells[:-1] if len(cells) > 1 and not cells[-1] else cells


class TableRow(str):
    """A table row as :func:`split_sentences` returns it, with what it was made of.

    ``columns`` holds the names of the columns, and is empty if they are not known.
    ``cells`` is the text of the row without them, and ``filled`` the number of
    cells that are not empty.
    """

    columns: tuple[str, ...]
    cells: str
    filled: int

    def __new__(cls, text: str, columns: Sequence[str], cells: Sequence[str]) -> TableRow:
        row = super().__new__(cls, text)
        row.columns = tuple(columns)
        row.cells = " | ".join(cells)
        row.filled = sum(map(bool, cells))
        return row


@dataclass(frozen=True, slots=True)
class HtmlRows:
    """Rows of an HTML table, whose text does not show where a cell ends.

    ``columns`` holds the names of the columns, and is empty if they are not known.
    Each of ``rows`` is ``(first line, last line, words in each cell)``, with the lines
    counted from 0.
    """

    columns: tuple[str, ...]
    rows: tuple[tuple[int, int, tuple[int, ...]], ...]


@dataclass(slots=True)
class LineFacts:
    """What :func:`split_sentences` found out about the lines of a whole document.

    A chunk may not show it: ``items`` are the lines that begin a numbered list item,
    ``headers`` those with the names of the columns of a table, and ``columns`` holds
    these names for each line below. Lines are counted from 0.
    """

    items: set[int] = field(default_factory=set)
    headers: set[int] = field(default_factory=set)
    columns: dict[int, tuple[str, ...]] = field(default_factory=dict)


def _header_cells(line: str, below: str) -> tuple[str, ...]:
    """Return the names in the header ``line`` of a table; ``below`` is the line under it.

    In "- | Plan | Storage |" the table stands in a list item, and "-" is no name.
    """
    names = _cells(line)
    if len(names) == len(_cells(below)) + 1:
        names = _cells(_ITEM_MARKUP_RE.sub("", line))
    return tuple(names)


def cells_before(line: str, position: int) -> int:
    """How many cells of the table row ``line`` end before the text from ``position`` on."""
    line, shown = line[:position], line[position:]
    ended = len(_CELL_END_RE.findall(line)) + shown.startswith("|")
    row = QUOTE_RE.sub("", line + shown).lstrip()
    return max(ended - row.startswith("|"), 0)


def _quote_row(cells: Sequence[str], header: Sequence[str]) -> str:
    """Write a table row on one line, with the name of its column before each cell."""
    named = []
    for number, cell in enumerate(cells):
        name = header[number].rstrip(":") if number < len(header) else ""
        if cell:
            named.append(f"{name}: {cell}" if name else cell)
    return " | ".join(named)


def _split_cells(lines: Sequence[str], counts: Sequence[int]) -> list[str]:
    """Cut the text of an HTML row into cells of so many words, or return none if it does not fit."""
    words = " ".join(lines).split()
    if len(words) != sum(counts):
        return []
    cells, position = [], 0
    for count in counts:
        cells.append(" ".join(words[position : position + count]))
        position += count
    return cells


def split_sentences(
    text: str,
    *,
    code_fences: bool = True,
    code_lines: Iterable[tuple[int, int]] | None = None,
    heading_lines: Iterable[tuple[int, int]] = (),
    quote_depth: int = 0,
    item_lines: Iterable[tuple[int, int]] | None = None,
    table_columns: Sequence[str] = (),
    table_cell: int = 0,
    html_rows: Iterable[HtmlRows] = (),
    facts: LineFacts | None = None,
) -> list[str]:
    """Split ``text`` into cleaned sentences.

    Breaks at the end of a sentence, at blank lines, at Markdown list items and
    around heading lines. Sentence ends are found with the same rules the
    chunker uses (:func:`docuquery.structure.ends_sentence`), so "Dr.", "e.g."
    and initials do not end a sentence. Leading Markdown markers are removed,
    horizontal rules are dropped and whitespace is collapsed.

    As in Markdown, a line that starts with a number is a list item inside a
    paragraph only if the number is 1 or the next one of a list, so the year in
    "the flood of" and "1987. It" on the next line is text. The lines of a block
    quote are read as a text of their own, so a sentence may go on from one to
    the next. In plain text, "> 39 degrees" on a line that goes on from the one
    before means "more than 39" and is no quote.

    Every row of a table is one sentence, whatever is in it. If the header of a
    Markdown table is in ``text`` too, it is not returned itself, but each cell gets
    the name of its column: "Plan: Plus | Storage: 50 GB". Rows are :class:`TableRow`.

    With ``code_fences`` true, fenced code blocks are left out entirely: a line
    of code is not a sentence. Pass false for plain text sources.

    A piece cut out of a longer document may start or end in the middle of a
    code block, which cannot be seen from the piece alone. For such text pass
    ``code_lines``: the ``(first, last)`` ranges of its lines, counted from 0,
    that are code (:attr:`docuquery.chunking.Chunk.code_lines` holds them for a
    chunk). The fences in the text are then not looked at.

    The lines in ``heading_lines``, given in the same way, are left out as well.
    ``quote_depth`` is the number of ``>`` that the first line has in the document but
    not in ``text``, because the piece begins behind them.

    The other arguments too are for a piece of a longer document (a
    :class:`docuquery.chunking.Chunk` has them under the same names). ``item_lines`` are
    the lines that begin a numbered list item; without it that is judged from ``text``.
    ``table_columns`` are the names of the columns if ``text`` begins inside a table,
    and ``table_cell`` is the number of cells of its first line that ``text`` does not
    show. ``html_rows`` tells which lines are a row of an HTML table. Such a row is a
    :class:`TableRow` if its columns have names or it is a single sentence.

    ``facts``, if given, is filled with what a piece of ``text`` has to be told.
    """
    lines = text.split("\n")
    if code_lines is not None and code_fences:
        left_out = [False] * len(lines)
        for first, last in code_lines:
            for number in range(max(first, 0), min(last, len(lines) - 1) + 1):
                left_out[number] = True
    elif code_fences:
        left_out = _fence_states(lines)
    else:
        left_out = [False] * len(lines)
    for first, last in heading_lines:
        for number in range(max(first, 0), min(last, len(lines) - 1) + 1):
            left_out[number] = True
    items: set[int] | None = None
    if item_lines is not None:
        items = {
            number
            for first, last in item_lines
            for number in range(max(first, 0), min(last, len(lines) - 1) + 1)
        }
    rows = {
        first: (last, table.columns, words)
        for table in html_rows
        for first, last, words in table.rows
    }
    row_end = -1  # the last line of the HTML row that is being read
    row_cells: list[str] = []
    row_at = 0  # where its sentences begin
    row_done = False  # it is quoted with names, so its lines need not be read
    sentences: list[str] = []
    current: list[str] = []
    header = tuple(table_columns)  # of the table that is being read
    numbers = ListNumbers()
    markup = _LEADING_MARKUP_RE  # what to remove from the start of the sentence
    in_block = quote_depth > 0  # the line before belongs to the same paragraph or item
    in_table = bool(header)
    depth = quote_depth  # of the block quote
    quoted_code = False

    def flush() -> None:
        nonlocal markup
        cleaned = markup.sub("", " ".join(current))
        markup = _LEADING_MARKUP_RE
        cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
        if cleaned:
            sentences.append(cleaned)
        current.clear()

    def end_row() -> None:
        """Mark the HTML row that ends here as one, if it is a single sentence."""
        nonlocal row_end
        flush()
        row_end = -1
        if len(sentences) == row_at + 1 and not isinstance(sentences[-1], TableRow):
            sentences[-1] = TableRow(sentences[-1], (), row_cells)

    for number, (line, skipped) in enumerate(zip(lines, left_out)):
        if 0 <= row_end < number:
            end_row()
            in_block = False
        if number in rows:
            last, names, counts = rows[number]
            row_cells = _split_cells(lines[number : last + 1], counts)
            if row_cells:
                flush()
                row_end, row_at, row_done = last, len(sentences), bool(names)
                if names:
                    sentences.append(TableRow(_quote_row(row_cells, names), names, row_cells))
                    in_block = in_table = False
        if number <= row_end and row_done:
            continue
        quote = None if skipped else QUOTE_RE.match(line)
        in_quote = in_block and depth > 0
        if quote and not code_fences and not in_quote and is_comparison(lines, number):
            quote = None
        if quote:
            line = line[quote.end() :]
            marks = quote[0].count(">") + (quote_depth if number == 0 else 0)
            if marks > depth:
                flush()
                in_block = False
                in_table = in_table and number == 0  # the table began before the text
            depth = marks
        elif quoted_code or not in_block:
            depth, quoted_code = 0, False
        if quote and code_fences and FENCE_RE.match(line):
            quoted_code = not quoted_code
            skipped = True
        if skipped or quoted_code or not line.strip() or _is_rule(line):
            flush()
            in_block = False
            in_table = in_table and bool(_GRID_RULE_RE.match(line))
            if facts is not None and in_table and header:
                facts.columns[number] = header
            continue
        if _HEADING_LINE_RE.match(line):
            flush()
            current.append(line)
            markup = _ITEM_MARKUP_RE
            flush()
            in_block = in_table = False
            numbers.clear()
            continue
        below = lines[number + 1] if number + 1 < len(lines) else ""
        below = QUOTE_RE.sub("", below) if quote else below
        if _BELOW_HEADER_RE.match(below) and "|" in line and not _BELOW_HEADER_RE.match(line):
            flush()
            header, in_table, in_block = _header_cells(line, below), True, False
            if facts is not None:
                facts.headers.add(number)
            continue
        if _BELOW_HEADER_RE.match(line):
            flush()
            header = header if in_table else ()
            in_table, in_block = True, False
            if facts is not None and header:
                facts.columns[number] = header
            continue
        if _ROW_RE.match(line) or (in_table and "|" in line):
            flush()
            if not in_table:
                header, in_table = (), True
            if facts is not None and header:
                facts.columns[number] = header
            cells = _cells(line)
            names = header[table_cell:] if number == 0 else header
            row = _WHITESPACE_RE.sub(" ", _quote_row(cells, names))
            if row:
                sentences.append(TableRow(row, header, cells))
            in_block = False
            continue
        in_table = False
        numbered = (
            numbers.starts_item(line, in_paragraph=in_block) if items is None else number in items
        )
        if facts is not None and numbered:
            facts.items.add(number)
        if numbered or BULLET_RE.match(line):
            flush()
            markup = _ITEM_MARKUP_RE
        in_block = True
        # A number that begins a sentence on a line of its own belongs to the text after it.
        label = 0 if numbered or not current else -1
        if label == 0 and BULLET_RE.match(line):
            label = 1  # "- 1998. The hall opens."
        for position, word in enumerate(line.split()):
            current.append(word)
            if ends_sentence(word, first_on_line=position == label):
                flush()
    if row_end >= 0:
        end_row()
    flush()
    return sentences
