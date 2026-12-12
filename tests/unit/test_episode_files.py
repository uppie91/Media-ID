"""Afleveringsbestanden: naamparser, dekking per seizoen en controle tegen de provider. Offline."""

from __future__ import annotations

import io
import json
import os

import pytest

from media_tools.application.services.episode_files import check_episode_files, coverage
from media_tools.application.services.episode_service import EpisodeLine
from media_tools.application.services.folder_identification import ScanStatus
from media_tools.domain.episode_names import parse_episode_filename, parse_subtitle_filename, subtitle_belongs_to
from media_tools.infrastructure.filesystem.folder_scanner import list_media_files

BR = "Buck Rogers in the 25th Century"


def br(number, title, tvdbep):
    return f"{BR} - S01E{number:02d} - {title} - (1979) - {{imdb-tt0078579}} - {{tvdbep-{tvdbep}}}.mkv"


@pytest.mark.parametrize("name, season, episodes, title", [
    (br(6, "The Plot to Kill a City (1)", 147886), 1, (6,), "The Plot to Kill a City (1)"),
    ("Show.S01E01.Pilot.1080p.WEB-DL.x264.mkv", 1, (1,), "Pilot"),
    ("Show - 1x01 - Pilot.mkv", 1, (1,), "Pilot"),
    ("Episode 5.mkv", None, (5,), None),
    ("Aflevering 12.avi", None, (12,), None),
    ("Show S01E01E02 Title.mkv", 1, (1, 2), "Title"),
    ("Show - S01E01-E02 - Title.mkv", 1, (1, 2), "Title"),
    ("Show - S01E01-02 - Title.mkv", 1, (1, 2), "Title"),
    ("Show - S01E01-S01E02 - Title.mkv", 1, (1, 2), "Title"),
    ("Show - 1x01-02 - Title.mkv", 1, (1, 2), "Title"),
    ("Show - S01E01-03.mkv", 1, (1, 2, 3), None),
    ("Doctor Who - S00E05 - The Christmas Invasion.mkv", 0, (5,), "The Christmas Invasion"),
    ("Bones - S01E10 - The Man in the Fallout Shelter - (2005).mkv", 1, (10,), "The Man in the Fallout Shelter"),
])
def test_parser(name, season, episodes, title):
    p = parse_episode_filename(name)
    assert (p.season, p.episodes, p.title) == (season, episodes, title)


def test_parser_ids_deel_cut_datum():
    p = parse_episode_filename(br(6, "The Plot to Kill a City (1)", 147886))
    assert (p.series, p.year, p.imdb, p.tvdb_episode, p.part) == (BR, 1979, "tt0078579", 147886, 1)
    p = parse_episode_filename("Show - S02E03 - Title Part 2 - Extended.mkv")
    assert (p.part, p.cut) == (2, "Extended")
    p = parse_episode_filename("Show - 2010-12-25 - Christmas Special.mkv")
    assert p.episodes == () and p.aired == "2010-12-25" and p.special
    assert parse_episode_filename("Episode 5.mkv", default_season=3).season == 3
    assert parse_episode_filename("Show 720p.mkv").episodes == ()


def test_ondertitels():
    s = parse_subtitle_filename("Show - S01E01 - T.en.forced.srt")
    assert (s.video_stem, s.language, s.flags) == ("Show - S01E01 - T", "en", ("forced",))
    assert subtitle_belongs_to(s, "Show - S01E01 - T.mkv") and not subtitle_belongs_to(s, "Show - S01E02 - T.mkv")
    assert parse_subtitle_filename("Video.srt").language is None


def line(n, title, tvdb, imdb=None):
    ids = {"tvdb": tvdb} | ({"imdb": imdb} if imdb else {})
    return EpisodeLine(n, title, None, None, ids, {})


LINES = (
    line(1, "Awakening (1)", 147881), line(2, "Awakening (2)", 147882), line(3, "Planet of the Slave Girls", 147883),
    line(4, "Vegas in Space", 147884), line(5, "The Plot to Kill a City (1)", 147885), line(6, "The Plot to Kill a City (2)", 147886),
)


def test_dekking_telt_afleveringsnummers():
    names = ("S01E01E02 - A.mkv", "S01E03 - B.mkv", "S01E03 - B kopie.mkv", "S01E07 - X.mkv", "readme.mkv", "S02E01.mkv")
    cov = coverage(names, 1, (1, 2, 3, 4, 5, 6))
    assert cov.missing == (4, 5, 6) and cov.duplicates == {3: 2} and cov.extra == (7,) and cov.unparsed == 1
    assert cov.other_season == 1 and cov.multi == 1 and not cov.complete
    assert "ontbreekt: E04-E06" in cov.summary() and "E03 (2x)" in cov.summary()
    assert coverage(("S01E01E02.mkv", "S01E03.mkv"), 1, (1, 2, 3)).complete


def run_check(names, subs=()):
    return check_episode_files([(n, f"/m/{n}") for n in names], list(subs), 1, LINES, "tt0078579")


def test_ids_en_titel_worden_gecontroleerd():
    files = [
        br(1, "Awakening", 147881),                       # titel zonder (1): klopt, tvdbep klopt
        br(3, "Planet of the Slave Girls", 147883),
        br(5, "Vegas in Space", 147885),                  # titel hoort bij E04
        br(6, "The Plot to Kill a City (1)", 147886),     # tvdbep hoort bij E06, maar titel bij E05
    ]
    results, cov = run_check(files, [os.path.splitext(files[0])[0] + ".nl.srt"])
    r = {x.parsed.episodes[0]: x for x in results}
    assert r[1].status is ScanStatus.OK and "tvdbep klopt" in r[1].remark and "imdb (serie) klopt" in r[1].remark
    assert r[1].subtitles == ("nl",) and r[1].tvdb_ids == (147881,)
    assert r[5].status is ScanStatus.CHECK and "titel bij tvdb: The Plot to Kill a City (1)" in r[5].remark
    assert r[6].status is ScanStatus.CHECK and "titel bij tvdb" in r[6].remark
    assert cov.missing == (2, 4)


def test_verkeerd_tvdbep_zegt_waar_het_wel_hoort():
    results, _ = run_check([br(3, "Planet of the Slave Girls", 147884), br(4, "Vegas in Space", 999)])
    r = {x.parsed.episodes[0]: x for x in results}
    assert r[3].status is ScanStatus.MISMATCH and "tvdbep-147884 hoort bij E04 'Vegas in Space'" in r[3].remark
    assert "E03 is tvdbep-147883" in r[3].remark
    assert r[4].status is ScanStatus.MISMATCH and "niet in dit seizoen" in r[4].remark


def test_verkeerd_imdb_onbekend_nummer_en_dubbel():
    results, _ = run_check([
        f"{BR} - S01E01 - Awakening - {{imdb-tt1111111}}.mkv",
        "Show - S01E09 - Bestaat niet.mkv",
        "Show - S01E03 - Planet of the Slave Girls.mkv",
        "Show - S01E03 - Planet of the Slave Girls (2).mkv",
        "zonder nummer.mkv",
        "Show - S02E04 - Vegas in Space.mkv",
    ])
    by_name = {x.name: x for x in results}
    assert by_name[f"{BR} - S01E01 - Awakening - {{imdb-tt1111111}}.mkv"].status is ScanStatus.MISMATCH
    assert by_name["Show - S01E09 - Bestaat niet.mkv"].status is ScanStatus.ERROR
    assert "E03 ook in" in by_name["Show - S01E03 - Planet of the Slave Girls.mkv"].remark
    assert by_name["zonder nummer.mkv"].status is ScanStatus.ERROR
    assert by_name["Show - S02E04 - Vegas in Space.mkv"].status is ScanStatus.CHECK


def test_dubbele_aflevering_dekt_twee_nummers():
    results, cov = run_check(["Show - S01E01E02 - Awakening.mkv"])
    assert results[0].tvdb_ids == (147881, 147882) and "dubbele aflevering E01-E02" in results[0].remark
    assert results[0].status is ScanStatus.OK and cov.missing == (3, 4, 5, 6)


def test_bestanden_een_submap_diep(tmp_path):
    (tmp_path / "Season 01" / "Extra").mkdir(parents=True)
    (tmp_path / "Season 01" / "Extra" / "Diep").mkdir()
    for p in ("Season 01/a.mkv", "Season 01/a.nl.srt", "Season 01/Extra/b.mp4", "Season 01/Extra/Diep/c.mkv", "Season 01/x.nfo"):
        (tmp_path / p).write_text("")
    videos, subs = list_media_files(str(tmp_path / "Season 01"))
    assert sorted(v.name for v in videos) == ["a.mkv", "b.mp4"] and [s.name for s in subs] == ["a.nl.srt"]
    with pytest.raises(OSError):
        list_media_files(str(tmp_path / "bestaat niet"))


def test_seizoensscan_telt_nummers_niet_bestanden():
    from media_tools.application.services.season_folders import match_season_folders
    from media_tools.domain.folder_names import ScannedFolder, parse_folder_name
    from tests.unit.test_seasons import IDS, doctor_who

    names = tuple(f"Show - S01E{n:02d} - T.mkv" for n in range(1, 13)) + ("Show - S01E01 - T (kopie).mkv",)
    folder = ScannedFolder("/x/S/Season 01", "Season 01", "S/Season 01", parse_folder_name("Season 01"), videos=13, video_names=names)
    r = next(x for x in match_season_folders(doctor_who(), IDS, (folder,)) if x.folder is folder)
    assert r.status is ScanStatus.CHECK and "ontbreekt: E13" in r.remark and "E01 (2x)" in r.remark


# --- CLI ---------------------------------------------------------------------------

def test_cli_scan_afleveringen(tmp_path, monkeypatch):
    import media_tools.cli_episodes as ce
    from media_tools.application.services.episode_service import SeasonEpisodes
    from media_tools.application.services.folder_identification import FolderResult
    from media_tools.application.services.season_service import SeasonIdentification
    from media_tools.cli import main
    from media_tools.domain.models import LookupStatus, ProviderIds, ProviderName, SeasonOrder
    from media_tools.infrastructure.config.credentials import Credentials
    from tests.fakes import FakeTransport, fast_service

    season_dir = tmp_path / f"{BR} (1979) {{imdb-tt0078579}}" / f"{BR} Season 01 (1979) {{tvdbs-7596}}"
    season_dir.mkdir(parents=True)
    for n, t, e in ((1, "Awakening", 147881), (3, "Planet of the Slave Girls", 147883)):
        (season_dir / br(n, t, e)).write_text("")
    ids = ProviderIds(imdb="tt0078579", tmdb=2443, tvdb=74523)
    season = SeasonIdentification(1, "regulier", SeasonOrder.OFFICIAL, ids, LookupStatus.FOUND, {ProviderName.TVDB: 7596})

    monkeypatch.setattr(ce, "identify_folder", lambda ident, folder, **kw: FolderResult(folder, ScanStatus.OK, BR, 1979, ids))
    monkeypatch.setattr(ce.SeasonService, "season", lambda self, i, n, o: season)
    monkeypatch.setattr(ce.EpisodeService, "episodes", lambda self, s: SeasonEpisodes(s, LookupStatus.FOUND, 1979, "en", LINES, {}))
    out = io.StringIO()
    code = main(["scan", "afleveringen", str(season_dir)], service=fast_service(Credentials(), FakeTransport()), out=out)
    text = out.getvalue()
    assert code == 0
    assert "Seizoen:  1 (official)  tvdb=7596" in text
    assert "Afleveringen: 2 van 6 bij tvdb in 2 bestanden; ontbreekt: E02, E04-E06" in text
    out = io.StringIO()
    main(["scan", "afleveringen", str(season_dir), "--json"], service=fast_service(Credentials(), FakeTransport()), out=out)
    data = json.loads(out.getvalue())
    assert data["dekking"]["ontbreekt"] == [2, 4, 5, 6] and data["bestanden"][0]["tvdbep"] == [147881]


def test_cli_afleveringen_zonder_seizoennummer(tmp_path, capsys):
    from media_tools.cli import main
    from media_tools.infrastructure.config.credentials import Credentials
    from tests.fakes import FakeTransport, fast_service

    (tmp_path / "Serie" / "Diversen").mkdir(parents=True)
    code = main(["scan", "afleveringen", str(tmp_path / "Serie" / "Diversen")], service=fast_service(Credentials(), FakeTransport()), out=io.StringIO())
    assert code == 2 and "--seizoen" in capsys.readouterr().err
