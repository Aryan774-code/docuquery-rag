"""Text normalisation shared by the indexer, the retriever and the extractive client.

Everything here is deliberately simple and dependency-free: a regex word
tokenizer, a short English stopword list, a plural-only suffix stripper and a
punctuation-based sentence splitter.
"""

from __future__ import annotations

import re
import unicodedata

_WORD_RE = re.compile(r"[^\W_]+")
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*+>]|\d+[.)])\s)")
_HEADING_LINE_RE = re.compile(r"^ {0,3}#{1,6}[ \t].*$", re.MULTILINE)
_RULE_LINE_RE = re.compile(r"^ {0,3}(?:=+|-{2,}|\*{3,}|_{3,})[ \t]*$", re.MULTILINE)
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


def stem(token: str) -> str:
    """Reduce a plural noun to a rough singular form.

    This is not a real stemmer. It only folds the most common English plural
    endings so that "chunks" and "chunk" land on the same index term.
    """
    if len(token) <= 3:
        return token
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if token.endswith("sses"):
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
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
    """Split ``text`` into lowercase, stemmed index terms.

    Words are runs of Unicode letters and digits, with any combining marks.
    Composed and decomposed forms of a letter give the same term. Stopwords are
    dropped unless ``keep_stopwords`` is true.
    """
    tokens: list[str] = []
    for raw in _find_words(unicodedata.normalize("NFC", text.lower())):
        if not keep_stopwords and raw in STOPWORDS:
            continue
        tokens.append(stem(raw))
    return tokens


def split_sentences(text: str) -> list[str]:
    """Split ``text`` into cleaned sentences.

    Breaks on sentence punctuation, blank lines, Markdown list items and around
    heading lines. Leading Markdown markers are removed, horizontal rules are
    dropped and whitespace is collapsed.
    """
    text = _RULE_LINE_RE.sub("\n", text)
    text = _HEADING_LINE_RE.sub(r"\n\n\g<0>\n\n", text)
    sentences: list[str] = []
    for part in _SENTENCE_BREAK_RE.split(text):
        cleaned = _LEADING_MARKUP_RE.sub("", part)
        cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
        if cleaned:
            sentences.append(cleaned)
    return sentences
