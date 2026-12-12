"""Doelnamen, mapdetails en het (niet uitgevoerde) hernoemplan voor het detailpaneel."""

from __future__ import annotations

from pathlib import Path

from media_tools.application.services.folder_details import (
    FolderType,
    inspect_folder,
    lookup,
    proposed_name,
    rename_plan,
)
from media_tools.application.services.folder_identification import ScanStatus
from media_tools.application.services.identification_service import (
    IdentificationService,
)
from media_tools.domain.folder_names import parse_folder_name
from media_tools.domain.target_names import (
    movie_file_name,
    movie_folder_name,
    name_problems,
    safe_title,
    series_folder_name,
)
from media_tools.infrastructure.filesystem.folder_scanner import list_entries
from tests.fakes import fast_service
from tests.unit.test_identification import KEYS, asterix_transport


def test_doelnamen_volgens_voorbeeld() -> None:
    assert movie_folder_name("Ballerina", 2025, "tt7181546") == "Ballerina (2025) [imdbid-tt7181546]"
    assert movie_file_name("Ballerina", 2025, "tt7181546", ".MKV") == "Ballerina (2025) [imdbid-tt7181546].mkv"
    assert series_folder_name("Bones", 2005, "tt0460627") == "Bones (2005) [imdbid-tt0460627]"
    assert movie_folder_name("Ballerina", 2025, None) == "Ballerina (2025)"


def test_veilige_titel_voor_windows() -> None:
    assert safe_title("Mission: Impossible") == "Mission Impossible"
    assert safe_title('What? "Now"/Then.') == "What_ _Now_ Then"


def test_naamcontrole() -> None:
    assert name_problems("Ballerina (2025) [imdbid-tt7181546]") == []
    assert name_problems("Atomic Blonde") == ["geen jaartal", "geen IMDb-ID"]
    assert name_problems("Heat (1995)") == ["geen IMDb-ID"]
    assert name_problems("Heat (1995) {imdb-tt0113277}")[0].startswith("opmaak wijkt af")
    assert name_problems("Bones (2005) [imdbid-tt0460627]") == []


def _film(tmp_path: Path, folder: str, *files: str) -> Path:
    path = tmp_path / "Action" / folder
    path.mkdir(parents=True)
    for f in files:
        (path / f).write_bytes(b"")
    return path


def test_inspect_film_compleet_en_mediabestand(tmp_path: Path) -> None:
    name = "Ballerina (2025) [imdbid-tt7181546]"
    ok = _film(tmp_path, name, name + ".mkv", "Ballerina.nl.srt")
    details = inspect_folder("films", name, str(ok), 2, list_entries)
    assert details.type is FolderType.MOVIE and details.complete
    assert details.video_files == (name + ".mkv",)

    other = _film(tmp_path, "Heat (1995) [imdbid-tt0113277]", "heat.1995.1080p.mkv")
    details = inspect_folder("films", other.name, str(other), 2, list_entries)
    assert details.problems == ("mediabestand heet anders dan de map",)


def test_inspect_genre_serie_en_seizoen(tmp_path: Path) -> None:
    genre = tmp_path / "Action"
    (genre / "Heat (1995)").mkdir(parents=True)
    assert inspect_folder("films", "Action", str(genre), 1, list_entries).type is FolderType.GROUP
    assert inspect_folder("films", "root", str(tmp_path), 0, list_entries).type is FolderType.GROUP
    serie = inspect_folder("series", "Bones (2005)", "x", 1, list_entries)
    assert serie.type is FolderType.SERIES and serie.problems == ("geen IMDb-ID",)
    # bestaande seriemappen met accolades worden herkend, maar krijgen het nieuwe formaat
    oud = inspect_folder("series", "Bones (2005) {imdb-tt0460627}", "x", 1, list_entries)
    assert oud.problems[0].startswith("opmaak wijkt af")
    assert parse_folder_name("Bones (2005) {imdb-tt0460627}").ids.imdb == "tt0460627"
    season_dir = tmp_path / "Bones (2005)" / "Season 01"
    season_dir.mkdir(parents=True)
    (season_dir / "bones.s01e01.mkv").write_bytes(b"")
    season = inspect_folder("series", "Season 01", str(season_dir), 2, list_entries)
    assert season.type is FolderType.SEASON and season.season_number == 1
    assert "1 afleveringsnaam niet volledig" in season.problems
    (tmp_path / "Bones (2005)" / "Extras").mkdir()
    assert inspect_folder("series", "Extras", str(tmp_path / "Bones (2005)" / "Extras"), 2, list_entries).type is FolderType.GROUP


def test_hernoemplan_map_en_videobestand(tmp_path: Path) -> None:
    path = _film(tmp_path, "Atomic Blonde", "atomic.blonde.2017.mkv")
    details = inspect_folder("films", "Atomic Blonde", str(path), 2, list_entries)
    plan = rename_plan(details, "Atomic Blonde", 2017, "tt2406566")
    assert [(s.what, s.old, s.new) for s in plan.steps] == [
        ("map", "Atomic Blonde", "Atomic Blonde (2017) [imdbid-tt2406566]"),
        ("bestand", "atomic.blonde.2017.mkv", "Atomic Blonde (2017) [imdbid-tt2406566].mkv"),
    ]
    assert plan.has_changes and not plan.notes
    assert path.exists() and (path / "atomic.blonde.2017.mkv").exists()  # er is niets hernoemd


def test_hernoemplan_meerdere_videos_en_zonder_imdb(tmp_path: Path) -> None:
    path = _film(tmp_path, "Kill Bill", "cd1.mkv", "cd2.mkv")
    details = inspect_folder("films", "Kill Bill", str(path), 2, list_entries)
    plan = rename_plan(details, "Kill Bill", 2003, None)
    assert len(plan.steps) == 1
    assert any("2 videobestanden" in n for n in plan.notes) and any("geen IMDb-ID" in n for n in plan.notes)


def test_lookup_geeft_voorstel_met_imdb(tmp_path: Path) -> None:
    name = "Asterix and Cleopatra (1968)"
    path = _film(tmp_path, name, "asterix.avi")
    details = inspect_folder("films", name, str(path), 2, list_entries)
    proposal = lookup(IdentificationService(fast_service(KEYS, asterix_transport())), details)
    assert proposal.status is ScanStatus.OK and proposal.imdb == "tt0062687" and proposal.year == 1968
    assert proposed_name(details, proposal.title, proposal.year, proposal.imdb).endswith("(1968) [imdbid-tt0062687]")


def test_3d_videobestand_krijgt_3d_achter_de_titel(tmp_path: Path) -> None:
    from media_tools.domain.target_names import three_d_title, video_stem_for_folder

    assert movie_file_name("Avatar", 2009, "tt0499549", ".MKV", three_d=True) == "Avatar 3D (2009) [imdbid-tt0499549].mkv"
    assert three_d_title("Avatar 3D") == "Avatar 3D" and three_d_title("Up") == "Up 3D"
    name = "Avatar (2009) [imdbid-tt0499549]"
    assert video_stem_for_folder(name, three_d=True) == "Avatar 3D (2009) [imdbid-tt0499549]"
    # 3D-map: map zonder 3D, video met 3D = compleet
    ok = _film(tmp_path, name, "Avatar 3D (2009) [imdbid-tt0499549].mkv")
    assert inspect_folder("3d", name, str(ok), 1, list_entries).complete
    # zelfde naam als de map is in 3D juist niet goed
    old = _film(tmp_path / "b", name, name + ".mkv")
    details = inspect_folder("3d", name, str(old), 1, list_entries)
    assert details.problems == ("mediabestand heet anders dan de map",)
    plan = rename_plan(details, "Avatar", 2009, "tt0499549")
    assert [(s.what, s.new) for s in plan.steps] == [
        ("map", name), ("bestand", "Avatar 3D (2009) [imdbid-tt0499549].mkv")]


def test_bijbestanden_van_de_mediaplayer_gaan_mee(tmp_path: Path) -> None:
    from media_tools.application.services.folder_details import companion_suffix

    assert companion_suffix("Heat-poster.JPG", "Heat") == "-poster.jpg"
    assert companion_suffix("Heat.nfo", "Heat") == ".nfo"
    assert companion_suffix("Heat (1995).nfo", "Heat") is None  # meer dan een achtervoegsel
    assert companion_suffix("Heat.1995.nfo", "Heat") is None
    assert companion_suffix("Heatwave.nfo", "Heat") is None
    path = _film(tmp_path, "Heat (1995)", "heat.mkv", "heat.nl.srt", "heat.nfo", "heat-fanart.jpg",
                 "Heat (1995)-poster.jpg", "folder.jpg", "Thumbs.db", "desktop.ini")
    details = inspect_folder("films", "Heat (1995)", str(path), 2, list_entries)
    assert details.other_files == ("folder.jpg", "Heat (1995)-poster.jpg", "heat-fanart.jpg", "heat.nfo")
    plan = rename_plan(details, "Heat", 1995, "tt0113277")
    new = "Heat (1995) [imdbid-tt0113277]"
    assert [(s.what, s.old, s.new) for s in plan.steps if s.what == "bijbestand"] == [
        ("bijbestand", "Heat (1995)-poster.jpg", new + "-poster.jpg"),
        ("bijbestand", "heat-fanart.jpg", new + "-fanart.jpg"),
        ("bijbestand", "heat.nfo", new + ".nfo"),
    ]
    assert any("'folder.jpg'" in n and "blijft ongewijzigd" in n for n in plan.notes)
