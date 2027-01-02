from pathlib import Path

import pytest

from docuquery.chunking import Chunk, chunk_text, iter_documents
from docuquery.text import split_sentences


def words(count: int) -> str:
    return " ".join(f"w{number}" for number in range(count))


def test_short_text_is_one_chunk():
    chunks = chunk_text("just a few words", "a.txt", chunk_size=10, overlap=2)
    assert len(chunks) == 1
    assert chunks[0].text == "just a few words"
    assert chunks[0].id == "a.txt#0"


def test_empty_text_gives_no_chunks():
    assert chunk_text("   \n\n", "a.txt") == []


def test_windows_overlap_by_the_requested_number_of_words():
    chunks = chunk_text(words(10), "a.txt", chunk_size=4, overlap=1)
    assert [chunk.text.split() for chunk in chunks] == [
        ["w0", "w1", "w2", "w3"],
        ["w3", "w4", "w5", "w6"],
        ["w6", "w7", "w8", "w9"],
    ]


def test_every_word_is_covered_and_last_chunk_is_not_redundant():
    chunks = chunk_text(words(11), "a.txt", chunk_size=4, overlap=2)
    covered = {word for chunk in chunks for word in chunk.text.split()}
    assert covered == set(words(11).split())
    assert chunks[-1].text.split()[-1] == "w10"
    assert not set(chunks[-1].text.split()) <= set(chunks[-2].text.split())


def test_line_numbers_are_one_based_and_inclusive():
    text = "alpha beta\ngamma delta\n\nepsilon zeta\n"
    chunks = chunk_text(text, "a.txt", chunk_size=4, overlap=0)
    assert (chunks[0].start_line, chunks[0].end_line) == (1, 2)
    assert (chunks[1].start_line, chunks[1].end_line) == (4, 4)
    assert chunks[0].citation == "a.txt:1-2"
    assert chunks[1].citation == "a.txt:4"


def test_chunk_text_preserves_original_line_breaks():
    chunks = chunk_text("alpha beta\ngamma", "a.txt", chunk_size=5, overlap=0)
    assert chunks[0].text == "alpha beta\ngamma"


@pytest.mark.parametrize(
    ("chunk_size", "overlap"),
    [(0, 0), (-1, 0), (5, 5), (5, 6), (5, -1)],
)
def test_invalid_sizes_are_rejected(chunk_size: int, overlap: int):
    with pytest.raises(ValueError):
        chunk_text("some text", "a.txt", chunk_size=chunk_size, overlap=overlap)


def test_chunk_round_trips_through_dict():
    chunk = Chunk(id="a.txt#0", source="a.txt", index=0, text="hello", start_line=1, end_line=1)
    assert Chunk.from_dict(chunk.to_dict()) == chunk


def test_iter_documents_filters_and_sorts(docs_dir: Path):
    found = [source for source, _ in iter_documents(docs_dir)]
    assert found == ["garden.md", "kitchen/bread.txt"]


def test_iter_documents_rejects_missing_directory(tmp_path: Path):
    with pytest.raises(NotADirectoryError):
        list(iter_documents(tmp_path / "missing"))


HALL = (
    "The village hall has a long history. The hall has been open to the public since\n"
    "1998. It seats two hundred people. The yearly fee for hall members is\n"
    "20. Pay it at the desk."
)


@pytest.mark.parametrize("source", ["hall.txt", "hall.md"])
@pytest.mark.parametrize("prefix", ["", "> "])
def test_a_chunk_does_not_end_before_a_number_that_starts_a_line(source: str, prefix: str):
    """The number was taken for that of a list item, so a chunk could end in the sentence."""
    text = "\n".join(prefix + line for line in HALL.split("\n"))
    for size in range(12, 30):
        for chunk in chunk_text(text, source, chunk_size=size, overlap=0):
            assert chunk.text.endswith(".")


def test_a_chunk_does_not_end_before_more_than_a_number_in_plain_text():
    text = "Ask at the desk first. Call the nurse if the reading is\n> 39 degrees. Then wait."
    chunks = chunk_text(text, "dose.txt", chunk_size=13, overlap=0)
    assert [chunk.text for chunk in chunks] == [
        "Ask at the desk first.",
        "Call the nurse if the reading is\n> 39 degrees. Then wait.",
    ]


def test_chunks_still_end_between_list_items():
    text = "Steps to take:\n" + "\n".join(f"{n}. Turn the wheel {n} times" for n in range(1, 9))
    chunks = chunk_text(text, "list.txt", chunk_size=15, overlap=0)
    assert len(chunks) > 2
    assert all(chunk.text.split()[0].rstrip(".").isdigit() for chunk in chunks[1:])


QUOTED = (
    "> The village hall is old. The hall has been open to the\n"
    "> public since\n"
    "> 1998. It seats two hundred people.\n"
    "The yearly fee for all\n"
    "> members is\n"
    "> 20. Pay it at the desk."
)
QUOTED_SENTENCES = [
    "The village hall is old.",
    "The hall has been open to the public since 1998.",
    "It seats two hundred people.",
    "The yearly fee for all members is 20.",
    "Pay it at the desk.",
]


@pytest.mark.parametrize("source", ["hall.md", "hall.txt"])
@pytest.mark.parametrize("overlap", [0, 8])
@pytest.mark.parametrize("mark", ["> ", ">", "> > "])
def test_sentences_of_a_block_quote_survive_every_cut(source: str, overlap: int, mark: str):
    """A chunk that begins in a quoted line lost the rest of its first sentence."""
    text = QUOTED.replace("> ", mark)
    for size in range(18, 50):
        found: list[str] = []
        for chunk in chunk_text(text, source, chunk_size=size, overlap=overlap):
            found += split_sentences(
                chunk.text,
                code_fences=source.endswith(".md"),
                code_lines=chunk.code_lines,
                quote_depth=chunk.quote_depth,
            )
        assert set(found) == set(QUOTED_SENTENCES)


def test_quote_depth_counts_the_marks_that_a_chunk_does_not_show():
    text = "Before it. He wrote this.\n\n> > One two. Three four\n> > five.\nSix seven.\n\nAfter it."
    chunks = chunk_text(text, "a.md", chunk_size=5, overlap=0)
    assert [(chunk.text, chunk.quote_depth) for chunk in chunks] == [
        ("Before it. He wrote this.", 0),
        ("> > One two.", 0),
        ("Three four\n> > five.", 2),
        ("Six seven.\n\nAfter it.", 2),
    ]
