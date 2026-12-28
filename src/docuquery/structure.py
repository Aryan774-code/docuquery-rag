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
    every paragraph start is also a sentence start.
    """

    start: int
    body: int
    heading: str = ""
    end: int = 0
    paragraphs: list[int] = field(default_factory=list)
    sentences: list[int] = field(default_factory=list)


def _classify_markdown(
    lines: list[str],
) -> tuple[dict[int, tuple[int, str]], set[int], set[int], dict[int, tuple[str, str]]]:
    """Return ``(headings, underlines, code, fences)`` keyed by 0-based line number.

    ``headings`` maps a line to its level and title, ``underlines`` holds the
    ``===`` or ``---`` line below a two-line heading, and ``code`` holds fenced
    code and front matter, where ``#`` does not start a heading. ``fences``
    maps each line of a fenced block to the fence marker that is open before
    the line and the one that is open after it (an empty string for none).
    """
    headings: dict[int, tuple[int, str]] = {}
    underlines: set[int] = set()
    code: set[int] = set()
    fences: dict[int, tuple[str, str]] = {}

    position = 0
    if len(lines) > 1 and lines[0].rstrip() == "---" and _FRONT_MATTER_KEY_RE.match(lines[1]):
        for closing in range(1, len(lines)):
            if lines[closing].rstrip() in ("---", "..."):
                code.update(range(closing + 1))
                position = closing + 1
                break

    fence = ""
    for number in range(position, len(lines)):
        line = lines[number]
        marker = FENCE_RE.match(line)
        if fence:
            code.add(number)
            before = fence
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            fences[number] = (before, fence)
            continue
        if marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
            code.add(number)
            fences[number] = ("", fence)
            continue
        if atx := _ATX_HEADING_RE.match(line):
            headings[number] = (len(atx[1]), _heading_title(atx[2]))
            continue
        underline = _SETEXT_UNDERLINE_RE.match(line)
        if underline and _is_lone_text_line(lines, number - 1, headings, underlines, code):
            headings[number - 1] = (1 if underline[1][0] == "=" else 2, lines[number - 1].strip())
            underlines.add(number)
    return headings, underlines, code, fences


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
    """Guess whether ``word`` is the last one of a sentence."""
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
    words, sections, _ = parse_with_fences(text, markdown=markdown)
    return words, sections


def parse_with_fences(
    text: str, *, markdown: bool
) -> tuple[list[Word], list[Section], dict[int, tuple[str, str]]]:
    """Like :func:`parse_document`, and also say where fenced code blocks are open.

    The third value maps the 0-based number of each line of a fenced block to
    the fence marker that is open before that line and the one open after it.
    It is empty for plain text.
    """
    lines = text.split("\n")
    headings: dict[int, tuple[int, str]] = {}
    underlines: set[int] = set()
    code: set[int] = set()
    fences: dict[int, tuple[str, str]] = {}
    if markdown:
        headings, underlines, code, fences = _classify_markdown(lines)

    words: list[Word] = []
    section = Section(start=0, body=0)
    sections = [section]
    open_headings: list[tuple[int, str]] = []
    offset = 0
    after_blank = False
    after_code = False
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
            after_blank = after_code = False
            continue

        if first > section.body:
            previous = words[first - 1]
            if after_blank:
                section.paragraphs.append(first)
                section.sentences.append(first)
            elif (
                in_code
                or after_code
                or _ITEM_RE.match(line)
                or ends_sentence(
                    text[previous.start : previous.end],
                    first_on_line=first < 2 or words[first - 2].line != previous.line,
                )
            ):
                section.sentences.append(first)
        if not in_code and not line.lstrip().startswith("|"):
            section.sentences.extend(
                index
                for index in range(first + 1, len(words))
                if ends_sentence(
                    text[words[index - 1].start : words[index - 1].end],
                    first_on_line=index - 1 == first,
                )
            )
        after_blank = False
        after_code = in_code
    section.end = len(words)
    return words, [item for item in sections if item.end > item.start], fences
