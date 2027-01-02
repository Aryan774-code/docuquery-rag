"""HTML, reStructuredText and JSON Lines documents (docuquery.formats)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from docuquery import index_documents, search_documents
from docuquery.chunking import SUPPORTED_EXTENSIONS, chunk_text
from docuquery.cli import main
from docuquery.formats import (
    JsonlFields,
    Part,
    html_parts,
    jsonl_parts,
    load_document,
    rst_parts,
)
from docuquery.index import DocIndex, build_index, index_status, update_index

PAGE = """<!DOCTYPE html>
<html>
<head>
<title>Harbour museum</title>
<style>body { color: teal; }</style>
<script>var secret = "tracking pixel";</script>
</head>
<body>
<p>The museum stands on the old quay.</p>
<h1>Visiting</h1>
<p>Doors open at ten
and close at five.</p>
<h2>Tickets &amp; prices</h2>
<ul>
<li>Adults pay six florins.</li>
<li>Children enter free.</li>
</ul>
<h2>Caf&eacute;</h2>
<p>The caf&eacute; serves <b>pea</b> soup.</p>
<h1>Archive</h1>
<p>The archive holds ship drawings.</p>
</body>
</html>
"""


def texts(parts: list[Part]) -> dict[str, str]:
    return {part.heading: part.text for part in parts}


# ---------------------------------------------------------------- HTML


def test_html_keeps_text_and_drops_scripts_and_styles():
    everything = "\n".join(part.text for part in html_parts(PAGE))
    assert "The museum stands on the old quay." in everything
    assert "The café serves pea soup." in everything
    assert "secret" not in everything and "tracking" not in everything
    assert "teal" not in everything
    assert "<" not in everything


def test_html_headings_become_heading_paths():
    parts = html_parts(PAGE)
    assert [part.heading for part in parts] == [
        "Harbour museum",
        "Visiting",
        "Visiting > Tickets & prices",
        "Visiting > Café",
        "Archive",
    ]
    assert texts(parts)["Visiting"] == "Doors open at ten\nand close at five."
    assert texts(parts)["Visiting > Tickets & prices"] == (
        "- Adults pay six florins.\n- Children enter free."
    )


def test_html_parts_remember_the_lines_of_the_file():
    parts = {part.heading: part for part in html_parts(PAGE)}
    lines = PAGE.split("\n")
    visiting = parts["Visiting"]
    assert visiting.lines == [11, 12]
    assert lines[visiting.lines[0] - 1] == "<p>Doors open at ten"
    assert parts["Visiting > Tickets & prices"].lines == [15, 16]
    for part in parts.values():
        assert len(part.lines) == part.text.count("\n") + 1


def test_the_title_is_only_the_heading_of_text_above_the_first_heading():
    parts = html_parts("<title>Top</title><p>Before.</p><h2>Later</h2><p>After.</p>")
    assert [(part.heading, part.text) for part in parts] == [
        ("Top", "Before."),
        ("Later", "After."),
    ]
    assert html_parts("<p>No title at all.</p>")[0].heading == ""
    parts = html_parts("<title>First</title><title>Second</title><p>Body.</p>")
    assert parts == [Part("First", "Body.", [1])]


def test_html_on_one_line_still_separates_blocks():
    parts = html_parts(
        "<div><h1>One</h1><p>First block.</p><p>Second block.</p><h1>Two</h1>"
        "<table><tr><td>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table></div>"
    )
    assert [(part.heading, part.text, part.lines) for part in parts] == [
        ("One", "First block.\n\nSecond block.", [1, 1, 1]),
        ("Two", "a b\n\nc d", [1, 1, 1]),
    ]


def test_html_rows_and_terms_start_a_paragraph_and_their_lines_stay_together():
    (part,) = html_parts(
        "<table>\n<tr>\n<th>Plan\n<th>Storage\n<tr>\n<td>Basic\n<td>5 GB\n</table>"
        "<dl><dt>Basic<dd>small<dd>cheap<dt>Plus<dd>large</dl>"
    )
    assert part.text == "Plan\nStorage\n\nBasic\n5 GB\n\nBasic\nsmall\ncheap\n\nPlus\nlarge"


@pytest.mark.parametrize(
    ("page", "text"),
    [
        ("<button>Save</button><button>Cancel</button>", "Save Cancel"),
        ("Press<button>Save</button>now", "Press Save now"),
        ("Note<textarea>your text</textarea>end", "Note your text end"),
        ("Size<select><option>S<option>M</select>end", "Size\nS\nM end"),
        ("<p>un<b>believ</b>able <span>wi</span>de", "unbelievable wide"),
    ],
)
def test_form_controls_end_a_word(page: str, text: str):
    assert [part.text for part in html_parts(page)] == [text]


def test_inline_tags_do_not_split_words_and_whitespace_is_collapsed():
    (part,) = html_parts("<p>un<b>believ</b>able   <i>wide</i>\tgaps&nbsp;here</p>")
    assert part.text == "unbelievable wide gaps here"


def test_pre_keeps_its_line_breaks_and_indentation():
    (part,) = html_parts("<pre>def f():\n    return 1\n</pre>")
    assert part.text == "def f():\n    return 1"
    assert part.lines == [1, 2]


def test_skipped_elements_and_comments_leave_nothing():
    html = (
        "<p>kept</p><!-- a comment --><template><p>templated</p></template>"
        "<svg><text>drawn</text></svg><noscript>enable scripts</noscript>"
        "<iframe>framed</iframe><p>also kept</p>"
    )
    assert "\n".join(part.text for part in html_parts(html)) == "kept\n\nalso kept"


def test_a_heading_without_text_below_it_is_not_lost():
    parts = html_parts("<h1>Guide</h1><h2>Empty</h2><h2>Full</h2><p>Words.</p><h1>Last</h1>")
    assert [(part.heading, part.text) for part in parts] == [
        ("Guide > Empty", "Empty"),
        ("Guide > Full", "Words."),
        ("Last", "Last"),
    ]


def test_broken_html_is_read_as_far_as_it_goes():
    parts = html_parts("<p>open <b>never closed <h2>Half</h3 <p>tail &bogus; &#xZZ; <")
    joined = " ".join(part.text for part in parts)
    assert "open never closed" in joined
    assert html_parts("") == [] and html_parts("<script>only()</script>") == []


def test_an_unclosed_script_hides_the_rest_like_in_a_browser():
    assert html_parts("<p>seen</p><script>var a = '<p>not seen</p>'") == [
        Part(heading="", text="seen", lines=[1])
    ]


@given(st.text(max_size=300))
def test_html_never_raises_and_lines_stay_inside_the_file(text: str):
    text = text.replace("\r", "\n")
    total = text.count("\n") + 1
    for part in html_parts(text):
        assert part.text.strip()
        assert len(part.lines) == part.text.count("\n") + 1
        assert part.lines == sorted(part.lines)
        assert 1 <= part.lines[0] and part.lines[-1] <= total


@given(st.text(alphabet=st.sampled_from(list("<>/!-[]?&#;=\"' \nabp1hscriptlevd")), max_size=120))
def test_html_never_raises_on_tag_soup(text: str):
    total = text.count("\n") + 1
    for part in html_parts(text):
        assert part.text.strip() and "\n" not in part.heading
        assert len(part.lines) == part.text.count("\n") + 1
        assert part.lines == sorted(part.lines) and 1 <= part.lines[0] <= part.lines[-1] <= total


_WORDS = st.lists(
    st.text(alphabet="abcdefghij", min_size=1, max_size=6), min_size=1, max_size=6
).map(" ".join)


@given(
    st.lists(
        st.tuples(st.sampled_from(["p", "div", "li", "h1", "h2", "h3", "script", "style"]), _WORDS),
        max_size=12,
    )
)
def test_html_keeps_every_visible_word_once_and_no_script_word(blocks: list[tuple[str, str]]):
    html = "\n".join(
        f"<{tag}>{words.upper() if tag in ('script', 'style') else words}</{tag}>"
        for tag, words in blocks
    )
    parts = html_parts(html)
    body = " ".join(part.text for part in parts).replace("- ", "").split()
    headings = [words for tag, words in blocks if tag.startswith("h")]
    visible = [words for tag, words in blocks if tag in ("p", "div", "li")]
    assert not any(word.isupper() for word in body)
    for words in visible:
        assert words in " ".join(body)
    for words in headings:
        assert any(words in part.heading.split(" > ") or words == part.text for part in parts)
    # Nothing is invented: the body holds the visible words, plus the titles
    # of headings that have no text of their own.
    expected = sorted(" ".join(visible).split())
    extra = sorted(body)
    for word in expected:
        extra.remove(word)
    assert set(extra) <= set(" ".join(headings).split())


# ---------------------------------------------------------------- reStructuredText

RST = """\
==========
Boat house
==========

The boat house keeps six rowing boats.

.. This is a comment that is not indexed.
   Neither is its second line.

Opening
=======

Open from April
to October.

.. note:: Life jackets are required.

.. image:: boats.png
   :alt: Boats on the shore

Fees
----

A boat costs two florins an hour.

.. _fees target: https://example.invalid/fees

----

Repairs
=======

.. code-block:: sh

   varnish --coats 2

Report damage to the warden.
"""


def test_rst_sections_become_heading_paths():
    parts = rst_parts(RST)
    assert [part.heading for part in parts] == [
        "Boat house",
        "Boat house > Opening",
        "Boat house > Opening > Fees",
        "Boat house > Repairs",
    ]


def test_rst_text_is_the_file_text_with_markup_lines_left_out():
    parts = texts(rst_parts(RST))
    assert parts["Boat house"] == "The boat house keeps six rowing boats."
    assert parts["Boat house > Opening"] == (
        "Open from April\nto October.\n\n.. note:: Life jackets are required."
    )
    assert parts["Boat house > Opening > Fees"] == "A boat costs two florins an hour."
    assert parts["Boat house > Repairs"] == (
        "varnish --coats 2\n\nReport damage to the warden."
    )
    everything = "\n".join(parts.values())
    for gone in ("comment", "second line", "boats.png", ":alt:", "example.invalid", "----", "=="):
        assert gone not in everything


def test_rst_lines_are_the_lines_of_the_file():
    lines = RST.split("\n")
    for part in rst_parts(RST):
        assert len(part.lines) == part.text.count("\n") + 1
        assert all(a < b for a, b in zip(part.lines, part.lines[1:]))
        assert "\n\n\n" not in part.text
        for number, shown in zip(part.lines, part.text.split("\n")):
            assert shown in ("", lines[number - 1].strip()) or shown == lines[number - 1].rstrip()


@pytest.mark.parametrize(
    "text",
    [
        "Not a title\n===\n\nThe underline is too short.\n",
        "A paragraph line\nSecond line\n===========\n\nTwo lines cannot be a title.\n",
        "=====  =====\nleft   right\n=====  =====\n",
        "Example::\n\n    literal\n",
    ],
)
def test_rst_lines_that_only_look_like_titles_stay_text(text: str):
    parts = rst_parts(text)
    assert [part.heading for part in parts] == [""]


def test_rst_title_levels_follow_the_order_the_underlines_appear_in():
    text = "A\n-\n\na.\n\nB\n~\n\nb.\n\nC\n-\n\nc.\n\nD\n~\n\nd.\n"
    assert [part.heading for part in rst_parts(text)] == ["A", "A > B", "C", "C > D"]


def test_rst_title_without_text_is_not_lost():
    assert [(part.heading, part.text) for part in rst_parts("Only a title\n============\n")] == [
        ("Only a title", "Only a title")
    ]


def test_rst_headings_agree_with_docutils():
    nodes = pytest.importorskip("docutils.nodes")
    core = pytest.importorskip("docutils.core")
    document = core.publish_doctree(RST, settings_overrides={"report_level": 5})
    expected = [node.astext() for node in document.findall(nodes.title)]
    found: list[str] = []
    for part in rst_parts(RST):
        for name in part.heading.split(" > "):
            if name not in found:
                found.append(name)
    assert found == expected


@given(st.text(alphabet=st.sampled_from(list("ab.:=-~ \n_|[]`*")), max_size=200))
def test_rst_never_raises_and_lines_stay_inside_the_file(text: str):
    total = text.count("\n") + 1
    previous = 0
    for part in rst_parts(text):
        assert part.text.strip()
        assert len(part.lines) == part.text.count("\n") + 1
        assert previous < part.lines[0] and part.lines[-1] <= total
        assert all(a < b for a, b in zip(part.lines, part.lines[1:]))
        previous = part.lines[-1]


_PLAIN = st.text(alphabet="abcdefg ", min_size=1, max_size=30).map(str.strip).filter(bool)


@given(st.lists(_PLAIN, min_size=1, max_size=8))
def test_rst_plain_paragraphs_are_kept_word_for_word(paragraphs: list[str]):
    parts = rst_parts("\n\n".join(paragraphs) + "\n")
    assert [part.heading for part in parts] == [""]
    assert parts[0].text.split() == " ".join(paragraphs).split()


# ---------------------------------------------------------------- JSON Lines


def jsonl(*records: object) -> str:
    return "".join(json.dumps(record) + "\n" for record in records)


def test_each_jsonl_line_is_a_document_with_its_title_and_line():
    text = jsonl(
        {"title": "Tide tables", "text": "High water is at noon."},
        {"title": "Ferry", "text": "The ferry leaves hourly.\nIt takes ten minutes."},
    )
    parts, left_out, ignored = jsonl_parts(text, JsonlFields())
    assert parts == [
        Part("Tide tables", "High water is at noon.", [1]),
        Part("Ferry", "The ferry leaves hourly.\nIt takes ten minutes.", [2, 2]),
    ]
    assert left_out == [] and ignored == []


def test_jsonl_fields_are_chosen_and_may_be_dotted_paths():
    text = jsonl(
        {"name": "Kiosk", "page": {"body": "Sells maps.", "lang": "en"}},
        {"name": "Pier", "page.body": "A literal key with a dot wins."},
    )
    parts, _, _ = jsonl_parts(text, JsonlFields(text=("page.body",), title="name"))
    assert parts == [
        Part("Kiosk", "Sells maps.", [1]),
        Part("Pier", "A literal key with a dot wins.", [2]),
    ]


def test_several_text_fields_are_labelled_paragraphs():
    text = jsonl({"title": "Atlas", "author": "Ines Okoro", "price": 12.5, "tags": ["maps", "sea"],
                  "in_stock": True, "gone": None})
    fields = JsonlFields(text=("author", "price", "tags", "in_stock", "gone", "absent"))
    parts, left_out, ignored = jsonl_parts(text, fields)
    assert parts == [
        Part(
            "Atlas",
            "author: Ines Okoro\n\nprice: 12.5\n\ntags: maps\nsea\n\nin_stock: true",
            [1] * 8,
        )
    ]
    assert left_out == [] and ignored == []


def test_jsonl_lines_that_are_not_objects_are_left_out_and_reported():
    text = '{"text": "good"}\n\nnot json\n[1, 2]\n{"text": "also good"}\n{"text": \n'
    parts, left_out, ignored = jsonl_parts(text, JsonlFields())
    assert [(part.text, part.lines) for part in parts] == [("good", [1]), ("also good", [5])]
    assert left_out == ["3 of 5 lines are not JSON objects and were left out (lines 3, 4, 6)"]
    assert ignored == []


def test_many_bad_jsonl_lines_are_summarised():
    text = '{"text": "good"}\n' + "oops\n" * 9
    _, left_out, _ = jsonl_parts(text, JsonlFields())
    assert left_out == [
        "9 of 10 lines are not JSON objects and were left out (lines 2, 3, 4, 5, 6 and 4 more)"
    ]


def test_jsonl_objects_without_text_are_empty_documents_with_a_note():
    text = jsonl({"text": "kept"}, {"title": "no text"}, {"text": "   "}, {"text": {"a": 1}})
    parts, left_out, ignored = jsonl_parts(text, JsonlFields())
    assert [part.text for part in parts] == ["kept"]
    assert left_out == []
    assert ignored == ["3 of 4 lines have no text in the field 'text'"]


def test_a_jsonl_file_with_other_fields_is_not_a_document_file():
    text = jsonl({"question": "Where?", "sources": ["a.md"]}, {"question": "When?"})
    parts, left_out, ignored = jsonl_parts(text, JsonlFields())
    assert parts == [] and left_out == []
    assert ignored == [
        "none of its 2 lines has text in the field 'text'; "
        "name the fields to index with --jsonl-text-field"
    ]
    assert jsonl_parts("", JsonlFields()) == ([], [], [])
    assert jsonl_parts("\n\n", JsonlFields()) == ([], [], [])


def test_jsonl_field_names_must_not_be_empty():
    with pytest.raises(ValueError, match="--jsonl-text-field"):
        JsonlFields(text=())
    with pytest.raises(ValueError, match="--jsonl-text-field"):
        JsonlFields(text=("ok", ""))
    assert JsonlFields(title="").title == ""


@given(st.lists(st.text(max_size=40), max_size=8), st.text(max_size=60))
def test_jsonl_never_raises_on_any_lines(lines: list[str], tail: str):
    text = "\n".join([*lines, tail]).replace("\r", " ")
    parts, left_out, ignored = jsonl_parts(text, JsonlFields())
    total = text.count("\n") + 1
    for part in parts:
        assert part.text.strip() and 1 <= part.lines[0] <= total
        assert len(part.lines) == part.text.count("\n") + 1


_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=20),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=5), inner, max_size=3),
    max_leaves=8,
)


@given(st.lists(st.dictionaries(st.sampled_from(["text", "title", "other"]), _VALUES), max_size=6))
def test_jsonl_round_trip_gives_one_document_per_line_with_text(records: list[dict[str, object]]):
    parts, left_out, _ = jsonl_parts(jsonl(*records), JsonlFields())
    assert left_out == []
    assert len(parts) <= len(records)
    for part in parts:
        record = records[part.lines[0] - 1]
        value = record["text"]
        if isinstance(value, str):
            assert part.text == value.replace("\r\n", "\n").replace("\r", "\n").strip()
    strings = [r for r in records if isinstance(r.get("text"), str) and r["text"].strip()]
    assert len(parts) >= len(strings)


# ---------------------------------------------------------------- chunks


def test_txt_and_md_documents_are_chunked_exactly_as_before():
    text = "# Title\n\nOne sentence here. Another one there.\n\n## Sub\n\nMore words.\n"
    for source in ("a.md", "a.txt", "A.MD"):
        document = load_document(text, source)
        assert document.chunks(chunk_size=5, overlap=1) == chunk_text(
            text, source, chunk_size=5, overlap=1
        )
        assert document.left_out == [] and document.ignored == []


def test_html_chunks_cite_file_lines_and_never_cross_a_heading():
    chunks = load_document(PAGE, "site/museum.html").chunks(chunk_size=6, overlap=0)
    assert [chunk.id for chunk in chunks] == [f"site/museum.html#{n}" for n in range(len(chunks))]
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    visiting = [chunk for chunk in chunks if chunk.heading == "Visiting"]
    assert [(chunk.text, chunk.citation) for chunk in visiting] == [
        ("Doors open at ten\nand close", "site/museum.html:11-12"),
        ("at five.", "site/museum.html:12"),
    ]
    assert all(chunk.code_lines == () for chunk in chunks)
    assert {chunk.heading for chunk in chunks} == {
        "Harbour museum", "Visiting", "Visiting > Tickets & prices", "Visiting > Café", "Archive",
    }


def test_jsonl_chunks_never_mix_two_records():
    text = jsonl(*({"title": f"Item {n}", "text": f"Record {n} says hello."} for n in range(5)))
    chunks = load_document(text, "items.jsonl").chunks(chunk_size=50, overlap=10)
    assert [(chunk.heading, chunk.citation) for chunk in chunks] == [
        (f"Item {n}", f"items.jsonl:{n + 1}") for n in range(5)
    ]


def test_chunks_of_every_format_survive_the_index_file(tmp_path: Path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "page.html").write_text(PAGE, encoding="utf-8")
    (root / "boat.rst").write_text(RST, encoding="utf-8")
    (root / "items.jsonl").write_text(
        jsonl({"title": "Tide tables", "text": "High water is at noon.\nLow water at six."}),
        encoding="utf-8",
    )
    index = build_index(root, chunk_size=8, overlap=2)
    path = tmp_path / "index.json"
    index.save(path)
    loaded = DocIndex.load(path)
    assert loaded.chunks == index.chunks
    assert loaded.sources == ["boat.rst", "items.jsonl", "page.html"]


# ---------------------------------------------------------------- index and CLI


@pytest.fixture
def mixed(tmp_path: Path) -> Path:
    root = tmp_path / "docs"
    (root / "site").mkdir(parents=True)
    (root / "site" / "museum.html").write_text(PAGE, encoding="utf-8")
    (root / "site" / "old.HTM").write_text("<p>The lighthouse lamp is lit at dusk.</p>", "utf-8")
    (root / "boat.rst").write_text(RST, encoding="utf-8")
    (root / "notes.md").write_text("# Notes\n\nThe quay floods in spring.\n", encoding="utf-8")
    (root / "items.jsonl").write_text(
        jsonl(
            {"title": "Tide tables", "text": "High water is at noon.", "summary": "Tides today."},
            {"title": "Ferry", "text": "The ferry leaves hourly.", "summary": "Crossing times."},
        ),
        encoding="utf-8",
        newline="\n",
    )
    return root


def test_the_new_extensions_are_supported():
    assert SUPPORTED_EXTENSIONS == (".txt", ".md", ".html", ".htm", ".rst", ".jsonl")


def test_index_reads_all_formats(mixed: Path):
    index = build_index(mixed)
    assert index.sources == ["boat.rst", "items.jsonl", "notes.md", "site/museum.html", "site/old.HTM"]
    hit = index.search("florins children", top_k=1)[0]
    assert hit.chunk.source == "site/museum.html"
    assert hit.chunk.heading == "Visiting > Tickets & prices"
    assert index.search("ferry", top_k=1)[0].chunk.citation == "items.jsonl:2"
    assert index.search("varnish", top_k=1)[0].chunk.heading == "Boat house > Repairs"
    assert index.search("lighthouse", top_k=1)[0].chunk.source == "site/old.HTM"
    assert index.search("tracking secret teal") == []


def test_a_heading_finds_the_text_below_it(mixed: Path):
    hit = build_index(mixed).search("archive", top_k=1)[0]
    assert hit.chunk.text == "The archive holds ship drawings."


def test_unchanged_files_of_every_format_are_reused(mixed: Path):
    first = update_index(mixed).index
    second = update_index(mixed, first)
    assert second.added == [] and second.changed == []
    assert len(second.unchanged) == 5
    assert second.index.chunks == first.chunks
    assert second.index.bm25.to_dict() == first.bm25.to_dict()
    (mixed / "site" / "museum.html").write_text(PAGE.replace("six", "seven"), encoding="utf-8")
    third = update_index(mixed, first)
    assert third.changed == ["site/museum.html"]
    assert third.index.to_dict()["chunks"] == build_index(mixed).to_dict()["chunks"]
    assert index_status(first, mixed).changed == ["site/museum.html"]


def test_other_jsonl_fields_chunk_the_jsonl_files_again(mixed: Path):
    first = update_index(mixed).index
    assert first.jsonl_fields == JsonlFields()
    fields = JsonlFields(text=("summary",), title="")
    second = update_index(mixed, first, jsonl_fields=fields)
    assert second.changed == [] and len(second.unchanged) == 5
    items = [chunk for chunk in second.index.chunks if chunk.source == "items.jsonl"]
    assert [(chunk.heading, chunk.text) for chunk in items] == [
        ("", "Tides today."), ("", "Crossing times."),
    ]
    assert second.index.to_dict() == {
        **update_index(mixed, jsonl_fields=fields).index.to_dict(),
        "built_at": second.index.built_at,
    }
    assert second.index.jsonl_fields == fields


def test_the_jsonl_fields_are_stored_in_the_index_file(mixed: Path, tmp_path: Path):
    fields = JsonlFields(text=("summary", "text"), title="title")
    index = build_index(mixed, jsonl_fields=fields)
    path = tmp_path / "index.json"
    index.save(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["jsonl_text_fields"] == ["summary", "text"]
    assert data["jsonl_title_field"] == "title"
    assert DocIndex.load(path).jsonl_fields == fields
    del data["jsonl_text_fields"], data["jsonl_title_field"]
    assert DocIndex.from_dict(data).jsonl_fields == JsonlFields()


@pytest.mark.parametrize("bad", [[], "text", [""], [1]])
def test_bad_jsonl_fields_in_an_index_file_are_a_format_error(mixed: Path, bad: object):
    from docuquery.index import IndexFormatError

    data = build_index(mixed).to_dict()
    data["jsonl_text_fields"] = bad
    with pytest.raises(IndexFormatError):
        DocIndex.from_dict(data)


def test_cli_indexes_and_searches_every_format(mixed: Path, tmp_path: Path, capsys):
    path = tmp_path / "index.json"
    assert main(["index", str(mixed), "--index", str(path)]) == 0
    assert "Indexed 5 files" in capsys.readouterr().out
    assert main(["search", "children", "--index", str(path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["source"] == "site/museum.html"
    assert result["heading"] == "Visiting > Tickets & prices"
    assert result["citation"] == "site/museum.html:15-16"
    assert main(["ask", "When does the ferry leave?", "--index", str(path)]) == 0
    out = capsys.readouterr().out
    assert "The ferry leaves hourly." in out and "items.jsonl:2" in out
    assert main(["status", str(mixed), "--index", str(path)]) == 0


def test_cli_jsonl_field_options(mixed: Path, tmp_path: Path, capsys):
    path = tmp_path / "index.json"
    argv = ["index", str(mixed), "--index", str(path), "--jsonl-text-field", "summary",
            "--jsonl-text-field", "title", "--jsonl-title-field", "title", "--json"]
    assert main(argv) == 0
    capsys.readouterr()
    assert main(["search", "crossing", "--index", str(path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["text"] == "summary: Crossing times.\n\ntitle: Ferry"
    assert result["heading"] == "Ferry"
    # The stored fields are kept: a run without the options gives the same index.
    assert main(["index", str(mixed), "--index", str(path)]) == 0
    capsys.readouterr()
    assert main(["search", "crossing", "--index", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == [result]


def test_cli_rejects_an_empty_field_name(mixed: Path, tmp_path: Path, capsys):
    path = tmp_path / "index.json"
    assert main(["index", str(mixed), "--index", str(path), "--jsonl-text-field", ""]) == 2
    assert "--jsonl-text-field" in capsys.readouterr().err
    assert not path.exists()


def test_cli_reports_bad_jsonl_lines_with_exit_code_3_every_time(mixed: Path, tmp_path: Path, capsys):
    with open(mixed / "items.jsonl", "a", encoding="utf-8", newline="\n") as handle:
        handle.write("{broken\n")
    path = tmp_path / "index.json"
    for _ in range(2):  # the second run reuses the file and must say the same
        assert main(["index", str(mixed), "--index", str(path), "--json"]) == 3
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["partial"] is True
        assert payload["skipped"] == [
            {
                "file": "items.jsonl",
                "reason": "1 of 3 lines is not a JSON object and was left out (line 3)",
            }
        ]
        assert "warning: skipped items.jsonl: 1 of 3 lines" in captured.err
    assert DocIndex.load(path).search("ferry", top_k=1)[0].chunk.citation == "items.jsonl:2"


def test_cli_notes_a_jsonl_file_without_the_text_field_and_exits_0(mixed: Path, tmp_path: Path, capsys):
    (mixed / "questions.jsonl").write_text(jsonl({"question": "Where?"}), encoding="utf-8")
    path = tmp_path / "index.json"
    for _ in range(2):
        assert main(["index", str(mixed), "--index", str(path)]) == 0
        err = capsys.readouterr().err
        assert "warning: questions.jsonl: none of its 1 lines has text in the field 'text'" in err
        assert "--jsonl-text-field" in err
    index = DocIndex.load(path)
    assert "questions.jsonl" in index.files and "questions.jsonl" not in index.sources


def test_cli_says_which_extensions_it_looked_for(tmp_path: Path, capsys):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "data.jsonl").write_text(jsonl({"body": "x"}), encoding="utf-8")
    assert main(["index", str(root), "--index", str(tmp_path / "i.json")]) == 1
    err = capsys.readouterr().err
    assert "no .txt or .md content found" in err and ".html" in err and ".jsonl" in err
    assert "--jsonl-text-field" in err


def test_index_path_may_not_be_a_new_document_extension(mixed: Path, capsys):
    assert main(["index", str(mixed), "--index", str(mixed / "index.jsonl")]) == 2
    assert "document path" in capsys.readouterr().err


def test_python_api_takes_the_jsonl_fields(mixed: Path, tmp_path: Path):
    path = tmp_path / "index.json"
    payload = index_documents(
        mixed, path, jsonl_text_fields=("summary",), jsonl_title_field="title"
    )
    assert payload["files"] == 5
    found = search_documents(path, "tides today")
    assert found["results"][0]["text"] == "Tides today."
    assert found["results"][0]["heading"] == "Tide tables"
    with pytest.raises(ValueError, match="--jsonl-text-field"):
        index_documents(mixed, path, jsonl_text_fields=())


def test_a_scrapekit_style_file_needs_no_adapter(tmp_path: Path, capsys):
    """The showcase wrote one Markdown file per scraped item; now the items file is enough."""
    root = tmp_path / "scrape"
    root.mkdir()
    (root / "items.jsonl").write_text(
        jsonl(
            {"title": "The Salt Road", "author": "Mira Tannen", "price": 14.5, "sku": "B-1001",
             "url": "http://127.0.0.1:8000/books/1"},
            {"title": "Harbour Lights", "author": "Odo Fenwick", "price": 9.0, "sku": "B-1002",
             "url": "http://127.0.0.1:8000/books/2"},
        ),
        encoding="utf-8",
    )
    path = tmp_path / "index.json"
    argv = ["index", str(root), "--index", str(path)]
    for field in ("author", "price", "sku"):
        argv += ["--jsonl-text-field", field]
    assert main(argv) == 0
    capsys.readouterr()
    assert main(["search", "Fenwick", "--index", str(path), "--json"]) == 0
    (result,) = json.loads(capsys.readouterr().out)["results"]
    assert result["heading"] == "Harbour Lights" and result["citation"] == "items.jsonl:2"
    assert result["text"] == "author: Odo Fenwick\n\nprice: 9.0\n\nsku: B-1002"
    assert main(["search", "salt road", "--index", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["citation"] == "items.jsonl:1"


def test_cli_can_switch_the_title_off(mixed: Path, tmp_path: Path, capsys):
    path = tmp_path / "index.json"
    assert main(["index", str(mixed), "--index", str(path), "--jsonl-title-field", ""]) == 0
    capsys.readouterr()
    assert main(["search", "ferry", "--index", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["heading"] == ""


def test_a_long_jsonl_record_is_split_and_every_chunk_cites_its_line():
    sentences = " ".join(f"Sentence number {n} is here." for n in range(30))
    text = jsonl({"title": "Short", "text": "Brief."}, {"title": "Long", "text": sentences})
    chunks = load_document(text, "items.jsonl").chunks(chunk_size=20, overlap=5)
    long = [chunk for chunk in chunks if chunk.heading == "Long"]
    assert len(long) > 5 and {chunk.citation for chunk in long} == {"items.jsonl:2"}
    assert all(len(chunk.text.split()) <= 20 for chunk in chunks)


# ---------------------------------------------------------------- the feature page


def test_the_feature_page_shows_what_the_program_prints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import shutil

    from test_docs import ROOT, console_steps, normalise, read_page, run_step

    shutil.copytree(ROOT / "examples", tmp_path / "examples")
    monkeypatch.chdir(tmp_path)
    steps = console_steps(read_page("docs/features/formats.md"))
    assert len(steps) >= 9
    for command, shown in steps:
        assert normalise(run_step(command)) == normalise(shown), command


def test_the_example_files_are_what_the_feature_page_says():
    from test_docs import ROOT

    folder = ROOT / "examples" / "formats"
    assert sorted(path.name for path in folder.iterdir()) == [
        "boats.rst", "catalogue.jsonl", "visit.html",
    ]
    index = build_index(folder, jsonl_fields=JsonlFields(text=("summary",)))
    assert "do not index this" not in json.dumps(index.to_dict())
    assert {chunk.heading for chunk in index.chunks if chunk.source == "visit.html"} == {
        "Lantern Quay Museum", "Visiting", "Visiting > Tickets", "Visiting > Getting here",
        "Collection",
    }


# ---------------------------------------------------------------- smaller cases


def test_tags_inside_a_heading_do_not_end_it():
    parts = html_parts("<h1>Fees <small>per hour</small><br>in florins</h1><p>Two.</p>")
    assert parts == [Part("Fees per hour in florins", "Two.", [1])]


def test_a_title_that_is_never_closed_ends_at_the_first_block():
    """Python versions differ in how they read an unclosed <title>, so feed the events."""
    from docuquery.formats import _HTMLReader

    reader = _HTMLReader()
    reader.handle_starttag("title", [])
    reader.handle_data("Open")
    reader.handle_starttag("b", [])
    reader.handle_data(" title")
    reader.handle_starttag("p", [])
    reader.handle_data("Body text.")
    assert reader.finish() == [Part("Open title", "Body text.", [1])]


def test_rst_footnotes_stay_and_machine_blocks_go():
    text = (
        "See the note [1]_ and |when|.\n\n"
        ".. [1] The note itself.\n\n"
        ".. |when| replace:: in spring\n\n"
        ".. toctree::\n   :maxdepth: 2\n\n   intro\n   usage\n\n"
        ".. raw:: html\n\n   <hr>\n\n"
        "..\n   An empty comment marker hides this.\n\n"
        ".. warning::\n   Deep water.\n\n"
        "Last line.\n"
    )
    (part,) = rst_parts(text)
    assert part.text == (
        "See the note [1]_ and |when|.\n\n.. [1] The note itself.\n\n"
        "   Deep water.\n\nLast line."
    )
    assert part.lines == [1, 2, 3, 4, 21, 22, 23]


def test_the_jsonl_title_field_must_be_a_string():
    with pytest.raises(ValueError, match="--jsonl-title-field"):
        JsonlFields(title=None)  # type: ignore[arg-type]


# ------------------------------------------- the fields are kept by an update


@pytest.fixture
def records(tmp_path, monkeypatch):
    """A folder with records whose text is in ``summary``, indexed that way."""
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "docs"
    folder.mkdir()
    rows = [
        {"summary": "Knots for beginners.", "text": "", "name": "Ropes"},
        {"summary": "Lighthouse keepers at work.", "text": "", "name": "Lamps"},
    ]
    (folder / "books.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), "utf-8")
    (folder / "note.txt").write_text("A plain note.\n", "utf-8")
    assert main(["index", "docs", "--jsonl-text-field", "summary", "--jsonl-title-field", "name"]) == 0
    return folder


def stored(path=Path(".docuquery/index.json")):
    index = DocIndex.load(path)
    return index.jsonl_fields, [chunk.heading for chunk in index.chunks if chunk.source == "books.jsonl"]


KEPT = (JsonlFields(("summary",), "name"), ["Ropes", "Lamps"])


def test_the_update_that_status_advises_keeps_the_records(records, capsys):
    (records / "note.txt").write_text("Another note.\n", "utf-8")
    capsys.readouterr()
    assert main(["status"]) == 1
    advice = capsys.readouterr().out.split("Run 'docuquery ")[1].split("'")[0]
    assert advice == "index docs"
    assert main(advice.split()) == 0
    captured = capsys.readouterr()
    assert "JSON Lines fields, as in the existing index: text summary; title name.\n" in captured.out
    assert captured.err == ""
    assert stored() == KEPT


@pytest.mark.parametrize("options", [["--rebuild"], ["--chunk-size", "50", "--overlap", "5"]])
def test_the_fields_are_kept_when_every_file_is_chunked_again(records, options):
    assert main(["index", "docs", *options]) == 0
    assert stored() == KEPT


def test_a_field_that_is_given_replaces_only_that_one(records, capsys):
    assert main(["index", "docs", "--jsonl-title-field", ""]) == 0
    assert "text summary; title (none)." in capsys.readouterr().out
    assert stored() == (JsonlFields(("summary",), ""), ["", ""])
    assert main(["index", "docs", "--jsonl-text-field", "name"]) == 0
    assert stored()[0] == JsonlFields(("name",), "")
    capsys.readouterr()
    assert main(["index", "docs", "--jsonl-text-field", "text", "--jsonl-title-field", "title"]) == 0
    assert "as in the existing index" not in capsys.readouterr().out
    assert stored() == (JsonlFields(), [])


def test_with_json_the_note_about_the_fields_goes_to_stderr(records, capsys):
    capsys.readouterr()
    assert main(["index", "docs", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["chunks"] == 3
    assert captured.err == "JSON Lines fields, as in the existing index: text summary; title name.\n"


def test_an_index_that_cannot_be_read_has_no_fields_to_keep(records):
    path = Path(".docuquery/index.json")
    data = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**data, "bm25": None}), "utf-8")
    assert main(["index", "docs", "--rebuild"]) == 0
    assert stored() == (JsonlFields(), [])


def test_the_fields_survive_a_new_index_format(records, capsys):
    path = Path(".docuquery/index.json")
    old = json.dumps({**json.loads(path.read_text("utf-8")), "format_version": 4})
    for argv in (["index", "docs"], ["index", "docs", "--rebuild"]):
        path.write_text(old, "utf-8")
        assert main(argv) == 0
        assert stored() == KEPT
    path.write_text(old, "utf-8")
    capsys.readouterr()
    assert main(["index", "docs"]) == 0
    out = capsys.readouterr().out
    assert "Existing index cannot be reused: unsupported index format 4" in out
    assert "JSON Lines fields, as in the existing index: text summary; title name." in out
    path.write_text(old, "utf-8")
    index_documents("docs", path)
    assert stored() == KEPT


def test_index_documents_keeps_the_fields_too(records):
    path = Path(".docuquery/index.json")
    for rebuild in (False, True):
        index_documents("docs", path, rebuild=rebuild)
        assert stored() == KEPT
    index_documents("docs", path, jsonl_title_field="")
    assert stored() == (JsonlFields(("summary",), ""), ["", ""])
    index_documents("docs", "new.json")
    assert stored(Path("new.json")) == (JsonlFields(), [])


def test_update_index_uses_the_fields_of_the_previous_index(records):
    previous = DocIndex.load(Path(".docuquery/index.json"))
    assert update_index(records, previous).index.jsonl_fields == KEPT[0]
    assert update_index(records, previous, chunk_size=50, overlap=5).index.jsonl_fields == KEPT[0]


def test_status_names_an_index_that_is_not_in_the_default_place(records, capsys):
    assert main(["index", "docs", "--index", "mine.json", "--jsonl-text-field", "summary"]) == 0
    (records / "note.txt").write_text("Another note.\n", "utf-8")
    capsys.readouterr()
    assert main(["status", "--index", "mine.json"]) == 1
    assert "Run 'docuquery index docs --index mine.json' to update it." in capsys.readouterr().out
    assert main(["index", "docs", "--index", "mine.json"]) == 0
    assert main(["status", "--index", "mine.json"]) == 0
