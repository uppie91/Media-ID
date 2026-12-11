from __future__ import annotations

import pytest

from media_tools.domain.titles import normalize_title, strip_leading_article, title_variants, titles_match


@pytest.mark.parametrize("a, b", [
    ("Astérix et Cléopâtre", "Asterix et Cleopatre"),
    ("Star Trek: Strange New Worlds", "Star Trek Strange New Worlds"),
    ("Tom & Jerry", "Tom and Jerry"),
    ("The Office", "Office"),
    ("De Lift", "lift"),
])
def test_titles_match(a, b):
    assert titles_match(a, b)


@pytest.mark.parametrize("a, b", [("Dune", "Dune Part Two"), ("Alien", "Aliens"), ("", "x"), (None, "x")])
def test_titles_no_match(a, b):
    assert not titles_match(a, b)


def test_normalize():
    assert normalize_title("  L'Été  meurtrier! ") == "l ete meurtrier"


def test_strip_article():
    assert strip_leading_article("The Matrix") == "Matrix"
    assert strip_leading_article("L'Avventura") == "Avventura"
    assert strip_leading_article("Theater") is None
    assert strip_leading_article("The") is None


def test_variants_volgorde_en_uniek():
    v = title_variants("Astérix et Cléopâtre", "Asterix and Cleopatra")
    assert v[0] == "Astérix et Cléopâtre" and v[1] == "Asterix and Cleopatra"
    assert "Asterix et Cleopatre" in v
    assert len(v) == len({x.casefold() for x in v})


def test_variants_zonder_lidwoord_als_laatste():
    v = title_variants("The Lord of the Rings: The Two Towers")
    assert v[-1] == "Lord of the Rings: The Two Towers" or v[-1].startswith("Lord of the Rings")


@pytest.mark.parametrize("candidate", ["Dune: Part Two", "Dune: Part Three", "Dune Part Two", "Dune - The Sequel", "Dune 2", "Dune II"])
def test_title_extends_ja(candidate):
    from media_tools.domain.titles import title_extends

    assert title_extends(candidate, "Dune")


@pytest.mark.parametrize("candidate", ["Dune", "Dunes", "Dunkirk", "Children of Dune", "Dune Warriors", "The Dune Saga", "Dune (2021)"])
def test_title_extends_nee(candidate):
    from media_tools.domain.titles import title_extends

    assert not title_extends(candidate, "Dune")
