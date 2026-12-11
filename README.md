# Media-ID

Desktopapplicatie (PySide6) die mediabestanden identificeert en metadata toevoegt uit TMDb, TVDB en OMDb.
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

## API-sleutels

Sleutels staan nooit in deze repository. De app leest ze uit `%APPDATA%\Media-ID\secrets.json` (buiten de repo);
omgevingsvariabelen uit `.env.example` gaan daarvoor. Afwijking van spec §3.7/§3.12: op verzoek van de eigenaar
een lokaal configbestand in plaats van `keyring`.
