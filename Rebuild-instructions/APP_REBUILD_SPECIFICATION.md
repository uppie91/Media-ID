# Integrale herbouwinstructie `app_check_media_V15.py`

> **Enig bron-document voor de Code-AI.**
> Dit document bundelt de voorgaande UI-/architectuurspecificatie met de connectie-, query-, extractie-, integratie- en opleverinstructies uit:
> `METADATA_QUICK_REFERENCE.md`, `METADATA_INTEGRATION_GUIDE.md`,
> `METADATA_EXTRACTION_README.md`, `INTEGRATION_INSTRUCTIONS_FOR_AI.md`,
> `EXTRACTION_AND_INTEGRATION_SUMMARY.md` en `DELIVERABLES_SUMMARY.txt`.
>
> Een uitvoerende AI hoeft voor de herbouw uitsluitend dit document en de broncode als referentie te gebruiken. De genoemde documenten blijven historisch materiaal, maar zijn niet aanvullend normatief.

## 0. Uitvoeringsopdracht en bronhiërarchie

### 0.1 Opdracht

Bouw de bestaande media-applicatie opnieuw op als een opgeschoonde, gelaagde en testbare PySide6-applicatie. Behoud de herkenbare UI en de functionele workflows, maar vervang:

- directe koppeling tussen widgets en providers;
- gemengde I/O-, business- en presentatiecode;
- ongeteste fallbacklogica;
- hardcoded of in een repositorybestand opgeslagen credentials;
- direct schrijven naar de process working directory;
- stille foutafhandeling;
- de monolithische runtime in `app_check_media_V15.py`.

De herbouw moet stapsgewijs gebeuren. De echte mediabibliotheek mag niet worden gebruikt voor ontwikkelingstests. Maak alle integratie- en regresiewijzigingen met fixtures, fakes en tijdelijke directories.

### 0.2 Bronnenvolgorde bij tegenstrijdigheid

Gebruik bij een tegenstrijdigheid deze volgorde:

1. expliciete veiligheids- en acceptatie-eisen in dit document;
2. feitelijk geobserveerd runtimegedrag in tests die zonder echte netwerk- of mediabibliotheek zijn vastgelegd;
3. de actuele, compileerbare broncode;
4. de historische UI- en metadata-documentatie;
5. beschrijvende prestatieclaims of tijdsschattingen uit oude documenten.

Een documentair voorbeeld is geen bewijs dat de onderliggende functie werkt. Controleer daarom alle legacyclaims tegen de code.

### 0.3 Bekende incoherenties die niet mogen worden voortgezet

De uitvoerende AI moet de volgende verschillen expliciet oplossen, niet kopiëren:

- `metadata_unified.py` presenteert een eenvoudige façade, maar de providerquerymethoden zijn hoofdzakelijk TODO-stubs. Behandel dit bestand als concept/API-schets, niet als productieklare implementatie.
- de huidige TMDb-adapter bevat andere methoden dan de orchestrator aanroept en ignoreert meegegeven configuratie. Deze contractbreuk moet met interfacecontracttests worden ontdekt en verholpen.
- meerdere oude documenten spreken over “zero dependencies”, terwijl de desktopapp aantoonbaar PySide6 gebruikt en provideradaptaties extra afhankelijkheden kunnen hebben. Leg dependencies expliciet vast.
- oude documentatie bevat voorbeeldcode die credentials in broncode of configuratie plaatst. Dat is verboden; secrets horen in een systeem-secretstore of veilige runtimeconfiguratie.
- bepaalde performancecijfers, confidencegrenzen en testtellingen zijn historische doelen. Zij moeten opnieuw worden gemeten; neem ze niet als geverifieerde feiten over.
- de oude code bevat dubbele UI-klassendefinities en dubbele entrypointlogica. De nieuwe toepassing mag precies één productie-entrypoint hebben.

### 0.4 Niet onderhandelen

- geen echte mediabibliotheek in geautomatiseerde tests;
- geen automatische apply na een lookup: mutaties vereisen preview en bevestiging;
- geen directe provider- of filesystem-I/O vanuit widgets;
- geen hardcoded secrets of tokens;
- geen stil overschrijven van bestaande bestanden;
- geen `os.getcwd()` als NFO-doellocatie;
- geen catch die een foutloze/succesvolle uitkomst simuleert;
- geen afhankelijkheid van `app_check_media_V15.py`;
- geen “alleen handmatig getest” als oplevering van kernlogica.

## 1. Doel en uitgangspunten

De bestaande applicatie vervangt handmatige correcties in een mediabibliotheek door begeleide metadata-opzoeking, naamvoorstellen en NFO-generatie. De huidige hoofdindeling is bruikbaar en moet herkenbaar blijven, maar `app_check_media_V15.py` moet niet als monolith verder worden uitgebreid.

Deze specificatie is de bouwopdracht voor een Code-AI. De Code-AI moet:

1. de bestaande PySide6-werkstromen en Nederlandse labels functioneel behouden;
2. de UI loskoppelen van metadata-providers, bestandssysteemacties en NFO-productie;
3. alle destructieve acties eerst tonen als preview en pas na expliciete bevestiging uitvoeren;
4. de nieuwe code incrementeel en testbaar opleveren;
5. de oude applicatie alleen als referentie gebruiken en niet als afhankelijkheid van de nieuwe runtime.

### Scope

De herbouw omvat films, serierootmappen, seizoensmappen, afleveringsbestanden, NFO-bestanden, instellingen, providerfoutafhandeling en lokale/UNC-bibliotheken.

Buiten scope voor de eerste werkende versie zijn een nieuw visueel thema, webinterface, mobiele interface, database-opslag en automatische verwerking zonder gebruikersbevestiging.

---

## 2. Functionele beschrijving van de huidige UI

### 2.1 Hoofdvenster

Het hoofdvenster gebruikt een vaste master/detail-indeling:

- links: een alleen-mappen-weergave van de actieve bibliotheek;
- rechts: de werkruimte voor films of series;
- bovenaan: menu `Bestand` met `Instellingen…` en `Ververs library`;
- onderaan: statusbalk met de actieve films- of series-root;
- werkbalk: snelle toegang tot `Ververs library`;
- hoofdtabbladen: `Films` en `Series`.

De gebruiker kiest een map in de linkerboom. Die selectie bepaalt welke metadata, status, acties en voorstellen rechts zichtbaar worden. Wisselen tussen `Films` en `Series` wisselt ook de bibliotheekroot uit de instellingen.

**Behouden UI-gedrag**

- links mappen navigeren, rechts werken met de selectie;
- de boom toont geen losse bestanden;
- de actieve map blijft zo veel mogelijk geselecteerd na verversen;
- als een vorige selectie buiten de actieve root valt, wordt zij gewist;
- vensterafmetingen mogen voldoen aan een desktopgebruik van circa 1400×840 pixels of groter.

### 2.2 Tab `Films`

De filmwerkruimte toont:

| Element | Functie |
|---|---|
| Huidige naam | Naam van de geselecteerde film- of collectiemap |
| Status | `compleet`, `incompleet` of `collectie-hoofdmap verouderd` |
| Titel | Bewerkbare titel die uit de mapnaam wordt afgeleid |
| Jaar | Uit metadata-lookup afgeleid uitgiftejaar |
| IMDb ID | Geselecteerd of gevonden IMDb-ID |
| Voorstel | Voorgestelde mapnaam en, indien relevant, bestandsnaam |
| `Voorstel ophalen` | Zoekt kandidaatmetadata via de providerlaag |
| `Apply hernoemen` | Past de weergegeven naamswijziging na controle toe |
| `Ververs bestandsinformatie` | Vernieuwt paneel en bestandsboom |

Bij een gewone film wordt de map normaliter benoemd als:

```text
Titel (Jaar)
```

Het primaire videobestand in die map kan daarnaast worden genormaliseerd met titel, jaar en IMDb-ID. Bij een filmcollectie wordt de hoofdmapprefix opgebouwd uit de vroegste en laatste herkende releasejaren:

```text
Collectienaam (Eerste jaar - Laatste jaar)
```

Als meerdere metadatakandidaten bestaan, moet de gebruiker één kandidaat kiezen voordat een voorstel actief wordt.

### 2.3 Tab `Series`

Het serietabblad gebruikt vier onderliggende navigatieknoppen:

1. `Serie`
2. `Seizoenen`
3. `Afleveringen`
4. `NFO`

De vier weergaven delen dezelfde geselecteerde serieroot uit de linkerboom. De geselecteerde serieroot moet voldoende informatie bevatten voordat seizoen-, aflevering- of NFO-acties worden toegestaan.

De vaste naamconventie voor een serieroot is:

```text
Serietitel (Jaar) {imdb-tt1234567}
```

#### 2.3.1 Weergave `Serie`

Deze is functioneel vergelijkbaar met de filmweergave:

- huidige naam en completestatus;
- bewerkbare titel;
- jaar en IMDb-ID;
- metadata-lookup met kandidaatselectie;
- voorgestelde rootnaam;
- knop om de map te hernoemen;
- knop om paneel en boom te verversen.

Bij onvolledige metadata moet het systeem duidelijk aangeven welke actie noodzakelijk is en geavanceerde acties uitschakelen.

#### 2.3.2 Weergave `Seizoenen`

Boven de lijst staat een samenvatting van de serieroot:

- rootnaam;
- status;
- IMDb-ID;
- jaar.

Daaronder staan:

- keuzelijst voor `Season order`: `official`, `dvd` of `absolute`;
- knop `Ververs seizoenenlijst`;
- knop `Hernoemen`;
- knop `Spot-check (geselecteerde)`;
- tabel met `Submap`, `Seizoen#`, intern TVDB-seizoen-ID en volledig pad.

De interne ID- en padkolommen mogen in de nieuwe UI verborgen blijven, mits de data beschikbaar is voor de toepassing. Het seizoennummer wordt uit de mapnaam herleid.

**Werkstroom**

1. Selecteer een seizoensrij.
2. Het systeem valideert rootmetadata, providerconfiguratie en seizoennummer.
3. Het systeem bepaalt de TVDB-seizoencontext met fallback over de gekozen seizoensvolgorde.
4. Een controledialoog toont:
   - serierootcontext;
   - huidige seizoensmap;
   - seizoennummer en seizoensvolgorde;
   - TVDB-seizoen-ID;
   - volledige voorgestelde naam.
5. Alleen `Toepassen` voert de wijziging uit.

`Spot-check` toont de door providers herkende serietitel, het seizoennummer en het jaar.

#### 2.3.3 Weergave `Afleveringen`

De weergave bevat opnieuw:

- samenvatting van de geselecteerde serieroot;
- `Season order`;
- knop `Ververs seizoenenlijst`;
- seizoentabel;
- knop `Detecteer afleveringen (stap 0)`.

Na detectie opent een beoordelingsdialoog met:

- context van serie en seizoen;
- selectievak per gevonden bestand;
- de huidige bestandsnaam;
- de voorgestelde bestandsnaam of een diagnose;
- kleurcodering:
  - groen: huidige naam is gelijk aan het voorstel;
  - geel: waarschuwend, controle nodig;
  - rood: ongeldig of niet automatisch te verwerken.

De nieuwe implementatie moet bovendien een `Selecteer alles`-functie bieden, omdat meerdere afleveringen per seizoen normaal gelijktijdig worden verwerkt.

**Werkstroom**

1. Analyseer videobestanden in de geselecteerde seizoensmap, optioneel één submapniveau diep.
2. Herleid seizoen, aflevering(en), titel, multi-episodevorm, specials, delen en cuts.
3. Match met de afleveringsmetadata van de gekozen provider-/seizoensvolgorde.
4. Toon een immutable voorstel per rij.
5. Laat selectie door de gebruiker aanpassen.
6. Open een bevestigingsdialoog met alle `huidig → doel`-paren.
7. Voer de geselecteerde renames als één operationeel plan uit.
8. Toon hoeveel acties zijn gelukt en welke foutmeldingen zijn ontstaan.

#### 2.3.4 Weergave `NFO`

De NFO-weergave gebruikt dezelfde serierootsamenvatting, seizoensvolgorde en seizoentabel. Beschikbare acties:

- `Selecteer afleveringen`;
- `Genereer tvshow.nfo`;
- `Genereer season.nfo`;
- `Genereer episode-nfo’s`.

De selectie van afleveringen opent een tabel met context, selectievakken, bestandsnaam en de afgeleide afleveringsinformatie.

NFO-uitvoer moet voor de nieuwe versie standaard naast het bijbehorende mediabestand, of in de gekozen serie-/seizoensmap, worden geschreven. Wegschrijven in de willekeurige process working directory is niet toegestaan. De gebruiker ziet vóór het schrijven een preview met doelbestand, overschrijvingsstatus en samengevoegde metadata.

### 2.4 Instellingen

Het instellingenvenster beheert:

- OMDb-credentials;
- TVDB-credentials en optionele PIN;
- TMDb API-key/token;
- films-root, met UNC-padondersteuning;
- series-root, met UNC-padondersteuning;
- standaard seizoensvolgorde;
- specials-modus;
- datumformaat;
- minimale releasejaargrens;
- scannen van submappen;
- ondersteunde video-extensies.

**Nieuwe eisen**

- Credentials worden niet als leesbare tekst in broncode of een repositoryconfiguratie opgeslagen.
- Invoer van secrets gebruikt een verborgen tekstveld met een expliciete optie om tijdelijk zichtbaar te maken.
- Ongeldige, ontbrekende of niet-toegankelijke paden produceren een concrete foutmelding.
- Instellingsvalidatie gebeurt vóór opslaan; wijzigingen mogen niet half worden gecommit.

### 2.5 Meldingen, annuleren en toegankelijkheid

- Informatieve meldingen worden alleen gebruikt voor een afgeronde actie of belangrijke toelichting.
- Waarschuwingen vragen altijd om een concrete gebruikersactie.
- Fouten tonen een korte oorzaak en via details de technische context.
- Lange provider- en schrijfoperaties tonen voortgang en een echte annuleermogelijkheid.
- Tabellen ondersteunen toetsenbordselectie.
- Elke knop heeft een duidelijke enabled/disabled-conditie; redenen worden via tooltip of statustekst getoond.
- Voor kleurcodering moet ook altijd tekst of een icoon beschikbaar zijn.

---

## 3. Architectuurbeschrijving

### 3.1 Diagnose van de oude structuur

`app_check_media_V15.py` combineert in één bestand:

- configuratie;
- helperfuncties;
- bestandsnaam- en parserregels;
- OMDb/TVDB-clientlogica;
- providerorkestratie;
- Qt-widgets en signalering;
- asynchrone workers;
- NFO-parsing en -schrijven;
- rename-operaties;
- startcode.

Daarnaast zijn enkele klassen en entrypointlogica dubbel aanwezig, staan versieaanduidingen niet synchroon en schrijft een deel van de NFO-acties naar de process working directory. Dit maakt de UI lastig te testen en maakt netwerk-, bestandssysteem- en weergavegedrag afhankelijk van elkaar.

De nieuwe implementatie volgt daarom een gelaagde architectuur. De bestaande metadata-package is een bruikbare richting, maar providers mogen geen hardcoded credentials bevatten en de hoofdapp mag slechts via stabiele interfaces met providers communiceren.

### 3.2 Voorgestelde projectstructuur

```text
media_tools/
  main.py
  app.py
  domain/
    models.py
    media_type.py
    operation.py
    diagnostics.py
  application/
    services/
      library_service.py
      media_lookup_service.py
      season_service.py
      episode_analysis_service.py
      rename_service.py
      nfo_service.py
    ports/
      metadata_provider.py
      file_system.py
      config_store.py
  infrastructure/
    providers/
      omdb_provider.py
      tvdb_provider.py
      tmdb_provider.py
    filesystem/
      windows_file_system.py
    config/
      config_store.py
      secret_store.py
    logging/
  ui/
    main_window.py
    library_tree.py
    components/
      root_editor.py
      season_table.py
      operation_preview.py
    views/
      movies_view.py
      series_view.py
      seasons_view.py
      episodes_view.py
      nfo_view.py
    dialogs/
      settings_dialog.py
      candidate_dialog.py
      rename_confirm_dialog.py
      season_plan_dialog.py
      episode_review_dialog.py
      nfo_preview_dialog.py
    workers/
      background_task.py
tests/
  unit/
  integration/
  ui/
```

De bestaande `metadata/` kan worden behouden indien haar publieke API eerst wordt opgeschoond. Provideradapters horen onder `infrastructure/providers/` of blijven onder `metadata/providers/`, maar mogen niet rechtstreeks vanuit widgets worden aangeroepen.

### 3.3 Gelaagde verantwoordelijkheden

#### UI-laag

- maakt widgets, tabellen en dialogs;
- dispatcht gebruikscommando’s;
- toont read-only viewmodels en voortgang;
- wijzigt nooit direct bestanden en doet geen HTTP-calls.

#### Applicatielaag

- vertaalt UI-opdrachten naar use cases;
- bouwt previewplannen;
- ordent providerfallback;
- valideert precondities;
- coördineert annuleren, voortgang en resultaten.

#### Domeinlaag

- bevat mediatypes, metadata, bestandsdetectie, rename-opdrachten en diagnostiek;
- bevat geen PySide6-imports;
- bevat geen netwerk- of bestandssysteem-I/O.

#### Infrastructuurlaag

- implementeert providers, HTTP-retries, caching, configuratie en bestandssysteemacties;
- mag providerspecifieke veldnamen vertalen naar domeinmodellen;
- rapporteert structured errors in plaats van uitzonderingen te slikken.

### 3.4 Kerncontracten

```python
class MetadataProvider(Protocol):
    def search(self, query: MediaQuery) -> list[MediaCandidate]: ...
    def resolve_movie(self, query: MediaQuery) -> MovieMetadata: ...
    def resolve_series(self, query: MediaQuery) -> SeriesMetadata: ...
    def resolve_season(self, query: SeasonQuery) -> SeasonMetadata: ...
    def resolve_episodes(self, query: EpisodeQuery) -> list[EpisodeMetadata]: ...
```

Elke service geeft expliciete resultaten terug:

```python
@dataclass(frozen=True)
class OperationPreview:
    operations: tuple[FileOperation, ...]
    diagnostics: tuple[Diagnostic, ...]
    can_apply: bool
```

```python
@dataclass(frozen=True)
class FileOperation:
    kind: Literal["rename", "write_nfo"]
    source: Path | None
    destination: Path
    overwrite: bool
    reason: str
```

Een preview is onafhankelijk van de UI en kan met unit- en integratietests worden gecontroleerd.

### 3.5 `Preview → Confirm → Apply`

Alle muterende werkstromen volgen exact dezelfde cyclus:

```mermaid
flowchart LR
    A[Gebruikersselectie] --> B[Valideer context]
    B --> C[Bouw preview]
    C --> D[Gebruiker controleert]
    D -->|Annuleer| E[Geen wijziging]
    D -->|Bevestig| F[Herplan/controleer doelen]
    F --> G[Pas atomair of per batch toe]
    G --> H[Rapporteer succes en fouten]
```

Vlak vóór toepassen moeten bron en doel opnieuw worden gecontroleerd. Een voorstel is dus geen autorisatie om een later gewijzigde bron of een inmiddels bestaand doel blind te overschrijven.

### 3.6 Asynchrone uitvoering

- netwerklookups gebruiken een cancellable worker;
- directoryanalyse gebruikt een cancellable worker als zij merkbaar lang kan duren;
- filesystemwijzigingen blijven op de UI-thread kort door de logica aan een taak uit te besteden;
- workers versturen typed resultaten en gestructureerde fouten;
- het sluiten van een venster of wisselen van selectie invalideert verouderde resultaten;
- resultaten bevatten een selection/request-ID zodat een oude lookup niet langer de nieuwe selectie kan overschrijven.

### 3.7 Configuratie en secrets

- gewone instellingen staan in een schema-gevalideerd JSON- of TOML-bestand buiten de repository;
- defaults worden in code beheerd;
- API-sleutels en tokens worden via het besturingssysteem secret storemechanisme opgeslagen;
- indien een provider niet is geconfigureerd, blijft de app starten met een duidelijke gedeactiveerde status;
- migratie van een legacyconfiguratie is éénmalig, logt geen secretwaarden en verwijdert of negeert hardcoded credentials.

### 3.8 Loggen

- gebruik gestructureerde logregels met context zoals provider, operatie-ID, media-ID en duur;
- log nooit API-sleutels, tokens, volledige HTTP-headers of credentials uit paden;
- onderscheid `INFO` voor normale beslissingen, `WARNING` voor fallback en `ERROR` voor mislukte mutaties;
- technische stacktraces alleen in debuglogs/detailpanelen, niet als enig gebruikersbericht.

### 3.9 Metadata-connectie en querylaag

De metadata-integratie is een afzonderlijk subsysteem met één publiek contract. De rest van de applicatie kent alleen gestandaardiseerde queries en resultaten; providerendpoints, veldnamen, authenticatiemethoden en responsevormen blijven infrastructuurdetails.

#### 3.9.1 Publieke use cases

| Use case | Invoer | Resultaat |
|---|---|---|
| Zoeken film | titel, optioneel jaar/IMDb-ID | meerdere genormaliseerde filmkandidaten |
| Resolven film | titel, optioneel jaar/IMDb-ID | één `MovieMeta` plus bronnen, confidence, ontbrekende velden en conflicten |
| Zoeken serie | titel, optioneel jaar/IMDb-ID | meerdere genormaliseerde seriekandidaten |
| Resolven serie | titel, optioneel jaar/IMDb-ID | één `SeriesMeta` met IMDb-, TMDb- en TVDB-ID's voor zover beschikbaar |
| Resolven seizoenscontext | seriecontext, seizoennummer, voorkeur voor seizoenstype | `SeasonContext` met gekozen ID en gebruikte seizoensvolgorde |
| Resolven afleveringen | seizoenscontext of provider-ID's | mapping van afleveringsnummer naar `EpisodeMeta` |
| Resolven mediamap | mapinformatie, optionele titel/jaar/mediatype | mediatype, metadata en voorgestelde mapnaam |

Elke query krijgt een type veilig inputmodel. Gebruik geen losse provider-dictionaries buiten de adapter- en orchestratorgrens.

#### 3.9.2 Providerrollen

| Provider | Normatieve rol |
|---|---|
| TMDb | primair voor film- en seriestructuur, overzichten, genres, runtime, crew/cast |
| OMDb | direct IMDb-ID-pad, IMDb-rating/stemmen en verrijking/fallback |
| TVDB | primair voor serie-/seizoen-/afleveringsstructuur en afleveringsnummering |

Een provider mag niet zomaar het resultaat van een andere provider overschrijven. Veldkeuze gebeurt via een centrale mergefunctie en een expliciete prioriteitsmatrix.

#### 3.9.3 Queryflow film

```mermaid
flowchart TD
    A[Filmquery] --> B[Valideer titel, jaar en IMDb-ID]
    B --> C[Cache op genormaliseerde sleutel]
    C -->|hit| D[Gestandaardiseerd resultaat]
    C -->|miss| E{IMDb-ID aanwezig?}
    E -->|ja| F[OMDb direct lookup]
    E -->|nee| G[TMDb zoeken/resolven]
    F --> H{Bruikbaar?}
    H -->|ja| I[Ontvang plus merge]
    H -->|nee| G
    G --> J[OMDb verrijking/fallback]
    J --> K{Nog niets bruikbaar?}
    K -->|ja| L[Genormaliseerde titelvarianten]
    K -->|nee| M[Merge en conflictregistratie]
    L --> M
    M --> N[Confidence en ontbrekende velden]
    N --> O[Positief of negatief cachen]
    O --> D
```

Regels:

- een geldig IMDb-ID is voor disambiguatie betrouwbaarder dan alleen een titel;
- combineer meerdere bruikbare providerresultaten; return niet onnodig de eerste louter gevulde response;
- probeer titelvarianten alleen na de normale titel-/ID-paden;
- titelvarianten omvatten ten minste diakritiek/ASCII-normalisatie, whitespace/punctuatienormalisatie en beheerste verwijdering van vooraanstaande lidwoorden;
- geen variant moet een ander medium accepteren zonder jaar-/ID-controle.

#### 3.9.4 Queryflow serie en seizoenscontext

```mermaid
flowchart TD
    A[Seriequery] --> B[TMDb seriecontext]
    A --> C[TVDB serie-ID via IMDb of titel + jaar]
    A --> D[OMDb verrijking]
    B --> E[Merge SeriesMeta]
    C --> E
    E --> F{Seizoen gevraagd?}
    D --> E
    F -->|nee| G[Resultaat met alle IDs]
    F -->|ja| H[Probeer gekozen seizoensvolgorde]
    H --> I[Fallback official/aired/dvd/absolute zonder duplicaten]
    I --> J{TVDB seizoen-ID gevonden?}
    J -->|ja| K[SeasonContext + gebruikte volgorde]
    J -->|nee| L[Diagnostiek; geen impliciete guess]
```

Voor de fallbackvolgorde:

- begin met de expliciete gebruikerskeuze;
- probeer daarna alleen ondersteunde, gedocumenteerde alternatieven;
- sla geen map op “official” over wanneer feitelijk “dvd” is gevonden zonder dit zichtbaar te rapporteren;
- `season_type_used` is verplicht onderdeel van het resultaat;
- bij meerdere dezelfde seizoennummers of onverenigbare mappings stopt de operatie voor gebruikerscontrole.

#### 3.9.5 Queryflow afleveringen

1. Resolveer eerst de serie en verzamel IMDb-, TMDb- en TVDB-ID's.
2. Resolveer vervolgens de juiste TVDB-seizoencontext.
3. Haal TVDB-afleveringen op voor exacte structuur, nummering, titel, airdate en TVDB-aflevering-ID.
4. Haal TMDb-seizoensafleveringen op voor verrijking wanneer een TMDb-serie-ID bestaat.
5. Gebruik OMDb zo nodig voor direct beschikbare IMDb-afleveringsverrijking; behandel ontbrekende OMDb-episodeondersteuning niet als providercrash.
6. Merge op seizoensnummer en afleveringsnummer, niet op lijstindex.
7. Bewaar conflicts, ontbrekende velden en bronherkomst.
8. Retourneer een mapping per afleveringsnummer, zodat multi-episodebestanden meerdere `EpisodeMeta`-records kunnen raadplegen.

#### 3.9.6 Veldprioriteit en conflicts

De exacte numerieke matrix blijft codeconfiguratie, maar deze voorkeuren zijn normatief:

| Gegevenstype | Films | Series | Afleveringen |
|---|---|---|---|
| titel | TMDb > OMDb | TMDb of geverifieerde TVDB-context > OMDb > lokale hint | TVDB of TMDb > overige bronnen |
| jaar | TMDb > OMDb | TMDb > OMDb > lokale hint | airdate bepaalt zo nodig jaar |
| IMDb-ID | OMDb > TMDb | OMDb > TMDb > gevalideerde hint | aflevering-IMDb-ID indien expliciet; anders serie-ID niet mislabelen |
| TMDb-ID | TMDb exclusief | TMDb exclusief | TMDb external ID indien beschikbaar |
| TVDB-ID | n.v.t. | TVDB exclusief | TVDB exclusief |
| rating/stemmen | OMDb > TMDb | OMDb > overige bronnen | providerafhankelijk, met bronlabel |
| overview | TMDb > OMDb | TMDb > OMDb | TMDb > TVDB |
| airdate/nummering | n.v.t. | n.v.t. | TVDB/TMDb-structuur boven tekstuele hints |

Voordat een nieuwe veldwaarde wordt geaccepteerd:

- normaliseer typen en lege waarden;
- vergelijk semantische waarden, niet alleen ruwe strings;
- registreer een verschil als `ConflictRecord` wanneer beide bronnen een waarde leveren;
- vermeld gekozen bron en reden;
- raak exclusieve provider-ID's nooit kwijt door een merge;
- een confidence score is diagnostiek, geen automatische autorisatie om te hernoemen of overschrijven.

#### 3.9.7 Gestandaardiseerde resultaten

`MovieMeta`, `SeriesMeta`, `SeasonMeta` en `EpisodeMeta` bevatten ten minste:

- kernmetadata;
- alle relevante provider-ID's;
- `source` en `source_id`;
- `confidence` van 0-100;
- `missing_fields`;
- `conflicts`;
- zo nodig `provider_attempts` of equivalente diagnostiek.

Een “niet gevonden”-resultaat moet te onderscheiden zijn van “provider niet bereikbaar”, “credentials ontbreken” en “afgebroken door gebruiker”. Lege dataklassen mogen deze foutklassen niet maskeren.

#### 3.9.8 Caching

Gebruik thread-safe TTL-cache met gescheiden positieve en negatieve resultaten.

- positieve TTL als startwaarde: 3600 seconden;
- negatieve TTL als startwaarde: 300 seconden;
- maximaal aantal entries configureerbaar; startwaarde 1000 of 2000;
- cachekeys bevatten het mediatype, genormaliseerde titel, jaarhint, IMDb/provider-ID en seizoensvolgorde waar relevant;
- een credentialwissel of providerconfiguratiewijziging invalideert gecachte providerstatus/resultaten waar nodig;
- negatieve cache verbergt nooit permanente configuratiefouten;
- annuleren wordt niet gecachet;
- voeg counters toe voor hit, miss, negative hit, eviction en invalidatie als observability nodig is.

Afgeleide prestatieclaims moeten worden gemeten. Herhaalde cachehits zijn geen vervanging voor een echte cold-lookuptest.

#### 3.9.9 Retry, timeout en rate limiting

Per provider:

- valideer configuratie vóór een netwerkcall;
- gebruik begrensde timeouts;
- respecteer `Retry-After` indien aanwezig;
- retry alleen tijdelijke fouten, netwerkproblemen, 429 en passende 5xx-responses;
- retry niet op permanente 4xx-fouten, invalid identifiers of niet gevonden;
- gebruik exponential backoff met jitter;
- respecteer een gedeelde rate limiter per provider, ook bij parallelle gebruikersacties;
- annuleer een lopende retryketen direct wanneer de UI-taak is geannuleerd;
- leg het eindresultaat per poging vast zonder secrets in de log.

Startgrenzen uit de oude code (circa 0,4-0,6 seconden minimuminterval, maximaal 3 retries) zijn configuratievoorstellen, geen bewezen optimale waarden.

#### 3.9.10 Providerstatus in de UI

Toon per provider minimaal één van:

- geconfigureerd;
- niet geconfigureerd;
- tijdelijk niet beschikbaar;
- beperkte/rate-limited beschikbaarheid;
- configuratie ongeldig.

Providerproblemen mogen alleen leiden tot “actie gedeactiveerd” wanneer de use case echt van die provider afhankelijk is. Een operationeel fallbackpad blijft beschikbaar wanneer een andere provider de noodzakelijke identiteit of metadata kan leveren.

### 3.10 MediaInfo-resolutie en extractie uit paden

De bestaande `MediaInfoResolver`-richting mag worden behouden als use case, maar niet als UI-laag. Het gewenste gedrag:

1. extraheer titel, jaar en eventueel IMDb-ID uit de mapnaam;
2. gebruik een expliciet mediatype wanneer de UI dat weet;
3. auto-detectie alleen als read-only heuristiek en providercontrole;
4. probeer serie- en filmdetectie deterministisch, met jaar/ID als disambiguatie;
5. retourneer een resultaat met:
   - `success`;
   - mediatype;
   - titel, jaar en provider-ID's;
   - geformatteerde naam;
   - confidence;
   - waarschuwingen/diagnostiek;
6. gooi bij geen match geen exception naar de UI; rapporteer een typed `not_found`;
7. voer bij auto-detectie geen mutatie uit.

Auto-detectie via extern netwerk is trager en minder deterministisch dan een door de gebruiker gekozen tab. Daarom mag `auto` nooit de expliciete `Films`-/`Series`-context overrulen.

### 3.11 Configuratie- en credentialgrens

De applicatie ondersteunt twee configuratiecategorieën:

1. niet-gevoelige gebruikersinstellingen: roots, seizoensvolgorde, specialsmodus, datumformaat, jaargrens, scanoptie en extensies;
2. providercredentials: TMDb-token/key, OMDb-key, TVDB-key/PIN.

Verplicht:

- laad secrets éénmalig via een secretstoreinterface of veilig besturingssysteemmechanisme;
- geef provideradapters credentials via dependency injection;
- supporteer omgevingsvariabelen voor headless tests/CI, maar niet als enige desktopoplossing;
- commit nooit reële secrets of geheime voorbeeldwaarden;
- een `.env.example` bevat alleen lege plaatsaanduidingen;
- migreer bekende legacyconfigkeys, zonder onbekende velden blind over te nemen;
- log bij migratie alleen veldnamen/status, nooit waarden;
- een ontbrekende key schakelt uitsluitend de betreffende provider uit.

### 3.12 Dependencybeleid

De dependencybasis is bewust klein en gescheiden in runtime en ontwikkeling:

| Dependency | Noodzaak | Besluit |
|---|---|---|
| `PySide6` | Desktop-UI, `QThread`, bestandsmodel, dialogs en widgets | Handhaven als runtimevereiste; moderne 6.x-versie |
| `requests` | Legacy- en infrastructuur-HTTP-client met sessions, timeouts en retries | Handhaven en upgraden binnen requests 2.x |
| `beautifulsoup4` | Robuuste IMDb JSON-LD-extractie; regex blijft fallback, geen primaire parser | Expliciet als runtimevereiste opnemen |
| `keyring` | Veilige providersecretopslag voor de herbouw | Nieuw runtimevereiste |
| `pytest` | Offline unit- en integratietests | Alleen ontwikkeldependency |
| `pytest-qt` | Gecontroleerde Qt-widget-, signal- en eventlooptests | Nieuw; alleen ontwikkeldependency |
| `pytest-cov` | Meetbare regressiedekking van domein en services | Alleen ontwikkeldependency |
| `tmdbv3api` | Alleen gebruikt door het niet-actieve bestand `old-tmdb - kopie.py` | Niet opnemen; actieve TMDb-adapter herbouwt HTTP rechtstreeks en moet aan een eigen contract voldoen |
| `http.client`, `urllib.parse`, `json`, `xml.dom`, `unittest` | Standaardbibliotheek | Geen dependency |

`requirements.txt` bevat uitsluitend runtimepakketten. `requirements-dev.txt` neemt runtime over via `-r requirements.txt` en voegt testtooling toe. Gebruik versiegrenzen per major-versie om onbedoelde breaking upgrades bij een gewone installatie te voorkomen.

De minimumversies zijn een afgeleid beheersbesluit, geen substituut voor validatie. Bij iedere deliberate minimum-/major-upgrade moet de AI:

1. een schone virtuele omgeving maken;
2. runtime- en dev-vereisten installeren;
3. de volledige relevante testset draaien;
4. GUI-import en minimale applicatiestart controleren;
5. dependencyconflicten met `pip check` uitsluiten;
6. pas daarna de ondergrens in de requirements verhogen.

---

## 4. UI-overname voor de Code-AI

### 4.1 Direct overnemen

De Code-AI moet de volgende elementen herkenbaar overnemen zonder oude controllerlogica te kopiëren:

- horizontale splitter met bibliotheekboom links en werkruimte rechts;
- topmenubalk en toolbaractie voor verversen;
- hoofdtabbladen `Films` en `Series`;
- serie-subnavigatie `Serie`, `Seizoenen`, `Afleveringen`, `NFO`;
- formuleervelden voor titel, jaar, IMDb-ID en voorstel;
- samenvattingsgroep met rootnaam, status, IMDb-ID en jaar;
- seizoentabellen met verborgen technische kolommen;
- kandidaatselectiedialoog met titel, jaar en IMDb-ID;
- controledialogen met serie-/seizoencontext;
- checkbox- en previewtabellen voor renames/NFO;
- instellingenveldgroepen;
- Nederlandse labels en expliciete statusberichten.

### 4.2 Nieuw opstellen

Deze UI-elementen moeten nieuw worden opgebouwd:

- herbruikbare banner voor providerstatus en ontbrekende configuratie;
- herbruikbare `OperationPreviewDialog` voor rename- en NFO-acties;
- consequente `Selecteer alles`- en `Wis selectie`-bediening;
- kolom `Status` met zowel tekst als kleur;
- tooltip of detailpaneel voor diagnostiek;
- een expliciete uitvoerlocatie voor NFO;
- overschrijfwaarschuwing met bestandsdiff;
- voortgangsweergave met operationeel annuleren;
- resultaatvenster met succes-, skip- en foutaantallen;
- verborgen secretvelden met maskering.

### 4.3 Niet overnemen

- directe calls naar providers vanuit dialogen;
- directe `os.rename`, `write_text` of NFO-schrijfaanroepen vanuit widgets;
- opeenvolgende `cfg.set(...)`-schrijfacties per settingsveld;
- afhankelijkheid van `os.getcwd()`;
- globale mutable providerclients als enige bron van waarheid;
- dubbele klassendefinities;
- catch-all fallback die fouten als succes of ontbrekende data presenteert;
- `--selftest`-code en productie-entrypoints na de normale `main()`-blokkering.

---

## 5. Stappenplan voor de Code-AI

Voer onderstaande stappen in deze volgorde uit. Werk bij elke stap in kleine commits, behoud compilatie en laat bestaande UI-labels zo lang mogelijk intact.

### Uitvoeringsdiscipline per stap

Voor iedere stap geldt:

1. Begin met een korte inventaris van de bestaande code en relevante tests.
2. Schrijf of activeer eerst tests die het gewenste contract beschrijven.
3. Verander één gelaagde verantwoordelijkheid tegelijk.
4. Gebruik fakes voor netwerk en tijdelijke directories voor filesystemacties.
5. Voer het smalste relevante test- en typecheckcommando uit.
6. Documenteer breaking changes en migratiestappen.
7. Rond een stap alleen af wanneer het genoemde acceptatiecriterium aantoonbaar is gehaald.
8. Commit werk niet automatisch naar een gedeelde of beschermde branch zonder opdracht; bereid wel een heldere wijzigingssamenvatting voor.

De AI mag de historische `metadata/`-modules hergebruiken wanneer zij aan de contracten voldoen. Zij moet de API niet herschrijven “omdat het overzichtelijker is” als dat geen huidige defect of acceptatie-eis oplost. Omgekeerd mag placeholdercode zoals `metadata_unified.py` niet als werkend uitgangspunt worden beschouwd; voltooi providers eerst met tests of bouw de façade op de geverifieerde `metadata/`-implementatie.

### Stap 1 — Contracttests vastleggen

1. Maak karakteriseringstests voor:
   - parsing van serie-, film-, seizoen- en afleveringsnamen;
   - bijzondere gevallen zoals multi-episode, specials, cuts, collectiejaarbereiken;
   - sanitization en veilige doelpaden;
   - voorgestelde bestands- en mapnamen;
   - NFO-veldinhoud en XML-structuur.
2. Zet geanonimiseerde providerresponses vast als JSON-fixtures. Neem nooit echte credentials of volledige authorisatieheaders op in fixtures.
3. Test de oude regels zonder netwerk of echte mediabibliotheek.
4. Leg het huidige extern zichtbare gedrag vast, ook als een oude implementatiedetail later moet verdwijnen.
5. Maak contracttests voor de methoden die de orchestrator van elke provider verwacht, inclusief fout- en lege responsepaden.
6. Leg per UI-workflow vast welk resultaat alleen read-only is en welk resultaat een mutatiepreview vertegenwoordigt.

**Acceptatiecriterium:** de tests draaien volledig offline en gebruiken tijdelijke directories.

### Stap 2 — Domein en operationele modellen maken

1. Extraheer dataclasses voor film, serie, seizoen, aflevering en metadata-diagnostiek.
2. Voeg waardeobjecten toe voor mediaquery, seizoensquery, bestandsoperatie en preview.
3. Maak pure functies voor naamparsing, matching en naamsvorming.
4. Verwijder alle Qt-, HTTP- en filesystemimports uit deze laag.
5. Modelleer expliciete uitkomsttoestanden: `success`, `not_found`, `provider_unavailable`, `invalid_input`, `cancelled` en `failed`.
6. Zorg dat `MovieMeta`, `SeriesMeta`, `SeasonMeta` en `EpisodeMeta` geen providerresponse-dictionaries als onbeheerde openbare API vereisen.

**Acceptatiecriterium:** de domeinlaag kan onafhankelijk in een interpreter zonder PySide6 worden geïmporteerd.

### Stap 3 — Configuratie en providergrens beveiligen

1. Definieer configschema en settingsrepository.
2. Verhuis credentials uit repositoryconfiguratie en broncode naar een secretstore.
3. Maak één providerinterface.
4. Wikkel OMDb, TVDB en TMDb als adapters om.
5. Centraliseer retry, rate limit, timeout, caching, titelvarianten en fallback.
6. Voeg migratie voor de bestaande `config.json` toe zonder secrets te loggen.
7. Breng de feitelijke methodesignaturen van `TMDbProvider`, `OMDbProvider`, `TVDBProvider` en `MetadataOrchestrator` in overeenstemming; verwijder hardcoded tokens.
8. Leg de providerprioriteit per mediatype en veld op één plek vast en test conflictregistratie.
9. Voeg een providerstatusservice toe voor de UI.
10. Controleer bij dependencywijzigingen eerst de feitelijke imports; archiveer ongebruikte clientlibraries in plaats van ze preventief te installeren.

**Acceptatiecriterium:** de app start met nul providers, toont ontbrekende configuratie, crasht niet, alle orchestrator/providercontracttests slagen met fakes en `requirements.txt` beschrijft uitsluitend noodzakelijke runtime-dependencies.

### Stap 4 — Filesystem- en previewservices bouwen

1. Maak een file-systeminterface met veilige padvalidatie voor drive-, relative- en UNC-paden.
2. Bouw rename-, NFO-write- en conflictpreview zonder mutatie.
3. Controleer bron, doel en overschrijven opnieuw bij apply.
4. Maak hernoemplanning case-safe voor Windows.
5. Voeg per-batch operatie-ID's, rollback of hersteladvies toe waar atomisch hernoemen niet mogelijk is.

**Acceptatiecriterium:** previewfuncties veroorzaken nul wijzigingen; apply-tests gebruiken alleen tijdelijke paden.

### Stap 5 — Applicatieservices uit de oude controller halen

1. Maak use cases voor rootlookup, kandidaatselectie, seizoenoplossing, afleveringsdetectie en NFO-generatie.
2. Elk use case-object accepteert interfaces, nooit een concrete widget.
3. Services retourneren immutable previews en gedetailleerde diagnostiek.
4. Voorzien requests van operation-ID's en cancellation tokens.
5. Gebruik één `MetadataService`-grens voor UI-query's in plaats van directe orchestrator- of providerinstanties per dialoog.
6. Houd de mediatype-/titel-/jaar-/IMDb-input intact tussen zoekresultaat, kandidaatselectie en definitieve resolve.

**Acceptatiecriterium:** alle hoofdwerkstromen zijn zonder Qt uitvoerbaar in applicatietests.

### Stap 6 — Lege nieuwe UI-shell bouwen

1. Bouw `MainWindow`, splitter, bestandboom, Films-/Series-tabs en de vier serie-weergaven.
2. Bekabel alleen selectie- en viewstate.
3. Voeg geen provider- of writecode toe aan widgets.
4. Test tabwisseling, selectieherstel, rootwisseling en disabled states.

**Acceptatiecriterium:** de shell start met lege/fake services en toont dezelfde navigatiestructuur.

### Stap 7 — Film- en serierootflow overzetten

1. Koppel de rooteditor aan `lookup`- en `rename-preview`-services.
2. Bouw kandidaatselectie met jaarhint.
3. Koppel `Apply hernoemen` uitsluitend aan het bevestigde preview.
4. Vernieuw boom en huidige selectie na succes.
5. Behoud collectieherkenning en het apart hernoemen van het primaire filmbestand.

**Acceptatiecriterium:** voor beide mediatypes zijn success-, cancel-, provider-fout- en conflictpaden getest.

### Stap 8 — Seizoenflow overzetten

1. Toon seizoensubmappen en afgeleide seizoennummers.
2. Koppel de seizoensvolgorde aan providerresolutie.
3. Bouw de seizoenscontroledialoog op basis van een previewmodel.
4. Implementeer spot-check als read-only operatie.

**Acceptatiecriterium:** geen seizoensrename is mogelijk bij onvolledige rootmetadata of ontbrekend seizoen-ID.

### Stap 9 — Afleveringsflow overzetten

1. Extrahere episodeparse- en fuzzy-matchregels naar pure functies.
2. Analyseer alle ondersteunde videopatternen en de optionele één submaplaag.
3. Genereer per bestand één status: `ok`, `warning`, `error` of `unchanged`.
4. Bouw de reviewtabel met select-all, rijselectie, tooltipdiagnose en preview.
5. Voeg een bevestigingsdialoog toe met alle definitieve bron/doelparen.
6. Pas een geselecteerde batch toe en rapporteer per bestand.

**Acceptatiecriterium:** testen dekken multi-episode, specials, onherkenbare naam, verkeerd seizoennummer en naamconflict.

### Stap 10 — NFO-flow herbouwen

1. Definieer een provideronafhankelijk NFO-domeinmodel.
2. Bouw `tvshow`, `season` en `episode` NFO's via één serializer.
3. Laat een preview de samengevoegde bronnen, doelbestanden en overwrite-status tonen.
4. Schrijf altijd naar een expliciete, gevalideerde doelmap.
5. Voeg round-trip XML-tests toe.

**Acceptatiecriterium:** geen NFO schrijft naar `os.getcwd()`, en bestaande doelbestanden worden niet stil overschreven.

### Stap 11 — Instellingen, migratie en UX afronden

1. Vervang de losse vrije-tekstkeuzes waar mogelijk door combo's, booleans en padselectors.
2. Valideer paden asynchroon indien netwerkpaden traag kunnen reageren.
3. Sla settings atomair op en initialiseer services pas opnieuw na een geldige save.
4. Voeg providerstatus, secretmaskering, annuleerbare voortgang en toegankelijkheid toe.
5. Migreer alleen bekende legacykeys.

**Acceptatiecriterium:** ongeldige settings laten de vorige geldige configuratie intact.

### Stap 12 — Oude monolith uitfaseren

1. Laat de nieuwe entrypoint de volledige UI bedienen.
2. Schrap imports van de nieuwe code naar `app_check_media_V15.py`.
3. Vergelijk de oude en nieuwe naamvoorstellen op een representatieve fixture-set.
4. Archiveer de oude applicatie als alleen-lezen referentie of verwijder haar na verificatie.
5. Werk installatie-instructies en requirements bij.
6. Verwijder of kwalificeer verouderde stukken uit `metadata_unified.py`, voorbeeldscripts en duplicaatdocumentatie zodat een nieuwe ontwikkelaar niet opnieuw een TODO-façade of hardcoded-credentialpad volgt.
7. Maak één actuele ontwikkelaarsstartpagina met installatie, configuratie, tests en startcommando.

**Acceptatiecriterium:** de nieuwe applicatie wordt gestart zonder dat het oude bestand aanwezig of importeerbaar hoeft te zijn.

### Verplichte fase-oplevering

Na iedere stap levert de AI beknopt:

- gewijzigde modules;
- behaalde acceptatiecriteria;
- uitgevoerde testcommando's en uitkomsten;
- openstaande risico's;
- eventuele bewust uitgestelde items met reden;
- de volgende stap en haar afhankelijkheden.

Als een acceptatiecriterium niet is gehaald, meld de stap als `gedeeltelijk` of `geblokkeerd`. Label haar niet als voltooid op basis van alleen compilatie.

---

## 6. Teststrategie

### Unit tests

- map- en bestandsnaamparsing;
- sanitization en UNC-padveiligheid;
- providermerge en conflicts;
- seizoens- en afleveringsmatching;
- confidence/missing-fielddiagnostiek;
- titelvariantgeneratie zonder onbedoelde betekenisverandering;
- cachekeys, positieve/negatieve TTL en invalidatie;
- providercontracten en responsnormalisatie;
- retrybeslissingen per HTTP-/netwerkfoutklasse;
- onderscheid tussen not-found, provider-failure, invalid-input en cancelled;
- NFO-serializer;
- previewmodellen;
- settingsvalidatie.

### Integratietests

- tijdelijke filmbibliotheek;
- tijdelijke seriebibliotheek met meerdere seizoenen;
- gemockte OMDb-, TVDB- en TMDb-adapters;
- cache- en fallbackgedrag;
- fallbackketen voor alleen/geen IMDb-ID, alleen TMDb-ID, alleen TVDB-ID en ontbrekende credentials;
- rate limiting en cancellation van backoff/retry;
- schrijfconflict, bestemming bestaat al en bron verdween;
- cancel tijdens een verlengde taak.

### UI-tests

- tab- en subnavigatiewisseling;
- selectie in de boom;
- enabled/disabled states;
- kandidaatselectie;
- selecteer alles / deels selecteren;
- preview, annuleren en bevestigen;
- progress en gewijzigde selectie tijdens een lopende taak;
- succesvolle refresh na mutatie.

### Handmatige regressie op Windows

1. Werk met een gelimiteerde testbibliotheek op lokaal volume.
2. Herhaal root-, seizoen-, aflevering- en NFO-workflows op een UNC-share.
3. Test bestanden die in Verkenner of een mediaplayer openstaan.
4. Test ontbrekende providerkeys, timeout, rate limit en een provider die geen resultaat vindt.
5. Controleer dat bij annuleren geen preview wordt toegepast.

### Verwijzingsfixtures

Leg ten minste deze queryfixtures vast:

- eenduidige film met titel en jaar;
- directe film-ID-resolutie;
- twee dezelfde filmtitels uit verschillende jaren;
- gelauwerde titel met accent/ASCII-variant;
- serie met geldige IMDb-, TMDb- en TVDB-koppeling;
- serie waarvoor één provider ontbreekt;
- serie met verschillende officiële en DVD-seizoennummering;
- seizoen met specials;
- multi-episodebestand;
- aflevering zonder expliciet SxxExx maar met bruikbare titel;
- aflevering met verkeerd seizoennummer;
- volledig ontbrekende metadata;
- malformed providerresponse;
- tijdelijke timeout/rate limit gevolgd door herstel.

Geen fixture mag echte tokens, accountgegevens, NAS-credentials of productiepaths bevatten.

---

## 7. Done-definition voor de nieuwe applicatie

De herbouw is klaar wanneer:

- de herkenbare UI-structuur aanwezig is;
- `Films` en alle vier seriesubweergaven volledig werken;
- alle mutaties een preview- en bevestigingsstap hebben;
- providers via interfaces en mocks getest kunnen worden;
- de orchestratorcontracten overeenkomen met alle provideradapters;
- film-, serie-, seizoen- en afleveringqueries de gedocumenteerde fallbackvolgorde volgen;
- providerconflicten, bronkeuze, ontbrekende velden en confidence zichtbaar in diagnostiek blijven;
- alle asynchrone UI-taken cancelbaar zijn en geen verouderde selectie kunnen overschrijven;
- NFO-bestanden naar een expliciete doelmap gaan;
- credentials niet in code of repositoryconfiguratie staan;
- geen dubbele klassendefinities of dubbele productie-entrypoints bestaan;
- de oude monolith niet meer wordt geïmporteerd;
- naamconventies, NFO-XML en de belangrijkste fallbackscenario's regressietests hebben;
- alle operationele fouten een concrete gebruikerstaal en technische details bieden.

## 8. Bronconsolidatie en afwijkingen

Dit document vervangt de volgende historische documenten als normatieve implementatie-instructie:

| Historisch document | Overgenomen waarde | Niet klakkeloos overnemen |
|---|---|---|
| `METADATA_QUICK_REFERENCE.md` | beslisbomen, fallbackvolgorde, cacheconcept, providerrollen, troubleshooting | onbewezen latencies/speedup en productiestatus |
| `METADATA_INTEGRATION_GUIDE.md` | gelaagde integratie, normalisatie, field priorities, voorbeelden | credentials in bron/configuratie, API's of modelvelden die niet in de huidige contracten bestaan |
| `METADATA_EXTRACTION_README.md` | extractiepad, bestandsinventaris, integratiechecklist | claim dat alle extractie production-ready of nul dependency is |
| `INTEGRATION_INSTRUCTIONS_FOR_AI.md` | gefaseerde uitvoering, tests, wrapperlaag, deployment/maintenance | TODO-stubs als implementatiebasis, automatische deploy/merge zonder opdracht |
| `EXTRACTION_AND_INTEGRATION_SUMMARY.md` | queryanalyse, providerstrategie, outputmodellen, performancedoelen | geschatte tijd, testcounts en prestaties zonder meting |
| `DELIVERABLES_SUMMARY.txt` | historische opleverinventaris en use cases | claims van volledigheid of productiegereedheid zonder verificatie |

Wanneer één van deze documenten een concreet gedrag noemt dat niet met de actuele interface strookt, moet de AI eerst:

1. de actuele aanroepers en implementaties vergelijken;
2. een contracttest voor het beoogde gedrag toevoegen;
3. de kleinste passende adapter- of orchestratorwijziging kiezen;
4. het gemoderniseerde contract in dit masterdocument weerspiegelen indien de functionaliteit daarmee fundamenteel wijzigt.

De historische documenten hoeven na de herbouw niet als losse onboarding door een nieuwe AI te worden ingelezen.

## 9. Eerste opdracht aan een Code-AI

Gebruik exact deze startopdracht voor de implementatie:

> Bouw de desktopmedia-applicatie volledig opnieuw naast `app_check_media_V15.py` volgens `docs/APP_REBUILD_SPECIFICATION.md`, dat de enige normatieve herbouwinstructie is. Lees eerst de actuele broncode en toets de historische metadata-claims eraan. Importeer de oude applicatie niet.
>
> Werk uitsluitend stapsgewijs: contract- en karakteriseringstests; pure domeinmodellen en parsers; secret/configuratiegrens; providercontracten en orchestrator; cache/retry/fallback; filesystempreview; applicatieservices; UI-shell; film/serie/seizoen/aflevering/NFO-flows; uitfasering van de monolith. Gebruik geanonimiseerde providerfixtures, fakes en tijdelijke directories. Verander of test nooit tegen de echte mediabibliotheek.
>
> Behoud de Nederlandse hoofdindeling `Films` en `Series` met `Serie`, `Seizoenen`, `Afleveringen` en `NFO`. Widgets mogen geen directe netwerk- of filesystem-I/O uitvoeren. Elke mutatie volgt `preview -> bevestiging -> hercontrole -> apply -> resultaat`. Zet credentials nooit in broncode, repositoryconfiguratie, logs of fixtures. Los contractbreuken tussen de huidige TMDb-adapter en orchestrator expliciet op; beschouw `metadata_unified.py` uitsluitend als conceptueel tenzij alle stubs getest zijn geïmplementeerd.
>
> Rapporteer na iedere stap gewijzigde modules, tests en resultaten, behaalde acceptatiecriteria, open risico's, onderbouwde afwijkingen en de volgende stap. Declareer niets voltooid zonder tests. Push, merge of verander geen gedeelde main-branch zonder een afzonderlijke expliciete opdracht.
