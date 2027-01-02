"""Text normalisation shared by the indexer, the retriever and the extractive client.

Everything here is deliberately simple and dependency-free: a regex word
tokenizer, a short English stopword list, a plural-only suffix stripper and a
sentence splitter that shares its rules with the chunker.
"""

from __future__ import annotations

import re
import unicodedata

from collections.abc import Iterable

from docuquery.structure import FENCE_RE, ends_sentence

_WORD_RE = re.compile(r"[^\W_]+")
# What is left of a contraction, after an apostrophe that is straight or curly:
# "I've" is "i" and "isn't" is "is". The "s" of "it's" and "Paris's" is a stopword.
_NEGATED = {"can": "can", "won": "will", "shan": "shall", "ain": "is"}
_NEGATED_RE = re.compile(rf"(?<![^\W_])({'|'.join(_NEGATED)})['\u2019]t(?![^\W_])")
_CONTRACTION_END_RE = re.compile(
    r"(?<=[^\W\d_])(?:n['\u2019]t|['\u2019](?:d|ll|m|re|ve))(?![^\W_])"
)
_ITEM_START_RE = re.compile(r"^\s*(?:[-*+>]|\d+[.)])\s")
_HEADING_LINE_RE = re.compile(r"^ {0,3}#{1,6}[ \t].*$")
_RULE_LINE_RE = re.compile(r"^ {0,3}(?:=+|-{2,}|\*{3,}|_{3,})[ \t]*$")
_LEADING_MARKUP_RE = re.compile(r"^\s*(?:>\s*|(?:[-*+]|#{1,6}|\d+[.)])(?:\s+|$))+")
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
    states: list[bool] = []
    fence = ""
    for line in lines:
        marker = FENCE_RE.match(line)
        if fence:
            states.append(True)
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
            states.append(True)
        else:
            states.append(False)
    return states


def split_sentences(
    text: str,
    *,
    code_fences: bool = True,
    code_lines: Iterable[tuple[int, int]] | None = None,
    heading_lines: Iterable[tuple[int, int]] = (),
) -> list[str]:
    """Split ``text`` into cleaned sentences.

    Breaks at the end of a sentence, at blank lines, at Markdown list items and
    around heading lines. Sentence ends are found with the same rules the
    chunker uses (:func:`docuquery.structure.ends_sentence`), so "Dr.", "e.g."
    and initials do not end a sentence. Leading Markdown markers are removed,
    horizontal rules are dropped and whitespace is collapsed.

    With ``code_fences`` true, fenced code blocks are left out entirely: a line
    of code is not a sentence. Pass false for plain text sources.

    A piece cut out of a longer document may start or end in the middle of a
    code block, which cannot be seen from the piece alone. For such text pass
    ``code_lines``: the ``(first, last)`` ranges of its lines, counted from 0,
    that are code (:attr:`docuquery.chunking.Chunk.code_lines` holds them for a
    chunk). The fences in the text are then not looked at.

    The lines in ``heading_lines``, given in the same way, are left out as well.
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
    sentences: list[str] = []
    current: list[str] = []

    def flush() -> None:
        cleaned = _LEADING_MARKUP_RE.sub("", " ".join(current))
        cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
        if cleaned:
            sentences.append(cleaned)
        current.clear()

    for line, skipped in zip(lines, left_out):
        if skipped or not line.strip() or _RULE_LINE_RE.match(line):
            flush()
            continue
        if _HEADING_LINE_RE.match(line):
            flush()
            current.append(line)
            flush()
            continue
        if _ITEM_START_RE.match(line):
            flush()
        for position, word in enumerate(line.split()):
            current.append(word)
            if ends_sentence(word, first_on_line=position == 0):
                flush()
    flush()
    return sentences
