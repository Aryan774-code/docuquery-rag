"""Text normalisation shared by the indexer, the retriever and the extractive client.

Everything here is deliberately simple and dependency-free: a regex word
tokenizer, a short English stopword list, a plural-only suffix stripper and a
sentence splitter that shares its rules with the chunker.
"""

from __future__ import annotations

import re
import unicodedata

from docuquery.structure import FENCE_RE, ends_sentence

_WORD_RE = re.compile(r"[^\W_]+")
_ITEM_START_RE = re.compile(r"^\s*(?:[-*+>]|\d+[.)])\s")
_HEADING_LINE_RE = re.compile(r"^ {0,3}#{1,6}[ \t].*$")
_RULE_LINE_RE = re.compile(r"^ {0,3}(?:=+|-{2,}|\*{3,}|_{3,})[ \t]*$")
_LEADING_MARKUP_RE = re.compile(r"^\s*(?:>\s*|(?:[-*+]|#{1,6}|\d+[.)])(?:\s+|$))+")
_WHITESPACE_RE = re.compile(r"\s+")

STOPWORDS: frozenset[str] = frozenset(
    """
    a an and are as at be been but by can could did do does for from had has have
    how i if in into is it its may me my no not of on or our s should so t than
    that the their them then there these they this to was we were what when where
    which who whom why will with would you your
    """.split()
)


_ES_PLURALS = ("ches", "shes", "sses", "xes")
_SILENT_E = ("che", "she", "xe")
_VOWELS = "aeiou"


def stem(token: str) -> str:
    """Reduce a noun to a rough form shared by its singular and plural.

    This is not a real stemmer. It folds the common English plural endings
    ``-s``, ``-es`` and ``-ies``, and then evens out the singular endings those
    plurals can come from, so that both forms land on the same index term:
    "chunks" and "chunk" give ``chunk``, "boxes" and "box" give ``box``,
    "caches" and "cache" give ``cach``, "queries" and "query" give ``queri``,
    and "movies" and "movie" give ``movi``. The result is an index key, not
    always a word.
    """
    if len(token) <= 3:
        return token
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "i"
    if token.endswith(_ES_PLURALS):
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


def tokenize(text: str, *, keep_stopwords: bool = False) -> list[str]:
    """Split ``text`` into case-folded, stemmed index terms.

    Words are runs of Unicode letters and digits, with any combining marks.
    Composed and decomposed forms of a letter give the same term, and so do
    spellings that differ only in case ("STRASSE" and "straße"). Stopwords are
    dropped unless ``keep_stopwords`` is true.
    """
    tokens: list[str] = []
    for raw in _find_words(unicodedata.normalize("NFC", text.casefold())):
        if not keep_stopwords and raw in STOPWORDS:
            continue
        tokens.append(stem(raw))
    return tokens


def _fence_states(lines: list[str]) -> list[bool]:
    """Return, for each line, whether it is a code fence or inside one.

    ``text`` is often a chunk cut out of a longer document, so the first fence
    line may be the *end* of a block that started before the chunk. Fence lines
    alternate between opening and closing, and only an opening one can name a
    language. If reading the first fence line as an opening one puts a language
    on a closing line, and reading it as a closing one does not, the text is
    taken to start inside a block.
    """
    markers = {
        number: marker
        for number, line in enumerate(lines)
        if (marker := FENCE_RE.match(line))
    }
    if not markers:
        return [False] * len(lines)
    named = [bool(marker[2].strip()) for marker in markers.values()]
    starts_inside = any(named[1::2]) and not any(named[0::2])
    first = next(iter(markers.values()))
    states: list[bool] = []
    fence = first[1] if starts_inside else ""
    for number in range(len(lines)):
        marker = markers.get(number)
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


def split_sentences(text: str, *, code_fences: bool = True) -> list[str]:
    """Split ``text`` into cleaned sentences.

    Breaks at the end of a sentence, at blank lines, at Markdown list items and
    around heading lines. Sentence ends are found with the same rules the
    chunker uses (:func:`docuquery.structure.ends_sentence`), so "Dr.", "e.g."
    and initials do not end a sentence. Leading Markdown markers are removed,
    horizontal rules are dropped and whitespace is collapsed.

    With ``code_fences`` true, fenced code blocks are left out entirely: a line
    of code is not a sentence. Pass false for plain text sources.
    """
    lines = text.split("\n")
    in_code = _fence_states(lines) if code_fences else [False] * len(lines)
    sentences: list[str] = []
    current: list[str] = []

    def flush() -> None:
        cleaned = _LEADING_MARKUP_RE.sub("", " ".join(current))
        cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
        if cleaned:
            sentences.append(cleaned)
        current.clear()

    for line, code in zip(lines, in_code):
        if code or not line.strip() or _RULE_LINE_RE.match(line):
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
