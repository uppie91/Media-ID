"""
Utilities voor titelnormalisatie en zoekvariant-generatie.

Helpt bij het oplossen van lookup-fouten door accenten/speciale tekens, door
geordende zoekvariant-lijsten te genereren (origineel → ASCII-variant).
"""
from __future__ import annotations

import unicodedata
import re
from typing import List


def strip_diacritics(text: str) -> str:
    """
    Verwijder diakritische tekens (accenten) uit een string via NFD-decompositie.

    Voorbeelden::

        strip_diacritics("Astérix")  -> "Asterix"
        strip_diacritics("Galliër") -> "Gallier"
        strip_diacritics("Über")    -> "Uber"
    """
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def title_search_variants(title: str) -> List[str]:
    """
    Geef een geordende lijst van titelvarianten terug om bij zoeken te proberen.

    Volgorde:
    1. Originele titel (NFC-genormaliseerd, spaties verwijderd).
    2. ASCII-variant zonder diakritische tekens — alleen toegevoegd als die
       afwijkt van de originele titel.

    Duplicaten worden verwijderd met behoud van volgorde.

    Voorbeelden::

        title_search_variants("Astérix le Gaulois")
        -> ["Astérix le Gaulois", "Asterix le Gaulois"]

        title_search_variants("Inception")
        -> ["Inception"]   # geen diakritische tekens, dus geen extra variant
    """
    if not title:
        return []

    variants: List[str] = []

    # 1) NFC-genormaliseerde originele titel
    nfc = unicodedata.normalize("NFC", title).strip()
    if nfc:
        variants.append(nfc)

    # 2) Variant zonder diakritische tekens (alleen toevoegen als anders)
    stripped = strip_diacritics(nfc)
    if stripped and stripped != nfc:
        variants.append(stripped)

    # 3) Punctuatie-normalisatie (bijv. "Star Trek: Strange New Worlds" →
    #    "Star Trek Strange New Worlds")
    punct_normalized = re.sub(r"[^\w\s]", " ", nfc, flags=re.UNICODE)
    punct_normalized = re.sub(r"\s+", " ", punct_normalized).strip()
    if punct_normalized and punct_normalized not in variants:
        variants.append(punct_normalized)

    # 4) Gecombineerde ASCII + punctuatie-normalisatie
    punct_ascii = re.sub(r"[^\w\s]", " ", stripped, flags=re.UNICODE)
    punct_ascii = re.sub(r"\s+", " ", punct_ascii).strip()
    if punct_ascii and punct_ascii not in variants:
        variants.append(punct_ascii)

    return variants
