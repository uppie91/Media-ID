"""Commandline-tool om de providers rechtstreeks te bevragen.

Voorbeelden::

    media-id gui                                            (grafische app)
    media-id status
    media-id config pad
    media-id config init
    media-id query film "The Matrix" --jaar 1999            (identificeert: kiest kandidaat en haalt alle ID's op)
    media-id query film "The Matrix" --zoeken               (alleen ruwe zoekresultaten)
    media-id query film --imdb tt0133093
    media-id query serie "Breaking Bad"
    media-id query serie "Doctor Who"                       (meerdere treffers: genummerde keuzelijst)
    media-id query serie "Doctor Who" --keuze 2             (kies zonder te vragen)
    media-id query serie --imdb tt0903747
    media-id query serie "Doctor Who" --jaar 2005 --seizoen 0      (seizoen-ID's; 0 = specials)
    media-id query serie "Doctor Who" --jaar 2005 --seizoenen      (alle seizoenen naast elkaar)
    media-id query serie --imdb tt0436992 --seizoen 3
    media-id query serie --tvmaze 210 --seizoenen
    media-id query serie "Doctor Who" --jaar 2005 --afleveringen              (kies een seizoen uit de lijst)
    media-id query serie "Doctor Who" --jaar 2005 --afleveringen --seizoen 1  (direct seizoen 1)
    media-id query seizoenen --tvdb 81189 --volgorde dvd
    media-id query afleveringen --imdb tt0903747 --seizoen 1
    media-id scan films --max 20                            (mappen uit config.json; alleen-lezen)
    media-id scan series --seizoenen --max 5                (seizoensmappen met seizoen-ID's)
    media-id scan afleveringen "Buck Rogers" --seizoen 1               (serie zoeken in de seriepaden uit config.json)
    media-id scan afleveringen "\\\\RASNAS\\TVShows-on-RasNas12\\Bones (2005)\\Bones Season 01"   (bestanden vs TVDB)
    media-id scan films --pad "\\\\RASNAS\\Films-on-RasNas12" --csv films.csv
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any, TextIO

from media_tools.application.services.comparison import (
    compare_episodes,
    compare_seasons,
)
from media_tools.application.services.episode_service import (
    EpisodeService,
    SeasonEpisodes,
)
from media_tools.application.services.identification_service import (
    IdentificationService,
    matches_title,
    merged_meta,
)
from media_tools.application.services.metadata_query_service import MetadataQueryService
from media_tools.application.services.season_service import (
    NO_SPECIALS,
    SeasonIdentification,
    SeasonOverview,
    SeasonService,
)
from media_tools.domain.models import (
    Candidate,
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
    normalize_imdb_id,
)
from media_tools.domain.titles import format_title_year
from media_tools.infrastructure.config.app_config import (
    ConfigError,
    default_config_path,
    load_app_config,
    write_config_template,
)
from media_tools.infrastructure.config.credentials import (
    CredentialsError,
    default_secrets_path,
    load_credentials,
    write_template,
)

STATUS_LABEL = {
    "found": "OK",
    "not_found": "niet gevonden",
    "not_configured": "geen sleutel",
    "auth_failed": "sleutel geweigerd",
    "rate_limited": "limiet bereikt",
    "unavailable": "onbereikbaar",
    "invalid_input": "ongeldige invoer",
    "invalid_response": "onverwacht antwoord",
    "unsupported": "n.v.t.",
    "cancelled": "geannuleerd",
}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="media-id", description="Media-ID: metadata opvragen bij TMDb, OMDb, TVDB en TVMaze.")
    p.add_argument("--version", action="store_true", help="toon versie")
    p.add_argument("-v", "--verbose", action="store_true", help="toon HTTP-logregels (zonder sleutels)")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("gui", help="start de grafische app (startvenster met Films, 3D en Series)")

    st = sub.add_parser("status", help="controleer per provider of de sleutel werkt")
    st.add_argument("--json", action="store_true")

    cfg = sub.add_parser("config", help="sleutelbestand (secrets.json) en instellingen (config.json) beheren")
    cfg.add_argument("actie", choices=["pad", "init", "toon"],
                     help="pad: toon locaties; init: maak lege bestanden aan (overschrijft nooit); toon: ingevulde sleutels en mediapaden")

    sc = sub.add_parser("scan", help="scan mediamappen (alleen-lezen) en zoek per map de ID's")
    sc.add_argument("soort", choices=["films", "3d", "series", "afleveringen"],
                    help="films/3d/series: paden uit config.json; afleveringen: één seizoensmap (geef de map op)")
    sc.add_argument("map", nargs="?",
                    help='afleveringen: (een deel van) de serienaam, bijv. "Buck Rogers", of het volledige pad van een serie- of seizoensmap')
    sc.add_argument("--keuze", type=int, help="afleveringen: kies nummer N uit de lijst met gevonden series zonder te vragen")
    sc.add_argument("--seizoen", type=int, help="afleveringen: seizoennummer als het niet uit de mapnaam te halen is")
    sc.add_argument("--pad", action="append", help="scan dit pad in plaats van de paden uit config.json (mag vaker)")
    sc.add_argument("--max", type=int, help="zoek alleen de eerste N films/series op (handig om te testen)")
    sc.add_argument("--diepte", type=int, default=6, help="hoe diep genre-/collectiemappen worden doorzocht (standaard 6)")
    sc.add_argument("--csv", help="schrijf de tabel ook naar dit CSV-bestand (puntkomma's, opent in Excel)")
    sc.add_argument("--seizoenen", action="store_true", help="series: per seizoensmap het seizoennummer en de seizoen-ID's (TVDB/TMDb/TVMaze)")
    sc.add_argument("--volgorde", choices=[o.value for o in SeasonOrder], default=SeasonOrder.OFFICIAL.value, help="seizoensvolgorde bij --seizoenen en afleveringen")
    sc.add_argument("--json", action="store_true", help="uitvoer als JSON")

    ctl = sub.add_parser("controle", help="live controle van een vaste lijst lastige titels")
    ctl.add_argument("soort", choices=["series", "specials"], help="series: identificatie van lastige series; specials: echte specials vs extra's in seizoen 0")
    ctl.add_argument("--bestand", help="eigen JSON-bestand met cases (zelfde opbouw als de ingebouwde lijst)")
    ctl.add_argument("--uitgebreid", action="store_true", help="toon ook notities bij goede resultaten")

    q = sub.add_parser("query", help="vraag metadata op")
    q.add_argument("wat", choices=["film", "serie", "seizoenen", "afleveringen"])
    q.add_argument("titel", nargs="?", help="titel om op te zoeken (film/serie)")
    q.add_argument("--jaar", type=int)
    q.add_argument("--imdb")
    q.add_argument("--tmdb", type=int)
    q.add_argument("--tvdb", type=int)
    q.add_argument("--tvmaze", type=int)
    q.add_argument("--seizoen", type=int, help="serie: toon de ID's van dit seizoen (0 = specials); afleveringen: welk seizoen")
    q.add_argument("--seizoenen", action="store_true", help="serie: toon alle seizoenen met hun ID's per provider")
    q.add_argument("--extras", action="store_true", help="afleveringen van seizoen 0: toon ook de extra's (making-ofs, minisodes, ...) met de reden")
    q.add_argument("--afleveringen", action="store_true", help="serie: kies een seizoen en toon de afleveringen met hun ID's (met --seizoen N zonder te vragen)")
    q.add_argument("--volgorde", choices=[o.value for o in SeasonOrder], default=SeasonOrder.OFFICIAL.value)
    q.add_argument("--provider", action="append", choices=[n.value for n in ProviderName], help="beperk tot provider(s)")
    q.add_argument("--json", action="store_true", help="uitvoer als JSON")
    q.add_argument("--kies", action="store_true", help="film/serie: toon altijd de keuzelijst, ook als er één duidelijke match is")
    q.add_argument("--alles", action="store_true", help="film/serie: toon in de keuzelijst alle vervolgdelen en ondertitels")
    q.add_argument("--keuze", type=int, help="film/serie: kies nummer N uit de keuzelijst zonder te vragen")
    q.add_argument("--vergelijk", action="store_true", help="afleveringen: zet de providers naast elkaar en markeer verschillen")
    q.add_argument("--zoeken", action="store_true", help="film/serie: alleen de ruwe zoekresultaten per provider, zonder identificatie")
    q.add_argument("--max", type=int, default=10, help="maximaal aantal zoekresultaten per provider")
    return p


def _plain(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {k: _plain(v) for k, v in asdict(value).items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {(k.value if isinstance(k, Enum) else k): _plain(v) for k, v in value.items()}
    return value


def _ids_text(ids: ProviderIds) -> str:
    parts = [f"imdb={ids.imdb}" if ids.imdb else "", f"tmdb={ids.tmdb}" if ids.tmdb else "", f"tvdb={ids.tvdb}" if ids.tvdb else "",
             f"tvmaze={ids.tvmaze}" if ids.tvmaze else ""]
    return " ".join(p for p in parts if p)


def _line(item: Any) -> str:
    if isinstance(item, Candidate):
        return f"{format_title_year(item.title, item.year)}  {_ids_text(item.ids)}"
    if isinstance(item, (MovieRecord, SeriesRecord)):
        extra = []
        if item.rating is not None:
            extra.append(f"rating {item.rating}" + (f" ({item.votes} stemmen)" if item.votes else ""))
        if isinstance(item, MovieRecord) and item.runtime_minutes:
            extra.append(f"{item.runtime_minutes} min")
        if isinstance(item, SeriesRecord) and item.season_count:
            extra.append(f"{item.season_count} {'seizoen' if item.season_count == 1 else 'seizoenen'}")
        if item.genres:
            extra.append(", ".join(item.genres))
        return f"{format_title_year(item.title, item.year)}  {_ids_text(item.ids)}" + (f"\n      {' | '.join(extra)}" if extra else "")
    if isinstance(item, SeasonRecord):
        return f"Seizoen {item.number:>2}  [{item.order.value}]" + (f"  id={item.provider_season_id}" if item.provider_season_id else "") + (f"  {item.name}" if item.name else "")
    if isinstance(item, EpisodeRecord):
        return f"S{item.season:02d}E{item.number:02d}  {item.title or '-'}" + (f"  ({item.aired})" if item.aired else "")
    return str(item)


def _print_results(results: Mapping[ProviderName, LookupResult], out: TextIO, limit: int) -> None:
    for name, result in results.items():
        label = STATUS_LABEL.get(result.status.value, result.status.value)
        header = f"[{name.value.upper()}] {label}"
        if result.retries:
            header += f" (na {result.retries} herhaalde {'poging' if result.retries == 1 else 'pogingen'})"
        if result.message and not result.ok:
            header += f": {result.message}"
        print(header, file=out)
        if result.ok:
            if result.message:
                print(f"    {result.message}", file=out)
            value = result.value
            if isinstance(value, tuple):
                shown = value[:limit] if limit and value and isinstance(value[0], Candidate) else value
                for item in shown:
                    print(f"    {_line(item)}", file=out)
                if len(shown) < len(value):
                    print(f"    ... en nog {len(value) - len(shown)}", file=out)
            elif isinstance(value, str):
                if value != result.message:
                    print(f"    {value}", file=out)
            elif value is not None:
                print(f"    {_line(value)}", file=out)
        print(file=out)


def _ids_from_args(args: argparse.Namespace) -> ProviderIds | None:
    if args.imdb is not None and normalize_imdb_id(args.imdb) is None:
        raise SystemExit(f"Ongeldig IMDb-ID: {args.imdb} (verwacht zoiets als tt0133093)")
    ids = ProviderIds(imdb=normalize_imdb_id(args.imdb), tmdb=args.tmdb, tvdb=args.tvdb, tvmaze=args.tvmaze)
    return None if ids.is_empty() else ids


_META_LABELS = {
    "title": "titel", "original_title": "orig. titel", "year": "jaar", "overview": "overview", "runtime_minutes": "looptijd",
    "genres": "genres", "rating": "rating", "votes": "stemmen", "season_count": "seizoenen", "name": "naam",
    "episode_count": "afleveringen", "imdb": "imdb-id", "tmdb": "tmdb-id", "tvdb": "tvdb-id", "tvmaze": "tvmaze-id",
}
_SEVERITY_MARK = {"klein": "~", "conflict": "!", "ernstig": "!!"}


def _meta_value(name: str, value: Any) -> str:
    if isinstance(value, tuple):
        return ", ".join(str(v) for v in value)
    text = str(value)
    if name == "runtime_minutes":
        text += " min"
    return text if len(text) <= 70 else text[:67] + "..."


def _print_meta(meta: Any, out: TextIO) -> None:
    """Samengevoegde velden met bron, daaronder de conflicten."""
    if meta is None:
        return
    print("Samengevoegd:", file=out)
    for name, label in _META_LABELS.items():
        if name in ("imdb", "tmdb", "tvdb", "tvmaze") and hasattr(meta, "ids"):
            value = getattr(meta.ids, name)
        elif hasattr(meta, name):
            value = getattr(meta, name)
        else:
            continue
        if value is None or value == ():
            continue
        source = meta.sources.get(name)
        print(f"  {label:13} {_meta_value(name, value)}" + (f"  [{source.value}]" if source else ""), file=out)
    if meta.missing_fields:
        print(f"  ontbreekt:    {', '.join(_META_LABELS.get(f, f) for f in meta.missing_fields)}", file=out)
    if meta.conflicts:
        print("Conflicten:", file=out)
        for c in meta.conflicts:
            values = ", ".join(f"{p.value} {_meta_value(c.field, v)}" + (" (gekozen)" if p is c.source else "") for p, v in c.values.items())
            print(f"  {_SEVERITY_MARK.get(c.severity.value, '!'):2} {_META_LABELS.get(c.field, c.field)}: {values}  [{c.severity.value}]", file=out)
    else:
        print("Conflicten:   geen", file=out)
    print(file=out)


def print_cache_stats(service: MetadataQueryService, out: TextIO) -> None:
    """Eén regel: hoeveel opvragingen uit de cache kwamen (alleen als er een cache is)."""
    cache = getattr(service, "cache", None)
    if cache is None or not cache.stats.lookups:
        return
    st = cache.stats
    text = f"\nCache: {st.hits + st.negative_hits} van de {st.lookups} opvragingen uit de cache"
    if st.negative_hits:
        text += f" (waarvan {st.negative_hits} 'niet gevonden')"
    if st.evictions:
        text += f", {st.evictions} verwijderd wegens volle cache"
    print(text, file=out)


def _print_comparison(results: Mapping[ProviderName, LookupResult], out: TextIO) -> None:
    for name, result in results.items():
        if not result.ok:
            label = STATUS_LABEL.get(result.status.value, result.status.value)
            print(f"[{name.value.upper()}] {label}: {result.message}", file=out)
    rows = compare_episodes(results)
    providers = [p for p, r in results.items() if r.ok]
    print(file=out)
    for row in rows:
        mark = "!" if row.issues else " "
        print(f"{mark} E{row.number:02d}", file=out)
        for p in providers:
            e = row.by_provider.get(p)
            text = f"{e.title or '-'}  ({e.aired or '?'})" if e else "--- ontbreekt ---"
            print(f"      {p.value:5} {text}", file=out)
        if row.issues:
            print(f"      => {'; '.join(row.issues)}", file=out)
    problems = sum(1 for r in rows if r.issues)
    print(f"\n{len(rows)} afleveringen vergeleken, {problems} met verschillen.", file=out)


RELATED_LIMIT = 8


def _pick_from_list(ident, kind, options, args, out: TextIO, ask) -> Candidate | None:
    """Toon een genummerde keuzelijst en laat de gebruiker kiezen. ``None`` = niets gekozen.

    Bovenaan de titels die gelijk zijn aan de zoekterm, daaronder (apart) vervolgdelen en
    ondertitels; van die laatste alleen de populairste, tenzij ``--alles``.
    """
    def by_year(cands):
        return sorted(cands, key=lambda c: (c.year is None, c.year or 0))

    exact = [c for c in options if matches_title(c, args.titel)]
    related = [c for c in options if c not in exact]  # provider-volgorde = populariteit
    hidden = 0 if args.alles else max(0, len(related) - RELATED_LIMIT)
    if hidden:
        related = related[:RELATED_LIMIT]
    groups = [by_year(exact), by_year(related)]
    enriched_all = ident.candidate_ids(kind, tuple(groups[0] + groups[1]))
    enriched = list(enriched_all)

    print(f"Meerdere kandidaten voor '{args.titel}'" + (f" ({args.jaar})" if args.jaar else "") + ":\n", file=out)
    print(f"  {'nr':>3}  {'titel':40} {'jaar':>4}  {'imdb':11} {'tmdb':>8} {'tvdb':>8}  bron", file=out)
    for nr, c in enumerate(enriched, 1):
        if nr == len(groups[0]) + 1:
            print("       -- vervolgdelen en ondertitels --", file=out)
        title = c.title if len(c.title) <= 40 else c.title[:37] + "..."
        print(f"  {nr:>3}  {title:40} {c.year or '?':>4}  {c.ids.imdb or '-':11} {c.ids.tmdb or '-':>8} {c.ids.tvdb or '-':>8}  {c.provider.value}", file=out)
    if hidden:
        print(f"       (+{hidden} minder bekende titels; toon alles met --alles)", file=out)
    print(file=out)
    if args.keuze is not None:
        choice = args.keuze
    elif ask is None:
        print("Kies met --keuze N (bijv. --keuze 1), of geef een jaar op met --jaar.", file=out)
        return None
    else:
        answer = ask(f"Kies een nummer (1-{len(enriched)}, Enter = stoppen): ").strip()
        if not answer:
            print("Niets gekozen.", file=out)
            return None
        if not answer.isdigit():
            print(f"'{answer}' is geen nummer.", file=out)
            return None
        choice = int(answer)
    if not 1 <= choice <= len(enriched):
        print(f"Nummer {choice} bestaat niet (kies 1-{len(enriched)}).", file=out)
        return None
    print(file=out)
    return enriched[choice - 1]


def _identify_with_choice(ident: IdentificationService, kind: MediaKind, args, out: TextIO, ask, allow_list: bool = True):
    """Identificeer op titel; toon zo nodig de keuzelijst. ``None`` = gebruiker koos niets."""
    result = ident.identify(kind, args.titel, args.jaar)
    if allow_list and (args.kies or args.keuze is not None or (result.chosen is None and result.options)):
        options = ident.all_options(result) if (args.kies or args.keuze is not None) else result.options
        if options:
            picked = _pick_from_list(ident, kind, options, args, out, ask)
            if picked is None:
                return None
            result = ident.confirm(kind, picked, args.titel, args.jaar, result.searches)
    return result


def _identify(args: argparse.Namespace, kind: MediaKind, ids: ProviderIds | None, service: MetadataQueryService, out: TextIO, ask=None) -> int:
    ident = IdentificationService(service)
    if ids is not None:
        final_ids, details = ident.resolve(kind, ids)
        meta = merged_meta(kind, final_ids, details)
        if args.json:
            json.dump(_plain({"ids": final_ids, "meta": meta, "details": details}), out, indent=2, ensure_ascii=False)
            out.write("\n")
        else:
            print(f"ID's: {_ids_text(final_ids) or '-'}\n", file=out)
            _print_meta(meta, out)
            _print_results(details, out, args.max)
        return 0 if any(r.ok for r in details.values()) else 1

    result = _identify_with_choice(ident, kind, args, out, ask, allow_list=not args.json)
    if result is None:
        return 1
    if args.json:
        json.dump(_plain(result), out, indent=2, ensure_ascii=False)
        out.write("\n")
        return 0 if result.status is LookupStatus.FOUND else 1
    if result.chosen is not None:
        c = result.chosen
        print(f"Gevonden: {format_title_year(c.title, c.year)}", file=out)
        print(f"ID's:     {_ids_text(result.ids) or '-'}", file=out)
    else:
        print(f"Niet eenduidig geïdentificeerd: {args.titel}" + (f" ({args.jaar})" if args.jaar else ""), file=out)
    for note in result.notes:
        print(f"  - {note}", file=out)
    for warning in result.warnings:
        print(f"  ! LET OP: {warning}", file=out)
    if result.options:
        print("\nKandidaten:", file=out)
        for option in result.options:
            print(f"    [{option.provider.value}] {_line(option)}", file=out)
    print(file=out)
    _print_meta(result.meta, out)
    if result.details:
        _print_results(result.details, out, args.max)
    else:
        _print_results(result.searches, out, args.max)
    return 0 if result.status is LookupStatus.FOUND else 1


def _series_for_season(args, ids: ProviderIds | None, service: MetadataQueryService, out: TextIO, ask):
    """Bepaal de serie (op titel of ID) en geef (ID's, omschrijving) terug, of ``None``."""
    ident = IdentificationService(service)
    if ids is not None:
        final_ids, details = ident.resolve(MediaKind.SERIES, ids)
        label = next((format_title_year(r.value.title, r.value.year) for r in details.values() if r.ok), None)
        if label is None:
            print("Serie niet gevonden bij de providers:", file=out)
            _print_results(details, out, args.max)
            return None
        return final_ids, label
    result = _identify_with_choice(ident, MediaKind.SERIES, args, out, ask, allow_list=not args.json)
    if result is None:
        return None
    if result.chosen is None:
        print(f"Serie niet eenduidig geïdentificeerd: {args.titel}" + (f" ({args.jaar})" if args.jaar else ""), file=out)
        for note in result.notes:
            print(f"  - {note}", file=out)
        if result.options:
            print("Geef --jaar of --keuze N op (zonder --json verschijnt een keuzelijst).", file=out)
        return None
    for warning in result.warnings:
        print(f"  ! LET OP (serie): {warning}", file=out)
    return result.ids, format_title_year(result.chosen.title, result.chosen.year)


def _season_query(args, ids, service: MetadataQueryService, out: TextIO, ask, order: SeasonOrder) -> int:
    found = _series_for_season(args, ids, service, out, ask)
    if found is None:
        return 1
    series_ids, label = found
    seasons = SeasonService(service)
    if args.afleveringen:
        return _episode_query(args, series_ids, label, service, seasons, out, ask, order)
    if args.seizoenen:
        overview = seasons.overview(series_ids, order)
        if args.json:
            json.dump(_plain({"serie": label, "overzicht": overview}), out, indent=2, ensure_ascii=False)
            out.write("\n")
        else:
            _print_overview(label, overview, out)
        return 0 if overview.rows else 1
    result = seasons.season(series_ids, args.seizoen, order)
    if args.json:
        json.dump(_plain({"serie": label, "seizoen": result}), out, indent=2, ensure_ascii=False)
        out.write("\n")
    else:
        _print_season(label, result, out)
    return 0 if result.status is LookupStatus.FOUND and not result.ambiguous else 1


def _choose_season(args, label, overview: SeasonOverview, out: TextIO, ask) -> int | None:
    """Toon de seizoenenlijst met volgnummers en vraag welk seizoen. Geeft het seizoennummer."""
    _print_overview(label, overview, out, numbered=True)
    if not overview.rows:
        return None
    if ask is None:
        print("\nKies een seizoen met --seizoen N (seizoennummer, 0 = specials).", file=out)
        return None
    answer = ask(f"\nVan welk seizoen wil je de afleveringen zien? (volgnummer 1-{len(overview.rows)}, Enter = stoppen): ").strip()
    if not answer:
        print("Niets gekozen.", file=out)
        return None
    if not answer.isdigit() or not 1 <= int(answer) <= len(overview.rows):
        print(f"'{answer}' is geen geldig volgnummer (kies 1-{len(overview.rows)}).", file=out)
        return None
    print(file=out)
    return overview.rows[int(answer) - 1].number


def _without_empty_specials(overview: SeasonOverview, seasons: SeasonService, service) -> SeasonOverview:
    """Haal seizoen 0 uit de keuzelijst als het geen echte specials bevat.

    TVDB is leidend voor de seizoensindeling: heeft TVDB geen seizoen 0, dan staan eventuele
    specials in de gewone seizoenen. Heeft TVDB wel een seizoen 0 maar blijft er na het filteren
    niets over (alleen making-ofs, minisodes, ...), dan is er ook niets om te kiezen.
    """
    from dataclasses import replace

    row = next((r for r in overview.rows if r.number == 0), None)
    if row is None:
        return overview
    tvdb = overview.results.get(ProviderName.TVDB)
    if tvdb is not None and tvdb.ok and not row.by_provider.get(ProviderName.TVDB):
        reason = "TVDB heeft geen seizoen 0 voor deze serie"
    else:
        season = seasons.season(overview.series_ids, 0, overview.order)
        if season.status is not LookupStatus.FOUND or season.ambiguous:
            return overview
        episodes = EpisodeService(service).episodes(season)
        if episodes.lines or episodes.status is not LookupStatus.FOUND and not episodes.extras:
            return overview
        reason = f"alleen extra's ({len(episodes.extras)}), geen echte specials"
    rows = tuple(r for r in overview.rows if r.number != 0)
    return replace(overview, rows=rows, notes=(*overview.notes, f"Seizoen 0 niet in de lijst: {reason}"))


def _episode_query(args, series_ids, label, service, seasons: SeasonService, out: TextIO, ask, order: SeasonOrder) -> int:
    number = args.seizoen
    if number is None:
        if args.json:
            print("Geef bij --json ook --seizoen N op.", file=sys.stderr)
            return 2
        overview = _without_empty_specials(seasons.overview(series_ids, order), seasons, service)
        number = _choose_season(args, label, overview, out, ask)
        if number is None:
            return 1
    season = seasons.season(series_ids, number, order)
    if season.status is not LookupStatus.FOUND or season.ambiguous:
        if args.json:
            json.dump(_plain({"serie": label, "seizoen": season}), out, indent=2, ensure_ascii=False)
            out.write("\n")
        else:
            _print_season(label, season, out)
            print("\nGeen afleveringen opgevraagd: het seizoen is niet eenduidig gevonden.", file=out)
        return 1
    result = EpisodeService(service).episodes(season)
    if args.json:
        json.dump(_plain({"serie": label, "afleveringen": result}), out, indent=2, ensure_ascii=False)
        out.write("\n")
    else:
        _print_episodes(label, result, out, args.extras)
    return 0 if result.status is LookupStatus.FOUND else 1


def _episode_table(lines, out: TextIO, with_note: bool = False) -> None:
    print(f"  {'nr':>3}  {'titel':40} {'uitgezonden':11} {'tvdb-id':>9} {'tmdb-id':>9} {'tvmaze-id':>9}  {'imdb':11} "
          + ("reden" if with_note else "bron"), file=out)
    for ln in lines:
        title = ln.title or "-"
        title = title if len(title) <= 40 else title[:37] + "..."
        mark = "!" if ln.issues else " "
        last = (ln.note or "") if with_note else (ln.title_source.value if ln.title_source else "-")
        print(
            f"{mark} {ln.number:>3}  {title:40} {ln.aired or '-':11} {ln.ids.get('tvdb', '-'):>9} {ln.ids.get('tmdb', '-'):>9} "
            f"{ln.ids.get('tvmaze', '-'):>9}  {ln.ids.get('imdb', '-'):11} {last}",
            file=out,
        )


def _print_episodes(label: str, result: SeasonEpisodes, out: TextIO, show_extras: bool = False) -> None:
    season = result.season
    season_ids = "  ".join(f"{p.value}={i}" for p, i in sorted(season.ids.items(), key=lambda kv: SEASON_PROVIDER_ORDER.index(kv[0])))
    print(f"Serie:    {label}", file=out)
    print(f"ID's:     {_ids_text(season.series_ids) or '-'}", file=out)
    print(f"Seizoen:  {_season_label(season.number, season.kind)}" + (f"  ({result.year})" if result.year else "") + f"  [volgorde {season.order.value}]", file=out)
    print(f"Seizoen-ID's: {season_ids or '-'}", file=out)
    if result.language:
        print(f"Taal:     {result.language} (originele taal van de serie)", file=out)
    print(file=out)
    for provider, lookup in result.results.items():
        if not lookup.ok:
            print(f"[{provider.value.upper()}] {STATUS_LABEL.get(lookup.status.value, lookup.status.value)}" + (f": {lookup.message}" if lookup.message else ""), file=out)
    if not result.lines:
        print("Geen afleveringen gevonden.", file=out)
    else:
        _episode_table(result.lines, out)
        noun = ("special" if len(result.lines) == 1 else "specials") if season.number == 0 else ("aflevering" if len(result.lines) == 1 else "afleveringen")
        print(f"\n{len(result.lines)} {noun}", file=out)
        for ln in result.lines:
            if ln.issues:
                print(f"  ! E{ln.number:02d}: {'; '.join(ln.issues)}", file=out)
    if show_extras and result.extras:
        print(f"\nExtra's in seizoen 0 ({len(result.extras)}), geen echte specials:", file=out)
        _episode_table(result.extras, out, with_note=True)
        print(file=out)
    for note in (*season.notes, *result.notes):
        print(f"  - {note}", file=out)
    # het aantal uit de seizoensgegevens is hier vervangen door de echte telling hieronder
    season_warnings = [w for w in season.warnings if not w.startswith("aantal afleveringen verschilt")]
    for warning in (*season_warnings, *result.warnings):
        print(f"  ! LET OP: {warning}", file=out)


# TVDB is primair voor de seizoensstructuur en staat daarom bovenaan
SEASON_PROVIDER_ORDER = (ProviderName.TVDB, ProviderName.TMDB, ProviderName.TVMAZE, ProviderName.OMDB)


def _season_label(number: int, kind: str) -> str:
    return f"{number} (specials)" if kind == "specials" else str(number)


def _print_season(label: str, result: SeasonIdentification, out: TextIO) -> None:
    print(f"Serie:    {label}", file=out)
    print(f"ID's:     {_ids_text(result.series_ids) or '-'}", file=out)
    print(f"Seizoen:  {_season_label(result.number, result.kind)}  [volgorde {result.order.value}]", file=out)
    print(file=out)
    shown = [p for p in SEASON_PROVIDER_ORDER if p in result.results]
    for provider in shown:
        lookup = result.results[provider]
        name = f"[{provider.value.upper()}]"
        record = result.records.get(provider)
        if record is None and lookup.ok and result.number == 0 and provider in NO_SPECIALS and provider is not ProviderName.OMDB:
            print(f"{name:8} n.v.t. (geen seizoen 0)", file=out)
            continue
        if provider is ProviderName.OMDB:
            exists = result.exists_at.get(provider)
            text = {True: "seizoen bestaat (OMDb heeft geen seizoen-ID's)", False: "seizoen niet gevonden", None: None}[exists]
            if text is None:
                text = "n.v.t. (geen specials)" if result.number == 0 and lookup.ok else STATUS_LABEL.get(lookup.status.value, lookup.status.value) + (f": {lookup.message}" if lookup.message else "")
            print(f"{name:8} {text}", file=out)
            continue
        if record is not None:
            extra = [f"seizoen-id {record.provider_season_id}" if record.provider_season_id else "geen seizoen-id"]
            if record.name:
                extra.append(record.name)
            if record.year:
                extra.append(str(record.year))
            count = result.episode_counts.get(provider) or record.episode_count
            if count:
                extra.append(f"{count} afl.")
            print(f"{name:8} {'  '.join(extra)}", file=out)
        elif lookup.ok:
            dup = [o for o in result.options if o.provider is provider]
            if dup:
                print(f"{name:8} niet eenduidig: " + ", ".join(f"id {o.provider_season_id}" for o in dup), file=out)
            else:
                print(f"{name:8} seizoen niet gevonden", file=out)
        else:
            print(f"{name:8} {STATUS_LABEL.get(lookup.status.value, lookup.status.value)}" + (f": {lookup.message}" if lookup.message else ""), file=out)
    if result.meta is not None and not result.ambiguous:
        print(file=out)
        _print_meta(result.meta, out)
    elif result.notes or result.warnings:
        print(file=out)
    for note in result.notes:
        print(f"  - {note}", file=out)
    # jaar en aantal afleveringen staan al bij de conflicten van de samenvoeging
    covered = ("aantal afleveringen verschilt", "jaar verschilt") if result.meta is not None and not result.ambiguous else ()
    for warning in result.warnings:
        if not warning.startswith(covered):
            print(f"  ! LET OP: {warning}", file=out)


def _print_overview(label: str, overview: SeasonOverview, out: TextIO, numbered: bool = False) -> None:
    print(f"Serie:    {label}", file=out)
    print(f"ID's:     {_ids_text(overview.series_ids) or '-'}", file=out)
    print(f"Volgorde: {overview.order.value}\n", file=out)
    for provider, lookup in overview.results.items():
        if not lookup.ok:
            print(f"[{provider.value.upper()}] {STATUS_LABEL.get(lookup.status.value, lookup.status.value)}" + (f": {lookup.message}" if lookup.message else ""), file=out)
    if not overview.rows:
        print("Geen seizoenen gevonden.", file=out)
        return
    usable = overview.usable
    show_omdb = ProviderName.OMDB in usable
    header = ("   vnr" if numbered else "") + f"  {'nr':>3}  {'soort':9} {'tvdb-id':>9} {'tmdb-id':>9} {'tvmaze-id':>9}  {'jaar':>4} {'afl.':>4}" + ("  omdb  " if show_omdb else "") + "  naam"
    print(header, file=out)
    for volgnr, row in enumerate(overview.rows, 1):
        tv = row.by_provider.get(ProviderName.TVDB, ())
        tm = row.by_provider.get(ProviderName.TMDB, ())
        tv_id = "?" if len(tv) > 1 else (str(tv[0].provider_season_id) if tv and tv[0].provider_season_id else "-")
        tm_id = str(tm[0].provider_season_id) if tm and tm[0].provider_season_id else "-"
        mz = row.by_provider.get(ProviderName.TVMAZE, ())
        mz_id = "?" if len(mz) > 1 else (str(mz[0].provider_season_id) if mz and mz[0].provider_season_id else ("n.v.t." if row.number == 0 and ProviderName.TVMAZE in usable else "-"))
        year = (tm[0].year if tm and tm[0].year else None) or (tv[0].year if len(tv) == 1 else None) or (mz[0].year if len(mz) == 1 else None)
        count = (tm[0].episode_count if tm and tm[0].episode_count else None) or (mz[0].episode_count if len(mz) == 1 else None)
        name = (tm[0].name if tm and tm[0].name else None) or (tv[0].name if len(tv) == 1 and tv[0].name else "")
        omdb = ""
        if show_omdb:
            omdb = "  " + ("n.v.t." if row.number == 0 else ("ja" if row.by_provider.get(ProviderName.OMDB) else "-")).ljust(6)
        mark = "!" if row.missing_at(usable) or len(tv) > 1 or len(mz) > 1 else " "
        prefix = f"{mark}  {volgnr:>3} " if numbered else mark
        print(f"{prefix} {row.number:>3}  {row.kind:9} {tv_id:>9} {tm_id:>9} {mz_id:>9}  {year or '-':>4} {count or '-':>4}{omdb}  {name}", file=out)
    regular = sum(1 for r in overview.rows if r.number != 0)
    specials = any(r.number == 0 for r in overview.rows)
    print(f"\n{regular} reguliere {'seizoen' if regular == 1 else 'seizoenen'}" + (" + specials (seizoen 0)" if specials else ", geen specials"), file=out)
    for row in overview.rows:
        missing = row.missing_at(usable)
        if missing:
            print(f"  ! seizoen {row.number} ontbreekt bij {', '.join(p.value for p in missing)}", file=out)
    for note in overview.notes:
        print(f"  - {note}", file=out)
    for warning in overview.warnings:
        print(f"  ! LET OP: {warning}", file=out)


def run_query(args: argparse.Namespace, service: MetadataQueryService, out: TextIO, ask=None) -> int:
    only = [ProviderName(p) for p in args.provider] if args.provider else None
    ids = _ids_from_args(args)
    order = SeasonOrder(args.volgorde)
    if args.wat in ("film", "serie"):
        kind = MediaKind.MOVIE if args.wat == "film" else MediaKind.SERIES
        wants_season = args.seizoen is not None or args.seizoenen or args.afleveringen
        if wants_season and kind is MediaKind.MOVIE:
            print("--seizoen/--seizoenen/--afleveringen kan alleen bij 'query serie'.", file=sys.stderr)
            return 2
        if wants_season:
            if args.zoeken or only:
                print("--seizoen/--seizoenen/--afleveringen gaat niet samen met --zoeken of --provider.", file=sys.stderr)
                return 2
            if ids is None and not args.titel:
                print("Geef een titel of een ID (--imdb/--tmdb/--tvdb) op.", file=sys.stderr)
                return 2
            return _season_query(args, ids, service, out, ask, order)
        if args.zoeken or only:
            if ids is not None:
                results = service.movie(ids, only) if kind is MediaKind.MOVIE else service.series(ids, only)
            elif args.titel:
                results = service.search(kind, args.titel, args.jaar, only)
            else:
                print("Geef een titel of een ID (--imdb/--tmdb/--tvdb) op.", file=sys.stderr)
                return 2
        elif ids is not None or args.titel:
            return _identify(args, kind, ids, service, out, ask)
        else:
            print("Geef een titel of een ID (--imdb/--tmdb/--tvdb) op.", file=sys.stderr)
            return 2
    else:
        if ids is None:
            print("Geef een serie-ID op (--imdb, --tmdb of --tvdb).", file=sys.stderr)
            return 2
        if args.wat == "afleveringen" and args.seizoen is None:
            print("Geef --seizoen op.", file=sys.stderr)
            return 2
        if not only:
            # vul eerst de ontbrekende ID's aan, zodat elke provider de serie kan vinden
            ids, _ = IdentificationService(service).resolve(MediaKind.SERIES, ids)
            if not args.json:
                print(f"ID's: {_ids_text(ids)}\n", file=out)
        if args.wat == "seizoenen":
            results = service.seasons(ids, order, only)
            if not args.json:
                for note in compare_seasons(results):
                    print(f"  ! {note}", file=out)
        else:
            results = service.episodes(ids, args.seizoen, order, only)
            if args.vergelijk and not args.json:
                _print_comparison(results, out)
                return 0 if any(r.ok for r in results.values()) else 1
    if args.json:
        json.dump(_plain({n: r for n, r in results.items()}), out, indent=2, ensure_ascii=False)
        out.write("\n")
    else:
        _print_results(results, out, args.max)
    return 0 if any(r.ok for r in results.values()) else 1


def _config_command(action: str, secrets_path, config_path, out: TextIO) -> int:
    if action == "pad":
        print(f"Sleutels:     {secrets_path}", file=out)
        print(f"Instellingen: {config_path}", file=out)
        return 0
    if action == "init":
        for target, created in ((secrets_path, write_template(secrets_path)), (config_path, write_config_template(config_path))):
            print(f"{'Aangemaakt' if created else 'Bestaat al (niet overschreven)'}: {target}", file=out)
        return 0
    try:
        summary = load_credentials(secrets_path).summary()
        config = load_app_config(config_path)
    except (CredentialsError, ConfigError) as exc:
        print(f"Fout: {exc}", file=sys.stderr)
        return 2
    for key, filled in summary.items():
        print(f"{key:14} {'ingevuld' if filled else '-'}", file=out)
    print(f"\nMediapaden ({config_path}{'' if config_path.exists() else ', bestaat nog niet'}):", file=out)
    for kind in sorted(set(config.media) | {"films", "3d", "series"}):
        paths = config.paths(kind)
        print(f"  {kind:8} {', '.join(paths) if paths else '-'}", file=out)
    print(f"\nVideo:        {','.join(config.video_exts)}", file=out)
    print(f"Ondertitels:  {','.join(config.subtitle_exts)}", file=out)
    return 0


def main(
    argv: list[str] | None = None,
    *,
    service: MetadataQueryService | None = None,
    out: TextIO | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    from media_tools import __version__

    out = out or sys.stdout
    args = _parser().parse_args(argv)
    if args.version:
        print(f"Media-ID {__version__}", file=out)
        return 0
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    if args.cmd is None:
        _parser().print_help(out)
        return 0

    if args.cmd == "gui":
        from media_tools.ui.gui import main as gui_main

        return gui_main([])

    path = default_secrets_path()
    config_path = default_config_path()
    if args.cmd == "config":
        return _config_command(args.actie, path, config_path, out)

    scan_paths: list[str] = []
    app_config = None
    if args.cmd == "scan":
        try:
            app_config = load_app_config(config_path)
        except ConfigError as exc:
            print(f"Fout: {exc}", file=sys.stderr)
            return 2
        if args.soort == "afleveringen":
            scan_paths = [args.map] if args.map else list(args.pad or [])
            if len(scan_paths) != 1:
                print('Fout: geef een serienaam of één map op, bijv. media-id scan afleveringen "Buck Rogers" --seizoen 1', file=sys.stderr)
                return 2
        else:
            scan_paths = list(args.pad) if args.pad else list(app_config.paths(args.soort))
        if not scan_paths:
            print(f"Fout: geen paden voor '{args.soort}'. Vul media.{args.soort} in {config_path} "
                  "(maak het bestand aan met 'media-id config init') of geef --pad.", file=sys.stderr)
            return 2

    if service is None:
        try:
            credentials = load_credentials(path)
        except CredentialsError as exc:
            print(f"Fout: {exc}", file=sys.stderr)
            return 2
        from media_tools.app import build_query_service, make_cache

        if app_config is None:
            try:
                app_config = load_app_config(config_path)
            except ConfigError as exc:
                print(f"Let op: {exc}; standaardinstellingen voor de cache gebruikt", file=sys.stderr)
        service = build_query_service(credentials, cache=make_cache(app_config.cache if app_config else None))

    if args.cmd == "scan":
        if args.soort == "afleveringen":
            from media_tools.cli_episodes import run_episode_scan

            if ask is None and sys.stdin.isatty() and out is sys.stdout:
                ask = input
            code = run_episode_scan(args, scan_paths[0], service, out, app_config, ask)
        else:
            from media_tools.cli_scan import run_scan

            code = run_scan(args, scan_paths, service, out, app_config)
        if not getattr(args, "json", False):
            print_cache_stats(service, out)
        return code

    if args.cmd == "controle":
        from pathlib import Path

        from media_tools.diagnostics.series_check import run_series_check
        from media_tools.diagnostics.specials_check import run_specials_check

        if args.soort == "specials":
            return run_specials_check(service, out, Path(args.bestand) if args.bestand else None, args.uitgebreid)
        return run_series_check(service, out, Path(args.bestand) if args.bestand else None, args.uitgebreid)

    if args.cmd == "status":
        results = service.status()
        if args.json:
            json.dump(_plain(results), out, indent=2, ensure_ascii=False)
            out.write("\n")
        else:
            print(f"Sleutelbestand: {path}\n", file=out)
            _print_results(results, out, 0)
        return 0 if all(r.ok for r in results.values()) else 1
    if ask is None and sys.stdin.isatty() and out is sys.stdout:
        ask = input
    return run_query(args, service, out, ask)
