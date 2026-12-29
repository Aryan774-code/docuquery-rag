import math

import pytest

from docuquery.bm25 import BM25Index


def make_index() -> BM25Index:
    index = BM25Index()
    index.add(["red", "apple", "pie"])
    index.add(["green", "apple", "apple", "tart"])
    index.add(["blue", "sky"])
    return index


def test_length_and_average():
    index = make_index()
    assert len(index) == 3
    assert index.average_length == pytest.approx(3.0)


def test_empty_index_returns_nothing():
    index = BM25Index()
    assert index.average_length == 0.0
    assert index.search(["anything"]) == []


def test_idf_matches_the_formula():
    index = make_index()
    # "apple" is in 2 of 3 documents, "sky" in 1 of 3.
    assert index.idf("apple") == pytest.approx(math.log(1 + (3 - 2 + 0.5) / (2 + 0.5)))
    assert index.idf("sky") == pytest.approx(math.log(1 + (3 - 1 + 0.5) / (1 + 0.5)))
    assert index.idf("missing") == 0.0


def test_rarer_terms_have_higher_idf():
    index = make_index()
    assert index.idf("sky") > index.idf("apple") > 0


def test_score_matches_a_hand_computed_value():
    index = make_index()
    # Document 2 is ["blue", "sky"]: tf = 1, length 2, average length 3.
    idf = math.log(1 + 2.5 / 1.5)
    norm = 1.5 * (1 - 0.75 + 0.75 * 2 / 3)
    expected = idf * 1 * 2.5 / (1 + norm)
    assert index.scores(["sky"]) == {2: pytest.approx(expected)}


def test_search_ranks_the_most_relevant_document_first():
    index = make_index()
    ranked = index.search(["apple", "tart"])
    assert [doc_id for doc_id, _ in ranked] == [1, 0]
    assert ranked[0][1] > ranked[1][1]


def test_search_ignores_unknown_terms_and_respects_top_k():
    index = make_index()
    assert index.search(["unicorn"]) == []
    assert len(index.search(["apple"], top_k=1)) == 1
    assert index.search(["apple"], top_k=0) == []


def test_repeated_query_terms_count_once():
    index = make_index()
    assert index.scores(["apple", "apple"]) == index.scores(["apple"])


def test_ties_are_broken_by_document_id():
    index = BM25Index()
    index.add(["same", "words"])
    index.add(["same", "words"])
    assert [doc_id for doc_id, _ in index.search(["same"])] == [0, 1]


def test_length_normalisation_prefers_the_shorter_document():
    index = BM25Index()
    index.add(["cat"])
    index.add(["cat", "filler", "filler", "filler", "filler"])
    ranked = index.search(["cat"])
    assert ranked[0][0] == 0


def test_round_trip_through_dict_preserves_scores():
    index = make_index()
    restored = BM25Index.from_dict(index.to_dict())
    assert restored.search(["apple", "sky"]) == index.search(["apple", "sky"])
    assert restored.average_length == index.average_length


@pytest.mark.parametrize(("k1", "b"), [(-0.1, 0.5), (1.5, -0.1), (1.5, 1.1)])
def test_invalid_parameters_are_rejected(k1: float, b: float):
    with pytest.raises(ValueError):
        BM25Index(k1=k1, b=b)


def test_a_huge_k1_does_not_overflow_into_infinite_or_nan_scores():
    # Found by hypothesis: corpus=[[], ['a', 'a']], query=['a'], k1=1.2967614853529988e+308, b=0.0
    import math

    index = BM25Index(k1=1.2967614853529988e308, b=0.0)
    index.add([])
    index.add(["a", "a"])
    scores = index.scores(["a"])
    assert set(scores) == {1}
    assert math.isfinite(scores[1]) and scores[1] >= 0.0
