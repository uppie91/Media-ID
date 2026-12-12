# Media-ID

Desktopapplicatie (PySide6) die mediabestanden identificeert en metadata toevoegt uit TMDb, TVDB en OMDb (TVMaze als controle/terugval voor series).
Dit is de herbouw volgens [`Rebuild-instructions/APP_REBUILD_SPECIFICATION.md`](Rebuild-instructions/APP_REBUILD_SPECIFICATION.md).
De map `Oude code/` dient alleen als referentie en wordt door de nieuwe code nooit geïmporteerd.

## Structuur

```text
media_tools/
  domain/          pure modellen en regels (geen Qt, netwerk of bestands-I/O)
  application/     use cases en ports (interfaces)
  infrastructure/  providers, configuratie, bestandssysteem
  ui/              PySide6-schermen
  main.py          enige entrypoint
tests/             offline tests (netwerk is geblokkeerd)
```

## Installeren en testen

```bash
python -m pip install -r requirements-dev.txt
python -m pip install -e .
python -m pytest
```

## Grafische app (in opbouw)

```bash
media-id gui        # of: media-id-gui (zonder consolevenster)
```

Eén venster met drie panelen: links de knoppen Films, 3D en Series (met of de paden uit
`config.json` bereikbaar zijn), in het midden de mappenboom van de gekozen bibliotheek (alleen mappen,
een map wordt pas gelezen als je hem openklapt) en rechts de gegevens van de geselecteerde map.
`F5` ververst de boom. Via **Instellingen** open je `config.json` en `secrets.json` in Kladblok
(ontbreekt het bestand, dan wordt eerst een leeg sjabloon aangemaakt); kies daarna
*Instellingen opnieuw laden*.

Klik je een film, 3D-film of serie aan, dan toont het rechterpaneel de huidige naam en het
mediabestand. De naam is **rood** als map, mediabestand, jaartal of IMDb-ID niet volledig of juist
zijn (doel: `Titel (Jaar) [imdbid-tt…]` voor map en videobestand, ook bij series),
en anders groen. *Voorstel ophalen* zoekt bij de providers; bij meerdere mogelijkheden kies je uit
een lijst met titel, jaar en IMDb-ID. *Hernoemen* (films en 3D) toont eerst een voorbeeld met
vinkjes: map, videobestand, de ondertitels die bij het videobestand horen (taalcode en `.forced`
blijven staan) en bijbestanden van de mediaplayer die met de video- of mapnaam beginnen
(`.nfo`, `-poster.jpg`, `-fanart.jpg`, ...; het achtervoegsel blijft staan). Andere bestanden
(bijv. `folder.jpg`) blijven ongewijzigd. Bij 3D krijgt het videobestand `3D` achter de titel:
`Avatar 3D (2009) [imdbid-tt0499549].mkv` (de map niet). Pas na *Hernoemen uitvoeren* wordt er iets gewijzigd: eerst volgt een hercontrole
(bron nog aanwezig en ongewijzigd, doel bestaat niet: er wordt nooit overschreven), daarna de
bestanden en als laatste de map. Mislukt een stap, dan worden de gedane stappen teruggezet. Elke actie
komt in `rename-log.jsonl` in de app-map; *Bestand > Laatste hernoeming terugdraaien…* zet de laatste
actie terug. Dit geldt ook voor series (hoofdmap, seizoensmap en afleveringen).

Klik je een **seizoensmap** aan, dan zie je de mapnaam en alle afleveringen. *Voorstel ophalen*
zoekt de serie (bovenliggende map), het seizoen en de afleveringen op en stelt voor:
`Bones Season 01 (2005) [imdbid-tt0460627] [tvdbs-…]` voor de map en
`Bones - S01E01 - Pilot - (2005) - [imdbid-tt…] - [tvdbep-…].mkv` per aflevering (ondertitels gaan mee).
Eerst wordt de hoofdmap van de serie gecontroleerd (`Bones (2005) [imdbid-tt0460627]`). Is die niet in orde, dan
toont *Hernoemen* alleen het voorbeeld met de melding dat eerst de seriemap hernoemd moet worden (klik daarvoor
de seriemap aan). Is de seriemap in orde, dan worden afleveringen, ondertitels en de seizoensmap echt hernoemd.

## Metadata opvragen vanaf de commandline

```bash
media-id config init          # maakt lege secrets.json en config.json aan (overschrijft nooit)
media-id config pad           # waar staat het sleutelbestand?
media-id config toon          # welke sleutels zijn ingevuld (zonder waarden)
media-id status               # werkt de sleutel per provider?

media-id query film "The Matrix" --jaar 1999       # identificeert en haalt alle ID's op
media-id query film "The Matrix" --zoeken          # alleen de ruwe zoekresultaten per provider
media-id query film --imdb tt0133093
media-id query serie "Breaking Bad"
media-id query serie "Doctor Who"                  # meerdere treffers: genummerde keuzelijst, kies met het nummer
media-id query film "Dune" --alles                 # keuzelijst met álle vervolgdelen/ondertitels (standaard de 8 bekendste)
media-id query serie "Doctor Who" --keuze 2        # kies zonder te vragen
media-id query serie "Sherlock" --kies             # toon de keuzelijst altijd, ook bij één duidelijke match
media-id query serie --imdb tt0903747
media-id query serie "Doctor Who" --jaar 2005 --seizoen 3     # seizoen-ID's per provider
media-id query serie "Doctor Who" --jaar 2005 --seizoen 0     # seizoen 0 = specials
media-id query serie "Doctor Who" --jaar 2005 --seizoenen     # alle seizoenen naast elkaar
media-id query serie "Doctor Who" --jaar 2005 --afleveringen              # seizoenenlijst met volgnummers, dan kiezen
media-id query serie "Doctor Who" --jaar 2005 --afleveringen --seizoen 1  # direct de afleveringen van seizoen 1
media-id query seizoenen --tvdb 81189 --volgorde dvd
media-id query afleveringen --imdb tt0903747 --seizoen 1 --provider tvdb
media-id query afleveringen --imdb tt0303461 --seizoen 1 --vergelijk   # providers naast elkaar, verschillen gemarkeerd
media-id controle series                                                # vaste lijst lastige series tegen de echte API's
media-id controle specials                                              # echte specials vs extra's in seizoen 0 (Doctor Who-lijst)
```

Seizoenen: seizoen 0 is altijd *specials*, de rest zijn reguliere seizoenen. TVDB (primair), TMDb en
TVMaze geven elk een eigen seizoen-ID. Het aantal afleveringen per seizoen wordt tussen TVDB, TMDb en
TVMaze vergeleken; een verschil verschijnt als waarschuwing. TVMaze kent geen seizoen 0 (specials staan
daar binnen de gewone seizoenen); OMDb kent geen seizoen-ID's en geen specials en laat alleen zien of het
seizoen bestaat. Met `--volgorde dvd|absolute` wordt alleen TVDB gebruikt. Bestaat een seizoen niet in
de gevraagde volgorde maar wel in een andere, dan wordt dat gemeld en niet stilzwijgend overgenomen.
Komt een seizoennummer twee keer voor, dan wordt er geen ID gekozen en zie je beide kandidaten.

Afleveringen (`--afleveringen`): per aflevering het nummer, de titel in de originele taal van de serie
(van TVDB, anders TMDb in de originele taal; TVMaze en OMDb alleen als terugval, de kolom `bron` zegt
waar de titel vandaan komt), de uitzenddatum en de afleverings-ID's van TVDB, TMDb, TVMaze en IMDb (via
OMDb). Het jaar van het seizoen staat bovenaan. Een aflevering die bij een provider ontbreekt of een
uitzenddatum die meer dan een dag afwijkt, krijgt een `!`.

Specials (seizoen 0): TVDB zet daar naast de echte specials ook making-ofs, minisodes, prequels en
documentaires. `--afleveringen` toont bij seizoen 0 alleen de echte specials, met de TVDB-nummering.
Regel: lengte minstens 40 minuten én TVMaze noemt hem `significant_special` (getoetst op Doctor Who:
22 van 22). Uitzonderingen staan per serie in `media_tools/data/special_overrides.json` en worden altijd
gemeld. Met `--extras` zie je ook de extra's met de reden waarom ze geen special zijn. Is TVMaze niet
bereikbaar, dan wordt niet gefilterd en verschijnt een waarschuwing. `media-id controle specials` toetst de
regel tegen een referentielijst.

Bij `query film` en `query serie` op titel kiest Media-ID eerst één kandidaat, maar alleen bij een duidelijke titel- en
jaarmatch (anders krijg je de kandidaten te zien). Daarna haalt hij de details op bij die provider, en vraagt hij de
andere providers op de gevonden ID's in plaats van opnieuw op titel. Zo komt bijvoorbeeld het IMDb-ID via TMDb binnen, ook
als OMDb de titel zelf niet vindt. Pas als er dan nog geen IMDb-ID is, zoekt OMDb met titelvarianten (originele titel,
zonder accenten, zonder leestekens, zonder lidwoord).

Elke provider geeft een eigen, expliciete uitkomst: `OK`, `niet gevonden`, `geen sleutel`, `sleutel geweigerd`,
`limiet bereikt`, `onbereikbaar`, `ongeldige invoer`, `onverwacht antwoord` of `n.v.t.` (provider kan deze vraag niet
beantwoorden). Met `--json` krijg je dezelfde gegevens als JSON, met `-v` de HTTP-logregels (zonder sleutels).

| Provider | Gebruikt voor | Seizoensvolgorden |
|---|---|---|
| TMDb | films en series zoeken/details, seizoenen, afleveringen | alleen `official` |
| OMDb | IMDb-ID, IMDb-rating/stemmen, afleveringen per seizoen | alleen `official`, geen specials |
| TVDB | series zoeken/details, seizoenen en afleveringen | `official`, `dvd`, `absolute` |
| TVMaze | controle/terugval: serie op IMDb/TVDB-ID, seizoen-ID's, afleveringen. Geen sleutel nodig; max. 20 verzoeken per 10 s | alleen `official`, geen seizoen 0 |

## Mediamappen scannen

Paden staan in `config.json` in de applicatiemap (naast `secrets.json`, ook in `.gitignore`). In JSON moet elke backslash dubbel:

```json
{
  "media": {
    "films":  ["\\\\RASNAS\\Films-on-RasNas12"],
    "3d":     ["\\\\RASNAS\\3D-on-RasNas12"],
    "series": ["\\\\RASNAS\\TVShows-on-RasNas12"]
  }
}
```

```
media-id config toon                       # controleer de paden
media-id scan films --max 20               # eerste 20 filmmappen
media-id scan films --csv films.csv        # alles, ook als CSV (puntkomma's, opent in Excel)
media-id scan 3d --pad "D:\Test\3D"       # ander pad zonder config.json
```

Het scannen is **alleen-lezen**: alleen map- en bestandsnamen worden gelezen, nooit de inhoud, en er wordt niets
hernoemd of geschreven. Hetzelfde mechanisme voor `films`, `3d` en `series`:

- Een map met direct een videobestand (`.mkv`, `.mp4`, `.m2ts`, `.iso`, ...) of een `BDMV`/`VIDEO_TS`-map is een
  filmmap (bij series: een seizoen). Daaronder wordt niet verder gekeken (Subs, Extras).
- Andere mappen (genre, collectie, serie) worden doorzocht, tot `--diepte` niveaus (standaard 6). Een map met een
  jaarbereik zoals `Action (1983 - 2026)` is altijd een genre-/collectiemap; video's daarin zijn losse bestanden.
- Losse videobestanden worden op bestandsnaam opgezocht (opmerking "los bestand"); bij series worden ze overgeslagen.
- Series: seizoensmappen (`Season 1`, `Seizoen 01`, `Series 1`, `Specials`, ...) horen bij de map erboven; die
  serie-map wordt één regel met het aantal seizoenen.
- `scan series --seizoenen [--volgorde official|dvd|absolute]`: per seizoensmap het seizoennummer uit de naam
  (`Season 01`, `Seizoen 1`, `S01`, `Series 1`, `Specials` = 0) met de seizoen-ID's van TVDB, TMDb en TVMaze, het
  jaar en het aantal video's naast het aantal afleveringen (bij seizoen 0 alleen echte specials). Dubbele
  seizoennummers geven `FOUT`, onbekende seizoenen `NIET GEVONDEN`, seizoenen zonder map `ONTBREEKT`. Staat er een ID
  in de naam van de seriemap (`{imdb-tt…}`, `[tvdbid-…]`), dan wordt de serie daarmee opgezocht.
- `scan afleveringen "Buck Rogers" --seizoen 1`: zoekt de serie op naam in de seriepaden uit config.json (meerdere
  treffers: keuzelijst, of `--keuze N`); zonder `--seizoen` een genummerde lijst van de seizoensmappen. Een volledig pad
  van een serie- of seizoensmap mag ook. Per videobestand seizoen, aflevering(en)
  en titel uit de naam (`S01E01`, `1x01`, `Episode 5`, dubbele afleveringen `S01E01E02`/`S01E01-E02`/`S01E01-02`,
  delen `(1)`/`Part 1`, cuts, specials `S00E05` of een datum) naast de officiële titel en het TVDB-afleverings-ID.
  `{tvdbep-…}` en `{imdb-…}` in de naam worden gecontroleerd (bij een verkeerd tvdbep: bij welke aflevering het wél
  hoort), ondertitels (`.nl.srt`, `.en.forced.srt`) worden aan hun video gekoppeld. Onderaan: welke afleveringen
  ontbreken of dubbel zijn. Bij `scan series --seizoenen` worden zo ook afleveringsnummers geteld in plaats van bestanden.
- Welke bestanden video of ondertitel zijn, staat in `config.json`: `"video_exts": ".mkv,.mp4,..."` en
  `"subtitle_exts": ".srt,.sub,.idx,.ass,.ssa"` (zonder deze regels gelden die standaardlijsten). Een map met alleen
  ondertitels is geen film- of seizoensmap.
- Het jaarbereik in de naam van een genre-/collectiemap wordt vergeleken met de oudste en nieuwste jaartallen in de
  namen eronder (tweede tabel).

Uit elke naam komen titel en jaar (ID's als `{imdb-tt…}` of `[tmdbid-…]` worden alleen gebruikt om mee te
vergelijken), daarna wordt gezocht zoals bij `media-id query film|serie`. Status per regel: `OK`, `LET OP`
(afwijkend jaar, waarschuwing of geen jaartal), `KEUZE` (meerdere kandidaten), `NIET GEVONDEN`, `WIJKT AF` (ID in
de naam klopt niet), `LEEG` (geen video's), `OVERGESLAGEN` of `FOUT` (onleesbaar, te diep of provider onbereikbaar).

Extra regels: een aanduiding als `Episode VII` telt niet mee bij het vergelijken van titels. Bij 3D-films (`3D`/`SBS`
in de naam of `scan 3d`) zonder jaartal worden eerst alleen kandidaten vanaf 2003 bekeken. Vindt de gewone zoekopdracht
niets, dan wordt gezocht met telkens één woord minder en wordt alleen een vrijwel gelijk gespelde titel geaccepteerd
(bijv. `Hotel Transsylvania` -> `Hotel Transylvania`), altijd met status `LET OP`.

## API-sleutels

Sleutels staan nooit in deze repository. De app leest ze uit `secrets.json` in de applicatiemap (bijv. `D:\PyProjects\Media-ID`, aan te maken met `media-id config init`). Dat bestand staat in `.gitignore` en wordt dus nooit gecommit;
omgevingsvariabelen uit `.env.example` gaan daarvoor. Afwijking van spec §3.7/§3.12: op verzoek van de eigenaar
een lokaal configbestand in plaats van `keyring`.
