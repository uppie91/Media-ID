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


_QUALIFIER_RE = re.compile(r"\s*[\(\[]\s*(\d{4}|[A-Za-z]{2,3})\s*[\)\]]\s*$")


def split_title_qualifier(title: str) -> tuple[str, str | None]:
    """Splits een achtervoegsel zoals ``(2005)``, ``(US)`` of ``[UK]`` af: ``("Doctor Who", "2005")``.

    TVDB gebruikt zulke achtervoegsels om remakes en landversies met dezelfde titel te onderscheiden.
    """
    match = _QUALIFIER_RE.search(title)
    if not match or match.start() == 0:
        return title.strip(), None
    return title[: match.start()].strip(), match.group(1)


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


_EPISODE_RE = re.compile(r"\bepisode (?:[ivx]+|\d+)\b")


def strip_episode_designation(normalized: str) -> str:
    """'star wars episode vii the force awakens' -> 'star wars the force awakens'.
    Werkt op een genormaliseerde titel (zie ``normalize_title``)."""
    return re.sub(r"\s+", " ", _EPISODE_RE.sub(" ", normalized)).strip()


def titles_match(a: str | None, b: str | None) -> bool:
    """Gelijke titels, ongeacht accenten, leestekens, '&', lidwoord vooraan, een
    achtervoegsel als ``(2005)``/``(US)`` of een 'Episode VII'-aanduiding.
    Het jaar moet apart worden gecontroleerd."""
    if not a or not b:
        return False
    for x in {a, split_title_qualifier(a)[0]}:
        for y in {b, split_title_qualifier(b)[0]}:
            nx, ny = normalize_title(x), normalize_title(y)
            if nx and ny and (nx == ny or (strip_leading_article(nx) or nx) == (strip_leading_article(ny) or ny)):
                return True
            ex, ey = strip_episode_designation(nx), strip_episode_designation(ny)
            if (ex != nx or ey != ny) and ex and ex == ey:
                return True
    return False


def title_similarity(a: str | None, b: str | None) -> float:
    """0..1: hoe dicht twee titels bij elkaar liggen (voor spellingsvarianten als
    'Transsylvania'/'Transylvania'). Alleen als laatste redmiddel, nooit als gewone match."""
    if not a or not b:
        return 0.0
    from difflib import SequenceMatcher

    return SequenceMatcher(None, normalize_title(split_title_qualifier(a)[0]), normalize_title(split_title_qualifier(b)[0])).ratio()


def qualifier_year(title: str | None) -> int | None:
    """Jaar uit een achtervoegsel als ``Doctor Who (2005)``, anders ``None``."""
    if not title:
        return None
    qualifier = split_title_qualifier(title)[1]
    return int(qualifier) if qualifier and qualifier.isdigit() else None


def format_title_year(title: str, year: int | None) -> str:
    """'Titel (jaar)' zonder het jaar te herhalen als de titel al op '(jaar)' eindigt (TVDB-stijl)."""
    if year is not None and qualifier_year(title) == year:
        return title
    return f"{title} ({year or '?'})"


_CONTINUATION_RE = re.compile(
    r"^(\s*[:\-\u2013\u2014]"  # 'Titel: ...', 'Titel - ...'
    r"|\s+(part|deel|chapter|hoofdstuk|vol\.?|volume|episode)\b"  # 'Titel Part Two'
    r"|\s+(\d+|[ivx]+)\b)",  # 'Titel 2', 'Titel II'
    re.IGNORECASE,
)


def title_extends(candidate: str | None, query: str | None) -> bool:
    """De kandidaat is een vervolg of ondertitel van de gezochte titel: 'Dune: Part Two',
    'Alien 3', 'Rocky II' bij 'Dune', 'Alien', 'Rocky'. Een los woord erachter ('Dune Warriors')
    telt niet. Alleen voor keuzelijsten, nooit voor een automatische keuze."""
    if not candidate or not query:
        return False
    words = normalize_title(query).split()
    if not words:
        return False
    text = strip_diacritics(split_title_qualifier(candidate)[0]).casefold().replace("&", "and")
    articles = "|".join(re.escape(a.rstrip("'")) for a in LEADING_ARTICLES)
    pattern = rf"^\W*(?:(?:{articles})['\s]+)?" + r"\W*\s*".join(re.escape(w) for w in words) + r"(?P<rest>.*)$"
    match = re.match(pattern, text)
    if not match or not match.group("rest").strip():
        return False
    return bool(_CONTINUATION_RE.match(match.group("rest")))
