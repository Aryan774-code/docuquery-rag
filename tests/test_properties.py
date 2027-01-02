"""Property-based tests for the pure parts: terms, chunks, the index file and BM25."""

from __future__ import annotations

import json
import math
import re
import tempfile
import unicodedata
from pathlib import Path

from hypothesis import assume, given
from hypothesis import strategies as st

from docuquery.bm25 import BM25Index
from docuquery.chunking import Chunk, chunk_text
from docuquery.cli import escape_control
from docuquery.evaluate import EvalFormatError, load_cases
from docuquery.index import DocIndex, IndexFormatError, build_index, update_index
from docuquery.llm import ExtractiveClient
from docuquery.qa import ask
from docuquery.text import _fence_states, split_sentences, stem, tokenize

# --- terms ------------------------------------------------------------------------

_ENDINGS = ("s", "es", "ies", "ie", "y", "uses", "use", "us", "ches", "che", "xes", "ss", "is")
plural_like = st.builds(
    lambda head, endings: head + "".join(endings),
    st.text(alphabet="abcehistuxy", max_size=6),
    st.lists(st.sampled_from(_ENDINGS), max_size=3),
)


@given(st.one_of(st.text(), plural_like))
def test_stem_never_raises_and_is_idempotent(token: str):
    once = stem(token)
    assert isinstance(once, str)
    assert stem(once) == once
    assert len(once) <= len(token) + 2


@given(st.text())
def test_tokenize_never_raises_and_gives_clean_terms(text: str):
    terms = tokenize(text, keep_stopwords=True)
    assert all(term and not any(char.isspace() for char in term) for term in terms)
    kept = tokenize(text)
    assert len(kept) <= len(terms)
    # Dropping stopwords only removes terms; it never reorders or changes them.
    remaining = iter(terms)
    assert all(term in remaining for term in kept)


@given(st.text())
def test_tokenizing_the_terms_again_changes_nothing(text: str):
    terms = tokenize(text, keep_stopwords=True)
    assert tokenize(" ".join(terms), keep_stopwords=True) == terms


@given(st.text())
def test_composed_and_decomposed_text_give_the_same_terms(text: str):
    composed = tokenize(unicodedata.normalize("NFC", text), keep_stopwords=True)
    decomposed = tokenize(unicodedata.normalize("NFD", text), keep_stopwords=True)
    assert composed == decomposed


@given(st.text(), st.booleans())
def test_split_sentences_never_raises_and_gives_clean_sentences(text: str, code_fences: bool):
    for sentence in split_sentences(text, code_fences=code_fences):
        assert sentence == sentence.strip() and sentence
        assert "\n" not in sentence and "  " not in sentence


@given(st.text(), st.booleans())
def test_escape_control_removes_every_control_character_and_is_idempotent(
    text: str, single_line: bool
):
    escaped = escape_control(text, single_line=single_line)
    assert not re.search("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", escaped)
    if single_line:
        assert "\n" not in escaped and "\u2028" not in escaped
    assert escape_control(escaped, single_line=single_line) == escaped


# --- chunks -----------------------------------------------------------------------

_MARKERS = ("#", "##", "###", "```", "```py", "~~~", "~~~~", "---", "===", "-", "1.", ">", "|")
_ENDS = ("", "", "", ".", "!", "?", "...", ":")


@st.composite
def documents(draw: st.DrawFn) -> str:
    """A document whose ordinary words are all different, mixed with Markdown markers."""
    counter = 0
    lines: list[str] = []
    for _ in range(draw(st.integers(0, 25))):
        parts: list[str] = []
        if draw(st.integers(0, 3)) == 0:
            parts.append(draw(st.sampled_from(_MARKERS)))
        for _ in range(draw(st.integers(0, 9))):
            if draw(st.integers(0, 14)) == 0:
                parts.append(draw(st.sampled_from(_MARKERS)))
            else:
                parts.append(f"w{counter:04d}{draw(st.sampled_from(_ENDS))}")
                counter += 1
        indent = draw(st.sampled_from(("", "", "", " ", "    ", "\t")))
        lines.append(indent + draw(st.sampled_from((" ", " ", "  ", "\t"))).join(parts))
    return "\n".join(lines) + draw(st.sampled_from(("", "\n", "\n\n")))


chunk_settings = st.integers(1, 40).flatmap(
    lambda size: st.tuples(st.just(size), st.integers(0, size - 1))
)
sources = st.sampled_from(("notes.md", "notes.txt", "NOTES.MD"))
_UNIQUE_WORD_RE = re.compile(r"w\d{4}")


@given(documents(), sources, chunk_settings)
def test_every_word_lands_in_a_chunk_and_no_chunk_is_too_long(
    text: str, source: str, settings: tuple[int, int]
):
    chunk_size, overlap = settings
    chunks = chunk_text(text, source, chunk_size=chunk_size, overlap=overlap)
    words = text.split()
    assert bool(chunks) == bool(words)
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert len({chunk.id for chunk in chunks}) == len(chunks)

    # Walk through the document's words: every chunk has to continue where the
    # ones before it stopped, or earlier (the overlap), and reach further.
    covered = 0
    for chunk in chunks:
        own = chunk.text.split()
        assert 1 <= len(own) <= chunk_size
        reach = max(
            (
                start + len(own)
                for start in range(max(0, covered - len(own) + 1), covered + 1)
                if words[start : start + len(own)] == own
            ),
            default=None,
        )
        assert reach is not None, f"chunk {chunk.id} does not continue the chunks before it"
        covered = reach
    assert covered == len(words)


@given(documents(), sources, chunk_settings)
def test_chunk_text_and_line_numbers_point_at_the_source(
    text: str, source: str, settings: tuple[int, int]
):
    lines = text.split("\n")
    for chunk in chunk_text(text, source, chunk_size=settings[0], overlap=settings[1]):
        assert chunk.text == chunk.text.strip()
        assert 1 <= chunk.start_line <= chunk.end_line <= len(lines)
        assert chunk.end_line - chunk.start_line == chunk.text.count("\n")
        cited = "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
        assert chunk.text in cited
        # The slow way: find a word that occurs once and count the line breaks before it.
        unique = _UNIQUE_WORD_RE.search(chunk.text)
        if unique:
            offset = text.index(unique[0]) - unique.start()
            assert text[offset : offset + len(chunk.text)] == chunk.text
            assert chunk.start_line == text.count("\n", 0, offset) + 1


@given(documents(), chunk_settings)
def test_code_lines_agree_with_a_scan_of_the_whole_document(text: str, settings: tuple[int, int]):
    assume(not text.startswith("---"))  # front matter is code for chunks, not for the scan
    in_code = _fence_states(text.split("\n"))
    for chunk in chunk_text(text, "notes.md", chunk_size=settings[0], overlap=settings[1]):
        assert chunk.code_lines is not None
        marked = {
            chunk.start_line - 1 + number
            for first, last in chunk.code_lines
            for number in range(first, last + 1)
        }
        expected = {
            number for number in range(chunk.start_line - 1, chunk.end_line) if in_code[number]
        }
        assert marked == expected
        assert Chunk.from_dict(json.loads(json.dumps(chunk.to_dict()))) == chunk


@given(st.text(), sources, chunk_settings)
def test_chunking_any_text_never_raises(text: str, source: str, settings: tuple[int, int]):
    chunks = chunk_text(text, source, chunk_size=settings[0], overlap=settings[1])
    assert sum(len(chunk.text.split()) for chunk in chunks) >= len(text.split())
    for chunk in chunks:
        assert Chunk.from_dict(json.loads(json.dumps(chunk.to_dict()))) == chunk


# --- the index file ---------------------------------------------------------------

file_names = st.sampled_from(("a.md", "b.txt", "sub/c.md", "sub/deep/d.txt", "Ünï cödé.md"))
folders = st.dictionaries(file_names, st.one_of(documents(), st.text(max_size=200)), max_size=4)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))


@given(folders, chunk_settings, st.text(max_size=30))
def test_an_index_survives_saving_and_loading(
    files: dict[str, str], settings: tuple[int, int], query: str
):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "docs"
        root.mkdir()
        _write(root, files)
        index = build_index(root, chunk_size=settings[0], overlap=settings[1])
        path = Path(folder) / "out" / "index.json"
        index.save(path)
        loaded = DocIndex.load(path)
    assert loaded.to_dict() == index.to_dict()
    assert loaded.chunks == index.chunks
    assert loaded.search(query) == index.search(query)
    assert DocIndex.from_dict(json.loads(json.dumps(index.to_dict()))).to_dict() == index.to_dict()


@given(folders, folders, chunk_settings)
def test_an_incremental_update_equals_a_full_build(
    before: dict[str, str], after: dict[str, str], settings: tuple[int, int]
):
    chunk_size, overlap = settings
    with tempfile.TemporaryDirectory() as folder:
        old_root, new_root = Path(folder) / "old", Path(folder) / "new"
        old_root.mkdir()
        new_root.mkdir()
        _write(old_root, before)
        _write(new_root, after)
        previous = build_index(old_root, chunk_size=chunk_size, overlap=overlap)
        update = update_index(new_root, previous, chunk_size=chunk_size, overlap=overlap)
        full = build_index(new_root, chunk_size=chunk_size, overlap=overlap)
    updated, expected = update.index.to_dict(), full.to_dict()
    for data in (updated, expected):
        del data["built_at"]
    assert updated == expected
    names = [*update.added, *update.changed, *update.unchanged]
    assert sorted(names) == sorted(after) and len(set(names)) == len(names)
    assert sorted(update.removed) == sorted(set(before) - set(after))


json_values = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(), st.floats(), st.text(max_size=8)),
    lambda children: st.one_of(
        st.lists(children, max_size=3), st.dictionaries(st.text(max_size=8), children, max_size=3)
    ),
    max_leaves=6,
)


def _paths(value: object, prefix: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    found = [prefix]
    if isinstance(value, dict):
        for key, item in value.items():
            found.extend(_paths(item, (*prefix, key)))
    elif isinstance(value, list):
        for number, item in enumerate(value):
            found.extend(_paths(item, (*prefix, number)))
    return found


_VALID_INDEX = None


def _valid_index() -> dict[str, object]:
    global _VALID_INDEX
    if _VALID_INDEX is None:
        with tempfile.TemporaryDirectory() as folder:
            _write(Path(folder), {"a.md": "# Title\n\nOne two three.\n\n```\ncode\n```\n", "b.txt": "x y"})
            _VALID_INDEX = build_index(Path(folder), chunk_size=4, overlap=1).to_dict()
    return json.loads(json.dumps(_VALID_INDEX))


@given(st.data())
def test_a_damaged_index_is_refused_with_the_documented_error(data: st.DataObject):
    damaged = _valid_index()
    for _ in range(data.draw(st.integers(1, 3))):
        path = data.draw(st.sampled_from(_paths(damaged)))
        replacement = data.draw(json_values)
        if not path:
            damaged = replacement
            break
        target = damaged
        for key in path[:-1]:
            target = target[key]  # type: ignore[index]
        if data.draw(st.booleans()) and isinstance(target, dict):
            del target[path[-1]]
        else:
            target[path[-1]] = replacement  # type: ignore[index]
    try:
        index = DocIndex.from_dict(damaged)  # type: ignore[arg-type]
    except IndexFormatError:
        return
    # Whatever is accepted can be searched and written back without an error.
    for hit in index.search("one two three code title x y", top_k=10):
        assert math.isfinite(hit.score) and hit.score >= 0
    json.dumps(index.to_dict())


_TABLES_AND_LISTS = {
    "a.md": "| One | Two |\n|---|---|\n| three | x |\n| title | y |\n\n1. One two\n2. three code\n",
    "b.html": "<table><tr><th>One<th>Two</tr><tr><td>three<td>x</tr><tr><td>title<td>y</tr></table>",
}
_CONTEXT = ("item_lines", "table_columns", "table_cell", "html_rows")


@given(st.data())
def test_damaged_context_of_a_chunk_is_refused_or_can_be_answered_from(data: st.DataObject):
    with tempfile.TemporaryDirectory() as folder:
        _write(Path(folder), _TABLES_AND_LISTS)
        damaged = json.loads(json.dumps(build_index(Path(folder), 6, 1).to_dict()))
    chunk = data.draw(st.sampled_from(damaged["chunks"]))
    name = data.draw(st.sampled_from(_CONTEXT))
    *parents, last = (name, *data.draw(st.sampled_from(_paths(chunk[name]))))
    target = chunk
    for key in parents:
        target = target[key]
    target[last] = data.draw(st.one_of(json_values, st.integers(-1, 4)))
    try:
        index = DocIndex.from_dict(damaged)
    except IndexFormatError:
        return
    assert ask(index, "one two three code title x y", ExtractiveClient()).text
    json.dumps(index.to_dict())


@given(st.one_of(st.text(), st.lists(json_values, max_size=4).map(
    lambda items: "\n".join(json.dumps(item) for item in items)
)))
def test_a_question_file_gives_cases_or_the_documented_error(content: str):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "qa.jsonl"
        path.write_bytes(content.encode("utf-8", errors="surrogatepass"))
        try:
            cases = load_cases(path)
        except EvalFormatError as exc:
            assert "qa.jsonl" in str(exc)
            return
    assert cases and all(case.question.strip() for case in cases)


# --- BM25 -------------------------------------------------------------------------

terms = st.sampled_from(("a", "b", "c", "d", "e"))
corpora = st.lists(st.lists(terms, max_size=12), max_size=8)


@given(
    corpora,
    st.lists(st.one_of(terms, st.just("z")), max_size=6),
    st.floats(0, 1.7976931348623157e308),
    st.floats(0, 1),
)
def test_bm25_scores_are_finite_and_not_negative(
    corpus: list[list[str]], query: list[str], k1: float, b: float
):
    index = BM25Index(k1=k1, b=b)
    for tokens in corpus:
        index.add(tokens)
    scores = index.scores(query)
    assert all(math.isfinite(score) and score >= 0.0 for score in scores.values())
    assert set(scores) == {
        doc_id for doc_id, tokens in enumerate(corpus) if set(tokens) & set(query)
    }
    ranked = index.search(query, top_k=3)
    assert len(ranked) == min(3, len(scores))
    assert ranked == sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:3]
    again = BM25Index.from_dict(json.loads(json.dumps(index.to_dict())))
    assert again.scores(query) == scores


@given(corpora, st.lists(terms, max_size=6), st.floats(0, 10), st.floats(0, 1))
def test_bm25_agrees_with_the_formula_written_out(
    corpus: list[list[str]], query: list[str], k1: float, b: float
):
    index = BM25Index(k1=k1, b=b)
    for tokens in corpus:
        index.add(tokens)
    scores = index.scores(query)
    total = len(corpus)
    average = sum(len(tokens) for tokens in corpus) / total if total else 0.0
    for doc_id, tokens in enumerate(corpus):
        expected = 0.0
        for term in set(query):
            frequency = tokens.count(term)
            if not frequency:
                continue
            containing = sum(1 for other in corpus if term in other)
            idf = math.log(1 + (total - containing + 0.5) / (containing + 0.5))
            length = len(tokens) / average
            expected += idf * frequency * (k1 + 1) / (frequency + k1 * (1 - b + b * length))
        assert math.isclose(scores.get(doc_id, 0.0), expected, rel_tol=1e-9, abs_tol=1e-12)
