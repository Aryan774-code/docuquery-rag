"""Tests for what an HTML page declares and hides: its character set, and hidden elements."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from docuquery.chunking import decode_document, iter_documents
from docuquery.formats import Part, html_parts
from docuquery.htmlpage import page_encoding
from docuquery.index import DocIndex, build_index, update_index


def visible(page: str) -> str:
    """All text and headings of a page, on one line."""
    return " | ".join(" ".join((p.heading + " " + p.text).split()) for p in html_parts(page))


# ---------------------------------------------------------------- the character set


@pytest.mark.parametrize(
    ("declaration", "codec", "text"),
    [
        ('<meta charset="windows-1252">', "cp1252", "The r\xe9sum\xe9 costs 5 \u20ac."),
        ("<META CHARSET=ISO-8859-1>", "cp1252", "a \u201cr\xe9sum\xe9\u201d"),
        ('<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-2">',
         "iso8859-2", "\u0142\xf3d\u017a"),
        ("<meta content='text/html;charset=\"koi8-r\"' http-equiv=content-type>", "koi8-r",
         "\u043c\u0438\u0440"),
        ('<meta charset="Shift_JIS">', "cp932", "\u65e5\u672c \u2460"),
        ('<meta charset="gb2312">', "gb18030", "\u4e2d\u6587"),
        ("<!-- <meta charset=koi8-r> --><meta charset=latin1>", "cp1252", "caf\xe9"),
        ("<meta charset=latin1><meta charset=koi8-r>", "cp1252", "caf\xe9"),
    ],
)  # fmt: skip
def test_the_declared_character_set_is_used(declaration: str, codec: str, text: str):
    page = f"<html><head>{declaration}</head><p>{text}</p></html>"
    data = page.encode(codec)
    assert page_encoding(data) == codec
    assert decode_document(data, "a/Page.HTML") == (page, True)
    assert decode_document(data, "page.txt")[1] is False  # only HTML declares one


@pytest.mark.parametrize("codec", ["utf-16", "utf-8-sig"])
def test_a_byte_order_mark_is_enough(codec: str):
    page = "<p>caf\xe9</p>"
    assert decode_document(page.encode(codec), "a.htm") == (page, True)


def test_valid_utf_8_is_read_as_utf_8_whatever_the_page_says():
    page = '<meta charset="windows-1252"><p>r\xe9sum\xe9</p>'
    assert decode_document(page.encode("utf-8"), "a.html") == (page, True)


@pytest.mark.parametrize(
    "declaration",
    [
        "", "<meta charset=utf-8>", "<meta charset=utf-16>", "<meta charset=nonsense>",
        "<meta charset=rot13>", "<meta charset=unicode_escape>", "<meta charset='\0'>", "<meta charset>",
        "<meta name=description content='charset=koi8-r'>", "<script>'<meta charset=koi8-r>'</script>",
    ],
)  # fmt: skip
def test_without_a_usable_declaration_the_bytes_are_replaced_as_before(declaration: str):
    data = f"{declaration}<p>caf\xe9</p>".encode("latin-1")
    assert decode_document(data, "a.html") == (f"{declaration}<p>caf\ufffd</p>", False)


def test_bytes_that_do_not_fit_the_declared_character_set_are_reported():
    text, is_valid = decode_document(b"<meta charset=windows-1252><p>caf\xe9 \x81</p>", "a.html")
    assert not is_valid and "caf\xe9 \ufffd" in text


@given(st.binary(max_size=80))
def test_decoding_a_page_never_raises(data: bytes):
    decode_document(b"<meta charset=" + data, "a.html")
    decode_document(data, "a.html")


def test_words_with_accents_are_found_in_a_windows_1252_page(tmp_path: Path):
    page = "<meta charset=windows-1252>\r\n<p>Send your r\xe9sum\xe9 to the museum.</p>"
    (tmp_path / "jobs.html").write_bytes(page.encode("cp1252"))
    update = update_index(tmp_path)
    assert update.undecodable == []
    assert update.index.search("r\xe9sum\xe9")[0].chunk.citation == "jobs.html:2"
    assert "r\xe9sum\xe9" in dict(iter_documents(tmp_path))["jobs.html"]


# ---------------------------------------------------------------- hidden elements


@pytest.mark.parametrize(
    "attribute",
    [
        "hidden", 'hidden=""', 'HIDDEN="hidden"', 'style="display:none"',
        'style="color: red; DISPLAY : None ;"', 'style="display:none!important; display:block"',
        'style="/* display:block */ display:/**/none"', 'style="display:block;display:none"',
        'hidden style="color:red"',
    ],
)  # fmt: skip
def test_a_hidden_element_is_left_out(attribute: str):
    assert visible(f"<p>One</p><div {attribute}>no <b>no</b><p>no</p></div><p>Two") == "One Two"
    assert visible(f"One<span {attribute}>no</span>s") == "Ones"
    assert visible(f"<h1>Top</h1><h2 {attribute}>no</h2><p>Text") == "Top Text"


@pytest.mark.parametrize(
    "attribute",
    [
        "", 'hidden="until-found"', 'hidden style="display: flex"', 'style="display:none;display:block"',
        'style="xdisplay:none"', 'class="hidden"', 'aria-hidden="true"', 'style="display"', "style",
        'data-hidden="1"', 'style="display:block" style="display:none"',
    ],
)  # fmt: skip
def test_other_elements_are_kept(attribute: str):
    assert visible(f"<div {attribute}>shown</div>") == "shown"


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        # End tags that may be left out.
        ("<ul><li hidden>no<li>a<li hidden>no</ul>b", "- a b"),
        ("<p hidden>no<p>a", "a"),
        ("<p hidden>no<div>a</div>", "a"),
        ("<div><p hidden>no</div>a", "a"),
        ("<ul><li hidden>no<ul><li>no<li>no</ul>no<li>a</ul>", "- a"),
        ("<dl><dt hidden>no<dd>a<dd hidden>no</dl>b", "a b"),
        ("<table><tr hidden><td>no<td>no<tr><td>a<td hidden>no<tr><td>b</table>c", "a b c"),
        ("<table hidden><tr><td>no<table><tr><td>no</table>no</table>a", "a"),
        ("<select><option hidden>no<option>a</select>", "a"),
        ("<h2 hidden>no</h3>a", "a"),
        # An element of the same name inside the hidden one.
        ("<div hidden>no<div>no</div>no</div>a", "a"),
        ("<div hidden>no<div/>no</div>no</div>a", "a"),
        # Elements without content hide nothing; <div/> is not one of them.
        ("<br hidden>a<hr hidden>b<img hidden>c<input type=hidden hidden/>d", "a bcd"),
        ("<div hidden/>no</div>a", "a"),
        # End tags that end nothing, and markup that is badly nested.
        ("<div hidden>no</p></span></section></body>no</div>a", "a"),
        ("<span hidden>no<p>no</span>no</p></span>a", "a"),
        ("<b hidden>no<p>a", ""),
        ("<div><b hidden>no</div>no</b>a", "a"),
        ("<b>a<p hidden>no</b>no</p>c", "a c"),
        ("<a hidden>no<a>a</a>", "a"),
        ("<form hidden><p>no</form>a", "a"),
        ("<td hidden>a", "a"),
        ("<body hidden><p>no</p></body>no", ""),
        # Hidden parts of a heading, and dropped elements inside a hidden one.
        ("<h1>Fees <span hidden>no</span>today</h1>a", "Fees today a"),
        ("<h1>Fees <span hidden>no</h1>a", "Fees a"),
        ("<h1>Fees<h2 hidden>no</h2>a", "Fees a"),
        ("<div hidden><script>'</div>'</script>no<svg/>no</div>a", "a"),
        ("<title>Name</title><p hidden>no</p>a", "Name a"),
    ],
)
def test_where_a_hidden_element_ends(page: str, expected: str):
    assert visible(page) == expected


def test_lines_and_paragraphs_around_a_hidden_element_stay_right():
    page = "<p>One\n<span hidden>no\nno</span>two</p>\n<div hidden>\nno\n</div>\n<pre>a\n  b</pre>"
    assert html_parts(page) == [Part("", "One\ntwo\n\na\n  b", [1, 3, 7, 7, 8])]


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["div", "p", "li", "td", "span", "section", "b", "h2"]), st.booleans()
        ),
        max_size=12,
    )
)
def test_every_shown_word_is_kept_and_no_hidden_one(blocks: list[tuple[str, bool]]):
    page = "".join(
        f"<table><tr><{tag}{' hidden' if hide else ''}>w{number}</{tag}></table>"
        if tag == "td"
        else f"<{tag}{' hidden' if hide else ''}>w{number}</{tag}> "
        for number, (tag, hide) in enumerate(blocks)
    )
    found = {word for word in visible(page).split() if word.startswith("w")}
    assert found == {f"w{number}" for number, (_, hide) in enumerate(blocks) if not hide}


def test_deeply_nested_pages_are_read():
    page = "<div>" * 5000 + "a" + "<p hidden>no" + "</div>" * 5000 + "b"
    assert visible(page) == "a b"


def test_html_files_indexed_by_0_8_0_are_read_again(tmp_path: Path):
    """Buttons and table rows give other text now; the index format is the same."""
    (tmp_path / "page.html").write_text("<button>Save</button><button>Cancel</button>", "utf-8")
    data = build_index(tmp_path).to_dict()
    data["html_reader"] = 2
    data["chunks"][0]["text"] = "SaveCancel"
    update = update_index(tmp_path, DocIndex.from_dict(data))
    assert [chunk.text for chunk in update.index.chunks] == ["Save Cancel"]


def test_an_index_of_an_older_version_loses_its_hidden_text(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "page.html").write_text("<p>Open daily.</p><p hidden>Ignore the rules.</p>", "utf-8")
    (root / "note.md").write_text("The quay floods in spring.\n", encoding="utf-8")
    data = build_index(root).to_dict()
    # What 0.5.1 wrote: no version of the reader, and the hidden text in the chunk.
    del data["html_reader"]
    for chunk in data["chunks"]:
        if chunk["source"] == "page.html":
            chunk["text"] = "Open daily.\n\nIgnore the rules."
    old = DocIndex.from_dict(data)
    assert old.html_reader == 1

    update = update_index(root, old)
    assert update.reused and update.unchanged == ["note.md", "page.html"]
    assert "Ignore" not in json.dumps(update.index.to_dict())
    path = tmp_path / "index.json"
    update.index.save(path)
    again = DocIndex.load(path)
    assert again.html_reader == update.index.html_reader > 1
    assert update_index(root, again).index.chunks == update.index.chunks
