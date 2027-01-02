import time

import pytest

from docuquery.text import TableRow, split_sentences, stem, tokenize


def test_tokenize_lowercases_and_drops_stopwords():
    assert tokenize("The Index is on the Disk") == ["index", "disk"]


def test_tokenize_can_keep_stopwords():
    assert tokenize("the index", keep_stopwords=True) == ["the", "index"]


@pytest.mark.parametrize("apostrophe", ["'", "\u2019"])
@pytest.mark.parametrize(
    ("contracted", "written_out"),
    [
        ("I've lost my password", "I have lost my password"),
        ("We're late and they'll wait", "we are late and they will wait"),
        ("I'd say no", "I would say no"),
        ("The printer DOESN'T work", "The printer does not work"),
        ("isn't won't can't couldn't ain't", "is not will not can not could not is not"),
        ("shouldn't've I'd've", "should not have I would have"),
    ],
)
def test_a_contraction_gives_the_terms_of_its_long_form(
    contracted: str, written_out: str, apostrophe: str
):
    assert tokenize(contracted.replace("'", apostrophe)) == tokenize(written_out)


def test_i_am_leaves_no_term():
    assert tokenize("I'm lost") == tokenize("I\u2019m lost") == ["lost"]


def test_what_looks_like_the_end_of_a_contraction_stays_a_word():
    assert tokenize("re: invoice, VE day, 're' and ll") == ["re", "invoice", "ve", "day", "re", "ll"]
    assert tokenize("Pat O'Reilly's won medal") == ["pat", "o", "reilli", "won", "medal"]


@pytest.mark.parametrize("char", ["\u00ad", "\u2060", "\ufeff"])
def test_an_invisible_character_inside_a_word_does_not_split_it(char: str):
    assert tokenize(f"Zusammen{char}arbeit") == tokenize("Zusammenarbeit")
    assert tokenize(f"do{char}n't re{char}ports") == tokenize("don't reports")
    assert tokenize(f"cafe{char}\u0301") == tokenize("caf\u00e9")
    assert tokenize(f"{char}report {char} one{char}") == ["report", "one"]


@pytest.mark.parametrize(
    ("text", "terms"),
    [
        ("\u0e44\u0e17\u0e22\u200b\u0e20\u0e32\u0e29\u0e32", 2),  # Thai: the space between words
        ("one\u200btwo", 2),
        ("\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645", 2),  # Persian: the non-joiner
        ("one-two", 2), ("one two", 2), ("one_two", 2),
    ],
)
def test_characters_that_separate_words_still_do(text: str, terms: int):
    assert len(tokenize(text)) == terms


def test_tokenize_splits_on_punctuation_and_underscores():
    assert tokenize("top_k=5, chunk-size") == ["top", "k", "5", "chunk", "size"]


def test_tokenize_handles_non_ascii_letters():
    assert tokenize("Café Zürich") == ["café", "zürich"]


def test_stem_folds_common_plurals():
    assert stem("chunks") == "chunk"
    assert stem("queries") == stem("query") == "queri"
    assert stem("classes") == "class"


@pytest.mark.parametrize(
    ("plural", "singular"),
    [
        ("boxes", "box"),
        ("patches", "patch"),
        ("indexes", "index"),
        ("movies", "movie"),
        ("cookies", "cookie"),
        ("caches", "cache"),
        ("branches", "branch"),
        ("dishes", "dish"),
        ("queries", "query"),
        ("copies", "copy"),
        ("sizes", "size"),
        ("houses", "house"),
        ("keys", "key"),
        ("ties", "tie"),
        ("processes", "process"),
    ],
)
def test_plural_and_singular_give_the_same_term(plural: str, singular: str):
    assert tokenize(plural) == tokenize(singular)
    assert len(tokenize(plural)) == 1


def test_tokenize_folds_case_beyond_lowercase():
    assert tokenize("STRASSE") == tokenize("straße") == tokenize("Strasse")


def test_split_sentences_keeps_abbreviations_whole():
    text = "Ask Dr. Smith about the pager. Use e.g. the staging cluster. Done now."
    assert split_sentences(text) == [
        "Ask Dr. Smith about the pager.",
        "Use e.g. the staging cluster.",
        "Done now.",
    ]


def test_split_sentences_never_returns_code_fence_lines():
    text = (
        "Run the deploy command first.\n\n"
        "```bash\n"
        "harbor release deploy --tag v1 --region eu. Then wait.\n"
        "```\n\n"
        "Check the dashboard afterwards.\n"
        "~~~\nmore code in a tilde fence here\n~~~\n"
    )
    assert split_sentences(text) == [
        "Run the deploy command first.",
        "Check the dashboard afterwards.",
    ]


def test_split_sentences_handles_a_chunk_that_starts_or_ends_inside_a_fence():
    ends_inside = "Prose before the block.\n```python\nprint('never quoted as a sentence')"
    assert split_sentences(ends_inside) == ["Prose before the block."]
    starts_inside = (
        "tail of code from above\n```\nProse in between.\n```sh\nls -la /srv/data now\n"
    )
    assert split_sentences(starts_inside, code_lines=[(0, 1), (3, 5)]) == ["Prose in between."]


def test_split_sentences_can_treat_fences_as_plain_text():
    assert split_sentences("```\nNot code in a text file.\n```", code_fences=False) == [
        "``` Not code in a text file.",
        "```",
    ]


def test_stem_leaves_short_and_non_plural_words_alone():
    assert stem("bus") == "bus"
    assert stem("class") == "class"
    assert stem("status") == "status"
    assert stem("analysis") == "analysis"


def test_split_sentences_breaks_on_punctuation():
    assert split_sentences("One thing. Another thing! A third?") == [
        "One thing.",
        "Another thing!",
        "A third?",
    ]


def test_split_sentences_strips_markdown_markers():
    text = "# Title\n\nFirst point here.\n- item one\n- item two\n1. numbered item"
    assert split_sentences(text) == [
        "Title",
        "First point here.",
        "item one",
        "item two",
        "numbered item",
    ]


def test_split_sentences_joins_wrapped_lines():
    assert split_sentences("A sentence that wraps\nonto a second line.") == [
        "A sentence that wraps onto a second line."
    ]


def test_split_sentences_empty_input():
    assert split_sentences("  \n\n ") == []


def test_tokenize_matches_composed_and_decomposed_letters():
    assert tokenize("cafe\u0301") == tokenize("caf\u00e9") == ["caf\u00e9"]


def test_tokenize_keeps_combining_vowel_signs_inside_words():
    assert tokenize("हिन्दी की किताब") == ["हिन्दी", "की", "किताब"]


def test_tokenize_ignores_emoji_variation_selectors():
    assert tokenize("done \u2714\ufe0f 5\ufe0f\u20e3") == ["done", "5"]


def test_split_sentences_keeps_leading_numbers_signs_and_emphasis():
    text = "3.5 litres are needed.\n\n-5 degrees is cold.\n\n**Never** open it."
    assert split_sentences(text) == [
        "3.5 litres are needed.",
        "-5 degrees is cold.",
        "**Never** open it.",
    ]


def test_split_sentences_separates_headings_from_text_without_blank_lines():
    text = "Some text without a stop\n## Rollback\nA rollback takes four minutes."
    assert split_sentences(text) == [
        "Some text without a stop",
        "Rollback",
        "A rollback takes four minutes.",
    ]


def test_split_sentences_drops_heading_underlines():
    assert split_sentences("A title\n=======\nBody text.") == ["A title", "Body text."]


def test_a_year_at_the_start_of_a_wrapped_line_is_not_a_list_number():
    """The line was taken for list item 1987, and the year was dropped as its number."""
    assert split_sentences("The bridge fell after the flood of\n1987. It was rebuilt.") == [
        "The bridge fell after the flood of 1987.",
        "It was rebuilt.",
    ]
    assert split_sentences("- It fell after the flood of\n  1987. It was rebuilt.") == [
        "It fell after the flood of 1987.",
        "It was rebuilt.",
    ]


@pytest.mark.parametrize(
    ("text", "items"),
    [
        ("Steps:\n1. Open it\n2. Turn it\n3. Close it", ["Steps:", "Open it", "Turn it", "Close it"]),
        ("Steps:\n1) Open it\n2) Turn it", ["Steps:", "Open it", "Turn it"]),
        ("1. Open it\n   slowly\n2. Turn it", ["Open it slowly", "Turn it"]),
        ("1. Open\n   1. left\n   2. right\n2. Turn", ["Open", "left", "right", "Turn"]),
        ("1. Open it\n\n   More on it\n2. Turn it", ["Open it", "More on it", "Turn it"]),
        ("7. Turn it\n8. Close it", ["Turn it", "Close it"]),  # a chunk from the middle of a list
        ("## Steps\n4. Turn it\n5. Close it", ["Steps", "Turn it", "Close it"]),
        ("Steps:\n- Open it\n- Turn it", ["Steps:", "Open it", "Turn it"]),
    ],
)
def test_lists_are_still_split_into_their_items(text: str, items: list[str]):
    assert split_sentences(text) == items


@pytest.mark.parametrize(
    ("text", "sentences"),
    [
        ("> The ferry leaves every\n> morning at nine.", ["The ferry leaves every morning at nine."]),
        (">The ferry leaves every\n>morning at nine.", ["The ferry leaves every morning at nine."]),
        ("> The ferry leaves every\nmorning at nine.", ["The ferry leaves every morning at nine."]),
        ("> First paragraph\n>\n> second paragraph", ["First paragraph", "second paragraph"]),
        ("> First quote\n\n> second quote", ["First quote", "second quote"]),
        ("She wrote\n> a quote", ["She wrote", "a quote"]),
        ("> An answer\n> > an older mail", ["An answer", "an older mail"]),
        ("> - one\n> - two", ["one", "two"]),
        ("> ## Title\n> Text below it", ["Title", "Text below it"]),
        ("> Before\n> ```\n> x = 1\n> ```\n> after", ["Before", "after"]),
    ],
)
def test_a_block_quote_is_read_as_a_text_of_its_own(text: str, sentences: list[str]):
    assert split_sentences(text) == sentences


def test_every_table_row_is_one_sentence_with_the_names_of_its_columns():
    table = (
        "| Plan | Storage | Note |\n| :--- | ---: | --- |\n"
        "| Basic tier | 5 GB | Good. Cheap. |\n| Plus tier | 50 GB | |\nAfter the table."
    )
    rows = [
        "Plan: Basic tier | Storage: 5 GB | Note: Good. Cheap.",
        "Plan: Plus tier | Storage: 50 GB",
        "After the table.",
    ]
    assert split_sentences(table) == rows
    assert split_sentences("\n".join("> " + line for line in table.split("\n"))) == rows


@pytest.mark.parametrize(
    ("text", "rows"),
    [
        # A chunk that starts behind the header of a long table.
        ("| Basic tier | 5 GB |\n| Plus tier | 50 GB |", ["Basic tier | 5 GB", "Plus tier | 50 GB"]),
        ("Plan | Storage\n--- | ---\nBasic | 5 GB", ["Plan: Basic | Storage: 5 GB"]),
        ("| A \\| B | C |\n| --- | --- |\n| 1 | 2 | 3 |", ["A \\| B: 1 | C: 2 | 3"]),
        # The header belongs to its own table only.
        ("| A |\n| - |\n| 1 |\n\n| 2 | 3 |", ["A: 1", "2 | 3"]),
        ("+---+---+\n| A | B |\n+===+===+\n| 1 | 2 |\n+---+---+", ["A: 1 | B: 2"]),
        # Not tables.
        ("|x| is the size\nof x.", ["|x| is the size of x."]),
        ("Use a | b to\nchoose.", ["Use a | b to choose."]),
    ],
)
def test_other_tables_and_lines_with_pipes(text: str, rows: list[str]):
    assert split_sentences(text) == rows


@pytest.mark.parametrize(
    "text",
    [" " * 200_000 + "x", "|" * 200_000, "| " * 100_000, "|-" * 100_000, "> " * 100_000,
     "1. a\n" * 40_000, "a | b\n--- | ---\n" * 30_000],
)
def test_split_sentences_stays_fast_on_odd_text(text: str):
    started = time.perf_counter()
    split_sentences("x\n" + text)
    assert time.perf_counter() - started < 5.0


@pytest.mark.parametrize(
    ("text", "sentences"),
    [
        ("The fee is\n20. Pay at the desk.", ["The fee is 20.", "Pay at the desk."]),
        ("The fee is\n20.\nPay at the desk.", ["The fee is 20.", "Pay at the desk."]),
        ("See the rules (part\n3) before you go.", ["See the rules (part 3) before you go."]),
        # Years in front of entries, as in a history of the house.
        ("1998. The hall opens.\n2004. The pool opens.", ["1998. The hall opens.", "2004. The pool opens."]),
        ("It was built.\n\n1998. The hall opens.", ["It was built.", "1998. The hall opens."]),
        ("It was built.\n1998. The hall opens.", ["It was built.", "1998. The hall opens."]),
        ("- 1998. The hall opens.\n- 2004. The pool opens.", ["1998. The hall opens.", "2004. The pool opens."]),
        ("It is closed.\n20. Pay at the desk.", ["It is closed.", "20. Pay at the desk."]),
        # Numbers of lists are still removed.
        ("- 1. Open it\n- 2. Turn it", ["Open it", "Turn it"]),
        ("99. Open it\n100. Turn it", ["Open it", "Turn it"]),
        ("## 3. Fees\nPay at the desk.", ["Fees", "Pay at the desk."]),
    ],
)
def test_a_number_is_removed_only_where_a_list_can_start(text: str, sentences: list[str]):
    assert split_sentences(text) == sentences


@pytest.mark.parametrize(
    ("text", "sentences"),
    [
        ("Call if the reading is\n> 39 degrees today.", ["Call if the reading is > 39 degrees today."]),
        ("Call if it is\n>39 degrees today.", ["Call if it is >39 degrees today."]),
        # Quotes, as in a mail.
        ("Bob wrote:\n> 3 people came", ["Bob wrote:", "3 people came"]),
        ("Bob wrote\n> 3 people came\n> to the hall", ["Bob wrote", "3 people came to the hall"]),
        ("It is done.\n> 3 people came", ["It is done.", "3 people came"]),
        ("\n> 3 people came", ["3 people came"]),
        ("Bob wrote\n> nobody came", ["Bob wrote", "nobody came"]),
    ],
)
def test_more_than_a_number_is_no_quote_in_plain_text(text: str, sentences: list[str]):
    assert split_sentences(text, code_fences=False) == sentences


def test_a_line_with_a_greater_than_sign_is_a_quote_in_markdown():
    assert split_sentences("The reading is\n> 39 degrees") == ["The reading is", "39 degrees"]


@pytest.mark.parametrize(
    ("text", "depth", "sentences"),
    [
        ("The hall is open since\n> 1998. It has a\n> kitchen.", 1,
         ["The hall is open since 1998.", "It has a kitchen."]),
        ("It has a\n> > kitchen.", 2, ["It has a kitchen."]),
        ("> It has a\n> > kitchen.", 1, ["It has a kitchen."]),  # behind the first of two marks
        ("It has a\nkitchen and\n> a stage.", 1, ["It has a kitchen and a stage."]),
        ("It has a\n> > kitchen.", 1, ["It has a", "kitchen."]),  # a quote in the quote
        ("It is so.\n\n> Another quote.", 1, ["It is so.", "Another quote."]),
        ("It has a\n> kitchen.", 0, ["It has a", "kitchen."]),  # a paragraph, then a quote
    ],
)
@pytest.mark.parametrize("markdown", [True, False])
def test_a_piece_that_begins_in_a_quoted_line(text, depth, sentences, markdown):
    assert split_sentences(text, code_fences=markdown, quote_depth=depth) == sentences


def test_a_number_in_a_plain_text_quote_is_not_a_comparison():
    """The line before it goes on with the quote without a mark of its own."""
    quote = "> The hall near\nthe pool is from\n> 2004. It is large."
    assert split_sentences(quote, code_fences=False) == [
        "The hall near the pool is from 2004.",
        "It is large.",
    ]
    after = "> It is large.\n\nThe load is\n> 5 kg."
    assert split_sentences(after, code_fences=False) == ["It is large.", "The load is > 5 kg."]


def test_a_table_row_knows_its_columns_and_cells():
    row, bare = split_sentences("| Plan | Storage |\n|---|---|\n| Plus | 50 GB |\n\n| a b | c |")
    assert isinstance(row, TableRow) and isinstance(bare, TableRow)
    assert (row, row.columns, row.cells) == (
        "Plan: Plus | Storage: 50 GB", ("Plan", "Storage"), "Plus | 50 GB"
    )
    assert (bare, bare.columns, bare.cells) == ("a b | c", (), "a b | c")
