"""Naamvoorstel voor seizoensmap en afleveringen (Breaking Bad-fixtures, geen netwerk)."""

from __future__ import annotations

from pathlib import Path

from media_tools.application.services.folder_details import inspect_folder
from media_tools.application.services.folder_identification import ScanStatus
from media_tools.application.services.series_details import (
    lookup_season,
    season_rename_ops,
    series_folder_block,
)
from media_tools.domain.target_names import (
    episode_file_name,
    episode_name_complete,
    episode_span,
    season_folder_name,
    season_name_problems,
)
from media_tools.infrastructure.filesystem.folder_scanner import list_entries
from tests.fakes import fast_service
from tests.unit.test_episodes import KEYS, transport


def test_seizoens_en_afleveringsnamen() -> None:
    assert season_folder_name("Bones", 1, 2005, "tt0460627", 12345) == "Bones Season 01 (2005) [imdbid-tt0460627] [tvdbs-12345]"
    assert season_name_problems("Bones Season 01 (2005) [imdbid-tt0460627] [tvdbs-12345]") == []
    assert season_name_problems("Season 1") == ["geen 'Season NN'", "geen jaartal", "geen IMDb-ID", "geen TVDB-seizoen-ID"]
    assert episode_span(1, (1, 2)) == "S01E01-E02" and episode_span(1, (1, 3)) == "S01E01E03"
    name = episode_file_name("Bones", 1, (1,), "Pilot", 2005, "tt0756254", 305813, ".MKV")
    assert name == "Bones - S01E01 - Pilot - (2005) - [imdbid-tt0756254] - [tvdbep-305813].mkv"
    assert episode_name_complete(name) and not episode_name_complete("bones.s01e01.mkv")


def _season(tmp_path: Path, *files: str, series: str = "Breaking Bad (2008)") -> Path:
    d = tmp_path / series / "Season 1"
    d.mkdir(parents=True)
    for f in files:
        (d / f).write_bytes(b"")
    return d


def test_voorstel_seizoen_met_afleveringen_en_ondertitels(tmp_path: Path) -> None:
    d = _season(tmp_path, "breaking.bad.s01e01.720p.mkv", "breaking.bad.s01e01.720p.nl.srt", "breaking.bad.s01e02.mkv", "random.mkv")
    details = inspect_folder("series", d.name, str(d), 2, list_entries)
    proposal = lookup_season(fast_service(KEYS, transport()), details)
    assert proposal.folder_name == "Breaking Bad Season 01 (2008) [imdbid-tt0903747] [tvdbs-30273]"
    assert proposal.status is ScanStatus.CHECK  # random.mkv heeft geen nummer
    by_video = {ep.video: ep for ep in proposal.episodes}
    pilot = by_video["breaking.bad.s01e01.720p.mkv"]
    assert pilot.new == "Breaking Bad - S01E01 - Pilot - (2008) - [imdbid-tt0959621] - [tvdbep-349232].mkv"
    assert pilot.subtitles == (("breaking.bad.s01e01.720p.nl.srt", "Breaking Bad - S01E01 - Pilot - (2008) - [imdbid-tt0959621] - [tvdbep-349232].nl.srt"),)
    assert by_video["random.mkv"].new is None

    ops, notes = season_rename_ops(details, proposal)
    assert [op.kind for op in ops] == ["aflevering", "ondertitel", "aflevering", "seizoen"]  # map als laatste
    # de seriemap is nog niet in orde: dan mag het seizoen niet hernoemd worden
    assert proposal.series_folder_name == "Breaking Bad (2008) [imdbid-tt0903747]"
    block = series_folder_block(details, proposal)
    assert block and "hernoem eerst de seriemap 'Breaking Bad (2008)' naar 'Breaking Bad (2008) [imdbid-tt0903747]'" in block
    assert any("random.mkv" in n for n in notes)
    assert all(Path(op.src).exists() for op in ops)  # er is niets hernoemd


def test_seizoen_zonder_nummer(tmp_path: Path) -> None:
    d = tmp_path / "Breaking Bad (2008)" / "Diversen"
    d.mkdir(parents=True)
    details = inspect_folder("series", d.name, str(d), 2, list_entries)
    assert details.season_number is None and "geen seizoennummer in de mapnaam" in details.problems
    assert lookup_season(fast_service(KEYS, transport()), details).folder_name is None


def test_seizoen_hernoemen_na_seriemap(tmp_path: Path) -> None:
    """Seriemap in orde -> seizoen en afleveringen via het generieke mechanisme, en terugdraaien."""
    from media_tools.application.services.rename import RenameService
    from media_tools.infrastructure.filesystem.renamer import (
        JsonlRenameLog,
        LocalFileSystem,
    )

    serie = "Breaking Bad (2008) [imdbid-tt0903747]"
    d = _season(tmp_path, "breaking.bad.s01e01.720p.mkv", "breaking.bad.s01e01.720p.nl.srt", series=serie)
    details = inspect_folder("series", d.name, str(d), 2, list_entries)
    proposal = lookup_season(fast_service(KEYS, transport()), details)
    assert series_folder_block(details, proposal) is None
    ops, _ = season_rename_ops(details, proposal)
    service = RenameService(LocalFileSystem(), JsonlRenameLog(tmp_path / "log.jsonl"))
    prepared, problems = service.prepare(ops)
    assert problems == []
    assert service.apply(prepared).ok
    season = tmp_path / serie / "Breaking Bad Season 01 (2008) [imdbid-tt0903747] [tvdbs-30273]"
    assert sorted(p.name for p in season.iterdir()) == [
        "Breaking Bad - S01E01 - Pilot - (2008) - [imdbid-tt0959621] - [tvdbep-349232].mkv",
        "Breaking Bad - S01E01 - Pilot - (2008) - [imdbid-tt0959621] - [tvdbep-349232].nl.srt",
    ]
    assert service.undo(service.last_undoable()).ok and d.exists()


def test_aflevering_zonder_eigen_imdb_krijgt_serie_imdb(tmp_path: Path) -> None:
    """Besluit Jeroen 12-12-2026: geen eigen IMDb-ID -> die van de serie, plus de eigen tvdbep."""
    import copy

    from tests.unit.test_episodes import (
        HttpRequest,
        breaking_bad,
        fixture,
        omdb,
        resp,
        tvdb_pages,
    )

    season_json = copy.deepcopy(fixture("omdb/season_1.json"))
    for ep in season_json["Episodes"]:
        if ep["Episode"] == "2":
            ep["imdbID"] = "N/A"

    def omdb_zonder_e02(request: HttpRequest):
        if request.params.get("i") == "tt0903747" and "Season" in request.params:
            return resp(200, season_json)
        return omdb(request)

    t = (breaking_bad()
         .add("GET", "/", omdb_zonder_e02)
         .add("GET", "/v4/series/81189/episodes/official", tvdb_pages)
         .add("GET", "/3/tv/1396/season/1", resp(200, fixture("tmdb/season_1.json")))
         .add("GET", "/shows/169/episodes", resp(200, fixture("tvmaze/episodes.json"))))
    d = _season(tmp_path, "breaking.bad.s01e01.mkv", "breaking.bad.s01e02.mkv")
    details = inspect_folder("series", d.name, str(d), 2, list_entries)
    proposal = lookup_season(fast_service(KEYS, t), details)
    by_video = {ep.video: ep for ep in proposal.episodes}
    e01, e02 = by_video["breaking.bad.s01e01.mkv"], by_video["breaking.bad.s01e02.mkv"]
    assert "[imdbid-tt0959621]" in e01.new and not e01.imdb_from_series
    assert "[imdbid-tt0903747]" in e02.new and "[tvdbep-" in e02.new and e02.imdb_from_series
    assert "IMDb-ID van de serie" in e02.note
    assert any("1 aflevering zonder eigen IMDb-ID" in n for n in proposal.notes)
