"""Samenvoegen per veld volgens de prioriteitsmatrix, met conflictregistratie (spec §3.9.6)."""

from __future__ import annotations

import io

from media_tools.application.services.episode_service import EpisodeService
from media_tools.application.services.identification_service import merged_meta
from media_tools.cli import _print_meta
from media_tools.domain.merge import (
    Severity,
    difference,
    merge_episode,
    merge_movie,
    merge_season,
    merge_series,
    normalize,
)
from media_tools.domain.models import (
    EpisodeRecord,
    LookupResult,
    LookupStatus,
    MediaKind,
    MovieRecord,
    ProviderIds,
    ProviderName,
    SeasonOrder,
    SeasonRecord,
    SeriesRecord,
)
from media_tools.domain.priorities import Kind
from tests.unit.test_episodes import StubQueries, baantjer, season

TM, OM, TV, MZ = ProviderName.TMDB, ProviderName.OMDB, ProviderName.TVDB, ProviderName.TVMAZE


def movie(p, title="The Matrix", year=1999, imdb="tt0133093", tmdb=603, **kw):
    return MovieRecord(p, title, year, ProviderIds(imdb=imdb, tmdb=tmdb), **kw)


def test_normalize_lege_waarden():
    assert normalize("  ") is None and normalize(" x ") == "x" and normalize(()) is None and normalize(("", "a")) == ("a",)


def test_semantische_vergelijking():
    assert difference(Kind.TITLE, "The Matrix", "the matrix!") is None
    assert difference(Kind.TITLE, "The Matrix", "Matrix Reloaded") is Severity.CONFLICT
    assert difference(Kind.YEAR, 1999, 1999) is None
    assert difference(Kind.YEAR, 1999, 2000) is Severity.SMALL
    assert difference(Kind.YEAR, 1999, 2003) is Severity.CONFLICT
    assert difference(Kind.DATE, "2008-01-20", "2008-01-21") is None
    assert difference(Kind.DATE, "2008-01-20", "2008-01-27") is Severity.CONFLICT
    assert difference(Kind.RUNTIME, 136, 140) is None and difference(Kind.RUNTIME, 136, 150) is Severity.SMALL
    assert difference(Kind.ID, "tt0133093", "TT0133093") is None and difference(Kind.ID, "tt1", "tt2") is Severity.SERIOUS
    assert difference(Kind.TEXT, "a", "b") is None and difference(Kind.RATING, 8.7, 7.9) is None


def test_film_tmdb_voor_titel_omdb_voor_imdb_en_rating():
    meta = merge_movie({
        TM: movie(TM, runtime_minutes=136, rating=8.2, overview="tmdb-tekst"),
        OM: movie(OM, tmdb=None, runtime_minutes=136, rating=8.7, overview="omdb-tekst"),
    })
    assert meta.title == "The Matrix" and meta.sources["title"] is TM
    assert meta.overview == "tmdb-tekst" and meta.rating == 8.7 and meta.sources["rating"] is OM
    assert meta.ids == ProviderIds(imdb="tt0133093", tmdb=603) and meta.sources["imdb"] is OM
    assert meta.conflicts == () and meta.missing_fields == ()


def test_film_jaar_een_verschil_is_klein():
    meta = merge_movie({TM: movie(TM, year=1999), OM: movie(OM, year=2000)})
    (c,) = meta.conflicts
    assert c.field == "year" and c.chosen == 1999 and c.source is TM and c.severity is Severity.SMALL
    assert c.values == {TM: 1999, OM: 2000}


def test_film_ander_imdb_id_is_ernstig_en_rating_nooit_conflict():
    meta = merge_movie({TM: movie(TM, imdb="tt0000001", rating=5.0), OM: movie(OM, imdb="tt0133093", rating=9.0)})
    assert [(c.field, c.severity) for c in meta.conflicts] == [("imdb", Severity.SERIOUS)]
    assert meta.ids.imdb == "tt0133093"


def test_exclusieve_ids_gaan_nooit_verloren():
    meta = merge_series({OM: SeriesRecord(OM, "Breaking Bad", 2008, ProviderIds(imdb="tt0903747"))},
                        known_ids=ProviderIds(tmdb=1396, tvdb=81189, tvmaze=169))
    assert meta.ids == ProviderIds(imdb="tt0903747", tmdb=1396, tvdb=81189, tvmaze=169)
    assert meta.missing_fields == ()


def test_serie_volgorde_en_ontbrekende_velden():
    meta = merge_series({
        TV: SeriesRecord(TV, "Baantjer", 1995, ProviderIds(tvdb=2)),
        MZ: SeriesRecord(MZ, "Baantjer", 1995, ProviderIds(tvmaze=3)),
    })
    assert meta.sources["title"] is TV and meta.ids.tvdb == 2 and meta.ids.tvmaze == 3
    assert set(meta.missing_fields) == {"imdb", "tmdb"}


def test_seizoen_aantal_afleveringen_conflict_met_echte_telling():
    records = {TV: SeasonRecord(TV, 1, SeasonOrder.OFFICIAL, 500, year=2008),
               TM: SeasonRecord(TM, 1, SeasonOrder.OFFICIAL, 600, year=2008, episode_count=7)}
    meta = merge_season(1, records, {TV: 8, TM: 7})
    assert meta.episode_count == 8 and meta.sources["episode_count"] is TV
    assert meta.season_ids == {TV: 500, TM: 600}
    assert [c.field for c in meta.conflicts] == ["episode_count"]


def test_afleveringstitel_alleen_tvdb_en_tmdb_vergeleken():
    per = {
        TV: EpisodeRecord(TV, 1, 1, "De Cock en de moord op de hoer", "1995-10-03", provider_episode_id=101),
        TM: EpisodeRecord(TM, 1, 1, "De Cock en de moord op de hoer", "1995-10-03", provider_episode_id=201),
        MZ: EpisodeRecord(MZ, 1, 1, "The Murder of the Whore", "1995-10-03", provider_episode_id=301),
    }
    meta = merge_episode(1, 1, per)
    assert meta.title.startswith("De Cock") and meta.sources["title"] is TV and meta.conflicts == ()
    assert meta.episode_ids == {TV: 101, TM: 201, MZ: 301}
    per[TM] = EpisodeRecord(TM, 1, 1, "Iets heel anders", "1995-10-03")
    assert [c.field for c in merge_episode(1, 1, per).conflicts] == ["title"]


def test_afleveringen_service_zet_conflicten_in_issues():
    result = EpisodeService(StubQueries(baantjer())).episodes(season())
    second = result.lines[1]
    assert second.meta is not None and second.meta.sources["title"] is TV
    assert any(i.startswith("uitzenddatum verschilt") for i in second.issues)
    assert [c.field for c in second.meta.conflicts] == ["aired"]
    assert result.lines[0].meta.conflicts == () and result.lines[0].ids["imdb"] == "tt0000101"


def test_identificatie_meta_en_cli_uitvoer():
    details = {
        TM: LookupResult(TM, LookupStatus.FOUND, movie(TM, year=1999)),
        OM: LookupResult(OM, LookupStatus.FOUND, movie(OM, year=2000, tmdb=None)),
        TV: LookupResult(TV, LookupStatus.UNSUPPORTED),
    }
    meta = merged_meta(MediaKind.MOVIE, ProviderIds(imdb="tt0133093", tmdb=603), details)
    out = io.StringIO()
    _print_meta(meta, out)
    text = out.getvalue()
    assert "Samengevoegd:" in text and "titel         The Matrix  [tmdb]" in text
    assert "~  jaar: tmdb 1999 (gekozen), omdb 2000  [klein]" in text
    assert merged_meta(MediaKind.MOVIE, ProviderIds(), {TV: details[TV]}) is None



def test_titel_in_originele_taal_is_geen_conflict():
    meta = merge_movie({
        TM: movie(TM, title="Asterix and Cleopatra", original_title="Astérix et Cléopâtre", year=1968),
        OM: movie(OM, title="Astérix et Cléopâtre", year=1968, tmdb=None),
    })
    assert meta.title == "Asterix and Cleopatra" and meta.conflicts == ()
    meta = merge_movie({TM: movie(TM, title="Asterix and Cleopatra", original_title="Astérix et Cléopâtre"),
                        OM: movie(OM, title="Asterix the Gaul", tmdb=None)})
    assert [c.field for c in meta.conflicts] == ["title"]


def test_cli_film_toont_samengevoegd_zonder_valse_conflicten():
    from media_tools.cli import main
    from tests.fakes import fast_service
    from tests.unit.test_identification import KEYS, asterix_transport

    out = io.StringIO()
    main(["query", "film", "Asterix and Cleopatra", "--jaar", "1968"], service=fast_service(KEYS, asterix_transport()), out=out)
    text = out.getvalue()
    assert "Samengevoegd:" in text and "imdb-id       tt0062687  [omdb]" in text and "rating        6.9  [omdb]" in text
    assert "Conflicten:   geen" in text
