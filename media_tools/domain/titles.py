"""Pure regels voor titelvergelijking en zoekvarianten (spec §3.9.3)."""

from __future__ import annotations

import re
import unicodedata

# Lidwoorden die vooraan een titel mogen worden weggelaten bij een fallback-zoekopdracht.
LEADING_ARTICLES = ("the", "a", "an", "de", "het", "een", "le", "la", "les", "l'", "der", "die", "das", "el", "il")


def strip_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _collapse_punctuation(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def normalize_title(title: str) -> str:
    """Vergelijkingssleutel: zonder accenten, hoofdletters, leestekens en '&'/'and'-verschil."""
    text = strip_diacritics(unicodedata.normalize("NFC", title)).casefold()
    text = text.replace("&", " and ")
    return _collapse_punctuation(text)


def strip_leading_article(title: str) -> str | None:
    """Titel zonder lidwoord vooraan, of ``None`` als er geen lidwoord is (of niets overblijft)."""
    stripped = title.strip()
    low = stripped.casefold()
    for article in LEADING_ARTICLES:
        sep = "" if article.endswith("'") else " "
        prefix = article + sep
        if low.startswith(prefix) and len(stripped) > len(prefix):
            return stripped[len(prefix):].lstrip()
    return None


def title_variants(*titles: str | None) -> list[str]:
    """Geordende, unieke zoekvarianten: eerst de titels zelf, dan zonder accenten,
    zonder leestekens en ten slotte zonder lidwoord vooraan."""
    base = [unicodedata.normalize("NFC", t).strip() for t in titles if t and t.strip()]
    out: list[str] = []

    def add(value: str | None) -> None:
        if value and value.casefold() not in {v.casefold() for v in out}:
            out.append(value)

    for t in base:
        add(t)
    for t in base:
        add(strip_diacritics(t))
        add(_collapse_punctuation(strip_diacritics(t)))
    for t in list(out):
        add(strip_leading_article(t))
    return out


def titles_match(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    na, nb = normalize_title(a), normalize_title(b)
    if na == nb:
        return True
    sa, sb = strip_leading_article(na) or na, strip_leading_article(nb) or nb
    return sa == sb
