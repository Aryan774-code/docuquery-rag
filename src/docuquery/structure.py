"""Finds the places where a document can be cut cleanly.

A document is read line by line into words, and the words are grouped into
sections. Each section starts at a Markdown heading (or at the top of the file)
and lists the word positions where a new paragraph or a new sentence begins.
:mod:`docuquery.chunking` picks chunk boundaries from those positions.

This is not a Markdown parser. It recognises headings, fenced code blocks, YAML
front matter, list items and table rows, because those affect where a cut makes
sense. Plain text files only have paragraphs and sentences.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MARKDOWN_EXTENSIONS: tuple[str, ...] = (".md",)
HEADING_SEPARATOR = " > "

_WORD_RE = re.compile(r"\S+")
_ATX_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?!\S)(.*)$")
_SETEXT_UNDERLINE_RE = re.compile(r"^ {0,3}(=+|-+)\s*$")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FRONT_MATTER_KEY_RE = re.compile(r"^\w[\w .-]*:")
_ITEM_RE = re.compile(r"^\s*(?:(?:[-*+>]|\d{1,9}[.)])\s+\S|\|)")
_UNNUMBERED_ITEM_RE = re.compile(r"^\s*(?:[-*+]\s+\S|\|)")
BULLET_RE = re.compile(r"^\s*[-*+]\s")
QUOTE_RE = re.compile(r"^\s*+(?:>\s*+)++")
_NUMBERED_RE = re.compile(r"^\s*(\d{1,9})[.)]\s")
_LIST_MARKER_RE = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?= |$)")
_MAX_ITEMS_ON_A_LINE = 20
_LIST_MARKERS_RE = re.compile(r"^(?:(?:[-*+]|\d{1,9}[.)]) +)+")
_THEMATIC_BREAK_RE = re.compile(r"^(?:(?:\* *){3,}|(?:- *){3,}|(?:_ *){3,})$")
_COMPARISON_RE = re.compile(r"^\s*>\s*[-+]?[.,]?\d")

_CLOSING_MARKS = "\"'”’»)]*_`"
_SENTENCE_ENDS = (".", "!", "?", "…", "。", "！", "？")
_INITIALS_RE = re.compile(r"^(?:[^\W\d_]\.)+$")
_LIST_NUMBER_RE = re.compile(r"^\d{1,9}[.)]$")
_ABBREVIATIONS = frozenset(
    "approx. cf. dr. etc. fig. incl. mr. mrs. ms. prof. st. vs.".split()
)


@dataclass(frozen=True, slots=True)
class Word:
    """One whitespace-delimited word: character span and 1-based line number."""

    start: int
    end: int
    line: int


@dataclass(slots=True)
class Section:
    """The words from one heading up to the next.

    All positions are indexes into the document's word list. ``body`` is the
    first word after the heading. ``paragraphs`` and ``sentences`` hold, in
    ascending order, the positions where a new paragraph or sentence starts;
    every paragraph start is also a sentence start. ``quotes`` maps the 1-based
    number of each line in a block quote to how deep it is in there, also of a line
    that goes on with the quote without a ``>`` of its own.
    """

    start: int
    body: int
    heading: str = ""
    end: int = 0
    paragraphs: list[int] = field(default_factory=list)
    sentences: list[int] = field(default_factory=list)
    quotes: dict[int, int] = field(default_factory=dict)


class ListNumbers:
    """Tells the number of a list item from a number that starts a wrapped line.

    As in Markdown, a line inside a paragraph starts a list item only if its
    number is 1 or the next one of a list. In "the flood of" and "1987. It" on the
    next line, 1987 is a year. Feed it every line of a text in order.
    """

    def __init__(self) -> None:
        self._next: set[int] = set()

    def starts_item(self, line: str, *, in_paragraph: bool) -> bool:
        """Whether ``line``, which is not empty, is a numbered list item.

        ``in_paragraph`` tells that the line before is text of the same paragraph
        or list item.
        """
        match = _NUMBERED_RE.match(line)
        value = int(match[1]) if match else 0
        if match and (not in_paragraph or value == 1 or value in self._next):
            self._next.add(value + 1)
            return True
        if not in_paragraph and not line[0].isspace() and not BULLET_RE.match(line):
            self._next.clear()
        return False

    def clear(self) -> None:
        """Forget the lists above, because a heading ends them."""
        self._next.clear()


def is_comparison(lines: list[str], number: int) -> bool:
    """Whether line ``number`` of a plain text goes on with "> 39", meaning "more than 39".

    A ">" quotes a line only if it does not stand between an unfinished line and a
    number, and no line next to it is quoted. In Markdown it always does.
    """
    before = lines[number - 1].strip() if number else ""
    after = lines[number + 1].lstrip() if number + 1 < len(lines) else ""
    return (
        bool(before)
        and _COMPARISON_RE.match(lines[number]) is not None
        and not before.endswith((":", *_SENTENCE_ENDS))
        and not before.startswith(">")
        and not after.startswith(">")
    )


def _opening_fence(text: str) -> str:
    """Return the marks of the code fence that ``text`` opens, or an empty string."""
    marker = FENCE_RE.match(text)
    if marker is None or (marker[1][0] == "`" and "`" in marker[2]):
        return ""
    return marker[1]


def _fence_end(lines: list[str], opening: int, fence: str, base: int) -> int:
    """Return the last line of the code block that ``fence`` opens on line ``opening``.

    ``base`` is where the text of the list item around it begins, 0 outside of a
    list. Code may be indented less than that, as long as the block is closed. If
    it is not, it ends where the list item does.
    """
    outside = 0  # the first line that is indented less than the list item
    for number in range(opening + 1, len(lines)):
        line = lines[number].expandtabs(4)
        text = line.lstrip(" ")
        if not text.strip():
            continue
        indent = len(line) - len(text)
        marker = FENCE_RE.match(text)
        if marker and marker[1].startswith(fence) and not marker[2].strip() and indent <= base + 3:
            return number
        if indent < base:
            outside = outside or number
            item = _LIST_MARKERS_RE.match(text)
            if _opening_fence(text[item.end() :] if item else text) and (
                item or (marker and marker[2].strip())
            ):
                return outside - 1  # the next block: this one was never closed
    return (outside or len(lines)) - 1


def fenced_lines(lines: list[str], start: int = 0) -> set[int]:
    """Return the 0-based numbers of the lines from ``start`` on that are fenced code.

    The fence lines belong to it. A fence may be indented by up to three spaces,
    counted from the text of the list item it stands in.
    """
    code: set[int] = set()
    items: list[int] = []  # where the text of each open list item begins
    numbers = ListNumbers()
    in_paragraph = False
    number = start
    while number < len(lines):
        line = lines[number].expandtabs(4)
        text = line.lstrip(" ")
        if not text.strip():
            in_paragraph = False
            number += 1
            continue
        at = len(line) - len(text)
        numbered = numbers.starts_item(line, in_paragraph=in_paragraph)
        new_block = (
            numbered
            or BULLET_RE.match(line)
            or _opening_fence(text)
            or _ATX_HEADING_RE.match(text)
            or not in_paragraph
        )
        while new_block and items and items[-1] > at:
            items.pop()
        base = items[-1] if items else 0
        for _ in range(_MAX_ITEMS_ON_A_LINE if new_block else 0):  # "- 1. text" opens two
            marker = _LIST_MARKER_RE.match(line, at)
            if marker is None or at > base + 3 or _THEMATIC_BREAK_RE.match(line[at:]):
                break
            following = line[marker.end() :].lstrip(" ")
            gap = len(line) - len(following) - marker.end()
            base = marker.end() + (gap if following and gap <= 4 else 1)
            items.append(base)
            at = len(line) - len(following)
        fence = _opening_fence(line[at:]) if at <= base + 3 else ""
        if fence:
            end = _fence_end(lines, number, fence, base)
            code.update(range(number, end + 1))
            number = end + 1
            in_paragraph = False
            continue
        in_paragraph = at < len(line) and not (
            _ATX_HEADING_RE.match(line[at:]) or _THEMATIC_BREAK_RE.match(line[at:])
        )
        number += 1
    return code


def _classify_markdown(lines: list[str]) -> tuple[dict[int, tuple[int, str]], set[int], set[int]]:
    """Return ``(headings, underlines, code)`` keyed by 0-based line number.

    ``headings`` maps a line to its level and title, ``underlines`` holds the
    ``===`` or ``---`` line below a two-line heading, and ``code`` holds fenced
    code and front matter, where ``#`` does not start a heading.
    """
    headings: dict[int, tuple[int, str]] = {}
    underlines: set[int] = set()
    code: set[int] = set()

    position = 0
    if len(lines) > 1 and lines[0].rstrip() == "---" and _FRONT_MATTER_KEY_RE.match(lines[1]):
        for closing in range(1, len(lines)):
            if lines[closing].rstrip() in ("---", "..."):
                code.update(range(closing + 1))
                position = closing + 1
                break

    code |= fenced_lines(lines, position)
    for number in range(position, len(lines)):
        if number in code:
            continue
        line = lines[number]
        if atx := _ATX_HEADING_RE.match(line):
            headings[number] = (len(atx[1]), _heading_title(atx[2]))
            continue
        underline = _SETEXT_UNDERLINE_RE.match(line)
        if underline and _is_lone_text_line(lines, number - 1, headings, underlines, code):
            headings[number - 1] = (1 if underline[1][0] == "=" else 2, lines[number - 1].strip())
            underlines.add(number)
    return headings, underlines, code


def _heading_title(raw: str) -> str:
    """Strip whitespace and an optional closing run of ``#`` from a heading."""
    title = raw.strip()
    without_marks = title.rstrip("#")
    if without_marks != title and (not without_marks or without_marks[-1].isspace()):
        return without_marks.rstrip()
    return title


def _is_lone_text_line(
    lines: list[str],
    number: int,
    headings: dict[int, tuple[int, str]],
    underlines: set[int],
    code: set[int],
) -> bool:
    """Whether line ``number`` is a one-line paragraph that could be a heading title."""

    def is_text(index: int) -> bool:
        special = index in headings or index in underlines or index in code
        return index >= 0 and bool(lines[index].strip()) and not special

    line = lines[number] if number >= 0 else ""
    indented = line.startswith(("    ", "\t"))
    rule = _SETEXT_UNDERLINE_RE.match(line)
    plain = not indented and not rule and not _ITEM_RE.match(line)
    return is_text(number) and plain and not is_text(number - 1)


def ends_sentence(word: str, *, first_on_line: bool) -> bool:
    """Guess whether ``word`` is the last one of a sentence.

    ``first_on_line`` tells that a number at this place is that of a list item.
    """
    bare = word.rstrip(_CLOSING_MARKS)
    if not bare.endswith(_SENTENCE_ENDS):
        return False
    if first_on_line and _LIST_NUMBER_RE.match(bare):
        return False
    bare = bare.lstrip("\"'“‘«([*_")
    return not (_INITIALS_RE.match(bare) or bare.lower() in _ABBREVIATIONS)


def parse_document(text: str, *, markdown: bool) -> tuple[list[Word], list[Section]]:
    """Split ``text`` into words and group them into sections.

    A heading with no text of its own is kept together with the section that
    follows it, so no section consists of headings only unless the document
    ends with one.
    """
    words, sections, _, _ = parse_with_code(text, markdown=markdown)
    return words, sections


def parse_with_code(
    text: str, *, markdown: bool
) -> tuple[list[Word], list[Section], set[int], set[int]]:
    """Like :func:`parse_document`, and also say which lines are not prose.

    The third value holds the 0-based numbers of the lines that belong to a
    fenced code block (the fence lines included) or to YAML front matter, the
    fourth those of the headings, with the line under a two-line heading. Both
    are empty for plain text.
    """
    lines = text.split("\n")
    headings: dict[int, tuple[int, str]] = {}
    underlines: set[int] = set()
    code: set[int] = set()
    if markdown:
        headings, underlines, code = _classify_markdown(lines)

    words: list[Word] = []
    section = Section(start=0, body=0)
    sections = [section]
    open_headings: list[tuple[int, str]] = []
    offset = 0
    after_blank = False
    after_code = False
    numbers = ListNumbers()
    in_paragraph = False  # the line before is text of the same paragraph or item
    depth = 0  # of the block quote
    label = -1  # the word that is the number of a list item, if the line has one
    for number, line in enumerate(lines):
        first = len(words)
        words.extend(
            Word(offset + match.start(), offset + match.end(), number + 1)
            for match in _WORD_RE.finditer(line)
        )
        offset += len(line) + 1
        in_code = number in code
        if first == len(words):
            after_blank = after_blank or not in_code
            in_paragraph = False
            continue

        if number in headings:
            if first > section.body:
                section.end = first
                section = Section(start=first, body=first)
                sections.append(section)
            level, title = headings[number]
            open_headings = [item for item in open_headings if item[0] < level]
            open_headings.append((level, title))
            section.heading = HEADING_SEPARATOR.join(name for _, name in open_headings if name)
        if number in headings or number in underlines:
            section.body = len(words)
            after_blank = after_code = in_paragraph = False
            numbers.clear()
            continue

        # What the line says without the marks of a block quote, and its first word.
        content, begin = line, first
        quote = None if in_code else QUOTE_RE.match(line)
        if quote and not markdown and is_comparison(lines, number):
            quote = None
        if quote and line[quote.end() :]:
            content = line[quote.end() :]
            begin += len(quote[0].split())
        deeper = quote is not None and quote[0].count(">") > depth
        if quote or not in_paragraph:
            depth = quote[0].count(">") if quote else 0
        if depth and not in_code:
            section.quotes[number + 1] = depth
        in_paragraph = in_paragraph and not deeper
        numbered = not in_code and numbers.starts_item(content, in_paragraph=in_paragraph)
        new_sentence = after_blank or first == section.body
        if first > section.body:
            previous = words[first - 1]
            if after_blank:
                section.paragraphs.append(first)
            elif (
                in_code
                or after_code
                or numbered
                or deeper
                or not in_paragraph
                or _UNNUMBERED_ITEM_RE.match(content)
                or ends_sentence(
                    text[previous.start : previous.end], first_on_line=first - 1 == label
                )
            ):
                new_sentence = True
            if new_sentence:
                section.sentences.append(first)
        # A number that begins a sentence on a line of its own belongs to the text after it.
        label = begin if numbered or (new_sentence and not in_code) else -1
        if label >= 0 and BULLET_RE.match(content):
            label += 1  # "- 1998. The hall opens."
        if not in_code and not line.lstrip().startswith("|"):
            section.sentences.extend(
                index
                for index in range(first + 1, len(words))
                if ends_sentence(
                    text[words[index - 1].start : words[index - 1].end],
                    first_on_line=index - 1 == label,
                )
            )
        after_blank = False
        after_code = in_code
        # Nothing goes on below a table, a rule or an empty line of a quote.
        in_paragraph = (
            not in_code
            and not content.lstrip().startswith("|")
            and any(map(str.isalnum, content))
        )
    section.end = len(words)
    kept = [item for item in sections if item.end > item.start]
    return words, kept, code, underlines.union(headings)
