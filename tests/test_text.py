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
