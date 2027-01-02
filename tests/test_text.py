import pytest

from docuquery.text import split_sentences, stem, tokenize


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
