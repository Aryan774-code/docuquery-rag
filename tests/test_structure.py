"""Chunk boundaries at headings, paragraphs and sentences, and exact line ranges."""

from __future__ import annotations

import random
import re
import time
from pathlib import Path

import pytest

from docuquery.chunking import Chunk, chunk_text
from docuquery.index import build_index
from docuquery.structure import parse_with_code


def assert_exact_citations(chunks: list[Chunk], text: str, chunk_size: int, overlap: int) -> None:
    """Check chunks against ``text`` without using any code from the package.

    The cited lines must contain the chunk text exactly, and the chunks must
    cover every word in order, sharing at most ``overlap`` words.
    """
    lines = text.split("\n")
    words = [(word, number) for number, line in enumerate(lines, 1) for word in line.split()]
    positions = {0}  # word positions the previous chunk may have ended at
    for chunk in chunks:
        pieces = chunk.text.split("\n")
        cited = lines[chunk.start_line - 1 : chunk.end_line]
        assert len(cited) == len(pieces)
        assert pieces[0].strip() and pieces[-1].strip()
        if len(pieces) == 1:
            assert pieces[0] in cited[0]
        else:
            assert cited[0].endswith(pieces[0])
            assert cited[-1].startswith(pieces[-1])
            assert cited[1:-1] == pieces[1:-1]

        content = chunk.text.split()
        assert 1 <= len(content) <= chunk_size
        ends = set()
        for start in range(len(words) - len(content) + 1):
            stop = start + len(content)
            if words[start][1] != chunk.start_line or words[stop - 1][1] != chunk.end_line:
                continue
            if [word for word, _ in words[start:stop]] != content:
                continue
            if any(end - overlap <= start <= end < stop for end in positions):
                ends.add(stop)
        assert ends, f"{chunk.citation} leaves a gap or overlaps too much"
        positions = ends
    assert len(words) in positions


GUIDE = """\
# Guide

Intro sentence for the guide.

## Rollback

First roll back the release. Then check the logs.
Wait four minutes.

Tell the team about it.

## Environments

There are three environments.
"""


def test_chunks_do_not_cross_markdown_headings():
    chunks = chunk_text(GUIDE, "guide.md", chunk_size=50, overlap=10)
    assert [(chunk.citation, chunk.heading) for chunk in chunks] == [
        ("guide.md:1-3", "Guide"),
        ("guide.md:5-10", "Guide > Rollback"),
        ("guide.md:12-14", "Guide > Environments"),
    ]
    assert_exact_citations(chunks, GUIDE, 50, 10)


def test_paragraphs_are_kept_whole_when_they_fit():
    text = "One two three.\n\nFour five six seven.\n\nEight nine ten eleven twelve."
    chunks = chunk_text(text, "a.txt", chunk_size=8, overlap=0)
    assert [chunk.text for chunk in chunks] == [
        "One two three.\n\nFour five six seven.",
        "Eight nine ten eleven twelve.",
    ]


def test_oversized_paragraph_is_split_between_sentences():
    text = "a1 a2 a3 a4. b1 b2 b3\nb4. c1 c2 c3 c4. d1 d2 d3 d4."
    chunks = chunk_text(text, "a.txt", chunk_size=10, overlap=4)
    assert [chunk.text for chunk in chunks] == [
        "a1 a2 a3 a4. b1 b2 b3\nb4.",
        "b1 b2 b3\nb4. c1 c2 c3 c4.",
        "c1 c2 c3 c4. d1 d2 d3 d4.",
    ]
    assert [chunk.citation for chunk in chunks] == ["a.txt:1-2", "a.txt:1-2", "a.txt:2"]


def test_oversized_sentence_falls_back_to_word_windows():
    text = "Short one here. " + " ".join(f"w{number}" for number in range(12)) + ". Tail end."
    chunks = chunk_text(text, "a.txt", chunk_size=5, overlap=1)
    assert chunks[0].text == "Short one here."
    assert chunks[1].text == "w0 w1 w2 w3 w4"
    assert chunks[2].text == "w4 w5 w6 w7 w8"
    assert_exact_citations(chunks, text, 5, 1)


def test_a_short_lead_in_does_not_become_its_own_chunk():
    items = "\n".join(f"- item {number} has five words" for number in range(10))
    chunks = chunk_text(f"The options are:\n\n{items}", "a.md", chunk_size=30, overlap=0)
    assert chunks[0].text.startswith("The options are:\n\n- item 0")
    assert all(chunk.text.startswith("- item") for chunk in chunks[1:])


def test_heading_stays_with_the_text_below_it():
    text = "# Top\n\n## Empty parent\n\n### Leaf\nBody text here.\n\n## Last\n"
    chunks = chunk_text(text, "a.md", chunk_size=30, overlap=5)
    assert [(chunk.citation, chunk.heading) for chunk in chunks] == [
        ("a.md:1-6", "Top > Empty parent > Leaf"),
        ("a.md:8", "Top > Last"),
    ]


def test_long_section_repeats_its_heading_as_context_only():
    text = "# Rollback\n\n" + " ".join(f"Sentence number {number} here." for number in range(12))
    chunks = chunk_text(text, "a.md", chunk_size=20, overlap=0)
    assert len(chunks) > 1
    assert {chunk.heading for chunk in chunks} == {"Rollback"}
    assert not any("Rollback" in chunk.text for chunk in chunks[1:])


@pytest.mark.parametrize(
    "text",
    [
        "Before.\n\n```sh\n# not a heading\nrun\n```\n\nAfter.",
        "Before.\n\n~~~\n```\n# not a heading\n~~~\n\nAfter.",
        "---\ntitle: Page\n# yaml comment\n---\n\nAfter.",
        "Text\n\n    # indented code\n\n#hashtag is not a heading",
        "A line\nand another\n---\n\nAfter the rule.",
        "- item\n---\n\nAfter the rule.",
    ],
)
def test_lines_that_only_look_like_headings(text: str):
    chunks = chunk_text(text, "a.md", chunk_size=50, overlap=0)
    assert [chunk.heading for chunk in chunks] == [""]


@pytest.mark.parametrize(
    ("line", "title"),
    [
        ("## Closed ##", "Closed"),
        ("## C#", "C#"),
        ("   # Indented", "Indented"),
        ("Setext one\n===", "Setext one"),
        ("Setext two\n---", "Setext two"),
    ],
)
def test_heading_forms(line: str, title: str):
    chunks = chunk_text(f"{line}\nBody.", "a.md")
    assert [chunk.heading for chunk in chunks] == [title]


def test_headings_are_only_recognised_in_markdown_files():
    chunks = chunk_text("# one\n\nbody\n\n# two\n\nbody", "a.txt")
    assert len(chunks) == 1
    assert chunks[0].heading == ""


def test_abbreviations_and_list_numbers_do_not_end_a_sentence():
    text = "Ask Dr. Lee, e.g. by mail, now.\n1. First item text\n2. Second item text"
    chunks = chunk_text(text, "a.txt", chunk_size=8, overlap=0)
    assert [chunk.text for chunk in chunks] == [
        "Ask Dr. Lee, e.g. by mail, now.",
        "1. First item text\n2. Second item text",
    ]


def test_table_rows_are_not_cut_inside():
    row = "| `name` | Does this. Also that. |"
    text = "\n".join([row] * 6)
    chunks = chunk_text(text, "a.md", chunk_size=20, overlap=0)
    assert all(set(chunk.text.split("\n")) == {row} for chunk in chunks)


LINES = [
    "", "", "", "   ", "# Title", "## Sub heading ##", "### Deep", "#", "Setext", "===", "---",
    "```", "~~~", "# maybe code", "- item one", "1. first thing", "| a | b |", "> quoted",
    "A short sentence.", "Two here. And here!", "no punctuation at all in this line",
    "    indented   text\twith gaps  ", "e.g. this one",
    "caf\u00e9 \u2028 odd \x0c breaks \x85 here",
]


@pytest.mark.parametrize("seed", range(150))
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_cited_lines_are_exact_for_random_documents(tmp_path: Path, seed: int, newline: str):
    rng = random.Random(seed)
    lines = []
    for number in range(rng.randint(1, 40)):
        if rng.random() < 0.3:
            words = [f"w{number}x{i}" for i in range(rng.randint(1, 30))]
            lines.append(" ".join(word + "." * (rng.random() < 0.2) for word in words))
        else:
            lines.append(rng.choice(LINES))
    lines.append("end")
    chunk_size = rng.randint(1, 40)
    overlap = rng.randrange(chunk_size)
    name = rng.choice(["doc.md", "doc.txt"])
    bom = b"\xef\xbb\xbf" if seed % 2 else b""
    (tmp_path / name).write_bytes(bom + newline.join(lines).encode("utf-8"))

    index = build_index(tmp_path, chunk_size=chunk_size, overlap=overlap)
    assert_exact_citations(index.chunks, "\n".join(lines), chunk_size, overlap)


def test_chunks_never_start_mid_sentence_when_sentences_fit():
    rng = random.Random(7)
    sentences = [
        f"S{number} " + " ".join("word" for _ in range(rng.randint(1, 15))) + "."
        for number in range(200)
    ]
    text = "".join(sentence + rng.choice([" ", "\n", "\n\n"]) for sentence in sentences)
    for chunk_size, overlap in [(17, 0), (17, 16), (40, 10), (120, 30)]:
        for chunk in chunk_text(text, "a.txt", chunk_size=chunk_size, overlap=overlap):
            assert re.match(r"S\d+ ", chunk.text)
            assert chunk.text.endswith(".")


# --- code fences in lists -------------------------------------------------------


@pytest.mark.parametrize(
    "item",
    [
        "- Run:\n\n  ```sh\n  make\n    ```",  # closed further in than it was opened
        "- Run:\n\n  ```sh\n  make\n```",  # and further out
        "- ```sh\n  make\n  ```",
        "1. ```sh\n   make\n   ```",
        "1.  Run:\n\n    ```sh\n    make\n    ```",
        "1.\tRun:\n\n\t```sh\n\tmake\n\t```",
        "10. Run:\n    ~~~\n    make\n    ~~~",
        "- a\n  - Run:\n\n    ```sh\n    make\n    ```",
        "- a\n  - b\n    1. Run:\n\n       ```sh\n       make\n       ```",
        "- 1. Run:\n\n     ```sh\n     make\n     ```",
        "- Run the\nprogram:\n\n  ```sh\n  make\n    ```",  # the item goes on without indentation
        "1.  Run:\n\n    ```sh\n# make\n    ```",  # code that is not indented
        "- Run:\n\n  ```sh\n  make",  # never closed: ends with the list
    ],
)
def test_a_code_block_in_a_list_is_code_and_ends_where_it_does(item: str):
    text = f"# Guide\n\n{item}\n\n## Restore\n\nAsk the operator."
    lines = text.split("\n")
    _, sections, code, _ = parse_with_code(text, markdown=True)
    assert [section.heading for section in sections] == ["Guide", "Guide > Restore"]
    assert next(n for n, line in enumerate(lines) if "make" in line) in code
    assert all(n in code for n, line in enumerate(lines) if "```" in line or "~~~" in line)
    assert not code.intersection([0, *range(lines.index("## Restore"), len(lines))])


def test_a_block_that_is_never_closed_in_a_list_does_not_take_the_next_one_with_it():
    text = "- ```sh\n  one\n\n## Two\n\n```sh\ntwo\n```\n\n## Three\n\nText."
    _, sections, code, _ = parse_with_code(text, markdown=True)
    assert [section.heading for section in sections] == ["", "Two", "Three"]
    assert {5, 6, 7} <= code and not code & {3, 9, 11}


@pytest.mark.parametrize(
    "text",
    [
        "Text\n\n    ```\n    shown as it is\n\n## Next",  # indented code outside a list
        "- a\n\n      ```\n\n## Next",  # and inside one
        "- a\n\nText\n\n    ```\n\n## Next",  # the list has ended
        "- use ``` here\n\n## Next",
        "- ```make``` runs it\n\n## Next",
    ],
)
def test_marks_that_open_no_code_block(text: str):
    _, sections, code, _ = parse_with_code(text, markdown=True)
    assert code == set()
    assert sections[-1].heading == "Next"


def test_a_fence_outside_a_list_is_closed_by_a_fence_with_up_to_three_spaces():
    _, _, code, _ = parse_with_code("```\na\n    ```\nb\n   ```\nc", markdown=True)
    assert code == {0, 1, 2, 3, 4}


@pytest.mark.parametrize(
    "text",
    [
        "- " * 50_000 + "\nx" * 20_000,
        "- ```\nx\n~~~\n" * 20_000,
        "- ```a\n- ~~~~b\nx\n" * 20_000,
        "- ~~~\nx\n\n" + "- a\n  b\n" * 30_000,
        "\n".join(f"{number}. a" for number in range(1, 40_000)),
    ],
)
def test_odd_lists_are_read_fast(text: str):
    started = time.perf_counter()
    parse_with_code(text, markdown=True)
    assert time.perf_counter() - started < 5.0
