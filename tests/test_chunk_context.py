"""What a chunk does not show: the header of a table above it, and the numbers of a list.

The offline answerer reads one chunk at a time. Each chunk therefore stores what its text
says only together with the text before it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from docuquery.chunking import Chunk, chunk_text
from docuquery.cli import main
from docuquery.index import DocIndex, IndexFormatError, build_index
from docuquery.llm import ExtractiveClient
from docuquery.qa import ask
from docuquery.text import split_sentences

NAMES = ("Code", "Timeout", "Retries", "Owner")


def sentences(chunk: Chunk) -> list[str]:
    return split_sentences(
        chunk.text,
        code_fences=chunk.source.endswith(".md"),
        code_lines=chunk.code_lines,
        heading_lines=chunk.heading_lines or (),
        quote_depth=chunk.quote_depth,
        item_lines=chunk.item_lines,
        table_columns=chunk.table_columns,
        table_cell=chunk.table_cell,
        html_rows=chunk.html_rows,
    )


def first_line(folder: Path, question: str, **settings: int) -> str:
    return ask(build_index(folder, **settings), question, ExtractiveClient()).text.split("\n")[0]


def cells(number: int, columns: int) -> list[str]:
    return [f"E{number}", str(number * 3), f"r{number}", f"Ann{number}"][:columns]


def pipe_table(columns: int, rows: int) -> str:
    lines = ["| " + " | ".join(NAMES[:columns]) + " |", "|" + " --- |" * columns]
    lines += ["| " + " | ".join(cells(number, columns)) + " |" for number in range(1, rows + 1)]
    return "\n".join(lines)


def grid_table(columns: int, rows: int) -> str:
    rule = "+" + "-------+" * columns
    lines = [rule, "| " + " | ".join(NAMES[:columns]) + " |", rule.replace("-", "=")]
    for number in range(1, rows + 1):
        lines += ["| " + " | ".join(cells(number, columns)) + " |", rule]
    return "\n".join(lines)


def html_table(columns: int, rows: int) -> str:
    def row(tag: str, texts: list[str] | tuple[str, ...]) -> str:
        return "<tr>" + "".join(f"<{tag}>{text}</{tag}>" for text in texts) + "</tr>\n"

    body = "".join(row("td", cells(number, columns)) for number in range(1, rows + 1))
    return f"<table>\n{row('th', NAMES[:columns])}{body}</table>\n"


@pytest.mark.parametrize("columns", [2, 4])
@pytest.mark.parametrize(
    ("name", "table"),
    [
        ("pipes.md", pipe_table),
        ("pipes.txt", pipe_table),
        ("grid.rst", grid_table),
        ("page.html", html_table),
        ("quote.md", lambda *size: "> " + pipe_table(*size).replace("\n", "\n> ")),
        ("list.md", lambda *size: "- Codes:\n\n  " + pipe_table(*size).replace("\n", "\n  ")),
    ],
)
def test_every_row_of_a_long_table_can_be_asked_for(tmp_path: Path, name: str, table, columns: int):
    (tmp_path / name).write_text(table(columns, 100), encoding="utf-8")
    index = build_index(tmp_path)
    assert len(index.chunks) > 1
    for number in range(1, 101):
        texts = cells(number, columns)
        question = f"What is the {NAMES[columns - 1].lower()} of E{number}?"
        answer = ask(index, question, ExtractiveClient()).text.split("\n")[0]
        row = " | ".join(f"{column}: {text}" for column, text in zip(NAMES, texts))
        assert answer.rsplit(" [", 1)[0] == row


def test_a_chunk_stores_the_columns_of_a_table_that_began_before_it():
    chunks = chunk_text("# Codes\n\n" + pipe_table(2, 30) + "\n\nThe end is here.", "a.md", 30, 0)
    assert chunks[0].table_columns == ()
    assert {chunk.table_columns for chunk in chunks[1:-1]} == {("Code", "Timeout")}
    assert all("Code |" not in chunk.text for chunk in chunks[1:])  # the text is not changed
    # Nothing that follows the table takes its names.
    after = chunk_text(pipe_table(2, 5) + "\n\nOne a | b two.\nThree | four", "a.md", 8, 0)
    assert after[-1].table_columns == ()


def test_each_table_of_a_file_keeps_its_own_columns(tmp_path: Path):
    owners = pipe_table(2, 40).replace("Timeout", "Owner")
    text = pipe_table(2, 40) + "\n\nThe second table has the owners.\n\n" + owners
    (tmp_path / "a.md").write_text(text, encoding="utf-8")
    settings = {"chunk_size": 40, "overlap": 5}
    assert first_line(tmp_path, "What is the timeout of E30?", **settings).startswith(
        "Code: E30 | Timeout: 90 ["
    )
    assert first_line(tmp_path, "Who is the owner of E30?", **settings).startswith(
        "Code: E30 | Owner: 90 ["
    )


def test_a_question_about_two_rows_far_apart_gets_both(tmp_path: Path):
    (tmp_path / "a.md").write_text(pipe_table(2, 90), encoding="utf-8")
    index = build_index(tmp_path, chunk_size=40, overlap=5)
    answer = ask(index, "What is the timeout of E20 and E80?", ExtractiveClient()).text
    found = {line.rsplit(" [", 1)[0] for line in answer.split("\n")}
    assert {"Code: E20 | Timeout: 60", "Code: E80 | Timeout: 240"} <= found


def test_a_row_that_a_chunk_cuts_gets_the_names_of_the_cells_it_shows():
    row = "| one two three four | five six seven eight | nine ten eleven twelve |"
    text = "| First | Second | Third |\n|---|---|---|\n" + "\n".join([row] * 4)
    cut = [chunk for chunk in chunk_text(text, "a.md", 9, 0) if chunk.table_cell]
    assert cut
    for chunk in cut:
        shown = sentences(chunk)[0]
        assert "First:" not in shown
        assert "nine" not in shown or "Third: nine" in shown


def test_a_short_row_is_quoted_for_its_cells_and_not_for_the_names(tmp_path: Path):
    (tmp_path / "a.txt").write_text("| E100 | 300 |\n| E200 | 600 |\n", encoding="utf-8")
    assert first_line(tmp_path, "What is E100?") == "E100 | 300 [1]"
    (tmp_path / "a.txt").write_text("E100 waits.\n| E200 | |\n", encoding="utf-8")
    assert "E100" not in first_line(tmp_path, "What is E100?")  # a fragment of prose
    assert "E200" not in first_line(tmp_path, "What is E200?")  # nothing but the word itself


def html_answer(folder: Path, rows: str, question: str) -> str:
    (folder / "a.html").write_text(f"<table>{rows}</table>", encoding="utf-8")
    return first_line(folder, question)


def test_an_html_row_gets_names_only_if_it_is_clear_whose_they_are(tmp_path: Path):
    head = "<tr><th>Code</th><th>Timeout</th></tr>"
    for rows, answer in [
        (head + "<tr><td>E1</td><td>5</td></tr>", "Code: E1 | Timeout: 5 [1]"),
        (head + "<tr><th>E1</th><td>5</td></tr>", "Code: E1 | Timeout: 5 [1]"),
        (head + "<tr><td>E1</td><td>5</td><td>7</td></tr>", "E1 5 7 [1]"),
        (head + "<tr><td>E1</td><td colspan=2>5</td></tr>", "E1 5 [1]"),
        (head + "<tr><td rowspan='2'>E1</td><td>5</td></tr><tr><td>6</td></tr>", "E1 5 [1]"),
        (
            "<tr><th>Code</th><th colspan=2>Times</th></tr><tr><td>E1</td><td>5</td><td>7</td></tr>",
            "E1 5 7 [1]",
        ),
        ("<tr><td>E1</td><td>5</td></tr>", "E1 5 [1]"),
        ("<tr><th>E1</th><td>5</td></tr>", "E1 5 [1]"),
    ]:
        assert html_answer(tmp_path, rows, "What is E1?") == answer, rows


def test_sentences_in_an_html_table_for_the_layout_stay_sentences(tmp_path: Path):
    rows = "<tr><td><p>The pool is open. It is large and warm.</p></td><td>The hall is shut.</td></tr>"
    assert html_answer(tmp_path, rows, "Is the pool warm?") in (
        "It is large and warm. [1]",
        "The pool is open. [1]",
    )
    assert html_answer(tmp_path, rows, "Is the hall shut?") == "The hall is shut. [1]"


def test_an_html_cell_that_looks_like_a_row_hides_nothing(tmp_path: Path):
    rows = "<tr><td><p>| a | b |</p><p>The pump is stopped first.</p></td><td>Call Ann.</td></tr>"
    assert html_answer(tmp_path, rows, "Is the pump stopped?") == "The pump is stopped first. [1]"


def test_the_text_of_an_html_table_is_not_changed(tmp_path: Path):
    (tmp_path / "a.html").write_text(html_table(2, 2), encoding="utf-8")
    assert build_index(tmp_path).chunks[0].text == "Code Timeout\n\nE1 3\n\nE2 6"


VALVES = "ABCDEFGHIJKL"


def steps(first: int = 1, mark: str = ".", indent: str = "", end: str = "") -> str:
    return "\n".join(
        f"{indent}{first + place}{mark} Open the cabinet number {first + place} and wait until the"
        f" lamp is green. Turn the valve {valve} to mark {(place + 1) * 10}{end}"
        for place, valve in enumerate(VALVES)
    )


@pytest.mark.parametrize("source", ["a.md", "a.txt"])
@pytest.mark.parametrize(
    "text",
    [
        steps(),
        steps(end="."),
        steps(first=7),
        steps(mark=")"),
        "- The valves of the house\n" + steps(indent="  ") + "\n- Other things to do",
        "> " + steps().replace("\n", "\n> "),
        steps().replace("\n", "\n\n"),
    ],
    ids=["plain", "full stops", "from 7", "brackets", "nested", "quote", "blank lines"],
)
def test_the_number_of_the_next_item_never_ends_a_sentence(text: str, source: str):
    for size in range(25, 121, 5):
        for overlap in (0, 15, 30):
            if overlap >= size:
                continue
            shown = {
                sentence
                for chunk in chunk_text("# Start\n\n" + text, source, size, overlap)
                for sentence in sentences(chunk)
            }
            for place, valve in enumerate(VALVES):
                values = {s.rstrip(".") for s in shown if s.startswith(f"Turn the valve {valve} ")}
                assert values == {f"Turn the valve {valve} to mark {(place + 1) * 10}"}, (size, overlap)


def test_a_year_at_the_start_of_a_line_is_still_no_list_item():
    text = "\n".join(
        f"The house was damaged by the flood of\n{1987 + n}. It was built again by ward {n}."
        for n in range(8)
    )
    for source in ("a.md", "a.txt"):
        for size in range(10, 60, 7):
            chunks = chunk_text(text, source, size, 3)
            assert all(chunk.item_lines == () for chunk in chunks)


def test_the_context_survives_saving_and_loading(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text(pipe_table(3, 40) + "\n\n" + steps(), encoding="utf-8")
    (docs / "b.html").write_text(html_table(3, 40), encoding="utf-8")
    index = build_index(docs, 30, 5)
    assert any(chunk.table_columns for chunk in index.chunks)
    assert any(chunk.item_lines for chunk in index.chunks)
    assert any(chunk.html_rows for chunk in index.chunks)
    index.save(tmp_path / "index.json")
    assert DocIndex.load(tmp_path / "index.json").chunks == index.chunks


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("table_cell", -1),
        ("table_columns", "Code"),
        ("table_columns", [1]),
        ("item_lines", [[0, 999]]),
        ("html_rows", [{"columns": [], "rows": [[0, 999, [1]]]}]),
        ("html_rows", [{"columns": [], "rows": [[0, 0, [-1]]]}]),
        ("html_rows", [{"rows": []}]),
        ("html_rows", 5),
    ],
)
def test_impossible_context_is_refused(docs_dir: Path, field: str, value: object):
    data = build_index(docs_dir).to_dict()
    data["chunks"][0][field] = value
    with pytest.raises(IndexFormatError):
        DocIndex.from_dict(data)


def test_an_index_of_0_9_is_refused_and_rebuilt_with_its_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    docs, path = tmp_path / "docs", tmp_path / "index.json"
    docs.mkdir()
    (docs / "a.md").write_text(pipe_table(2, 60), encoding="utf-8")
    main(["index", str(docs), "--index", str(path), "--chunk-size", "30", "--overlap", "5"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["format_version"] = 7
    for chunk in data["chunks"]:
        for field in ("item_lines", "table_columns", "table_cell", "html_rows"):
            del chunk[field]
    path.write_text(json.dumps(data), encoding="utf-8")
    capsys.readouterr()

    question = ["ask", "What is the timeout of E50?", "--index", str(path)]
    assert main(question) == 2
    assert "unsupported index format 7" in capsys.readouterr().err
    assert main(["index", str(docs), "--index", str(path)]) == 0
    assert "--chunk-size 30 --overlap 5" in capsys.readouterr().out
    assert main(question) == 0
    assert "Code: E50 | Timeout: 150 [" in capsys.readouterr().out
