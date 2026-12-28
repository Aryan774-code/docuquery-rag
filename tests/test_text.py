from docuquery.text import split_sentences, stem, tokenize


def test_tokenize_lowercases_and_drops_stopwords():
    assert tokenize("The Index is on the Disk") == ["index", "disk"]


def test_tokenize_can_keep_stopwords():
    assert tokenize("the index", keep_stopwords=True) == ["the", "index"]


def test_tokenize_splits_on_punctuation_and_underscores():
    assert tokenize("top_k=5, chunk-size") == ["top", "k", "5", "chunk", "size"]


def test_tokenize_handles_non_ascii_letters():
    assert tokenize("Café Zürich") == ["café", "zürich"]


def test_stem_folds_common_plurals():
    assert stem("chunks") == "chunk"
    assert stem("queries") == "query"
    assert stem("classes") == "class"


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
