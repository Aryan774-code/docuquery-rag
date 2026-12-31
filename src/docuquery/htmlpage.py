"""What a browser works out before it shows an HTML page: the encoding, and what is hidden.

:func:`page_encoding` finds the character set a page declares.
:class:`OpenElements` follows which elements are open, closing the ones whose
end tag may be left out (``<li>``, ``<p>``, ``<td>`` and so on), so that a
reader knows where a hidden element ends. It is a small part of the HTML
standard's tree building, not all of it.
"""

from __future__ import annotations

import codecs
import re
from collections import Counter
from html.parser import HTMLParser

HTML_EXTENSIONS: tuple[str, ...] = (".html", ".htm")

# ---------------------------------------------------------------- encoding

# How much of a page is searched for a declaration. Browsers promise 1024 bytes
# and in practice read on; pages with a long <head> need the difference.
_DECLARATION_BYTES = 8192

# Python's name of a character set -> the codec to read it with. As on the web,
# a page that says ISO-8859-1 or ASCII is read as Windows-1252, and so on. Names
# that are not listed (Python also has codecs such as "rot13") are not honoured.
_CODECS = {
    "ascii": "cp1252",
    "iso8859-1": "cp1252",
    "iso8859-9": "cp1254",
    "iso8859-11": "cp874",
    "tis-620": "cp874",
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "big5": "big5hkscs",
    "shift_jis": "cp932",
    "euc_kr": "cp949",
    **{
        name: name
        for name in (
            "cp866 cp874 cp932 cp949 cp1250 cp1251 cp1252 cp1253 cp1254 cp1255 cp1256 cp1257 "
            "cp1258 iso8859-2 iso8859-3 iso8859-4 iso8859-5 iso8859-6 iso8859-7 iso8859-8 "
            "iso8859-10 iso8859-13 iso8859-14 iso8859-15 iso8859-16 koi8-r koi8-u mac-roman "
            "gb18030 big5hkscs euc_jp"
        ).split()
    },
}
_CONTENT_CHARSET_RE = re.compile(r"""charset\s*=\s*["']?\s*([^\s"';]+)""", re.IGNORECASE)


class _Declaration(HTMLParser):
    """Finds the first character set that a ``<meta>`` element names."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.label = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta" or self.label:
            return
        values = {name: value or "" for name, value in reversed(attrs)}
        self.label = values.get("charset", "").strip()
        if not self.label and values.get("http-equiv", "").strip().lower() == "content-type":
            found = _CONTENT_CHARSET_RE.search(values.get("content", ""))
            self.label = found.group(1) if found else ""


def page_encoding(data: bytes) -> str | None:
    """Return the codec for a page that is not UTF-8, or ``None`` if it names none.

    A UTF-16 byte order mark counts first, then ``<meta charset="...">`` or the
    older ``<meta http-equiv="Content-Type" content="...; charset=...">`` near
    the start. A name that is unknown, or is UTF-8 after all, gives ``None``.
    """
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    reader = _Declaration()
    reader.feed(data[:_DECLARATION_BYTES].decode("latin-1"))
    try:
        return _CODECS.get(codecs.lookup(reader.label).name)
    except (LookupError, ValueError):
        return None


# ---------------------------------------------------------------- hidden elements

_VOID = frozenset(
    "area base basefont bgsound br col embed frame hr img input keygen link meta param "
    "source track wbr".split()
)
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_FORMATTING = frozenset("a b big code em font i nobr s small strike strong tt u".split())
# The standard's "special" elements: an end tag of an ordinary element such as
# </span> does not reach past them.
_SPECIAL = _HEADINGS | frozenset(
    "address applet article aside blockquote body button caption center colgroup dd details dir "
    "div dl dt fieldset figcaption figure footer form header hgroup html li listing main "
    "marquee menu nav object ol p pre search section select summary table tbody td template "
    "textarea tfoot th thead title tr ul".split()
)
_SCOPE = frozenset("applet caption html table td th marquee object template".split())
_IMPLIED = frozenset("dd dt li optgroup option p".split())
_MARKERS = frozenset("applet caption marquee object td th".split())
_TABLE = frozenset({"table"})
_LIST_STOPS = _SPECIAL - {"address", "div", "p"}

_ENDS_PARAGRAPH = _HEADINGS | frozenset(
    "address article aside blockquote center dd details dialog dir div dl dt fieldset "
    "figcaption figure footer form header hgroup hr li listing main menu nav ol p plaintext "
    "pre search section summary table ul xmp".split()
)
_CELLS = frozenset({"td", "th", "caption"})
_ROWS = _CELLS | {"tr", "colgroup"}
_ROW_GROUPS = _ROWS | {"tbody", "thead", "tfoot"}
# Start tag of a table part -> the open parts of the same table that it ends.
_TABLE_PARTS = {
    "td": _CELLS,
    "th": _CELLS,
    "tr": _ROWS,
    **dict.fromkeys(("tbody", "thead", "tfoot", "caption", "colgroup"), _ROW_GROUPS),
}

# Browsers do not nest deeper than this either; it bounds the work per tag.
_MAX_REACH = 512

_CSS_COMMENT_RE = re.compile(r"/\*.*?(?:\*/|\Z)", re.DOTALL)


def _is_hidden(attrs: list[tuple[str, str | None]]) -> bool:
    """Whether the attributes of an element take it off the page.

    That is an inline ``display: none``, or the ``hidden`` attribute unless an
    inline ``display`` brings the element back. ``hidden="until-found"`` is
    text a reader can get at, by searching the page.
    """
    values = {name: value or "" for name, value in reversed(attrs)}  # the first one counts
    display, important = "", False
    for declaration in _CSS_COMMENT_RE.sub("", values.get("style", "")).split(";"):
        name, _, value = declaration.partition(":")
        if name.strip().lower() != "display":
            continue
        value, mark, _ = value.lower().partition("!")
        if value.strip() and (mark or not important):
            display, important = value.strip(), bool(mark)
    if display:
        return display == "none"
    return "hidden" in values and values["hidden"].strip().lower() != "until-found"


class OpenElements:
    """The elements that are open at a point of a page, and whether one is hidden."""

    def __init__(self) -> None:
        self._open: list[tuple[str, bool]] = []
        self._count: Counter[str] = Counter()  # how often each name is in _open
        self._hidden = 0

    @property
    def hidden(self) -> bool:
        """Whether text at this point is inside a hidden element."""
        return self._hidden > 0

    def _find(self, tags: frozenset[str], stops: frozenset[str]) -> int | None:
        """The innermost open element among ``tags`` that is not beyond one of ``stops``."""
        if not any(self._count[tag] for tag in tags):
            return None
        last = len(self._open) - 1
        for position in range(last, max(last - _MAX_REACH, -1), -1):
            tag = self._open[position][0]
            if tag in tags:
                return position
            if tag in stops:
                return None
        return None

    def _cut(self, position: int) -> None:
        """Close the element at ``position`` and everything inside it.

        A hidden ``<b>`` or ``<a>`` that is still open goes on after the
        element around it has ended, as it does in a browser.
        """
        closed = self._open[position:]
        kept: list[tuple[str, bool]] = []
        if closed[0][0] not in _MARKERS:
            kept = [entry for entry in closed[1:] if entry[1] and entry[0] in _FORMATTING]
        self._open[position:] = kept
        for name, _ in closed:
            self._count[name] -= 1
        for name, _ in kept:
            self._count[name] += 1
        self._hidden += len(kept) - sum(hidden for _, hidden in closed)

    def _end(self, tags: frozenset[str], stops: frozenset[str]) -> None:
        position = self._find(tags, stops)
        if position is not None:
            self._cut(position)

    def start(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Take note of a start tag, which may end elements that are still open."""
        if tag in ("html", "head") or (tag in _TABLE_PARTS or tag == "col") and (
            self._find(_TABLE, frozenset()) is None
        ):
            return  # a table part without a table is ignored by browsers as well
        if tag == "form" and self._find(frozenset({"form"}), frozenset()) is not None:
            return  # and so is a form inside a form
        if tag in _ENDS_PARAGRAPH:
            self._end(frozenset({"p"}), _SCOPE | {"button"})
        if tag == "li":
            self._end(frozenset({"li"}), _LIST_STOPS)
        elif tag in ("dd", "dt"):
            self._end(frozenset({"dd", "dt"}), _LIST_STOPS)
        elif tag in ("a", "button"):
            self.end(tag)
        elif tag in _HEADINGS and self._open and self._open[-1][0] in _HEADINGS:
            self._cut(len(self._open) - 1)
        elif tag in ("option", "optgroup"):
            self._end(frozenset({"option", tag}), _SPECIAL)
        elif tag in _TABLE_PARTS:
            while (position := self._find(_TABLE_PARTS[tag], _TABLE)) is not None:
                self._cut(position)
        if tag not in _VOID:
            hidden = _is_hidden(attrs)
            self._open.append((tag, hidden))
            self._count[tag] += 1
            self._hidden += hidden

    def end(self, tag: str) -> bool:
        """Take note of an end tag; true if it ended a hidden element of that name."""
        if tag in ("html", "head", "body"):
            return False  # what follows </body> is still shown as part of the body
        if tag == "form" and self._find(frozenset({"form"}), _SCOPE) is not None:
            while self._open[-1][0] in _IMPLIED:
                self._cut(len(self._open) - 1)
        if tag in _HEADINGS:
            position = self._find(_HEADINGS, _SCOPE)
        elif tag in _TABLE_PARTS or tag == "table":
            position = self._find(frozenset({tag}), _TABLE)
        elif tag == "p":
            position = self._find(frozenset({tag}), _SCOPE | {"button"})
        elif tag == "li":
            position = self._find(frozenset({tag}), _SCOPE | {"ol", "ul"})
        elif tag in _SPECIAL or tag in _FORMATTING:
            position = self._find(frozenset({tag}), _SCOPE)
        else:
            position = self._find(frozenset({tag}), _SPECIAL)
        if position is None:
            return False
        hidden = self._open[position][1]
        inner = self._open[position + 1 :]
        if tag == "form" and inner:
            # <form><div></form>: the <div> stays open, and stays inside the form.
            name, also_hidden = inner[0]
            self._open[position : position + 2] = [(name, hidden or also_hidden)]
            self._count[tag] -= 1
            self._hidden -= hidden and also_hidden
        elif tag in _FORMATTING and any(name in _SPECIAL for name, _ in inner):
            del self._open[position]  # <b><p></b>: the paragraph stays open
            self._count[tag] -= 1
            self._hidden -= hidden
        else:
            self._cut(position)
        return hidden
