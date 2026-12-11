# Full, single-file application. Save as app_check_media_V14_rev1.py and run.
# ---------------------------------------------------------------
# Series Tools — V14_rev1 (NFO: richer metadata in .nfo — actors w/roles, full plot, runtime, directors, writers, genres, ratings, tvdb id)
# Non-invasive edit: adds "Selecteer alles" checkbox above episode selection tables (EpisodesDetectDialog and NfoSelectDialog).
# ---------------------------------------------------------------
import os
import sys
import re
import json
import platform
import unicodedata
import time
import random
import http.client
import urllib.parse
from pathlib import Path
from datetime import date, datetime
from typing import Optional, Dict, List, Tuple, Any
from dataclasses import dataclass
import difflib
from threading import Lock
import shutil
import errno
import tempfile
import logging
from xml.dom import minidom

from PySide6.QtCore import Qt, QDir, QByteArray, QObject, Signal, Slot, QThread
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTreeView, QFileSystemModel, QLabel, QLineEdit, QPushButton,
    QFormLayout, QSplitter, QDialog, QDialogButtonBox, QToolBar,
    QHeaderView, QTableWidget, QTableWidgetItem, QAbstractItemView, QComboBox,
    QTabWidget, QGroupBox, QTextEdit, QMessageBox, QProgressDialog, QCheckBox,
    QStackedWidget
)

# optional external dependency used for IMDB JSON-LD parsing
try:
    from bs4 import BeautifulSoup  # type: ignore
except Exception:
    BeautifulSoup = None  # runtime check later

# P1 metadata-kwaliteitslaag (providers, orchestrator, cache)
try:
    from metadata.orchestrator import MetadataOrchestrator
    from metadata.providers.omdb import OMDbProvider
    from metadata.providers.tvdb import TVDBProvider
    from metadata.providers.tmdb import TMDbProvider
    from metadata.cache import TTLCache as MetaTTLCache
    from metadata.title_utils import title_search_variants
    _METADATA_LAYER_AVAILABLE = True
except ImportError:
    _METADATA_LAYER_AVAILABLE = False
    def title_search_variants(title: str) -> List[str]:
        return [title] if title else []

log = logging.getLogger(__name__)

# ---------------------------------------------------------------
# Helpers & Config
# ---------------------------------------------------------------

def utc_now_iso(timespec: str = "seconds", z_suffix: bool = True) -> str:
    try:
        from datetime import UTC
        dt = datetime.now(UTC)
    except Exception:
        from datetime import timezone
        dt = datetime.now(timezone.utc)
    s = dt.isoformat(timespec=timespec)
    return s if not z_suffix else s.replace("+00:00", "Z")

def appdata_config_path() -> Path:
    """Config in current working directory (CWD). Legacy path migration is handled in ConfigManager.load()."""
    return Path.cwd() / "config.json"


def _legacy_config_path() -> Path:
    """Returns the old platform-specific config path for backward-compatible migration."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "SeriesTools" / "config.json"
    return Path.home() / ".config" / "SeriesTools" / "config.json"

def appdata_cache_path(filename: str) -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        p = Path(base) / "SeriesTools" / "cache"
    else:
        p = Path.home() / ".config" / "SeriesTools" / "cache"
    p.mkdir(parents=True, exist_ok=True)
    return p / filename

class ConfigManager:
    DEFAULTS = {
        "omdb_key": "",
        "tvdb_key": "",
        "tvdb_pin": None,
        "tmdb_api_key": "",
        "tmdb_read_token": "",
        "library_root": "",
        "movies_root": "",
        "series_root": "",
        "season_order": "official",
        "specials_mode": "auto",
        "date_format": "yyyy-mm-dd",
        "tree_header_state": None,
        "min_series_year": 1920,
        "scan_subdirs_one_level": True,
        "video_exts": ".mkv,.mp4,.m4v,.avi,.mov,.wmv,.mpg,.mpeg,.ts,.flv,.webm,.3gp,.3g2,.m2ts,.mts,.mk3d,.ogv,.vob,.divx,.xvid",
    }
    def __init__(self):
        self.path = appdata_config_path()
        self.data = dict(self.DEFAULTS)
        self.ensure_dirs(); self.load()
    def ensure_dirs(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
    def load(self):
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                self.data.update(loaded)
                legacy_root = (loaded.get("library_root") or "").strip()
                changed = False
                if legacy_root and not (self.data.get("movies_root") or "").strip():
                    self.data["movies_root"] = legacy_root
                    changed = True
                if legacy_root and not (self.data.get("series_root") or "").strip():
                    self.data["series_root"] = legacy_root
                    changed = True
                if "tmdb_api_key" not in self.data:
                    self.data["tmdb_api_key"] = ""
                    changed = True
                if "tmdb_read_token" not in self.data:
                    self.data["tmdb_read_token"] = ""
                    changed = True
                if changed:
                    self.save()
            except json.JSONDecodeError as e:
                print(f"[CONFIG] JSON error: {e}; resetting to defaults", file=sys.stderr)
                self.save()
            except Exception as e:
                print(f"[CONFIG] Load error: {e}", file=sys.stderr)
                self.save()
        else:
            # Try to migrate from legacy platform-specific config path
            legacy = _legacy_config_path()
            if legacy.exists():
                try:
                    loaded = json.loads(legacy.read_text(encoding="utf-8"))
                    self.data.update(loaded)
                    # Backfill TMDb keys if missing in legacy config
                    if "tmdb_api_key" not in self.data:
                        self.data["tmdb_api_key"] = ""
                    if "tmdb_read_token" not in self.data:
                        self.data["tmdb_read_token"] = ""
                    print(f"[CONFIG] Legacy config migrated from: {legacy}", file=sys.stderr)
                except Exception as e:
                    print(f"[CONFIG] Legacy migration skipped: {e}", file=sys.stderr)
            self.save()
    def save(self):
        try:
            self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"Kon config niet opslaan: {e}", file=sys.stderr)
    def get(self, key, default=None):
        return self.data.get(key, default)
    def set(self, key, value):
        self.data[key] = value
        self.save()

class ErrorHandler:
    @staticmethod
    def show_error(parent, title: str, message: str, details: str = ""):
        dlg = QMessageBox(parent); dlg.setIcon(QMessageBox.Critical)
        dlg.setWindowTitle(title); dlg.setText(message)
        if details: dlg.setDetailedText(details)
        dlg.exec()
    @staticmethod
    def show_warning(parent, title: str, message: str):
        QMessageBox.warning(parent, title, message)
    @staticmethod
    def show_info(parent, title: str, message: str):
        QMessageBox.information(parent, title, message)

class RegexPatterns:
    IMDB_TAG = re.compile(r"\{imdb\-(tt\d{7,8})\}", re.IGNORECASE)
    YEAR_TAG = re.compile(r"\((\d{4})\)")
    MOVIE_COLLECTION_RANGE_TAG = re.compile(r"\((\d{4})\s*-\s*(\d{4})\)")
    SEASON_NUM_SSEASON = re.compile(r"(?i)\b(?:s|season|seizoen)\s*0*(\d{1,2})\b")
    SEASON_NUM_X = re.compile(r"(?i)\b0*(\d{1,2})x\b")

IMDB_ID_RE = re.compile(r"^tt\d{7,8}$", re.IGNORECASE)

def is_valid_imdb_id(imdb_id: str) -> bool:
    if imdb_id is None:
        return False
    candidate = imdb_id.strip().lower()
    return bool(IMDB_ID_RE.match(candidate))

WINDOWS_FORBIDDEN = set(':*?"<>\n')
CONTROL_CHARS = set(chr(i) for i in range(0, 32))

def sanitize_dirname(name: str) -> str:
    if not name:
        return "unnamed"
    s = unicodedata.normalize("NFC", name)
    s = s.replace("..", "").replace("/", "").replace("\\", "")
    s = s.replace(":", " ")
    s = ''.join(ch for ch in s if ch not in CONTROL_CHARS and ch != '\x00')
    s = ''.join('_' if ch in WINDOWS_FORBIDDEN else ch for ch in s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.rstrip('. ')
    return s or "unnamed"

def unique_safe_target_dir(parent: Path, target_name: str, current: Optional[Path] = None) -> Path:
    """
    Produces a unique path (file or directory) under parent for the given target_name.
    If the candidate already exists, appends __{n} suffix before the extension (if present).
    If *current* is provided, a candidate that resolves to the same path as *current* is not
    treated as a conflict – renaming an item to its own existing name is a no-op, not a clash.
    """
    safe_name = sanitize_dirname(target_name)
    try:
        parent_resolved = parent.resolve()
    except Exception:
        parent_resolved = parent

    base, ext = os.path.splitext(safe_name)
    candidate = parent_resolved / (base + ext)
    rel_ok = False
    try:
        try:
            rel_ok = candidate.resolve().is_relative_to(parent_resolved)
        except Exception:
            rel_ok = str(candidate).startswith(str(parent_resolved))
    except Exception:
        rel_ok = str(candidate).startswith(str(parent_resolved))

    if not rel_ok:
        raise ValueError(f"Path escape detected voor naam: {target_name}")

    current_resolved: Optional[Path] = None
    if current is not None:
        try:
            current_resolved = current.resolve()
        except Exception:
            current_resolved = current

    idx = 1
    final = candidate
    while final.exists():
        if current_resolved is not None:
            try:
                if final.resolve() == current_resolved:
                    break
            except Exception:
                if str(final) == str(current_resolved):
                    break
        final = parent_resolved / f"{base}__{idx}{ext}"
        idx += 1
    return final

# ---------------------------------------------------------------
# Root meta & naamgeving
# ---------------------------------------------------------------
def _strip_tags_from_title(name: str) -> str:
    if not name:
        return ""
    s = RegexPatterns.IMDB_TAG.sub("", name)
    s = RegexPatterns.MOVIE_COLLECTION_RANGE_TAG.sub("", s)
    s = RegexPatterns.YEAR_TAG.sub("", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()

def canonical_series_title(name: str) -> str:
    if not name:
        return ""
    norm = unicodedata.normalize("NFC", name)
    return _strip_tags_from_title(norm)

def canonical_movie_title(name: str) -> str:
    if not name:
        return ""
    return sanitize_dirname(_strip_tags_from_title(unicodedata.normalize("NFC", name)))

def _normalize_media_title(title: str) -> str:
    return sanitize_dirname((title or "").strip())

def parse_movie_release_year(name: str, cfg: Optional[ConfigManager] = None) -> Optional[int]:
    m_year = RegexPatterns.YEAR_TAG.search(name or "")
    if not m_year:
        return None
    try:
        candidate = int(m_year.group(1))
        min_year = (cfg.get("min_series_year", 1920) if cfg else 1920)
        if min_year <= candidate <= (date.today().year + 1):
            return candidate
    except Exception:
        return None
    return None

def build_movie_collection_dir_name(title: str, first_year: Optional[int], last_year: Optional[int]) -> str:
    base = _normalize_media_title(title)
    if first_year and last_year:
        base += f" ({first_year} - {last_year})"
    return base

def inspect_movie_collection_root(root_dir: Path, cfg: ConfigManager, title_override: Optional[str] = None) -> Dict[str, Any]:
    current_name = root_dir.name
    title = _normalize_media_title(title_override or canonical_movie_title(current_name))
    releases: List[int] = []
    try:
        children = sorted(root_dir.iterdir())
    except Exception:
        children = []
    for child in children:
        if not child.is_dir():
            continue
        movie_file = select_primary_movie_file(child, cfg)
        if not movie_file:
            continue
        year_val = parse_movie_release_year(child.name, cfg=cfg)
        if year_val is None:
            year_val = parse_movie_release_year(movie_file.stem, cfg=cfg)
        if year_val is not None:
            releases.append(year_val)
    expected_name: Optional[str] = None
    if title and len(releases) >= 2:
        expected_name = build_movie_collection_dir_name(title, min(releases), max(releases))
    return {
        "title": title,
        "is_collection": bool(expected_name),
        "expected_name": expected_name,
        "is_up_to_date": bool(expected_name and current_name == expected_name),
        "is_outdated": bool(expected_name and current_name != expected_name),
        "release_years": sorted(releases),
    }

def parse_root_meta(root_name: str, cfg: Optional[ConfigManager] = None) -> Tuple[str, Optional[int], Optional[str], Optional[str]]:
    title = canonical_series_title(root_name)
    min_year = (cfg.get("min_series_year", 1920) if cfg else 1920)
    year_val: Optional[int] = None
    m_year = RegexPatterns.YEAR_TAG.search(root_name or "")
    if m_year:
        try:
            candidate = int(m_year.group(1))
            if 1920 <= candidate <= (date.today().year + 1) and candidate >= min_year:
                year_val = candidate
        except Exception:
            year_val = None
    imdb_tt: Optional[str] = None
    imdb_tag: Optional[str] = None
    m_imdb = RegexPatterns.IMDB_TAG.search(root_name or "")
    if m_imdb:
        candidate = m_imdb.group(1)
        if is_valid_imdb_id(candidate):
            imdb_tt = candidate.strip().lower()
            imdb_tag = f"imdb-{imdb_tt}"
    return title, year_val, imdb_tt, imdb_tag

def root_is_complete(name: str, cfg: Optional[ConfigManager] = None) -> bool:
    _, year, imdb_tt, _ = parse_root_meta(name, cfg=cfg)
    return bool(year and imdb_tt)

def build_root_target_name(title: str, year: Optional[int], imdb_id: Optional[str]) -> str:
    base = _normalize_media_title(title)
    if year:
        base += f" ({year})"
    if imdb_id:
        base += f" {{imdb-{imdb_id}}}"
    return base

def build_movie_dir_name(title: str, year: Optional[int]) -> str:
    base = _normalize_media_title(title)
    if year:
        base += f" ({year})"
    return base

def movie_dir_is_complete(name: str, cfg: Optional[ConfigManager] = None) -> bool:
    """Return True if the directory name follows the movie format: Title (Year)."""
    if not name:
        return False
    m_range = RegexPatterns.MOVIE_COLLECTION_RANGE_TAG.search(name)
    if m_range:
        try:
            first_year = int(m_range.group(1))
            last_year = int(m_range.group(2))
            min_year = (cfg.get("min_series_year", 1920) if cfg else 1920)
            if not (min_year <= first_year <= last_year <= (date.today().year + 1)):
                return False
        except Exception:
            return False
        title = name[:m_range.start()].strip()
        return bool(title)
    m = RegexPatterns.YEAR_TAG.search(name)
    if not m:
        return False
    year = parse_movie_release_year(name, cfg=cfg)
    if year is None:
        return False
    title = name[:m.start()].strip()
    return bool(title)

def build_movie_filename(title: str, year: Optional[int], imdb_id: Optional[str], original_ext: str) -> str:
    base = _normalize_media_title(title)
    if year:
        base += f" ({year})"
    if imdb_id:
        base += f" [imdbid-{imdb_id}]"
    ext = (original_ext or "").strip()
    if ext and not ext.startswith('.'):
        ext = '.' + ext
    return base + ext

def detect_season_number(name: str) -> Optional[int]:
    if not name:
        return None
    m = RegexPatterns.SEASON_NUM_SSEASON.search(name)
    if m:
        try:
            n = int(m.group(1))
            return n if 0 <= n <= 99 else None
        except Exception:
            return None
    m2 = RegexPatterns.SEASON_NUM_X.search(name)
    if m2:
        try:
            n = int(m2.group(1))
            return n if 0 <= n <= 99 else None
        except Exception:
            return None
    return None

def _format_stamp(cfg: ConfigManager) -> str:
    fmt = (cfg.get("date_format", "yyyy-mm-dd") or "yyyy-mm-dd").lower()
    today = date.today()
    if fmt in ("yyyy-mm-dd",):
        return today.strftime("%Y-%m-%d")
    elif fmt in ("yyyymmdd", "yyyy-mm-dd-compact"):
        return today.strftime("%Y%m%d")
    else:
        return today.strftime("%Y-%m-%d")

def build_season_target_name(title: str, year: int, imdb_tt: str, tvdbs_id: int, season_num: int, stamp: str) -> str:
    return (
        f"{title} Season {season_num:02d} ({year}) "
        f"{{imdb-{imdb_tt}}} "
        f"{{tvdbs-{tvdbs_id}}} "
        f"{stamp}"
    )

# ---------------------------------------------------------------
# Pad & rename helpers (safe rename, handle case-only)
# ---------------------------------------------------------------
def to_extended_path(p: Path) -> str:
    if platform.system().lower() != "windows":
        return str(p)
    s = str(p)
    if s.startswith("\\\\?\\"):
        return s
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s.lstrip("\\")
    return "\\\\?\\" + s

def safe_rename(src: Path, dst: Path):
    same_parent = (src.parent.resolve() == dst.parent.resolve())
    case_only = same_parent and (src.name.lower() == dst.name.lower()) and (src.name != dst.name)
    try:
        if case_only:
            temp = dst.parent / (dst.name + f".__tmp__{os.getpid()}_{random.getrandbits(32):08x}")
            os.rename(to_extended_path(src), to_extended_path(temp))
            os.rename(to_extended_path(temp), to_extended_path(dst))
            return
        try:
            os.rename(to_extended_path(src), to_extended_path(dst))
            return
        except OSError as e:
            if getattr(e, 'errno', None) == errno.EXDEV:
                try:
                    shutil.move(str(src), str(dst))
                    return
                except Exception:
                    shutil.copy2(str(src), str(dst))
                    try:
                        src.unlink()
                    except Exception:
                        pass
                    return
            raise
    except Exception:
        raise

# ---------------------------------------------------------------
# Requester / OMDb / TVDB
# ---------------------------------------------------------------
class Requester:
    def __init__(self, min_interval: float = 0.5, max_retries: int = 3, backoff_base: float = 0.8, backoff_max: float = 5.0):
        import requests
        self.session = requests.Session()
        self.min_interval = float(min_interval)
        self.max_retries = int(max_retries)
        self.backoff_base = float(backoff_base)
        self.backoff_max = float(backoff_max)
        self._last_call_ts = 0.0
    def _respect_rate_limit(self):
        now = time.time(); delta = now - self._last_call_ts
        if delta < self.min_interval:
            time.sleep(self.min_interval - delta)
        self._last_call_ts = time.time()
    def _retry_wait(self, attempt: int, retry_after: Optional[str] = None):
        if retry_after:
            try:
                ra = float(retry_after)
                time.sleep(min(ra, self.backoff_max)); return
            except Exception:
                pass
        sleep_s = min(self.backoff_base * (2 ** attempt) + random.uniform(0, 0.3), self.backoff_max)
        time.sleep(sleep_s)
    def get(self, url: str, **kwargs):
        import requests
        attempt = 0
        while True:
            self._respect_rate_limit()
            try:
                resp = self.session.get(url, **kwargs)
                if resp.status_code == 429 or (500 <= resp.status_code < 600):
                    if attempt >= self.max_retries:
                        return resp
                    self._retry_wait(attempt, resp.headers.get('Retry-After'))
                    attempt += 1
                    continue
                return resp
            except requests.RequestException as e:
                if attempt >= self.max_retries:
                    raise e
                self._retry_wait(attempt)
                attempt += 1
    def post(self, url: str, **kwargs):
        import requests
        attempt = 0
        while True:
            self._respect_rate_limit()
            try:
                resp = self.session.post(url, **kwargs)
                if resp.status_code == 429 or (500 <= resp.status_code < 600):
                    if attempt >= self.max_retries:
                        return resp
                    self._retry_wait(attempt, resp.headers.get('Retry-After'))
                    attempt += 1
                    continue
                return resp
            except requests.RequestException as e:
                if attempt >= self.max_retries:
                    raise e
                self._retry_wait(attempt)
                attempt += 1

class OMDbCache:
    def __init__(self):
        self.path = appdata_cache_path('omdb_cache.json')
        self._lock = Lock()
        self.data: Dict[str, Dict] = {}
        self._load(); self.max_entries = 1000
    def _load(self):
        if self.path.exists():
            try:
                with self._lock:
                    self.data = json.loads(self.path.read_text(encoding='utf-8'))
            except Exception:
                self.data = {}
    def _save(self):
        try:
            with self._lock:
                dirp = self.path.parent
                fd, tmp = tempfile.mkstemp(prefix=self.path.name, dir=str(dirp))
                os.close(fd)
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=2)
                os.replace(tmp, str(self.path))
        except Exception:
            pass
    def _key(self, name: str, params: Dict) -> str:
        items = sorted((k, str(v)) for k, v in (params or {}).items())
        return name + '\n' + '\n'.join(f"{k}={v}" for k, v in items)
    def get(self, name: str, params: Dict) -> Optional[Dict]:
        key = self._key(name, params)
        entry = self.data.get(key)
        if entry:
            return entry.get('data')
        return None
    def set(self, name: str, params: Dict, payload: Dict):
        key = self._key(name, params)
        self.data[key] = {'data': payload, 'ts': utc_now_iso()}
        if len(self.data) > self.max_entries:
            try:
                sorted_items = sorted(self.data.items(), key=lambda kv: kv[1].get('ts', ''))
                for k, _ in sorted_items[:50]:
                    self.data.pop(k, None)
            except Exception:
                pass
        self._save()

class OMDbClientMeta:
    BASE = "https://www.omdbapi.com/"
    def __init__(self, api_key: str, requester: Optional[Requester] = None, cache: Optional[OMDbCache] = None):
        self.api_key = api_key
        self.req = requester or Requester(min_interval=0.6, max_retries=3)
        self.cache = cache or OMDbCache()
    def fetch_series_meta_exact(self, title: str, year_hint: Optional[int] = None) -> Optional[Dict]:
        return self.fetch_meta_exact(title=title, year_hint=year_hint, media_type="series")
    def fetch_movie_meta_exact(self, title: str, year_hint: Optional[int] = None) -> Optional[Dict]:
        return self.fetch_meta_exact(title=title, year_hint=year_hint, media_type="movie")
    def fetch_meta_exact(self, title: str, year_hint: Optional[int] = None, media_type: str = "series") -> Optional[Dict]:
        if not self.api_key:
            return None
        params = {"t": title, "type": media_type, "apikey": self.api_key}
        if year_hint:
            params["y"] = str(year_hint)
        cached = self.cache.get('exact', params)
        if cached:
            return {
                "title": cached.get("Title") or title,
                "year": _parse_omdb_year(cached.get("Year"), fallback=year_hint),
                "imdb_id": (cached.get("imdbID") or "").lower() if is_valid_imdb_id(cached.get("imdbID") or "") else None,
            }
        try:
            r = self.req.get(self.BASE, params=params, timeout=20)
            if r.status_code == 200:
                data = r.json()
                if data.get("Response") == "True":
                    self.cache.set('exact', params, data)
                    return {
                        "title": data.get("Title") or title,
                        "year": _parse_omdb_year(data.get("Year"), fallback=year_hint),
                        "imdb_id": (data.get("imdbID") or "").lower() if is_valid_imdb_id(data.get("imdbID") or "") else None,
                    }
        except Exception:
            return None
        return None
    def search_series(self, title: str) -> List[Dict]:
        return self.search(title=title, media_type="series")
    def search_movies(self, title: str) -> List[Dict]:
        return self.search(title=title, media_type="movie")
    def search(self, title: str, media_type: str = "series") -> List[Dict]:
        if not self.api_key:
            return []
        params = {"s": title, "type": media_type, "apikey": self.api_key}
        cached = self.cache.get('search', params)
        if cached:
            return _omdb_search_to_list(cached)
        try:
            r = self.req.get(self.BASE, params=params, timeout=20)
            if r.status_code == 200:
                data = r.json(); self.cache.set('search', params, data)
                return _omdb_search_to_list(data)
        except Exception:
            return []
        return []

def select_primary_movie_file(movie_dir: Path, cfg: ConfigManager) -> Optional[Path]:
    exts = _exts_from_cfg(cfg)
    files: List[Path] = []
    try:
        for p in sorted(movie_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in exts:
                files.append(p)
    except Exception:
        return None
    if not files:
        return None
    return max(files, key=lambda p: (p.stat().st_size, p.name.lower()))

def looks_like_movie_root(root_dir: Path, cfg: ConfigManager) -> bool:
    try:
        children = list(root_dir.iterdir())
    except Exception:
        return False
    has_dirs = any(p.is_dir() for p in children)
    if has_dirs:
        return False
    return select_primary_movie_file(root_dir, cfg) is not None

def _parse_omdb_year(yr, fallback=None) -> Optional[int]:
    if not yr:
        return fallback
    try:
        return int(str(yr).split("–")[0])
    except Exception:
        return fallback

def _omdb_search_to_list(data: Dict) -> List[Dict]:
    items = data.get("Search") or []
    out: List[Dict] = []
    for it in items:
        imdb_id = (it.get("imdbID") or "").lower()
        if not is_valid_imdb_id(imdb_id):
            continue
        year_val = _parse_omdb_year(it.get("Year"))
        out.append({"title": it.get("Title") or "", "year": year_val, "imdb_id": imdb_id})
    return out

class TVDBClient:
    BASE = "https://api4.thetvdb.com/v4"
    def __init__(self, api_key: str, pin: Optional[str] = None, requester: Optional[Requester] = None):
        self.api_key = api_key; self.pin = pin
        self.req = requester or Requester(min_interval=0.4, max_retries=3)
        self.token: Optional[str] = None
        self.cache_map_path = appdata_cache_path('tvdb_cache.json')
        self.cache_map: Dict[str, Dict] = {}
        self._cache_lock = Lock()
        self._load_cache()
    def _load_cache(self):
        if self.cache_map_path.exists():
            try:
                with self._cache_lock:
                    self.cache_map = json.loads(self.cache_map_path.read_text(encoding='utf-8'))
            except Exception:
                self.cache_map = {}
    def _save_cache(self):
        try:
            with self._cache_lock:
                dirp = self.cache_map_path.parent
                fd, tmp = tempfile.mkstemp(prefix=self.cache_map_path.name, dir=str(dirp))
                os.close(fd)
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(self.cache_map, f, ensure_ascii=False, indent=2)
                os.replace(tmp, str(self.cache_map_path))
        except Exception:
            pass
    def login(self) -> bool:
        payload = {"apikey": self.api_key}
        if self.pin:
            payload["pin"] = self.pin
        try:
            r = self.req.post(f"{self.BASE}/login", json=payload, timeout=15)
            if r.status_code == 200:
                self.token = (r.json() or {}).get("data", {}).get("token")
                return bool(self.token)
        except Exception:
            return False
        return False
    def _get(self, endpoint: str, params: Optional[Dict] = None, _retry: bool = True):
        if not self.token and not self.login():
            return None
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        try:
            r = self.req.get(f"{self.BASE}{endpoint}", params=params, headers=headers, timeout=25)
            if r.status_code == 200:
                return (r.json() or {}).get("data")
            if r.status_code == 401 and _retry:
                # Token verlopen – forceer hernieuwde login en probeer éénmalig opnieuw
                self.token = None
                if self.login():
                    return self._get(endpoint, params=params, _retry=False)
        except Exception:
            return None
        return None

    def search_series_by_imdb(self, imdb_tt: str) -> Optional[int]:
        key = f"imdb2series\n{imdb_tt}"
        cached = self.cache_map.get(key)
        if cached:
            try:
                return int(cached.get('series_id'))
            except Exception:
                pass
        data = self._get(f"/search/remoteid/{imdb_tt}")
        sid: Optional[int] = None
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and "series" in item and item["series"].get("id"):
                    sid = int(item["series"]["id"]); break
        elif isinstance(data, dict) and "series" in data and data["series"].get("id"):
            sid = int(data["series"]["id"])
        if sid:
            self.cache_map[key] = {'series_id': sid, 'ts': utc_now_iso()}; self._save_cache()
        return sid
    @staticmethod
    def _norm_title(value: Any) -> str:
        if not value:
            return ""
        s = str(value).lower()
        s = re.sub(r"[^\w\s]", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    @staticmethod
    def _coerce_year(value: Any) -> Optional[int]:
        if value is None:
            return None
        try:
            return int(str(value)[:4])
        except Exception:
            return None

    def _score_series_candidate(
        self,
        item: Dict[str, Any],
        title: str,
        year_hint: Optional[int],
        imdb_id: Optional[str],
    ) -> int:
        score = 0
        item_title = (
            item.get("name")
            or item.get("seriesName")
            or item.get("series_name")
            or item.get("title")
        )
        norm_item_title = self._norm_title(item_title)
        norm_title = self._norm_title(title)
        if norm_item_title and norm_title:
            if norm_item_title == norm_title:
                score += 100
            elif norm_item_title.startswith(norm_title) or norm_title.startswith(norm_item_title):
                score += 80
            elif norm_title in norm_item_title or norm_item_title in norm_title:
                score += 60

        item_year = self._coerce_year(
            item.get("year")
            or item.get("firstAired")
            or item.get("first_air_time")
            or item.get("first_air_date")
        )
        if year_hint is not None and item_year is not None:
            delta = abs(item_year - year_hint)
            if delta == 0:
                score += 50
            elif delta == 1:
                score += 25
            elif delta <= 3:
                score += 10
            else:
                score -= min(delta, 20)

        if imdb_id:
            candidate_imdb = (
                item.get("imdbId")
                or item.get("imdb_id")
                or ((item.get("remoteIds") or {}).get("imdb"))
            )
            if candidate_imdb and str(candidate_imdb).strip().lower() == str(imdb_id).strip().lower():
                score += 200

        return score

    def search_series_by_name(
        self,
        title: str,
        year_hint: Optional[int] = None,
        imdb_id: Optional[str] = None,
    ) -> Optional[int]:
        """Zoek de TVDB series-ID op via serietitel, met optionele jaar/IMDb-hints."""
        key = f"name2series\n{title.lower()}\n{year_hint}\n{imdb_id}"
        cached = self.cache_map.get(key)
        if cached:
            try:
                return int(cached.get('series_id'))
            except Exception:
                pass
        data = self._get("/search", params={"query": title, "type": "series"})
        sid: Optional[int] = None
        if isinstance(data, list):
            ranked_items: List[Tuple[int, Dict[str, Any]]] = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                tvdb_id = item.get("tvdb_id") or item.get("id")
                if not tvdb_id:
                    continue
                try:
                    tvdb_id_str = str(tvdb_id)
                    parsed_sid = int(tvdb_id_str.removeprefix("s") if tvdb_id_str.startswith("s") else tvdb_id_str)
                except Exception:
                    continue
                ranked_items.append((
                    self._score_series_candidate(item, title, year_hint, imdb_id),
                    {"sid": parsed_sid, "item": item},
                ))

            if ranked_items:
                ranked_items.sort(key=lambda entry: entry[0], reverse=True)
                sid = ranked_items[0][1]["sid"]
        if sid:
            self.cache_map[key] = {'series_id': sid, 'ts': utc_now_iso()}
            self._save_cache()
        return sid
    def fetch_seasons_map(self, series_id: int, season_type: str = "official") -> Dict[int, int]:
        key = f"seasons\n{series_id}\n{season_type.lower()}"
        cached = self.cache_map.get(key)
        if cached and isinstance(cached.get('map'), dict):
            return {int(k): int(v) for k, v in cached['map'].items()}
        data = self._get(f"/series/{series_id}/extended")
        mapping: Dict[int, int] = {}
        picked_score: Dict[int, int] = {}

        def _score_type(slug: str, requested: str) -> int:
            req = (requested or "official").lower()
            s = (slug or "").lower()
            if req and req in s:
                return 100
            if "official" in s:
                return 90
            if "episodic" in s:
                return 85
            if "aired" in s:
                return 80
            if "dvd" in s:
                return 70
            if "absolute" in s:
                return 60
            if not s:
                return 50
            return 10

        if isinstance(data, dict):
            seasons = data.get("seasons") or []
            for s in seasons:
                t = s.get("type"); t_slug = ""
                if isinstance(t, dict):
                    t_slug = (t.get("type") or t.get("name") or "").lower()
                elif isinstance(t, str):
                    t_slug = t.lower()
                try:
                    num = int(s.get("number"))
                except Exception:
                    num = None
                if num is None:
                    continue
                req = season_type.lower()
                # Als het type niet bepaald kan worden, beschouw het als standaard
                # officieel seizoen (t_slug leeg = onbekend type, bijv. nieuw aangekondigd seizoen).
                include = (req in t_slug) if t_slug else (req == "official")
                # Voor seizoen 0 NIET blind opnemen: kies op type-score zodat
                # specials-order deterministisch is en niet door willekeurige
                # API-volgorde overschreven wordt.
                if not include and num == 0:
                    include = req == "official" and (
                        (not t_slug)
                        or ("official" in t_slug)
                        or ("episodic" in t_slug)
                        or ("aired" in t_slug)
                    )
                if not include:
                    continue
                try:
                    sid = int(s.get("id"))
                    score = _score_type(t_slug, req)
                    prev = picked_score.get(num, -1)
                    if num not in mapping or score > prev:
                        mapping[num] = sid
                        picked_score[num] = score
                except Exception:
                    continue
        self.cache_map[key] = {'map': {str(k): str(v) for k, v in mapping.items()}, 'ts': utc_now_iso()}
        self._save_cache(); return mapping
    def fetch_season_info(self, tvdbs_id: int) -> Optional[Dict]:
        data = self._get(f"/seasons/{tvdbs_id}/extended")
        if not isinstance(data, dict):
            return None
        series_title = None
        if data.get('series') and isinstance(data['series'], dict):
            series_title = data['series'].get('name') or data['series'].get('title')
        season_num = data.get('seasonNumber') or data.get('number')
        year_val = None
        y = data.get('year')
        if y:
            try:
                year_val = int(str(y)[:4])
            except Exception:
                year_val = None
        if year_val is None:
            fa = data.get('firstAired') or data.get('first_air_date')
            if fa:
                try:
                    year_val = int(str(fa)[:4])
                except Exception:
                    year_val = None
        return {
            'series_title': series_title,
            'season_number': season_num if isinstance(season_num, int) else None,
            'year': year_val,
        }
    def search_episodes_by_season(self, tvdbs_season_id: int, expected_season_num: Optional[int] = None) -> Dict[int, Dict]:
        # Cache-key v2: voorkomt hergebruik van oudere, te strikt gefilterde resultaten.
        key = f"season_episodes_v2\n{tvdbs_season_id}\n{expected_season_num}"
        cached = self.cache_map.get(key)
        if cached and isinstance(cached.get('episodes'), dict):
            try:
                return {int(k): v for k, v in cached['episodes'].items()}
            except Exception:
                pass
        episodes: Dict[int, Dict] = {}
        data_ext = self._get(f"/seasons/{tvdbs_season_id}/extended")
        eps_list = None
        if isinstance(data_ext, dict):
            eps_list = data_ext.get("episodes") or data_ext.get("episodesBySeason")
        if not isinstance(eps_list, list):
            data = self._get(f"/seasons/{tvdbs_season_id}/episodes")
            if isinstance(data, list):
                eps_list = data
        def _extract_ep(meta: dict):
            try:
                sid = meta.get('seasonId') or meta.get('seasonID') or meta.get('season_id')
                sid_matches = False
                if sid is not None and int(sid) != int(tvdbs_season_id):
                    return None, None
                if sid is not None and int(sid) == int(tvdbs_season_id):
                    sid_matches = True
                s_no = meta.get('seasonNumber') or meta.get('airedSeason') or meta.get('season')
                if (
                    expected_season_num is not None
                    and int(expected_season_num) != 0
                    and s_no is not None
                    and not sid_matches
                ):
                    try:
                        if int(s_no) != int(expected_season_num):
                            return None, None
                    except Exception:
                        pass
                ep_num = None
                # Voor specials/seizoenscontext eerst seizoen-gebonden nummering
                # gebruiken; het veld "number" kan in TVDB soms een andere
                # order representeren (bijv. interne/global order).
                for c in (
                    meta.get('seasonEpisodeNumber'),
                    meta.get('airedEpisodeNumber'),
                    meta.get('episodeNumber'),
                    meta.get('number'),
                ):
                    if c is None:
                        continue
                    try:
                        ep_num = int(c)
                        break
                    except Exception:
                        ep_num = None
                if ep_num is None:
                    return None, None
                title = meta.get('name') or meta.get('title')
                airdate = meta.get('aired') or meta.get('firstAired') or meta.get('airDate') or meta.get('first_aired') or meta.get('firstAiredDate')
                eid = meta.get('id') or meta.get('episodeId')
                runtime = meta.get('runtime')
                overview = meta.get('overview')
                # possible additional keys: 'cast', 'directors', 'writers', 'genres'
                return ep_num, {
                'title': title,
                'airdate': airdate,
                'tvdbs_id': eid,  # eid = unique episode-level TVDB ID
                'overview': overview,
                'runtime': runtime,
                'cast': meta.get('cast'),
                'directors': meta.get('directors'),
                'writers': meta.get('writers'),
                'genres': meta.get('genres'),
                'additional': meta,
            }
            except Exception:
                return None, None
        if isinstance(eps_list, list):
            for meta in eps_list:
                ep_num, payload = _extract_ep(meta)
                if ep_num is None or payload is None:
                    continue
                episodes[int(ep_num)] = payload
        if episodes:
            self.cache_map[key] = {'episodes': {str(k): v for k, v in episodes.items()}, 'ts': utc_now_iso()}
            self._save_cache()
        else:
            # Lege episode-lijst NIET cachen: het seizoen kan nog worden aangevuld
            # (bijv. aangekondigde maar nog niet uitgebrachte afleveringen).
            log.info(
                "TVDB: geen afleveringen gevonden voor seizoen-id=%s (seizoen=%s); niet gecacht",
                tvdbs_season_id, expected_season_num,
            )
        return episodes

# ---------------------------------------------------------------
# Date-detection, title cleaning & fuzzy helper
# ---------------------------------------------------------------
DATE_PATTERNS = [
    r"(?P<ymd>\b\d{4}[-./]\d{1,2}[-./]\d{1,2}\b)",
    r"(?P<ymd2>\b\d{4}\d{2}\d{2}\b)",
    r"(?P<dmy>\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|januari|februari|maart|april|mei|juni|juli|augustus|september|oktober|november|december)\b[ ,]*\d{4})",
    r"(?P<dotted>\b\d{1,2}[.-]\d{1,2}[.-]\d{4}\b)",
]
_SCENE_TOKENS_RE = re.compile(r"\b(480p|720p|1080p|2160p|4k|hdr|hdtv|web-?dl|webrip|bluray|bdrip|dvdrip|xvid|h264|h265|hevc|x264|x265|yify|rarbg|eztv|ettv|aac|dd5\.1)\b", re.I)
_BRACKETED_RE = re.compile(r"[\[\(].*?[\]\)]")
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")

def detect_date_in_name(name: str) -> Optional[str]:
    if not name:
        return None
    s = name
    month_map = {
        "januari": "January", "februari": "February", "maart": "March", "april": "April", "mei": "May", "juni": "June",
        "juli": "July", "augustus": "August", "september": "September", "oktober": "October", "november": "November", "december": "December",
        "jan": "Jan", "feb": "Feb", "mrt": "Mar", "apr": "Apr", "mei": "May", "jun": "Jun",
        "jul": "Jul", "aug": "Aug", "sep": "Sep", "sept": "Sep", "okt": "Oct", "nov": "Nov", "dec": "Dec",
    }
    for pat in DATE_PATTERNS:
        m = re.search(pat, s, flags=re.I)
        if not m:
            continue
        val = m.group(0)
        try:
            from dateutil import parser as _dparser
            try:
                dt = _dparser.parse(val, dayfirst=True, fuzzy=True)
                return dt.strftime("%Y-%m-%d")
            except Exception:
                pass
        except Exception:
            pass
        try:
            v = val
            lower_v = v.lower()
            for nl, en in month_map.items():
                if nl in lower_v:
                    v = re.sub(re.escape(nl), en, v, flags=re.I)
            txt = v.replace('.', '-').replace('/', '-').replace(',', ' ')
            for fmt in ("%Y-%m-%d", "%Y%m%d", "%d-%m-%Y", "%d %B %Y", "%B %d %Y", "%d %b %Y"):
                try:
                    dt = datetime.strptime(txt, fmt)
                    return dt.strftime("%Y-%m-%d")
                except Exception:
                    pass
            digits = re.sub(r"\D", "", val)
            if len(digits) == 8:
                return f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}"
        except Exception:
            continue
    return None

def _normalize_text(s: str) -> str:
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"[._\-]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

def clean_title_hint(s: str) -> Optional[str]:
    if not s:
        return None
    t = unicodedata.normalize("NFC", s)
    t = _normalize_text(t)
    t = _BRACKETED_RE.sub(" ", t)
    t = _SCENE_TOKENS_RE.sub(" ", t)
    t = _YEAR_RE.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t or None

def fuzzy_match_episode_by_title(title_hint: str, episodes_dict: Dict[int, Dict], cutoff: float = 0.75) -> Optional[int]:
    if not title_hint:
        return None
    hint = (clean_title_hint(title_hint) or "").lower()
    if not hint:
        return None
    choices = {}
    for num, meta in episodes_dict.items():
        t = (meta.get('title') or "").strip().lower()
        if t:
            choices[num] = t
    if not choices:
        return None
    names = list(choices.values())
    best = difflib.get_close_matches(hint, names, n=1, cutoff=cutoff)
    if best:
        best_name = best[0]
        for k, v in choices.items():
            if v == best_name:
                return int(k)
    return None

# ---------------------------------------------------------------
# Episode parsing helpers (slightly extended for multi-ep)
# ---------------------------------------------------------------
@dataclass
class EpisodeParseResult:
    path: Path
    season: int
    episodes: List[int]
    is_multi: bool
    is_special: bool
    special_type: Optional[str]
    part_number: Optional[int]
    cut_info: Optional[str]
    title_hint: Optional[str]
    source_text: str

@dataclass
class EpisodeFileInfo:
    series_name: str
    season_num: int
    episode_nums: List[int]
    episode_title: Optional[str]
    imdb_id: str
    tvdbs_season_id: int
    tvdbs_episode_id: Optional[int]
    year: int
    part_number: Optional[int]
    cut_info: Optional[str]
    airdate: Optional[str]
    is_special: bool
    special_type: Optional[str]

    def _airdate_year(self) -> Optional[str]:
        if not self.airdate:
            return None
        try:
            s = str(self.airdate)
            m = re.match(r"(\d{4})", s)
            if m:
                return m.group(1)
        except Exception:
            pass
        return None

    def _format_episode_span(self) -> str:
        if not self.episode_nums:
            return f"S{self.season_num:02d}E00"
        nums = sorted(int(e) for e in self.episode_nums)
        if len(nums) == 1:
            return f"S{self.season_num:02d}E{nums[0]:02d}"
        if all(b - a == 1 for a, b in zip(nums, nums[1:])):
            return f"S{self.season_num:02d}E{nums[0]:02d}-E{nums[-1]:02d}"
        ep_parts = "-".join(f"E{n:02d}" for n in nums)
        return f"S{self.season_num:02d}{ep_parts}"

    def build_target_filename(self, original_ext: str) -> str:
        ep_span = self._format_episode_span()
        title_part = f" - {self.episode_title}" if (self.episode_title) else ""
        air_year = self._airdate_year() or (str(self.year) if self.year else None)
        year_part = f" - ({air_year})" if air_year else ""
        base = f"{self.series_name} - {ep_span}{title_part}{year_part}"
        if self.imdb_id:
            base += f" - {{imdb-{self.imdb_id}}}"
        # Use episode-level TVDB ID (unique per episode) instead of season-level ID
        if self.tvdbs_episode_id:
            base += f" - {{tvdbep-{self.tvdbs_episode_id}}}"
        if self.part_number:
            base += f" - pt{self.part_number:02d}"
        if self.cut_info:
            base += f" - {self.cut_info}"
        return base + original_ext

def _exts_from_cfg(cfg: ConfigManager) -> set:
    raw = cfg.get("video_exts", ConfigManager.DEFAULTS["video_exts"]) or ""
    exts = set()
    for t in raw.split(','):
        t = t.strip()
        if not t:
            continue
        if not t.startswith('.'):
            t = '.' + t
        exts.add(t.lower())
    return exts or {'.mkv','.mp4','.m4v','.avi','.mov','.wmv','.mpg','.mpeg','.ts','.flv','.webm','.3gp','.3g2','.m2ts','.mts','.mk3d','.ogv','.vob','.divx','.xvid'}

def detect_special_type(filename: str) -> str:
    s = filename.lower()
    if re.search(r"(?i)\b(special|bonus|featurette)\b", s):
        return "special"
    return "normal"

def parse_multi_episode_formats(filename: str) -> Optional[Tuple[int, List[int]]]:
    s = _normalize_text(filename)
    sxe_all = list(re.finditer(r"(?i)S(\d{1,2})E(\d{1,3})", s))
    if len(sxe_all) >= 2:
        try:
            season = int(sxe_all[0].group(1))
            eps = [int(m.group(2)) for m in sxe_all if int(m.group(1)) == season]
            if len(eps) >= 2:
                return season, sorted(set(eps))
        except Exception:
            pass
    m = re.search(r"(?i)S(\d{1,2})E(\d{1,3})(E(\d{1,3}))+", s)
    if m:
        try:
            season = int(m.group(1))
            eps = [int(m.group(2))]
            for e in re.finditer(r"(?i)E(\d{1,3})", s[m.start(3):]):
                try: eps.append(int(e.group(1)))
                except: pass
            if len(eps) >= 2:
                return season, sorted(set(eps))
        except Exception:
            pass
    m = re.search(r"(?i)S(\d{1,2})E(\d{1,3})\s*[-–]\s*S\1E(\d{1,3})", s)
    if m:
        try:
            season = int(m.group(1)); a = int(m.group(2)); b = int(m.group(3))
            if b >= a:
                return season, list(range(a, b + 1))
            else:
                return season, [a, b]
        except Exception:
            pass
    m = re.search(r"(?i)S(\d{1,2})E(\d{1,3})\s*[-–]\s*(?:E)?(\d{1,3})", s)
    if m:
        try:
            season = int(m.group(1)); a = int(m.group(2)); b = int(m.group(3))
            if b >= a:
                return season, list(range(a, b + 1))
            else:
                return season, [a, b]
        except Exception:
            pass
    m = re.search(r"(?i)(\d{1,2})x(\d{2,3})\s*[-–]\s*(\d{2,3})", s)
    if m:
        try:
            season = int(m.group(1)); a = int(m.group(2)); b = int(m.group(3))
            if b >= a:
                return season, list(range(a, b + 1))
            else:
                return season, [a, b]
        except Exception:
            pass
    nxn_all = list(re.finditer(r"(?i)(\d{1,2})x(\d{2,3})", s))
    if len(nxn_all) >= 2:
        try:
            season = int(nxn_all[0].group(1))
            eps = [int(m.group(2)) for m in nxn_all if int(m.group(1)) == season]
            if len(eps) >= 2:
                return season, sorted(set(eps))
        except Exception:
            pass
    return None

def parse_episode_filename(name: str, default_season: Optional[int] = None) -> Tuple[Optional[int], List[int], bool, bool, Optional[int], Optional[str], Optional[str], Optional[str]]:
    s = _normalize_text(name)
    lower = s.lower()
    cut_info = None
    for kw in ("extended", "uncut", "recut", "director", "redux"):
        if kw in lower:
            cut_info = kw; break
    part_number = None
    m_part = re.search(r"(?i)\b(?:part|pt)\s*(\d{1,2})\b", s)
    if m_part:
        try: part_number = int(m_part.group(1))
        except Exception: part_number = None
    special_type = detect_special_type(name)
    detected_date = detect_date_in_name(name)
    is_special = bool(re.search(r"(?i)\b(season\s*0|specials?)\b", s)) or bool(detected_date)
    season = None
    episodes: List[int] = []
    me = parse_multi_episode_formats(name)
    if me:
        season, episodes = me
    if not episodes:
        sxe_all = list(re.finditer(r"(?i)\bS(\d{1,2})E(\d{1,3})\b", s))
        if sxe_all:
            try:
                season = int(sxe_all[0].group(1))
                episodes = [int(m.group(2)) for m in sxe_all if int(m.group(1)) == season]
            except Exception:
                pass
        m_range = re.search(r"(?i)\bE(\d{1,3})\s*[-–]\s*(\d{1,3})\b", s)
        if m_range:
            try:
                a, b = int(m_range.group(1)), int(m_range.group(2))
                if b >= a:
                    episodes.extend(list(range(a, b + 1)))
            except Exception:
                pass
    if not episodes:
        nxn_all = list(re.finditer(r"(?i)\b(\d{1,2})x(\d{2,3})\b", s))
        if nxn_all:
            try:
                season = int(nxn_all[0].group(1))
                episodes = [int(m.group(2)) for m in nxn_all if int(m.group(1)) == season]
            except Exception:
                pass
        m_range = re.search(r"(?i)\b(\d{1,2})x(\d{2,3})\s*[-–]\s*(?:\1x)?(\d{2,3})\b", s)
        if m_range:
            try:
                a, b = int(m_range.group(2)), int(m_range.group(3))
                if b >= a:
                    episodes.extend(list(range(a, b + 1)))
            except Exception:
                pass
    if not episodes and re.search(r"(?i)\bE(?:pisode)\b", s):
        for m in re.finditer(r"(?i)\bE(?:pisode)[\s.\-]*(\d{1,3})\b", s):
            try: episodes.append(int(m.group(1)))
            except Exception: continue
    if default_season is not None:
        season = default_season
    episodes = sorted(set(episodes))
    if season == 0:
        is_special = True
        if special_type == 'normal':
            special_type = 'season_0'
    is_multi = len(episodes) > 1
    title_hint = None
    try:
        title_hint = re.sub(r"(?i)\b(S\d{1,2}E\d{1,3}(\s*E\d{1,3})*)\b", "", s)
        title_hint = re.sub(r"(?i)\b(\d{1,2}x\d{2,3}(\s*[-–]\s*(\d{2,3}|\1x\d{2,3}))?)\b", "", title_hint)
        title_hint = re.sub(r"(?i)\bE(?:pisode)[\s.\-]*\d{1,3}\b", "", title_hint)
        title_hint = re.sub(r"\b\d{3,4}\b", "", title_hint)
        title_hint = clean_title_hint(title_hint)
    except Exception:
        title_hint = None
    if season is None and is_special:
        season = 0
    return season, episodes, is_multi, is_special, part_number, cut_info, title_hint, special_type

def _iter_media_files(season_dir: Path, exts: set, scan_subdirs: bool) -> List[Path]:
    files: List[Path] = []
    try:
        for p in sorted(season_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in exts:
                files.append(p)
            elif scan_subdirs and p.is_dir():
                for q in sorted(p.iterdir()):
                    if q.is_file() and q.suffix.lower() in exts:
                        files.append(q)
    except Exception:
        pass
    return files

def detect_episodes_in_season_dir(season_dir: Path, season_fallback: Optional[int], cfg: ConfigManager) -> Tuple[List[EpisodeParseResult], List[str]]:
    results: List[EpisodeParseResult] = []
    diags: List[str] = []
    if not season_dir.exists() or not season_dir.is_dir():
        diags.append(f"Pad bestaat niet of is geen map: {season_dir}")
        return results, diags
    if season_fallback is None:
        season_fallback = detect_season_number(season_dir.name)
    exts = _exts_from_cfg(cfg)
    scan_sub = bool(cfg.get("scan_subdirs_one_level", True))
    media_files = _iter_media_files(season_dir, exts, scan_subdirs=scan_sub)
    if not media_files:
        diags.append("Geen mediabestanden met gekozen extensies aangetroffen.")
        return results, diags
    for p in media_files:
        s, eps, is_multi, is_special, part, cut, hint, stype = parse_episode_filename(p.name, default_season=season_fallback)
        if s is None and not eps:
            diags.append(f"Niet herkend: {p.name}")
            continue
        results.append(EpisodeParseResult(
            path=p, season=(s if s is not None else (season_fallback or 0)), episodes=eps,
            is_multi=is_multi, is_special=is_special, special_type=stype, part_number=part, cut_info=cut,
            title_hint=hint, source_text=p.name
        ))
    return results, diags

# ---------------------------------------------------------------
# Dialogen — Afleveringen detectie & Rename flow
# ---------------------------------------------------------------
def _extract_explicit_season_from_name(name: str) -> Optional[int]:
    if not name:
        return None
    m = re.search(r"(?i)\bS(\d{1,2})E(\d{1,3})\b", name)
    if m:
        try:
            return int(m.group(1))
        except Exception:
            return None
    m2 = re.search(r"(?i)\b(\d{1,2})x(\d{2,3})\b", name)
    if m2:
        try:
            return int(m2.group(1))
        except Exception:
            return None
    return None

class RenameConfirmDialog(QDialog):
    """
    Show a list of original -> target filenames for confirmation.
    OK returns accepted; dialog stores the mapping in self.rename_pairs as list of tuples (src_path, target_basename).
    """
    def __init__(self, pairs: List[Tuple[Path, str]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Bevestig hernoemen")
        self.resize(800, 420)
        self.rename_pairs = pairs  # list of (Path, target_basename)
        tbl = QTableWidget(self); tbl.setColumnCount(2)
        tbl.setHorizontalHeaderLabels(["Huidige naam", "Doelnaam (gecontroleerd)"])
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows); tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tbl.setRowCount(len(pairs))
        for i, (src, tgt) in enumerate(pairs):
            tbl.setItem(i, 0, QTableWidgetItem(src.name))
            tbl.setItem(i, 1, QTableWidgetItem(tgt))
        hdr = tbl.horizontalHeader(); hdr.setSectionResizeMode(0, QHeaderView.Stretch); hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        lay = QVBoxLayout(self); lay.addWidget(tbl); lay.addWidget(btns)

class EpisodesDetectDialog(QDialog):
    """
    Dialog enhanced with:
     - checkbox column for selection
     - shows source filename and proposed target (or warning)
     - green highlight when existing name == proposed name
     - Cancel and 'Hernoem geselecteerde' buttons
    """
    def __init__(self, root_name: str, title: str, year: int, imdb_tt: str,
                 season_name: str, season_num: int, season_type: str,
                 tvdbs_id: Optional[int], episodes_dict: Dict[int, Dict],
                 parse_items: List[EpisodeParseResult], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Afleveringen — Overzicht & voorstellen")
        self.resize(1000, 640)
        self.parent_window = parent

        # store useful context
        self.root_name = root_name; self.series_title = title; self.series_year = year
        self.imdb_tt = imdb_tt; self.season_name = season_name; self.season_num = season_num
        self.season_type = season_type; self.tvdbs_id = tvdbs_id
        self.episodes_dict = episodes_dict or {}
        self.parse_items = parse_items or []

        # Top info
        grp_info = QGroupBox("Gekozen serie/seizoen")
        frm = QFormLayout()
        frm.addRow("Rootnaam", QLabel(root_name))
        frm.addRow("Titel", QLabel(title))
        frm.addRow("Jaar", QLabel(str(year)))
        frm.addRow("IMDb-ID", QLabel(imdb_tt or "—"))
        frm.addRow("Seizoensmap", QLabel(season_name))
        frm.addRow("Seizoen#", QLabel(str(season_num)))
        frm.addRow("Season order", QLabel(season_type))
        frm.addRow("TVDBS-ID", QLabel("—" if tvdbs_id is None else str(tvdbs_id)))
        grp_info.setLayout(frm)

        # Table with checkbox | Bestand | Voorgestelde naam
        self.tbl = QTableWidget(self)
        self.tbl.setColumnCount(3)
        self.tbl.setHorizontalHeaderLabels(["", "Bestand", "Voorgestelde naam / Opmerking"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setRowCount(len(self.parse_items))

        # fill table and keep mapping row -> parse_item and proposal data
        self._row_to_item: Dict[int, EpisodeParseResult] = {}
        self._row_to_proposal: Dict[int, Optional[str]] = {}
        self._row_to_status: Dict[int, str] = {}
        self._row_to_tooltip: Dict[int, Optional[str]] = {}

        for i, it in enumerate(self.parse_items):
            # checkbox cell
            chk_item = QTableWidgetItem()
            chk_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk_item.setCheckState(Qt.Unchecked)
            self.tbl.setItem(i, 0, chk_item)

            # left column: exact filename
            left_display = it.path.name
            left_item = QTableWidgetItem(left_display)
            left_item.setFlags(left_item.flags() ^ Qt.ItemIsEditable)
            self.tbl.setItem(i, 1, left_item)

            # compute proposal and status
            proposed, status, tooltip = self._build_proposal(it, self.series_title, self.series_year, self.imdb_tt, self.tvdbs_id, self.episodes_dict, self.season_num)
            display_text = proposed if proposed is not None else (tooltip or "(geen voorstel)")
            right_item = QTableWidgetItem(display_text)
            right_item.setFlags(right_item.flags() ^ Qt.ItemIsEditable)
            if tooltip:
                right_item.setToolTip(tooltip)

            # color green when identical (case-sensitive or case-insensitive?) -> use exact filename match
            if proposed is not None and proposed == left_display:
                # mark both cells lightly green
                right_item.setBackground(QColor(230, 255, 230))
                right_item.setForeground(QColor(0, 100, 0))
                left_item.setBackground(QColor(230, 255, 230))
                left_item.setForeground(QColor(0, 100, 0))

            # color warnings/errors
            if status == 'error':
                right_item.setBackground(QColor(255, 230, 230))
                right_item.setForeground(QColor(160, 0, 0))
            elif status == 'warn':
                right_item.setBackground(QColor(255, 250, 205))
                right_item.setForeground(QColor(120, 90, 0))
            self.tbl.setItem(i, 2, right_item)

            self._row_to_item[i] = it
            self._row_to_proposal[i] = proposed
            self._row_to_status[i] = status
            self._row_to_tooltip[i] = tooltip

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)

        # Buttons
        btn_row = QHBoxLayout()
        self.btn_cancel = QPushButton("Annuleren")
        self.btn_rename = QPushButton("Hernoem geselecteerde")
        btn_row.addStretch(1); btn_row.addWidget(self.btn_cancel); btn_row.addWidget(self.btn_rename)

        self.btn_cancel.clicked.connect(self.on_cancel)
        self.btn_rename.clicked.connect(self.on_rename_selected)

        layout = QVBoxLayout(self)
        layout.addWidget(grp_info)
        layout.addWidget(self.tbl)
        layout.addLayout(btn_row)

    def on_cancel(self):
        # Close and return to episodes tab
        self.reject()

    def _get_checked_rows(self) -> List[int]:
        rows: List[int] = []
        for r in range(self.tbl.rowCount()):
            itm = self.tbl.item(r, 0)
            if itm and itm.checkState() == Qt.Checked:
                rows.append(r)
        return rows

    def on_rename_selected(self):
        checked = self._get_checked_rows()
        if not checked:
            ErrorHandler.show_info(self, "Geen selectie", "Selecteer eerst één of meer bestanden om te hernoemen.")
            return
        # Prepare list of pairs (src_path, proposed_basename). Validate proposals exist.
        pairs: List[Tuple[Path, str]] = []
        invalid_rows: List[int] = []
        for r in checked:
            src_item = self._row_to_item.get(r)
            proposed = self._row_to_proposal.get(r)
            status = self._row_to_status.get(r)
            if proposed is None or status == 'error':
                invalid_rows.append(r)
            else:
                pairs.append((src_item.path, proposed))
        if invalid_rows:
            # Inform user that some selected rows lack valid proposals; they must unselect or fix.
            ErrorHandler.show_warning(self, "Ongeldige selectie", "Een of meer geselecteerde bestanden hebben geen geldig voorstel en kunnen niet automatisch worden hernoemd. Haal die selectie weg of los de issues op.")
            return
        # Open confirm dialog showing original -> target
        confirm = RenameConfirmDialog(pairs, parent=self)
        if not confirm.exec():
            return
        # User accepted -> perform renames
        failed: List[Tuple[Path, str, str]] = []  # (src, targetbasename, error)
        succeeded: List[Tuple[Path, Path]] = []
        for src, tgt_basename in pairs:
            try:
                parent_dir = src.parent
                # compute unique target path under same parent
                target_path = unique_safe_target_dir(parent_dir, tgt_basename)
                # perform rename
                safe_rename(src, target_path)
                succeeded.append((src, target_path))
            except Exception as e:
                failed.append((src, tgt_basename, str(e)))
        # Refresh and show result
        if succeeded:
            # refresh library & tabs
            try:
                if isinstance(self.parent_window, QWidget):
                    # Call parent's refresh if available
                    pw = self.parent_window
                    try:
                        pw.refresh_library()
                    except Exception:
                        pass
                # If the main window exists, also update
            except Exception:
                pass
        if failed:
            # Show errors summary
            msgs = "\n".join(f"{p.name} -> {tgt}: {err}" for p, tgt, err in failed)
            ErrorHandler.show_error(self, "Fouten tijdens hernoemen", f"Niet alle bestanden konden hernoemd worden. Succesvol: {len(succeeded)}. Mislukt: {len(failed)}.", details=msgs)
        else:
            ErrorHandler.show_info(self, "Klaar", f"Hernoemen gelukt voor {len(succeeded)} bestand(en).")
        self.accept()

    def _is_consecutive(self, lst: List[int]) -> bool:
        if not lst: return False
        return all(b - a == 1 for a, b in zip(lst, lst[1:]))

    def _airdate_year_from_meta(self, meta: Dict) -> Optional[int]:
        if not meta:
            return None
        for k in ('airdate', 'aired', 'firstAired', 'airDate', 'first_aired', 'firstAiredDate'):
            val = meta.get(k)
            if val:
                try:
                    return int(str(val)[:4])
                except Exception:
                    pass
        return None

    def _build_proposal(self, it: EpisodeParseResult, series_title: str, year: int,
                        imdb_tt: str, tvdbs_id: Optional[int], episodes_dict: Dict[int, Dict],
                        expected_season_num: int) -> Tuple[Optional[str], str, Optional[str]]:
        """
        Returns (proposal_or_None, status_str, tooltip_message)
        status_str: 'ok', 'warn', 'error'
        Proposal includes airdate year and handles multi-episode naming.
        """
        try:
            explicit_season = _extract_explicit_season_from_name(it.source_text or it.path.name)
            if explicit_season is not None and explicit_season != expected_season_num:
                return None, 'error', f"Deze aflevering lijkt expliciet bij seizoen S{explicit_season:02d} te horen, niet bij S{expected_season_num:02d}. Controleer de bestanden."
            if it.season is not None and it.season != expected_season_num:
                return None, 'error', f"Deze aflevering lijkt in een ander seizoen thuis te horen (S{it.season:02d}). Controleer de bestanden."

            ep_nums: List[int] = []
            if it.episodes:
                ep_nums = list(it.episodes)
            else:
                if episodes_dict:
                    fuzz = fuzzy_match_episode_by_title(it.title_hint or "", episodes_dict, cutoff=0.70)
                    if fuzz:
                        ep_nums = [fuzz]
                    else:
                        return None, 'error', "Afleveringsnummer niet te bepalen (geen SxxExx en fuzzy match faalde). Geen voorstel."
                else:
                    return None, 'warn', "Geen TVDB-gegevens beschikbaar voor dit seizoen — voorstel niet automatisch tonen. Controleer handmatig."

            if episodes_dict:
                missing = [e for e in ep_nums if int(e) not in episodes_dict]
                if missing:
                    return None, 'error', f"Aflevering(s) {', '.join('E'+str(m).zfill(2) for m in missing)} niet gevonden in TVDB voor seizoen {expected_season_num}."
                ep_meta = episodes_dict.get(int(ep_nums[0]), {}) or {}
                ep_title = ep_meta.get('title')
                tvdb_ep_id = ep_meta.get('tvdbs_id')  # episode-level unique TVDB ID
                airdate = ep_meta.get('airdate') if isinstance(ep_meta, dict) else None
                info = EpisodeFileInfo(
                    series_name=series_title,
                    season_num=expected_season_num,
                    episode_nums=ep_nums,
                    episode_title=ep_title,
                    imdb_id=(imdb_tt or ""),
                    tvdbs_season_id=(tvdbs_id or 0),
                    tvdbs_episode_id=tvdb_ep_id,
                    year=year or 0,
                    part_number=it.part_number,
                    cut_info=it.cut_info,
                    airdate=airdate,
                    is_special=it.is_special,
                    special_type=it.special_type,
                )
                return info.build_target_filename(it.path.suffix), 'ok', None
            else:
                return None, 'warn', "Geen TVDB-gegevens beschikbaar voor dit seizoen — voorstel niet automatisch tonen. Controleer handmatig."
        except Exception as e:
            return None, 'error', f"Fout bij opbouwen voorstel: {e}"

# ---------------------------------------------------------------
# NFO: Select dialog (voor Selecteer afleveringen)
# ---------------------------------------------------------------
class NfoSelectDialog(QDialog):
    def __init__(self, root_name: str, title: str, year: int, imdb_tt: str,
                 season_name: str, season_num: int, season_type: str,
                 tvdbs_id: Optional[int], episodes_dict: Dict[int, Dict],
                 parse_items: List[EpisodeParseResult], parent=None):
        super().__init__(parent)
        self.setWindowTitle("NFO — Selecteer afleveringen")
        self.resize(900, 640)
        self.root_name = root_name; self.series_title = title; self.series_year = year
        self.imdb_tt = imdb_tt; self.season_name = season_name; self.season_num = season_num
        self.season_type = season_type; self.tvdbs_id = tvdbs_id
        self.episodes_dict = episodes_dict or {}
        self.parse_items = parse_items or []
        self.selected_items: List[EpisodeParseResult] = []

        grp_info = QGroupBox("Gekozen serie/seizoen")
        frm = QFormLayout()
        frm.addRow("Rootnaam", QLabel(root_name))
        frm.addRow("Titel", QLabel(title))
        frm.addRow("Jaar", QLabel(str(year)))
        frm.addRow("IMDb-ID", QLabel(imdb_tt or "—"))
        frm.addRow("Seizoensmap", QLabel(season_name))
        frm.addRow("Seizoen#", QLabel(str(season_num)))
        frm.addRow("Season order", QLabel(season_type))
        frm.addRow("TVDBS-ID", QLabel("—" if tvdbs_id is None else str(tvdbs_id)))
        grp_info.setLayout(frm)

        self.tbl = QTableWidget(self)
        self.tbl.setColumnCount(3)
        self.tbl.setHorizontalHeaderLabels(["", "Bestand", "Opmerking / Voorgesteld"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setRowCount(len(self.parse_items))

        for i, it in enumerate(self.parse_items):
            chk = QTableWidgetItem(); chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled); chk.setCheckState(Qt.Unchecked)
            self.tbl.setItem(i, 0, chk)
            self.tbl.setItem(i, 1, QTableWidgetItem(it.path.name))
            remark = ""
            if it.episodes:
                remark = "Eps: " + ",".join(str(e) for e in it.episodes)
            else:
                remark = "(nummer onbekend)"
            if it.title_hint:
                remark += " — " + (it.title_hint or "")
            self.tbl.setItem(i, 2, QTableWidgetItem(remark))

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        btns.accepted.connect(self.on_accept)
        btns.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(grp_info)
        lay.addWidget(self.tbl)
        lay.addWidget(btns)

    def on_accept(self):
        sel: List[EpisodeParseResult] = []
        for r in range(self.tbl.rowCount()):
            itm = self.tbl.item(r, 0)
            if itm and itm.checkState() == Qt.Checked:
                if 0 <= r < len(self.parse_items):
                    sel.append(self.parse_items[r])
        self.selected_items = sel
        self.accept()

# ---------------------------------------------------------------
# Helper functions reused/adapted from Kodi_Snippets_V05_debug.py
# (IMDB JSON-LD fetch, OMDb episode fetch, XML build/write, derive data)
# ---------------------------------------------------------------
RE_IMDB_URL = re.compile(r'/title/(tt\d{6,8})', re.IGNORECASE)

def extract_imdb_id_from_url(s: str) -> Optional[str]:
    if not s:
        return None
    m = RE_IMDB_URL.search(s)
    if m:
        return m.group(1).lower()
    m = re.search(r'\b(tt\d{6,8})\b', s, re.IGNORECASE)
    if m:
        return m.group(1).lower()
    return None

def json_loads_unescaped(s: str) -> Any:
    try:
        return json.loads(s)
    except Exception:
        try:
            import html
            return json.loads(html.unescape(s))
        except Exception:
            return None

def fetch_imdb_jsonld(imdb_tt: str, ua: str = "Mozilla/5.0 (compatible)") -> Optional[Dict[str, Any]]:
    if not imdb_tt:
        return None
    url = f"https://www.imdb.com/title/{imdb_tt}/"
    headers = {"User-Agent": ua, "Accept-Language": "en"}
    try:
        import requests
        r = requests.get(url, headers=headers, timeout=15)
    except Exception:
        log.exception("HTTP error fetching IMDB")
        return None
    if r.status_code != 200:
        return None
    html = r.text
    if BeautifulSoup is not None:
        try:
            soup = BeautifulSoup(r.content, "html.parser")
            for script in soup.find_all("script", type="application/ld+json"):
                try:
                    txt = script.string or script.text
                    j = json_loads_unescaped(txt)
                    if isinstance(j, dict):
                        return j
                    if isinstance(j, list):
                        for item in j:
                            if isinstance(item, dict) and item.get("@type") in ("TVEpisode", "Episode"):
                                return item
                        return j[0] if j else None
                except Exception:
                    continue
        except Exception:
            pass
    # Regex fallback
    try:
        m = re.search(r'<script[^>]+type=[\"\']application/ld\+json[\"\'][^>]*>(.*?)</script>', html, re.I | re.S)
        if m:
            j = json_loads_unescaped(m.group(1))
            if isinstance(j, dict):
                return j
            if isinstance(j, list):
                for item in j:
                    if isinstance(item, dict) and item.get("@type") in ("TVEpisode", "Episode"):
                        return item
                return j[0] if j else None
    except Exception:
        pass
    return None
    if BeautifulSoup is None:
        log.debug("BeautifulSoup not available; cannot fetch IMDB JSON-LD")
        return None
    url = f"https://www.imdb.com/title/{imdb_tt}/"
    headers = {"User-Agent": ua, "Accept-Language": "en"}
    log.info("Fetching IMDB page: %s", url)
    try:
        import requests
        r = requests.get(url, headers=headers, timeout=15)
    except Exception:
        log.exception("HTTP error fetching IMDB")
        return None
    if r.status_code != 200:
        log.warning("IMDB returned status %s for %s", r.status_code, url)
        return None
    soup = BeautifulSoup(r.content, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            txt = script.string or script.text
            j = json_loads_unescaped(txt)
            if isinstance(j, dict):
                return j
            if isinstance(j, list):
                for item in j:
                    if isinstance(item, dict) and item.get("@type") in ("TVEpisode", "Episode"):
                        return item
                return j[0] if j else None
        except Exception:
            continue
    for script in soup.find_all("script", id="__NEXT_DATA__", type="application/json"):
        try:
            j = json_loads_unescaped(script.string or script.text)
            return j
        except Exception:
            continue
    return None

def omdb_get_episode_by_series_imdb(series_imdb: str, season: Optional[int], episode: Optional[int], omdb_api_key: str) -> Optional[Dict[str, Any]]:
    if not omdb_api_key or not series_imdb or season is None or episode is None:
        return None
    url = "https://www.omdbapi.com/"
    params = {"i": series_imdb, "Season": str(season), "Episode": str(episode), "apikey": omdb_api_key, "r": "json", "plot": "full"}
    try:
        import requests
        r = requests.get(url, params=params, timeout=12)
        j = r.json()
    except Exception:
        log.exception("OMDb request failed")
        return None
    if j.get("Response", "False") == "False":
        log.debug("OMDb no result or error: %s", j.get("Error"))
        return None
    return j

def omdb_get_by_title(title: str, year: Optional[str], omdb_api_key: str) -> Optional[Dict[str, Any]]:
    if not title or not omdb_api_key:
        return None
    url = "https://www.omdbapi.com/"
    params = {"t": title, "apikey": omdb_api_key, "plot": "full", "r": "json"}
    if year:
        params["y"] = str(year)
    try:
        import requests
        r = requests.get(url, params=params, timeout=12)
        j = r.json()
    except Exception:
        log.exception("OMDb request failed")
        return None
    if j.get("Response", "False") == "False":
        log.debug("OMDb no result or error: %s", j.get("Error"))
        return None
    return j

def derive_episode_data(parsed: Dict[str, Optional[str]],
                        imdb_json: Optional[Dict[str, Any]],
                        omdb_json: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    out = parsed.copy()
    series_imdb = None

    if omdb_json:
        if not out.get("ep_title"):
            t = omdb_json.get("Title") or omdb_json.get("title")
            if t:
                out["ep_title"] = t.strip()
        if not out.get("year"):
            y = omdb_json.get("Year") or omdb_json.get("year")
            if y:
                out["year"] = str(y).split("–")[0].strip()
        if not out.get("season") and "Season" in omdb_json:
            try:
                s = int(omdb_json.get("Season"))
                out["season"] = str(s) if s > 0 else None
            except Exception:
                pass
        if not out.get("episode") and "Episode" in omdb_json:
            try:
                e = int(omdb_json.get("Episode"))
                out["episode"] = str(e) if e > 0 else None
            except Exception:
                pass
        if omdb_json.get("imdbID") and not out.get("imdb"):
            out["imdb"] = str(omdb_json.get("imdbID")).lower()

    if imdb_json and isinstance(imdb_json, dict):
        j = imdb_json
        jtype = (j.get("@type") or "").lower() if isinstance(j.get("@type"), str) else None
        if jtype and "episode" in jtype:
            if "partOfSeries" in j and isinstance(j["partOfSeries"], dict):
                series_imdb = series_imdb or extract_imdb_id_from_url(j["partOfSeries"].get("url") or j["partOfSeries"].get("@id") or "")
                if not out.get("show") and j["partOfSeries"].get("name"):
                    out["show"] = j["partOfSeries"].get("name")
        else:
            if jtype and "series" in jtype:
                series_imdb = out.get("imdb")

        if not out.get("ep_title"):
            name = j.get("name") or j.get("headline")
            if isinstance(name, str):
                out["ep_title"] = name.strip()

        if not out.get("episode"):
            en = j.get("episodeNumber") or j.get("episode")
            try:
                if en is not None:
                    e = int(en)
                    out["episode"] = str(e) if e > 0 else None
            except Exception:
                pass

        if not out.get("season"):
            sn = j.get("seasonNumber") or (j.get("partOfSeason") and isinstance(j.get("partOfSeason"), dict) and j.get("partOfSeason").get("seasonNumber"))
            try:
                if sn is not None:
                    s = int(sn)
                    out["season"] = str(s) if s > 0 else None
            except Exception:
                pass

        if not out.get("year"):
            dp = j.get("datePublished")
            if isinstance(dp, str) and len(dp) >= 4:
                out["year"] = dp[:4]

        if not series_imdb:
            for k, v in j.items():
                if isinstance(v, dict):
                    sid = extract_imdb_id_from_url(v.get("url") or v.get("@id") or "")
                    if sid:
                        series_imdb = sid
                        break
                elif isinstance(v, str):
                    sid = extract_imdb_id_from_url(v)
                    if sid:
                        series_imdb = sid
                        break

    out["series_imdb"] = series_imdb or None

    try:
        if out.get("season"):
            out["season"] = str(int(out["season"]))
    except Exception:
        out["season"] = None
    try:
        if out.get("episode"):
            out["episode"] = str(int(out["episode"]))
    except Exception:
        out["episode"] = None

    if out.get("episode") == "0":
        out["episode"] = None

    return out

def xml_add_text(doc: minidom.Document, parent: minidom.Element, name: str, value: Optional[str]):
    if value is None:
        return None
    el = doc.createElement(name)
    parent.appendChild(el)
    txt = doc.createTextNode(str(value))
    el.appendChild(txt)
    return el

def build_episode_nfo(parsed: Dict[str, Optional[str]],
                      imdb_json: Optional[Dict[str, Any]],
                      omdb_json: Optional[Dict[str, Any]]) -> minidom.Document:
    doc = minidom.Document()
    root = doc.createElement("episodedetails")
    doc.appendChild(root)

    title = parsed.get("ep_title") or (omdb_json.get("Title") if omdb_json else None) or (imdb_json.get("name") if imdb_json and isinstance(imdb_json, dict) else None)
    if title:
        xml_add_text(doc, root, "title", title)

    if parsed.get("show"):
        xml_add_text(doc, root, "showtitle", parsed.get("show"))
    else:
        if imdb_json and isinstance(imdb_json, dict):
            pfs = imdb_json.get("partOfSeries")
            if isinstance(pfs, dict) and pfs.get("name"):
                xml_add_text(doc, root, "showtitle", pfs.get("name"))

    if parsed.get("season"):
        xml_add_text(doc, root, "season", parsed.get("season"))
    if parsed.get("episode"):
        xml_add_text(doc, root, "episode", parsed.get("episode"))

    # Episode-specific plot will be added in enrichment with priority TVDB -> OMDb -> IMDb
    # but include initial basic plot/outline if present in parsed/omdb/imdb
    # We'll add here a placeholder if any direct plot exists (kept minimal); enrichment will dedupe/add series/season/episode plots properly.
    if parsed.get("imdb"):
        uid = doc.createElement("uniqueid")
        uid.appendChild(doc.createTextNode(parsed.get("imdb")))
        uid.setAttribute("type", "imdb")
        uid.setAttribute("default", "true")
        root.appendChild(uid)

    return doc

def sanitize_for_filename(s: str) -> str:
    invalid = r'\/:*?"<>|'
    for ch in invalid:
        s = s.replace(ch, "_")
    s = re.sub(r'\s{2,}', ' ', s)
    return s.strip()

def make_full_filename(data: Dict[str, Optional[str]], series_imdb: Optional[str], tvdb_episode_id: Optional[int]) -> str:
    show = data.get("show") or "Unknown Show"
    season = int(data.get("season")) if data.get("season") else None
    episode = int(data.get("episode")) if data.get("episode") else None
    ep_title = data.get("ep_title") or "Unknown Episode"
    year = data.get("year") or ""
    series_imdb_field = f"imdb-{series_imdb}" if series_imdb else (f"imdb-{data.get('imdb')}" if data.get("imdb") else "imdb-unknown")
    tvdb_field = f"tvdbep-{tvdb_episode_id}" if tvdb_episode_id else "tvdbep-unknown"
    if season is not None and episode is not None:
        sxx = f"S{season:02d}E{episode:02d}"
    else:
        sxx = "S00E00"
    fname = f"{show} - {sxx} - {ep_title} - ({year}) - {{{series_imdb_field}}} - {{{tvdb_field}}}.nfo"
    return sanitize_for_filename(fname)

def write_nfo(doc: minidom.Document, output_path: str, dry_run: bool = False):
    xml_bytes = doc.toprettyxml(indent="  ", encoding="utf-8")
    if dry_run:
        print("=== NFO PATH ===")
        print(output_path)
        print("=== NFO CONTENT ===")
        try:
            sys.stdout.buffer.write(xml_bytes)
        except Exception:
            print(xml_bytes.decode("utf-8"))
    else:
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        with open(output_path, "wb") as fh:
            fh.write(xml_bytes)
        print(output_path)

# ---------------------------------------------------------------
# ENRICH: add TVDB/OMDb/IMDb extra fields into existing doc
# ---------------------------------------------------------------


def enrich_nfo_doc_with_meta(doc: minidom.Document,
                             tvdb_meta: Optional[Dict[str, Any]],
                             omdb_json: Optional[Dict[str, Any]],
                             imdb_json: Optional[Dict[str, Any]]):
    """Kodi-conforme verrijking voor episodedetails:
    - Alleen episode-velden in episodedetails: <plot> (aflevering), <aired>, <runtime>,
      een of meer <director>/<credits>/<genre>, <ratings> (imdb, default="true"),
      <uniqueid type="tvdb"> (episode-id), en <actor><name/><role/><order/>.
    - GEEN seriesplot/seasonplot/outline in episode-NFO.
    """
    if doc is None:
        return
    root = doc.documentElement

    def _remove(tag: str):
        for n in list(root.getElementsByTagName(tag)):
            try:
                root.removeChild(n)
            except Exception:
                try:
                    n.parentNode.removeChild(n)
                except Exception:
                    pass

    # Laat IMDb-uniqueid staan; verwijder andere uniqueids (we voegen tvdb later toe)
    for uid in list(root.getElementsByTagName("uniqueid")):
        try:
            t = (uid.getAttribute("type") or "").lower()
            if t != "imdb":
                try:
                    root.removeChild(uid)
                except Exception:
                    try:
                        uid.parentNode.removeChild(uid)
                    except Exception:
                        pass
        except Exception:
            pass

    # Reset velden die we opnieuw gaan zetten
    for tag in ("seriesplot","seasonplot","outline","ratings","actor","director","credits","genre","runtime","aired"):
        _remove(tag)
    # Verwijder losse rating-nodes
    for n in list(root.getElementsByTagName("rating")):
        try:
            pr = n.parentNode
            if pr is not None:
                pr.removeChild(n)
        except Exception:
            pass
    # Verwijder eventuele bestaande episode-plot zodat we schoon schrijven
    _remove("plot")

    # ---- Episode plot (TVDB -> OMDb -> IMDb) ----
    episode_plot = None
    if tvdb_meta:
        p = tvdb_meta.get('overview')
        if isinstance(p, str) and p.strip():
            episode_plot = p.strip()
    if not episode_plot and omdb_json:
        p = omdb_json.get("Plot") or omdb_json.get("plot")
        if isinstance(p, str) and p.strip():
            episode_plot = p.strip()
    if not episode_plot and imdb_json and isinstance(imdb_json, dict):
        p = imdb_json.get("description")
        if isinstance(p, str) and p.strip():
            episode_plot = p.strip()
    if episode_plot:
        xml_add_text(doc, root, "plot", episode_plot)

    # ---- aired ----
    def _norm_date(v):
        if not v:
            return None
        s = str(v).strip()
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        return s[:10] if len(s) >= 10 else None

    aired = None
    if tvdb_meta and tvdb_meta.get("airdate"):
        aired = _norm_date(tvdb_meta.get("airdate"))
    if not aired and omdb_json and (omdb_json.get("Released") or omdb_json.get("released")):
        aired = _norm_date(omdb_json.get("Released") or omdb_json.get("released"))
    if not aired and imdb_json and isinstance(imdb_json, dict) and imdb_json.get("datePublished"):
        aired = _norm_date(imdb_json.get("datePublished"))
    if aired:
        xml_add_text(doc, root, "aired", aired)
        xml_add_text(doc, root, "premiered", aired)

    # ---- runtime (minuten) ----
    runtime_val = None
    if tvdb_meta:
        rv = tvdb_meta.get("runtime") or tvdb_meta.get("duration")
        if rv:
            runtime_val = str(rv)
    if not runtime_val and omdb_json:
        runtime_val = omdb_json.get("Runtime") or omdb_json.get("runtime")
    if runtime_val:
        m = re.search(r"(\d+)", str(runtime_val))
        xml_add_text(doc, root, "runtime", m.group(1) if m else str(runtime_val))

    # ---- directors ----
    directors = []
    if tvdb_meta:
        for key in ("directors","director","directorsList"):
            v = tvdb_meta.get(key)
            if v:
                if isinstance(v, (list, tuple)):
                    directors.extend([str(x).strip() for x in v if x])
                elif isinstance(v, str):
                    directors.extend([s.strip() for s in v.split(',') if s.strip()])
    if not directors and omdb_json and omdb_json.get("Director"):
        directors = [s.strip() for s in str(omdb_json.get("Director")).split(',') if s.strip()]
    seen = set()
    for d in directors:
        k = d.lower()
        if k and k not in seen:
            seen.add(k)
            xml_add_text(doc, root, "director", d)

    # ---- writers -> <credits> ----
    writers = []
    if tvdb_meta:
        for key in ("writers","writer","credits"):
            v = tvdb_meta.get(key)
            if v:
                if isinstance(v, (list, tuple)):
                    writers.extend([str(x).strip() for x in v if x])
                elif isinstance(v, str):
                    writers.extend([s.strip() for s in v.split(',') if s.strip()])
    if not writers and omdb_json:
        w = omdb_json.get("Writer") or omdb_json.get("Writers")
        if w:
            writers = [s.strip() for s in str(w).split(',') if s.strip()]
    seen = set()
    for w in writers:
        k = w.lower()
        if k and k not in seen:
            seen.add(k)
            xml_add_text(doc, root, "credits", w)

    # ---- genres ----
    genres = []
    if omdb_json and omdb_json.get("Genre"):
        genres = [s.strip() for s in str(omdb_json.get("Genre")).split(',') if s.strip()]
    if tvdb_meta:
        tg = tvdb_meta.get("genres") or tvdb_meta.get("genre")
        if isinstance(tg, (list, tuple)):
            for g in tg:
                gs = str(g).strip()
                if gs and gs.lower() not in [x.lower() for x in genres]:
                    genres.append(gs)
        elif isinstance(tg, str):
            for g in [s.strip() for s in tg.split(',') if s.strip()]:
                if g.lower() not in [x.lower() for x in genres]:
                    genres.append(g)
    seen = set()
    for g in genres:
        kl = g.lower()
        if kl and kl not in seen:
            seen.add(kl)
            xml_add_text(doc, root, "genre", g)

    # ---- ratings (IMDb) ----
    rating_value = None
    votes = None
    if omdb_json and omdb_json.get("imdbRating"):
        rating_value = str(omdb_json.get("imdbRating"))
        votes = omdb_json.get("imdbVotes")
    elif imdb_json and isinstance(imdb_json, dict) and imdb_json.get("aggregateRating"):
        agg = imdb_json.get("aggregateRating")
        if isinstance(agg, dict):
            if agg.get("ratingValue") is not None:
                rating_value = str(agg.get("ratingValue"))
            votes = agg.get("ratingCount") or agg.get("reviewCount") or agg.get("votes")
    if rating_value:
        ratings_el = doc.createElement("ratings")
        rating_el = doc.createElement("rating")
        rating_el.setAttribute("name", "imdb")
        rating_el.setAttribute("max", "10")
        rating_el.setAttribute("default", "true")
        xml_add_text(doc, rating_el, "value", rating_value)
        if votes:
            vv = re.sub(r"[^0-9]", "", str(votes))
            xml_add_text(doc, rating_el, "votes", vv)
        ratings_el.appendChild(rating_el)
        root.appendChild(ratings_el)

    # ---- uniqueid tvdb (episode) ----
    tvdb_eid = None
    if tvdb_meta:
        tvdb_eid = tvdb_meta.get("tvdbs_id") or tvdb_meta.get("id") or tvdb_meta.get("episodeId")
    if tvdb_eid:
        try:
            ue = str(int(tvdb_eid))
        except Exception:
            ue = str(tvdb_eid)
        # add tvdb uniqueid if not already present
        present = False
        for uid in root.getElementsByTagName("uniqueid"):
            try:
                if (uid.getAttribute("type") or "").lower() == "tvdb" and uid.firstChild and uid.firstChild.nodeValue == ue:
                    present = True
                    break
            except Exception:
                pass
        if not present:
            uid = doc.createElement("uniqueid")
            uid.appendChild(doc.createTextNode(ue))
            uid.setAttribute("type", "tvdb")
            uid.setAttribute("default", "false")
            root.appendChild(uid)

    # ---- actors with order ----
    cast_entries: list[tuple[str, Optional[str]]] = []
    if tvdb_meta:
        cands = None
        for k in ("cast","actors","guestStars","guestStarsList","castList"):
            v = tvdb_meta.get(k)
            if v:
                cands = v
                break
        if isinstance(cands, list):
            for ent in cands:
                if isinstance(ent, dict):
                    name = ent.get("name") or ent.get("actor") or ent.get("person") or ent.get("fullName")
                    role = ent.get("role") or ent.get("character") or ent.get("characterName") or ent.get("as")
                    if name:
                        cast_entries.append((str(name).strip(), str(role).strip() if role else None))
                elif isinstance(ent, str):
                    s = ent.strip()
                    m = re.match(r'^(?P<name>.+?)\s+(?:as|\(|\-)\s*(?P<role>.+?)\)?$', s, flags=re.I)
                    if m:
                        cast_entries.append((m.group("name").strip(), m.group("role").strip()))
                    else:
                        cast_entries.append((s, None))
        elif isinstance(cands, str):
            for name in [x.strip() for x in cands.split(',') if x.strip()]:
                cast_entries.append((name, None))
    if not cast_entries and omdb_json and omdb_json.get("Actors"):
        for a in [s.strip() for s in str(omdb_json.get("Actors")).split(',') if s.strip()]:
            cast_entries.append((a, None))

    seen_names = set()
    order_idx = 0
    for name, role in cast_entries:
        if not name:
            continue
        key = name.strip().lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        actor_el = doc.createElement("actor")
        root.appendChild(actor_el)
        xml_add_text(doc, actor_el, "name", name)
        if role:
            xml_add_text(doc, actor_el, "role", role)
        xml_add_text(doc, actor_el, "order", str(order_idx))
        order_idx += 1

def is_valid_library_root(path_str: str) -> bool:
    if not path_str:
        return False
    try:
        p = Path(path_str).resolve(); return p.exists() and p.is_dir()
    except Exception:
        return False

class OMDbLookupWorker(QObject):
    progress = Signal(str); finished = Signal(dict); failed = Signal(str)
    def __init__(self, omdb_client: OMDbClientMeta, title: str, year_hint: Optional[int] = None, media_type: str = "series"):
        super().__init__()
        self.omdb_client = omdb_client
        self.title = title
        self.year_hint_in = year_hint
        self.media_type = media_type
        self._cancel = False
    @Slot()
    def run(self):
        try:
            self.progress.emit("OMDb zoekopdracht uitvoeren…")
            if self._cancel: return
            candidates = self.omdb_client.search(self.title, media_type=self.media_type) or []
            self.progress.emit("OMDb exact ophalen…")
            if self._cancel: return
            exact = self.omdb_client.fetch_meta_exact(self.title, year_hint=self.year_hint_in, media_type=self.media_type)
            if exact and exact.get("imdb_id") and all(c.get("imdb_id") != exact["imdb_id"] for c in candidates):
                candidates.insert(0, exact)
            self.finished.emit({"candidates": candidates, "year_hint": self.year_hint_in, "media_type": self.media_type})
        except Exception as e:
            self.failed.emit(str(e))
    def cancel(self):
        self._cancel = True

class SeasonPlanDialog(QDialog):
    def __init__(self, root_name: str, title: str, year: int, imdb_tt: str,
                 season_name: str, season_num: int, season_type: str,
                 tvdbs_id: int, proposal: str, full_path: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Seizoen — Controle & toepassen")
        self.resize(800, 520)
        self.proposal = proposal
        self.full_path = full_path
        self.result_apply = False
        self.equal_name = (self.full_path.name == self.proposal)
        grp_root = QGroupBox("Bovenliggende seriemap (root)")
        form_root = QFormLayout(); form_root.addRow("Rootnaam", QLabel(root_name))
        form_root.addRow("Titel", QLabel(title)); form_root.addRow("Jaar", QLabel(str(year)))
        form_root.addRow("IMDb-ID", QLabel(imdb_tt)); grp_root.setLayout(form_root)
        grp_season = QGroupBox("Geselecteerde seizoensmap")
        form_season = QFormLayout(); form_season.addRow("Huidige naam", QLabel(season_name))
        form_season.addRow("Seizoensnummer", QLabel(str(season_num)))
        form_season.addRow("Season order", QLabel(season_type)); form_season.addRow("TVDBS-ID", QLabel(str(tvdbs_id)))
        grp_season.setLayout(form_season)
        grp_prop = QGroupBox("Voorgestelde nieuwe naam")
        vbox_prop = QVBoxLayout(); self.txt_prop = QTextEdit(); self.txt_prop.setReadOnly(True); self.txt_prop.setPlainText(proposal)
        if self.equal_name:
            self.txt_prop.setStyleSheet("QTextEdit { background-color: #eaffea; color: #0a6b0a; font-weight: 600; border: 1px solid #0a6b0a; }")
            equal_hint = QLabel("✓ Voorgestelde naam is gelijk aan de huidige. Bij toepassen wordt automatisch een unieke suffix toegevoegd (bijv. '__1').")
            equal_hint.setStyleSheet("color: #0a6b0a;"); equal_hint.setWordWrap(True)
            vbox_prop.addWidget(equal_hint)
        vbox_prop.addWidget(self.txt_prop); grp_prop.setLayout(vbox_prop)
        btns = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel, self)
        btns.button(QDialogButtonBox.Apply).clicked.connect(self.on_apply)
        btns.button(QDialogButtonBox.Cancel).clicked.connect(self.reject)
        lay = QVBoxLayout(self); lay.addWidget(grp_root); lay.addWidget(grp_season); lay.addWidget(grp_prop); lay.addWidget(btns)

    def on_apply(self):
        try:
            target = unique_safe_target_dir(self.full_path.parent, self.proposal)
            safe_rename(self.full_path, target)
            ErrorHandler.show_info(self, "Succes", f"Hernoemd:\n{self.full_path.name}\n→\n{target.name}")
            self.result_apply = True; self.accept()
        except PermissionError as e:
            win_msg = ""
            try:
                we = getattr(e, 'winerror', None)
                if we is not None:
                    win_msg = f"\nWinError: {we}"
            except Exception:
                pass
            hint = (
                "Hernoemen is geblokkeerd omdat een onderliggende map of bestand in gebruik is (bijv. geopend in Verkenner of een mediaplayer).\n"
                "Sluit alle vensters/processen die deze map/bestanden gebruiken en probeer opnieuw."
            )
            ErrorHandler.show_error(self, "Toegang geweigerd", hint + win_msg, details=str(e)); self.result_apply = False
        except FileExistsError as e:
            ErrorHandler.show_error(self, "Doel bestaat al", "Een map met deze naam bestaat al.", details=str(e)); self.result_apply = False
        except Exception as e:
            ErrorHandler.show_error(self, "Onverwachte fout", f"Hernoeming mislukt: {self.proposal}", details=str(e)); self.result_apply = False

# ---------------------------------------------------------------
# Kandidaten-dialoog (OMDb)
# ---------------------------------------------------------------
class CandidateSelectDialog(QDialog):
    def __init__(self, candidates: List[Dict], prefer_year: Optional[int] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Kies serie (OMDb)"); self.resize(600, 360)
        self.selected: Optional[Dict] = None
        tbl = QTableWidget(self); tbl.setColumnCount(3)
        tbl.setHorizontalHeaderLabels(["Titel", "Jaar", "IMDb-ID"])
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows); tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        def sort_key(it: Dict):
            prio = -1 if (prefer_year and it.get("year") == prefer_year) else 0
            return (prio, (it.get("title") or "").lower(), it.get("year") or 0)
        candidates = sorted(candidates, key=sort_key)
        tbl.setRowCount(len(candidates))
        for i, it in enumerate(candidates):
            t = QTableWidgetItem(it.get("title") or ""); y = QTableWidgetItem("" if it.get("year") is None else str(it.get("year")))
            imdb = QTableWidgetItem(it.get("imdb_id") or "")
            tbl.setItem(i, 0, t); tbl.setItem(i, 1, y); tbl.setItem(i, 2, imdb)
        header = tbl.horizontalHeader(); header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents); header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        def on_double_click(_):
            row = tbl.currentRow()
            if 0 <= row < len(candidates): self.selected = candidates[row]; self.accept()
        tbl.itemDoubleClicked.connect(on_double_click)
        lay = QVBoxLayout(self); lay.addWidget(tbl); lay.addWidget(btns)
        if candidates: tbl.selectRow(0)
        def finalize():
            if self.selected is None:
                row = tbl.currentRow()
                if 0 <= row < len(candidates): self.selected = candidates[row]
        self.accepted.connect(finalize)

# ---------------------------------------------------------------
# Window, settings, workers, season plan, NFO integration
class SeriesToolsWindow(QMainWindow):
    def __init__(self, cfg: ConfigManager):
        super().__init__(); self.cfg = cfg
        self.setWindowTitle("Series Tools — Films & Series (V11)")
        self.resize(1400, 840)
        self.current_dir: Optional[Path] = None
        self._tree_click_connected = False
        self.fs_model: Optional[QFileSystemModel] = None
        self.root_editors: Dict[str, Dict[str, QWidget]] = {}
        self.series_view_buttons: Dict[str, QPushButton] = {}
        self.tvdb_mapping_cache: Dict[tuple, Dict[int, int]] = {}
        self.omdb_client = OMDbClientMeta(cfg.get("omdb_key", ""), requester=Requester(min_interval=0.6), cache=OMDbCache())
        self.tvdb_client = None
        self._omdb_thread: Optional[QThread] = None
        self._omdb_worker: Optional[QObject] = None
        self._progress: Optional[QProgressDialog] = None
        self._last_lookup_title: str = ""
        self._last_lookup_media_type: str = "series"

        # P1 – Metadata-orchestrator (centrale provider-laag)
        self._meta_orchestrator: Optional[Any] = None
        self._init_meta_orchestrator()

        menu_file = self.menuBar().addMenu("&Bestand")
        act_settings = QAction("Instellingen…", self); act_refresh = QAction("Ververs library", self)
        menu_file.addAction(act_settings); menu_file.addAction(act_refresh)
        act_settings.triggered.connect(self.open_settings); act_refresh.triggered.connect(self.refresh_library)

        tb = QToolBar("Toolbar", self); tb.setMovable(True); self.addToolBar(tb); tb.addAction(act_refresh)

        splitter = QSplitter(self); splitter.setOrientation(Qt.Horizontal)
        self.tree = QTreeView(self); splitter.addWidget(self.tree)
        self.tabs = QTabWidget(self); splitter.addWidget(self.tabs); self.setCentralWidget(splitter)

        # Tabs
        self.movies_panel = QWidget(self); self.tabs.addTab(self.movies_panel, "Films"); self.build_movies_tab()
        self.series_panel = QWidget(self); self.tabs.addTab(self.series_panel, "Series"); self.build_series_tab()
        self.tabs.currentChanged.connect(self.on_main_tab_changed)

        self.build_fs_model(initial=True)
        self.statusBar().showMessage(self._root_status_message())

    def _ensure_tvdb(self):
        if self.tvdb_client is None:
            tvdb_key = self.cfg.get("tvdb_key", "").strip(); tvdb_pin = self.cfg.get("tvdb_pin")
            self.tvdb_client = TVDBClient(tvdb_key, tvdb_pin, requester=Requester(min_interval=0.4))

    def _init_meta_orchestrator(self):
        """Initialiseer de centrale MetadataOrchestrator (P1 metadata-laag)."""
        if not _METADATA_LAYER_AVAILABLE:
            log.warning("Metadata-laag niet beschikbaar; orchestrator uitgeschakeld.")
            return
        try:
            omdb_key = self.cfg.get("omdb_key", "").strip()
            tvdb_key = self.cfg.get("tvdb_key", "").strip()
            tvdb_pin = self.cfg.get("tvdb_pin")
            tmdb_key = (self.cfg.get("tmdb_api_key", "") or self.cfg.get("tmdb_key", "")).strip()
            log.debug("TMDb key aanwezig: %s", bool(tmdb_key))
            shared_requester = Requester(min_interval=0.5, max_retries=3)
            omdb_prov = OMDbProvider(
                api_key=omdb_key,
                requester=shared_requester,
                cache=MetaTTLCache(ttl=3600, negative_ttl=300),
            ) if omdb_key else None
            tvdb_prov = None
            if tvdb_key:
                self._ensure_tvdb()
                tvdb_prov = TVDBProvider(
                    tvdb_client=self.tvdb_client,
                    cache=MetaTTLCache(ttl=3600, negative_ttl=300),
                )
            tmdb_prov = TMDbProvider(
                api_key=tmdb_key,
                cache=MetaTTLCache(ttl=3600, negative_ttl=300),
            ) if tmdb_key else None
            self._meta_orchestrator = MetadataOrchestrator(
                tmdb_provider=tmdb_prov,
                omdb_provider=omdb_prov,
                tvdb_provider=tvdb_prov,
                cache=MetaTTLCache(ttl=3600, negative_ttl=300),
            )
            log.info(
                "MetadataOrchestrator geïnitialiseerd (tmdb=%s omdb=%s tvdb=%s)",
                bool(tmdb_prov),
                bool(omdb_prov),
                bool(tvdb_prov),
            )
        except Exception as exc:
            log.warning("Kon MetadataOrchestrator niet initialiseren: %s", exc)
            self._meta_orchestrator = None

    def _rebuild_meta_orchestrator(self):
        """Herbouw de orchestrator na een instellingenwijziging."""
        self._meta_orchestrator = None
        # Tvdb-client herstellen zodat _init_meta_orchestrator hem opnieuw aanmaakt
        self.tvdb_client = None
        self._init_meta_orchestrator()

    def _resolve_series_season_context(
        self,
        title: str,
        year: Optional[int],
        imdb_tt: Optional[str],
        season_num: int,
        season_type: str,
    ) -> Dict[str, Any]:
        diagnostics: List[str] = []
        if self._meta_orchestrator is not None:
            try:
                ctx = self._meta_orchestrator.resolve_series_season_context(
                    title=title or "",
                    season_number=season_num,
                    preferred_season_type=season_type or "official",
                    year_hint=year,
                    imdb_id=imdb_tt,
                ) or {}
                diagnostics.extend(ctx.get("diagnostics") or [])
                ctx["diagnostics"] = diagnostics
                return ctx
            except Exception as exc:
                diagnostics.append(f"orchestrator-error={exc}")

        self._ensure_tvdb()
        if self.tvdb_client is None:
            diagnostics.append("tvdb-client-unavailable")
            return {
                "series_meta": None,
                "tvdb_series_id": None,
                "tmdb_series_id": None,
                "tvdb_season_id": None,
                "season_type_used": None,
                "diagnostics": diagnostics,
            }
        tvdb_series_id = None
        if imdb_tt:
            tvdb_series_id = self.tvdb_client.search_series_by_imdb(imdb_tt)
            diagnostics.append(f"tvdb-series-via-imdb={tvdb_series_id}")
        if not tvdb_series_id:
            for variant in title_search_variants(title or ""):
                sid = self.tvdb_client.search_series_by_name(
                    variant,
                    year_hint=year,
                    imdb_id=imdb_tt,
                )
                diagnostics.append(f"tvdb-series-via-title:{variant}={sid}")
                if sid:
                    tvdb_series_id = sid
                    break

        season_type_chain: List[str] = []
        for st in [season_type, "official", "aired", "dvd", "absolute"]:
            slug = (st or "").strip().lower()
            if slug and slug not in season_type_chain:
                season_type_chain.append(slug)
        if not season_type_chain:
            season_type_chain = ["official", "aired", "dvd", "absolute"]

        tvdb_season_id = None
        season_type_used = None
        if tvdb_series_id:
            for st in season_type_chain:
                mapping_cache_key = (
                    (imdb_tt, st) if imdb_tt else (f"tvdb:{tvdb_series_id}", st)
                )
                mapping = self.tvdb_mapping_cache.get(mapping_cache_key)
                if not mapping:
                    mapping = self.tvdb_client.fetch_seasons_map(tvdb_series_id, season_type=st) or {}
                    self.tvdb_mapping_cache[mapping_cache_key] = mapping
                diagnostics.append(f"tvdb-seasons-map:type={st}:count={len(mapping)}")
                sid = mapping.get(season_num)
                if sid:
                    tvdb_season_id = sid
                    season_type_used = st
                    diagnostics.append(f"tvdb-season-found:type={st}:season={season_num}:id={sid}")
                    break
        if not tvdb_season_id:
            diagnostics.append(f"tvdb-season-missing:season={season_num}:preferred={season_type}")

        return {
            "series_meta": None,
            "tvdb_series_id": tvdb_series_id,
            "tmdb_series_id": None,
            "tvdb_season_id": tvdb_season_id,
            "season_type_used": season_type_used,
            "diagnostics": diagnostics,
        }

    @staticmethod
    def _episode_meta_to_legacy_payload(ep: Any) -> Dict[str, Any]:
        return {
            "title": getattr(ep, "title", None),
            "airdate": getattr(ep, "airdate", None),
            "tvdbs_id": getattr(ep, "tvdb_episode_id", None),
            "overview": getattr(ep, "overview", None),
            "runtime": getattr(ep, "runtime", None),
            "cast": getattr(ep, "cast", None),
            "directors": getattr(ep, "directors", None),
            "writers": getattr(ep, "writers", None),
            "genres": getattr(ep, "genres", None),
            "source": getattr(ep, "source", None),
        }

    def _fetch_episode_payloads_with_fallback(
        self,
        tvdbs_id: Optional[int],
        tmdb_series_id: Optional[int],
        season_num: int,
        season_type: str,
        log_prefix: str = "Episodes",
    ) -> Tuple[Optional[int], Dict[int, Dict]]:
        episodes_dict: Dict[int, Dict] = {}
        if tvdbs_id and self.tvdb_client is not None:
            season_info = self.tvdb_client.fetch_season_info(tvdbs_id)
            if not season_info:
                log.warning("TVDB season-info ontbreekt voor season-id=%s; doorgaand met fallback", tvdbs_id)
            else:
                s_no = season_info.get('season_number')
                if s_no is None or int(s_no) != int(season_num):
                    log.warning(
                        "TVDB seizoen mismatch id=%s expected=%s got=%s; doorgaand met fallback",
                        tvdbs_id, season_num, s_no,
                    )
                    tvdbs_id = None
        if tvdbs_id and self.tvdb_client is not None:
            episodes_dict = self.tvdb_client.search_episodes_by_season(tvdbs_id, expected_season_num=season_num) or {}
        if (
            not episodes_dict
            and self._meta_orchestrator is not None
            and (tvdbs_id is not None or tmdb_series_id is not None)
        ):
            try:
                merged = self._meta_orchestrator.lookup_episodes(
                    tvdb_season_id=tvdbs_id,
                    season_number=season_num,
                    tmdb_series_id=tmdb_series_id,
                ) or {}
                episodes_dict = {int(k): self._episode_meta_to_legacy_payload(v) for k, v in merged.items()}
            except Exception as exc:
                log.warning("%s fallback via orchestrator mislukt: %s", log_prefix, exc)
        elif not episodes_dict and tvdbs_id is None and tmdb_series_id is None:
            log.info(
                "Geen provider-id beschikbaar voor %s fallback (season=%s, type=%s)",
                log_prefix.lower(), season_num, season_type,
            )
        return tvdbs_id, episodes_dict

    def active_media_mode(self) -> str:
        return "series" if self.tabs.currentWidget() is self.series_panel else "movies"

    def active_library_root(self) -> str:
        legacy_root = (self.cfg.get("library_root") or "").strip()
        key = "series_root" if self.active_media_mode() == "series" else "movies_root"
        return (self.cfg.get(key) or legacy_root or str(Path.home())).strip()

    def _root_status_message(self) -> str:
        label = "Series" if self.active_media_mode() == "series" else "Films"
        return f"{label} root: {self.active_library_root()}"

    def _is_current_dir_within_active_root(self) -> bool:
        if not self.current_dir:
            return False
        try:
            self.current_dir.resolve().relative_to(Path(self.active_library_root()).resolve())
            return True
        except Exception:
            return False

    def build_fs_model(self, initial: bool = False):
        if self.fs_model and not initial:
            try:
                state = self.tree.header().saveState(); self.cfg.set("tree_header_state", bytes(state).hex())
            except Exception:
                pass
        model = QFileSystemModel(self); model.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot)
        self.fs_model = model; self.tree.setModel(self.fs_model)
        self.tree.setHeaderHidden(False)
        header = self.tree.header(); header.setStretchLastSection(True)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tree.setColumnWidth(0, 520)
        if self._tree_click_connected:
            try: self.tree.clicked.disconnect(self.on_tree_clicked)
            except Exception: pass
        self._tree_click_connected = False
        self.tree.clicked.connect(self.on_tree_clicked); self._tree_click_connected = True
        root_path = self.active_library_root()
        self.fs_model.setRootPath(root_path); self.tree.setRootIndex(self.fs_model.index(root_path))
        state_hex = self.cfg.get("tree_header_state")
        if state_hex:
            try:
                ba = QByteArray.fromHex(state_hex.encode("ascii")); self.tree.header().restoreState(ba)
            except Exception: pass
        if self.current_dir and self.current_dir.exists() and self._is_current_dir_within_active_root():
            idx = self.fs_model.index(str(self.current_dir))
            if idx.isValid(): self.tree.setCurrentIndex(idx)
        else:
            self.current_dir = None
            self.update_root_tab()
            self.update_seasons_tab_list(keep_selection=False)
            self.update_episodes_tab_list(keep_selection=False)
            self.update_nfo_tab_list(keep_selection=False)

    def build_movies_tab(self):
        self.build_root_editor(self.movies_panel, "movies", "Filmtitel (afgeleid uit huidige naam)")

    def build_series_tab(self):
        layout = QVBoxLayout(self.series_panel)
        btn_row = QHBoxLayout()
        self.btn_series_root = QPushButton("Serie"); self.btn_series_root.setCheckable(True)
        self.btn_series_seasons = QPushButton("Seizoenen"); self.btn_series_seasons.setCheckable(True)
        self.btn_series_episodes = QPushButton("Afleveringen"); self.btn_series_episodes.setCheckable(True)
        self.btn_series_nfo = QPushButton("NFO"); self.btn_series_nfo.setCheckable(True)
        self.series_view_buttons = {
            "root": self.btn_series_root,
            "seasons": self.btn_series_seasons,
            "episodes": self.btn_series_episodes,
            "nfo": self.btn_series_nfo,
        }
        for name, button in self.series_view_buttons.items():
            btn_row.addWidget(button)
            button.clicked.connect(lambda checked=False, view_name=name: self.set_series_view(view_name))
        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        self.series_stack = QStackedWidget(self.series_panel)
        self.series_root_panel = QWidget(self.series_stack)
        self.seasons_panel = QWidget(self.series_stack)
        self.episodes_panel = QWidget(self.series_stack)
        self.nfo_panel = QWidget(self.series_stack)
        self.series_stack.addWidget(self.series_root_panel)
        self.series_stack.addWidget(self.seasons_panel)
        self.series_stack.addWidget(self.episodes_panel)
        self.series_stack.addWidget(self.nfo_panel)
        layout.addWidget(self.series_stack)

        self.build_root_editor(self.series_root_panel, "series", "Serietitel (afgeleid uit huidige naam)")
        self.build_seasons_tab()
        self.build_episodes_tab()
        self.build_nfo_tab()
        self.set_series_view("root")

    def build_root_editor(self, panel: QWidget, mode: str, title_placeholder: str):
        layout = QVBoxLayout(panel)
        lbl_cur = QLabel("—"); lbl_status = QLabel("—")
        ed_title = QLineEdit(); ed_title.setPlaceholderText(title_placeholder)
        ed_year = QLineEdit(); ed_year.setPlaceholderText("Jaar (OMDb/TVMaze)")
        ed_imdb = QLineEdit(); ed_imdb.setPlaceholderText("IMDb ID (tt#######)")
        ed_proposal = QLineEdit(); ed_proposal.setPlaceholderText("Voorgestelde nieuwe naam")
        btn_lookup = QPushButton("Voorstel ophalen (OMDb + TVMaze)")
        btn_apply = QPushButton("Apply hernoemen"); btn_apply.setEnabled(False)
        btn_refresh_panel = QPushButton("Ververs bestandsinformatie (paneel + boom)")
        form = QFormLayout()
        form.addRow("Huidige naam", lbl_cur); form.addRow("Status", lbl_status)
        form.addRow("Titel", ed_title); form.addRow("Jaar", ed_year)
        form.addRow("IMDb ID", ed_imdb); form.addRow("Voorstel", ed_proposal)
        layout.addLayout(form); layout.addWidget(btn_lookup); layout.addWidget(btn_apply); layout.addWidget(btn_refresh_panel); layout.addStretch(1)
        btn_lookup.clicked.connect(self.lookup_meta_root_async)
        btn_apply.clicked.connect(self.apply_rename_root)
        btn_refresh_panel.clicked.connect(self.refresh_library)
        self.root_editors[mode] = {
            "lbl_cur": lbl_cur,
            "lbl_status": lbl_status,
            "ed_title": ed_title,
            "ed_year": ed_year,
            "ed_imdb": ed_imdb,
            "ed_proposal": ed_proposal,
            "btn_lookup": btn_lookup,
            "btn_apply": btn_apply,
            "btn_refresh": btn_refresh_panel,
        }

    def active_root_editor(self) -> Dict[str, QWidget]:
        return self.root_editors[self.active_media_mode()]

    def set_series_view(self, view_name: str):
        mapping = {
            "root": self.series_root_panel,
            "seasons": self.seasons_panel,
            "episodes": self.episodes_panel,
            "nfo": self.nfo_panel,
        }
        self.series_stack.setCurrentWidget(mapping[view_name])
        for name, button in self.series_view_buttons.items():
            button.setChecked(name == view_name)

    def update_root_tab(self):
        for mode, widgets in self.root_editors.items():
            if not self.current_dir:
                widgets["lbl_cur"].setText("—")
                widgets["lbl_status"].setText("—")
                widgets["lbl_cur"].setStyleSheet("")
                widgets["lbl_status"].setStyleSheet("")
                widgets["ed_title"].setText("")
                widgets["ed_year"].setText("")
                widgets["ed_imdb"].setText("")
                widgets["ed_proposal"].setText("")
                widgets["btn_apply"].setEnabled(False)
                continue
            cur = self.current_dir.name
            widgets["lbl_cur"].setText(cur)
            if mode == "movies":
                movie_info = inspect_movie_collection_root(self.current_dir, self.cfg)
                if movie_info["is_collection"]:
                    is_complete = movie_info["is_up_to_date"]
                    status = "✅ collectie compleet" if is_complete else "❌ collectie-hoofdmap verouderd"
                    widgets["ed_title"].setText(movie_info["title"])
                    proposal = "" if is_complete else (movie_info["expected_name"] or "")
                    widgets["ed_proposal"].setText(proposal)
                    widgets["btn_apply"].setEnabled(bool(proposal))
                    style = "color: #0a6b0a; font-weight: 600;" if is_complete else "color: #9f0000; font-weight: 600;"
                    widgets["lbl_cur"].setStyleSheet(style)
                    widgets["lbl_status"].setStyleSheet(style)
                else:
                    is_complete = movie_dir_is_complete(cur, cfg=self.cfg)
                    status = "✅ compleet" if is_complete else "⚠️ incompleet"
                    widgets["ed_title"].setText(canonical_movie_title(cur))
                    widgets["ed_proposal"].setText("")
                    widgets["btn_apply"].setEnabled(False)
                    style = "color: #0a6b0a; font-weight: 600;" if is_complete else "color: #8a6d00; font-weight: 600;"
                    widgets["lbl_cur"].setStyleSheet(style)
                    widgets["lbl_status"].setStyleSheet(style)
            else:
                is_complete = root_is_complete(cur, cfg=self.cfg)
                status = "✅ compleet" if is_complete else "⚠️ incompleet"
                widgets["lbl_cur"].setStyleSheet("")
                widgets["lbl_status"].setStyleSheet("")
                widgets["ed_title"].setText(canonical_series_title(cur))
                widgets["ed_proposal"].setText("")
                widgets["btn_apply"].setEnabled(False)
            widgets["lbl_status"].setText(status)
            widgets["ed_year"].setText("")
            widgets["ed_imdb"].setText("")

    @Slot(str)
    def _on_progress(self, msg: str):
        if self._progress: self._progress.setLabelText(msg)

    @Slot(str)
    def _on_omdb_failed(self, message: str): ErrorHandler.show_error(self, "Lookup", f"Zoeken mislukt: {message}")

    @Slot(dict)
    def _on_omdb_finished(self, payload: dict):
        widgets = self.active_root_editor()
        title = self._last_lookup_title
        candidates = payload.get("candidates") or []
        year_hint = payload.get("year_hint")
        media_type = payload.get("media_type") or self._last_lookup_media_type or "series"
        if not candidates:
            ErrorHandler.show_warning(self, "Lookup", f"Geen OMDb kandidaten voor: {title}"); return
        if len(candidates) == 1:
            chosen = candidates[0]
        else:
            dlg = CandidateSelectDialog(candidates, prefer_year=year_hint, parent=self)
            if dlg.exec(): chosen = dlg.selected
            else: return
        if not chosen or not chosen.get("imdb_id"):
            ErrorHandler.show_warning(self, "Lookup", "Geen geldige keuze (IMDb-ID ontbreekt)."); return
        official_title = chosen.get("title") or title
        year_val = chosen.get("year") or year_hint
        imdb_id = chosen["imdb_id"]

        # P1 – Orchestrator verrijking en confidence logging
        if self._meta_orchestrator is not None:
            try:
                if media_type == "movie":
                    meta = self._meta_orchestrator.lookup_movie(official_title, year_hint=year_val, imdb_id=imdb_id)
                    if meta and meta.title:
                        official_title = meta.title or official_title
                        year_val = meta.year or year_val
                        if meta.imdb_id:
                            imdb_id = meta.imdb_id
                        log.info(
                            "Orchestrator film confidence=%d missing=%s conflicts=%d",
                            meta.confidence,
                            meta.missing_fields,
                            len(meta.conflicts),
                        )
                else:
                    meta = self._meta_orchestrator.lookup_series(
                        official_title, year_hint=year_val, imdb_id=imdb_id
                    )
                    if meta and meta.title:
                        official_title = meta.title or official_title
                        year_val = meta.year or year_val
                        if meta.imdb_id:
                            imdb_id = meta.imdb_id
                        log.info(
                            "Orchestrator serie confidence=%d tvdb_id=%s missing=%s conflicts=%d",
                            meta.confidence,
                            meta.tvdb_series_id,
                            meta.missing_fields,
                            len(meta.conflicts),
                        )
            except Exception as exc:
                log.warning("Orchestrator verrijking mislukt (niet fataal): %s", exc)

        widgets["ed_title"].setText(official_title)
        if year_val is None:
            widgets["ed_year"].setText("")
        else:
            widgets["ed_year"].setText(str(year_val))
        widgets["ed_imdb"].setText(imdb_id)
        if media_type == "movie" and self.current_dir:
            movie_info = inspect_movie_collection_root(self.current_dir, self.cfg, title_override=official_title)
            proposal = movie_info["expected_name"] if movie_info["is_collection"] else build_movie_dir_name(official_title, year_val)
        else:
            proposal = build_root_target_name(official_title, year_val, imdb_id)
        widgets["ed_proposal"].setText(proposal); widgets["btn_apply"].setEnabled(bool(proposal))

    def _cleanup_omdb_worker(self):
        if self._progress:
            self._progress.hide(); self._progress.deleteLater(); self._progress = None
        if self._omdb_worker:
            try: self._omdb_worker.deleteLater()
            except Exception: pass
            self._omdb_worker = None
        if self._omdb_thread:
            self._omdb_thread.quit(); self._omdb_thread.wait(); self._omdb_thread.deleteLater(); self._omdb_thread = None
        for widgets in self.root_editors.values():
            widgets["btn_lookup"].setEnabled(True)

    def lookup_meta_root_async(self):
        widgets = self.active_root_editor()
        if not self.current_dir:
            ErrorHandler.show_info(self, "Info", "Selecteer eerst een map in de boom."); return
        if not (self.omdb_client and self.omdb_client.api_key):
            ErrorHandler.show_warning(self, "OMDb", "Vul je OMDb API Key in via Instellingen…"); return
        if self.active_media_mode() == "movies":
            title = widgets["ed_title"].text().strip() or canonical_movie_title(self.current_dir.name)
            media_type = "movie"
        else:
            title = widgets["ed_title"].text().strip() or canonical_series_title(self.current_dir.name)
            media_type = "series"
        self._last_lookup_title = title
        self._last_lookup_media_type = media_type
        self._progress = QProgressDialog("Bezig met ophalen…", "Annuleren", 0, 0, self)
        self._progress.setWindowTitle("Zoeken naar metadata"); self._progress.setWindowModality(Qt.ApplicationModal)
        self._progress.setMinimumDuration(0); self._progress.show(); widgets["btn_lookup"].setEnabled(False)
        self._omdb_thread = QThread(self); self._omdb_worker = OMDbLookupWorker(self.omdb_client, title, media_type=media_type)
        self._omdb_worker.moveToThread(self._omdb_thread); self._omdb_thread.started.connect(self._omdb_worker.run)
        self._omdb_worker.progress.connect(self._on_progress, Qt.QueuedConnection)
        self._progress.canceled.connect(self._omdb_worker.cancel)
        self._progress.canceled.connect(self._cleanup_omdb_worker, Qt.QueuedConnection)
        self._omdb_worker.failed.connect(self._on_omdb_failed, Qt.QueuedConnection)
        self._omdb_worker.finished.connect(self._on_omdb_finished, Qt.QueuedConnection)
        self._omdb_worker.finished.connect(self._cleanup_omdb_worker, Qt.QueuedConnection)
        self._omdb_worker.failed.connect(self._cleanup_omdb_worker, Qt.QueuedConnection)
        self._omdb_thread.start()

    def apply_rename_root(self):
        widgets = self.active_root_editor()
        if not self.current_dir: return
        parent = self.current_dir.parent; cur = self.current_dir.name
        new_name = widgets["ed_proposal"].text().strip()
        if not new_name:
            ErrorHandler.show_info(self, "Info", "Geen voorstel om toe te passen."); return
        try:
            target = unique_safe_target_dir(parent, new_name, current=self.current_dir)
            if target.resolve() != self.current_dir.resolve():
                safe_rename(self.current_dir, target)
            if self._last_lookup_media_type == "movie":
                movie_file = select_primary_movie_file(target, self.cfg)
                imdb_id = widgets["ed_imdb"].text().strip().lower()
                if movie_file and is_valid_imdb_id(imdb_id):
                    year_val: Optional[int] = None
                    try:
                        year_val = int(widgets["ed_year"].text().strip()) if widgets["ed_year"].text().strip() else None
                    except Exception:
                        year_val = None
                    new_movie_name = build_movie_filename(widgets["ed_title"].text().strip() or target.name, year_val, imdb_id, movie_file.suffix)
                    movie_target = unique_safe_target_dir(movie_file.parent, new_movie_name, current=movie_file)
                    if movie_target.resolve() != movie_file.resolve():
                        safe_rename(movie_file, movie_target)
            ErrorHandler.show_info(self, "Succes", f"Hernoemd:\n{cur}\n→\n{target.name}")
            self.current_dir = target; self.refresh_library(); self.update_root_tab(); self.update_seasons_tab_list(keep_selection=False); self.update_episodes_tab_list(keep_selection=False); self.update_nfo_tab_list(keep_selection=False)
        except PermissionError as e:
            win_msg = ""
            try:
                we = getattr(e, 'winerror', None)
                if we is not None:
                    win_msg = f"\nWinError: {we}"
            except Exception:
                pass
            hint = (
                "Hernoemen is geblokkeerd omdat een onderliggende map of bestand in gebruik is (bijv. geopend in Verkenner of een mediaplayer).\n"
                "Sluit alle vensters/processen die deze map/bestanden gebruiken en probeer opnieuw."
            )
            ErrorHandler.show_error(self, "Toegang geweigerd", hint + win_msg, details=str(e))
        except FileExistsError as e:
            ErrorHandler.show_error(self, "Doel bestaat al", "Een map met deze naam bestaat al.", details=str(e))
        except ValueError as e:
            ErrorHandler.show_error(self, "Ongeldige doelnaam", "Path escape of ongeldige naam gedetecteerd.", details=str(e))
        except Exception as e:
            ErrorHandler.show_error(self, "Onverwachte fout", f"Hernoeming mislukt: {new_name}", details=str(e))

    # Seasons tab
    def build_seasons_tab(self):
        layout = QVBoxLayout(self.seasons_panel)
        info_box = QGroupBox("Geselecteerde serie (root)")
        info_form = QFormLayout(); self.sea_lbl_root = QLabel("—"); self.sea_lbl_status = QLabel("—"); self.sea_lbl_imdb = QLabel("—"); self.sea_lbl_year = QLabel("—")
        info_form.addRow("Rootnaam", self.sea_lbl_root); info_form.addRow("Status", self.sea_lbl_status)
        info_form.addRow("IMDb-ID", self.sea_lbl_imdb); info_form.addRow("Jaar", self.sea_lbl_year); info_box.setLayout(info_form)
        ctrl_row = QHBoxLayout(); self.cmb_season_type = QComboBox(); self.cmb_season_type.addItems(["official", "dvd", "absolute"])
        self.cmb_season_type.setCurrentText(self.cfg.get("season_order", "official"))
        self.btn_sea_refresh = QPushButton("Ververs seizoenenlijst")
        self.btn_check_sel = QPushButton("Hernoemen")
        self.btn_spot_check = QPushButton("Spot-check (geselecteerde)")
        ctrl_row.addWidget(QLabel("Season order:")); ctrl_row.addWidget(self.cmb_season_type); ctrl_row.addStretch(1)
        ctrl_row.addWidget(self.btn_sea_refresh); ctrl_row.addWidget(self.btn_check_sel); ctrl_row.addWidget(self.btn_spot_check)
        self.tbl_seasons = QTableWidget(self); self.tbl_seasons.setColumnCount(4)
        self.tbl_seasons.setHorizontalHeaderLabels(["Submap", "Seizoen#", "TVDBS-ID", "Volledig pad"])
        self.tbl_seasons.setSelectionBehavior(QAbstractItemView.SelectRows); self.tbl_seasons.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.tbl_seasons.horizontalHeader(); header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents); header.setSectionResizeMode(2, QHeaderView.ResizeToContents); header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.tbl_seasons.setColumnHidden(2, True); self.tbl_seasons.setColumnHidden(3, True)
        layout.addWidget(info_box); layout.addLayout(ctrl_row); layout.addWidget(self.tbl_seasons)
        self.btn_sea_refresh.clicked.connect(lambda: self.update_seasons_tab_list(keep_selection=False))
        self.btn_check_sel.clicked.connect(self.check_selected_season_dialog)
        self.btn_spot_check.clicked.connect(self.spot_check_selected_season)
        self.set_seasons_actions_enabled(False)

    def set_seasons_actions_enabled(self, enabled: bool):
        self.cmb_season_type.setEnabled(True)
        self.btn_sea_refresh.setEnabled(True)
        self.btn_check_sel.setEnabled(enabled)
        self.btn_spot_check.setEnabled(enabled)

    def update_seasons_tab_list(self, keep_selection: bool):
        self.tbl_seasons.setRowCount(0)
        if not self.current_dir:
            self.sea_lbl_root.setText("—"); self.sea_lbl_status.setText("—"); self.sea_lbl_imdb.setText("—"); self.sea_lbl_year.setText("—")
            self.set_seasons_actions_enabled(False); return
        root_name = self.current_dir.name; self.sea_lbl_root.setText(root_name)
        ok = root_is_complete(root_name, cfg=self.cfg)
        self.sea_lbl_status.setText("✅ compleet" if ok else "⚠️ incompleet")
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        self.sea_lbl_imdb.setText(imdb_tt or "—"); self.sea_lbl_year.setText(str(year) if year else "—")
        subs: List[Path] = []
        try:
            for p in sorted(self.current_dir.iterdir()):
                if p.is_dir(): subs.append(p)
        except Exception: subs = []
        self.tbl_seasons.setRowCount(len(subs))
        for i, sub in enumerate(subs):
            season_num = detect_season_number(sub.name)
            it0 = QTableWidgetItem(sub.name)
            it1 = QTableWidgetItem("" if season_num is None else str(season_num))
            it2 = QTableWidgetItem("")
            it3 = QTableWidgetItem(str(sub))
            self.tbl_seasons.setItem(i, 0, it0); self.tbl_seasons.setItem(i, 1, it1); self.tbl_seasons.setItem(i, 2, it2); self.tbl_seasons.setItem(i, 3, it3)
        self.set_seasons_actions_enabled(ok)

    def _get_selected_season_row(self) -> int:
        return self.tbl_seasons.currentRow()

    def check_selected_season_dialog(self):
        row = self._get_selected_season_row()
        if row < 0:
            ErrorHandler.show_info(self, "Info", "Kies eerst een seizoensmap in de lijst."); return
        root_name = self.current_dir.name if self.current_dir else ""
        if not root_is_complete(root_name, cfg=self.cfg):
            ErrorHandler.show_warning(self, "Root niet compleet", "Hernoemen van seizoenen is pas mogelijk nadat de root correct is."); return
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        if not (title and year and imdb_tt and imdb_tag):
            ErrorHandler.show_warning(self, "Ontbrekende metadata", "Kan titel/jaar/IMDb niet uit rootnaam halen."); return
        tvdb_key = self.cfg.get("tvdb_key", "").strip()
        if not tvdb_key:
            ErrorHandler.show_warning(self, "TVDB", "Vul je TVDB API Key in via Instellingen…"); return
        self._ensure_tvdb()
        if self.tvdb_client is None:
            ErrorHandler.show_warning(self, "TVDB", "TVDB-client kon niet worden geïnitialiseerd."); return
        season_name = self.tbl_seasons.item(row, 0).text(); season_num_txt = self.tbl_seasons.item(row, 1).text()
        full_path = Path(self.tbl_seasons.item(row, 3).text())
        try: season_num = int(season_num_txt)
        except Exception:
            ErrorHandler.show_warning(self, "Geen seizoennummer", f"Herken geen geldig seizoennummer in: {season_name}"); return
        season_type = self.cmb_season_type.currentText().strip().lower()
        ctx = self._resolve_series_season_context(
            title=title or "",
            year=year,
            imdb_tt=imdb_tt,
            season_num=season_num,
            season_type=season_type,
        )
        tvdbs_id = ctx.get("tvdb_season_id")
        if not tvdbs_id:
            diags = ctx.get("diagnostics") or []
            msg = (
                f"Geen TVDB season-id voor seizoen {season_num} "
                f"(gevraagd: {season_type}).\n\nDiagnose:\n- " + "\n- ".join(diags[-6:])
            )
            ErrorHandler.show_warning(self, "TVDB", msg); return
        stamp = _format_stamp(self.cfg)
        proposal = build_season_target_name(title=title, year=year, imdb_tt=imdb_tt, tvdbs_id=tvdbs_id, season_num=season_num, stamp=stamp)
        self.tbl_seasons.item(row, 2).setText(str(tvdbs_id))
        dlg = SeasonPlanDialog(root_name=root_name, title=title, year=year, imdb_tt=imdb_tt,
                               season_name=season_name, season_num=season_num, season_type=season_type,
                               tvdbs_id=tvdbs_id, proposal=proposal, full_path=full_path, parent=self)
        if dlg.exec():
            if dlg.result_apply:
                self.refresh_library(); self.update_seasons_tab_list(keep_selection=False); self.tabs.setCurrentWidget(self.seasons_panel)

    def spot_check_selected_season(self):
        row = self._get_selected_season_row()
        if row < 0:
            ErrorHandler.show_info(self, "Info", "Kies eerst een seizoensmap in de lijst."); return
        root_name = self.current_dir.name if self.current_dir else ""
        if not root_is_complete(root_name, cfg=self.cfg):
            ErrorHandler.show_warning(self, "Root niet compleet", "Spot-check vereist complete rootmetadata."); return
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        if not imdb_tt:
            ErrorHandler.show_warning(self, "IMDb-ID ontbreekt", "De rootnaam bevat geen geldige IMDb-ID."); return
        season_num_txt = self.tbl_seasons.item(row, 1).text()
        try: season_num = int(season_num_txt)
        except Exception:
            ErrorHandler.show_warning(self, "Geen seizoennummer", "Selectie bevat geen herkenbaar seizoennummer."); return
        tvdb_key = self.cfg.get("tvdb_key", "").strip()
        if not tvdb_key:
            ErrorHandler.show_warning(self, "TVDB", "Vul je TVDB API Key in via Instellingen…"); return
        self._ensure_tvdb()
        if self.tvdb_client is None:
            ErrorHandler.show_warning(self, "TVDB", "TVDB-client kon niet worden geïnitialiseerd."); return
        season_type = self.cmb_season_type.currentText().strip().lower()
        ctx = self._resolve_series_season_context(
            title=title or "",
            year=year,
            imdb_tt=imdb_tt,
            season_num=season_num,
            season_type=season_type,
        )
        tvdbs_id = ctx.get("tvdb_season_id")
        info = self.tvdb_client.fetch_season_info(tvdbs_id) if tvdbs_id else None
        if not info:
            series_meta = ctx.get("series_meta")
            fallback_title = (
                getattr(series_meta, "title", None)
                if series_meta is not None else None
            )
            fallback_year = (
                getattr(series_meta, "year", None)
                if series_meta is not None else None
            )
            info = {
                "series_title": fallback_title or title,
                "year": fallback_year or year,
                "season_number": season_num,
            }
        disp_title = info.get('series_title') or title or "—"
        disp_year = info.get('year') or year or "—"
        disp_season = info.get('season_number') or season_num
        reply_text = f"{disp_title} Season {disp_season:02d} ({disp_year})"
        ErrorHandler.show_info(self, "Spot-check resultaat", reply_text)

    # Episodes tab
    def build_episodes_tab(self):
        layout = QVBoxLayout(self.episodes_panel)
        info_box = QGroupBox("Geselecteerde serie (root)")
        info_form = QFormLayout(); self.ep_lbl_root = QLabel("—"); self.ep_lbl_status = QLabel("—"); self.ep_lbl_imdb = QLabel("—"); self.ep_lbl_year = QLabel("—")
        info_form.addRow("Rootnaam", self.ep_lbl_root); info_form.addRow("Status", self.ep_lbl_status)
        info_form.addRow("IMDb-ID", self.ep_lbl_imdb); info_form.addRow("Jaar", self.ep_lbl_year); info_box.setLayout(info_form)
        ctrl_row = QHBoxLayout(); self.ep_cmb_season_type = QComboBox(); self.ep_cmb_season_type.addItems(["official", "dvd", "absolute"])
        self.ep_cmb_season_type.setCurrentText(self.cfg.get("season_order", "official"))
        self.btn_ep_detect = QPushButton("Detecteer afleveringen (stap 0)")
        self.btn_ep_refresh = QPushButton("Ververs seizoenenlijst")
        ctrl_row.addWidget(QLabel("Season order:")); ctrl_row.addWidget(self.ep_cmb_season_type); ctrl_row.addStretch(1)
        ctrl_row.addWidget(self.btn_ep_refresh); ctrl_row.addWidget(self.btn_ep_detect)
        self.ep_tbl_seasons = QTableWidget(self); self.ep_tbl_seasons.setColumnCount(4)
        self.ep_tbl_seasons.setHorizontalHeaderLabels(["Submap", "Seizoen#", "TVDBS-ID", "Volledig pad"])
        self.ep_tbl_seasons.setSelectionBehavior(QAbstractItemView.SelectRows); self.ep_tbl_seasons.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.ep_tbl_seasons.horizontalHeader(); header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents); header.setSectionResizeMode(2, QHeaderView.ResizeToContents); header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.ep_tbl_seasons.setColumnHidden(2, True); self.ep_tbl_seasons.setColumnHidden(3, True)
        layout.addWidget(info_box); layout.addLayout(ctrl_row); layout.addWidget(self.ep_tbl_seasons)
        self.btn_ep_refresh.clicked.connect(lambda: self.update_episodes_tab_list(keep_selection=False))
        self.btn_ep_detect.clicked.connect(self.open_episodes_detect_dialog)
        self.set_episodes_actions_enabled(False)

    def set_episodes_actions_enabled(self, enabled: bool):
        self.ep_cmb_season_type.setEnabled(True)
        self.btn_ep_refresh.setEnabled(True)
        self.btn_ep_detect.setEnabled(enabled)

    def update_episodes_tab_list(self, keep_selection: bool):
        self.ep_tbl_seasons.setRowCount(0)
        if not self.current_dir:
            self.ep_lbl_root.setText("—"); self.ep_lbl_status.setText("—"); self.ep_lbl_imdb.setText("—"); self.ep_lbl_year.setText("—")
            self.set_episodes_actions_enabled(False); return
        root_name = self.current_dir.name; self.ep_lbl_root.setText(root_name)
        ok = root_is_complete(root_name, cfg=self.cfg)
        self.ep_lbl_status.setText("✅ compleet" if ok else "⚠️ incompleet")
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        self.ep_lbl_imdb.setText(imdb_tt or "—"); self.ep_lbl_year.setText(str(year) if year else "—")
        subs: List[Path] = []
        try:
            for p in sorted(self.current_dir.iterdir()):
                if p.is_dir(): subs.append(p)
        except Exception: subs = []
        self.ep_tbl_seasons.setRowCount(len(subs))
        for i, sub in enumerate(subs):
            season_num = detect_season_number(sub.name)
            it0 = QTableWidgetItem(sub.name)
            it1 = QTableWidgetItem("" if season_num is None else str(season_num))
            it2 = QTableWidgetItem("")
            it3 = QTableWidgetItem(str(sub))
            self.ep_tbl_seasons.setItem(i, 0, it0); self.ep_tbl_seasons.setItem(i, 1, it1); self.ep_tbl_seasons.setItem(i, 2, it2); self.ep_tbl_seasons.setItem(i, 3, it3)
        self.set_episodes_actions_enabled(ok)

    def _get_selected_ep_season_row(self) -> int:
        return self.ep_tbl_seasons.currentRow()

    def open_episodes_detect_dialog(self):
        row = self._get_selected_ep_season_row()
        if row < 0:
            ErrorHandler.show_info(self, "Info", "Kies eerst een seizoensmap in de lijst."); return
        root_name = self.current_dir.name if self.current_dir else ""
        if not root_is_complete(root_name, cfg=self.cfg):
            ErrorHandler.show_warning(self, "Root niet compleet", "Deze functie vereist complete rootmetadata."); return
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        season_name = self.ep_tbl_seasons.item(row, 0).text()
        season_path = Path(self.ep_tbl_seasons.item(row, 3).text())
        try: season_num = int(self.ep_tbl_seasons.item(row, 1).text()) if self.ep_tbl_seasons.item(row, 1).text() else None
        except Exception: season_num = None
        if season_num is None:
            ErrorHandler.show_warning(self, "Geen seizoennummer", f"Selectie heeft geen geldig seizoennummer."); return
        tvdb_key = self.cfg.get("tvdb_key", "").strip()
        if not tvdb_key:
            ErrorHandler.show_warning(self, "TVDB", "Vul je TVDB API Key in via Instellingen…"); return
        self._ensure_tvdb()
        if self.tvdb_client is None:
            ErrorHandler.show_warning(self, "TVDB", "TVDB-client kon niet worden geïnitialiseerd."); return
        season_type = self.ep_cmb_season_type.currentText().strip().lower()
        ctx = self._resolve_series_season_context(
            title=title or "",
            year=year,
            imdb_tt=imdb_tt,
            season_num=season_num,
            season_type=season_type,
        )
        tvdbs_id = ctx.get("tvdb_season_id")
        tmdb_series_id = ctx.get("tmdb_series_id")
        tvdbs_id, episodes_dict = self._fetch_episode_payloads_with_fallback(
            tvdbs_id=tvdbs_id,
            tmdb_series_id=tmdb_series_id,
            season_num=season_num,
            season_type=season_type,
            log_prefix="Episodes",
        )
        items, diags = detect_episodes_in_season_dir(season_path, season_fallback=season_num, cfg=self.cfg)
        if not items:
            msg = "Geen afleveringen herkend in deze map.\n\nDiagnose:" + ("\n- " + "\n- ".join(diags) if diags else "\n- (geen details)")
            ErrorHandler.show_warning(self, "Detectie — geen resultaten", msg); return
        dlg = EpisodesDetectDialog(root_name=root_name, title=title, year=year or 0, imdb_tt=imdb_tt or "",
                                   season_name=season_name, season_num=season_num, season_type=season_type,
                                   tvdbs_id=tvdbs_id, episodes_dict=episodes_dict, parse_items=items, parent=self)
        dlg.exec()

    # NFO tab (integration: select episodes and generate .nfo into cwd)
    def build_nfo_tab(self):
        layout = QVBoxLayout(self.nfo_panel)
        info_box = QGroupBox("Geselecteerde serie (root)")
        info_form = QFormLayout(); self.nfo_lbl_root = QLabel("—"); self.nfo_lbl_status = QLabel("—"); self.nfo_lbl_imdb = QLabel("—"); self.nfo_lbl_year = QLabel("—")
        info_form.addRow("Rootnaam", self.nfo_lbl_root); info_form.addRow("Status", self.nfo_lbl_status)
        info_form.addRow("IMDb-ID", self.nfo_lbl_imdb); info_form.addRow("Jaar", self.nfo_lbl_year); info_box.setLayout(info_form)
        ctrl_row = QHBoxLayout(); self.nfo_cmb_season_type = QComboBox(); self.nfo_cmb_season_type.addItems(["official", "dvd", "absolute"])
        self.nfo_cmb_season_type.setCurrentText(self.cfg.get("season_order", "official"))
        self.btn_nfo_refresh = QPushButton("Ververs seizoenenlijst")
        self.btn_nfo_select = QPushButton("Selecteer afleveringen")
        # Nieuwe acties: direct schrijven naar huidige map
        self.btn_nfo_tvshow = QPushButton("Genereer tvshow.nfo")
        self.btn_nfo_season = QPushButton("Genereer season.nfo")
        self.btn_nfo_episodes = QPushButton("Genereer episode-nfo’s")
        ctrl_row.addWidget(QLabel("Season order:")); ctrl_row.addWidget(self.nfo_cmb_season_type); ctrl_row.addStretch(1)
        ctrl_row.addWidget(self.btn_nfo_refresh); ctrl_row.addWidget(self.btn_nfo_select)
        ctrl_row.addWidget(self.btn_nfo_tvshow); ctrl_row.addWidget(self.btn_nfo_season); ctrl_row.addWidget(self.btn_nfo_episodes)
        self.nfo_tbl_seasons = QTableWidget(self); self.nfo_tbl_seasons.setColumnCount(4)
        self.nfo_tbl_seasons.setHorizontalHeaderLabels(["Submap", "Seizoen#", "TVDBS-ID", "Volledig pad"])
        self.nfo_tbl_seasons.setSelectionBehavior(QAbstractItemView.SelectRows); self.nfo_tbl_seasons.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.nfo_tbl_seasons.horizontalHeader(); header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents); header.setSectionResizeMode(2, QHeaderView.ResizeToContents); header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.nfo_tbl_seasons.setColumnHidden(2, True); self.nfo_tbl_seasons.setColumnHidden(3, True)
        layout.addWidget(info_box); layout.addLayout(ctrl_row); layout.addWidget(self.nfo_tbl_seasons)
        self.btn_nfo_refresh.clicked.connect(lambda: self.update_nfo_tab_list(keep_selection=False))
        self.btn_nfo_select.clicked.connect(self.open_nfo_select_dialog)
        # Veilige koppeling: alleen verbinden als handler bestaat
        _f = getattr(self, 'on_generate_tvshow_nfo_to_cwd', None)
        if callable(_f):
            self.btn_nfo_tvshow.clicked.connect(_f)
        else:
            self.btn_nfo_tvshow.setEnabled(False); self.btn_nfo_tvshow.setToolTip('Handler ontbreekt')
        _f = getattr(self, 'on_generate_season_nfo_to_cwd', None)
        if callable(_f):
            self.btn_nfo_season.clicked.connect(_f)
        else:
            self.btn_nfo_season.setEnabled(False); self.btn_nfo_season.setToolTip('Handler ontbreekt')
        _f = getattr(self, 'on_generate_episode_nfos_to_cwd', None)
        if callable(_f):
            self.btn_nfo_episodes.clicked.connect(_f)
        else:
            self.btn_nfo_episodes.setEnabled(False); self.btn_nfo_episodes.setToolTip('Handler ontbreekt')
        
        self.set_nfo_actions_enabled(False)

    def set_nfo_actions_enabled(self, enabled: bool):
        # Basis knoppen
        self.nfo_cmb_season_type.setEnabled(True)
        self.btn_nfo_refresh.setEnabled(True)
        self.btn_nfo_select.setEnabled(enabled)
        # Nieuwe directe acties
        try:
            root_ok = bool(self.current_dir) and root_is_complete(self.current_dir.name, cfg=self.cfg)
        except Exception:
            root_ok = False
        if hasattr(self, 'btn_nfo_tvshow'):
            self.btn_nfo_tvshow.setEnabled(root_ok)
        if hasattr(self, 'btn_nfo_season'):
            self.btn_nfo_season.setEnabled(enabled)
        if hasattr(self, 'btn_nfo_episodes'):
            self.btn_nfo_episodes.setEnabled(enabled)

    def update_nfo_tab_list(self, keep_selection: bool):
        self.nfo_tbl_seasons.setRowCount(0)
        if not self.current_dir:
            self.nfo_lbl_root.setText("—"); self.nfo_lbl_status.setText("—"); self.nfo_lbl_imdb.setText("—"); self.nfo_lbl_year.setText("—")
            self.set_nfo_actions_enabled(False); return
        root_name = self.current_dir.name; self.nfo_lbl_root.setText(root_name)
        ok = root_is_complete(root_name, cfg=self.cfg)
        self.nfo_lbl_status.setText("✅ compleet" if ok else "⚠️ incompleet")
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        self.nfo_lbl_imdb.setText(imdb_tt or "—"); self.nfo_lbl_year.setText(str(year) if year else "—")
        subs: List[Path] = []
        try:
            for p in sorted(self.current_dir.iterdir()):
                if p.is_dir(): subs.append(p)
        except Exception: subs = []
        self.nfo_tbl_seasons.setRowCount(len(subs))
        for i, sub in enumerate(subs):
            season_num = detect_season_number(sub.name)
            it0 = QTableWidgetItem(sub.name)
            it1 = QTableWidgetItem("" if season_num is None else str(season_num))
            it2 = QTableWidgetItem("")
            it3 = QTableWidgetItem(str(sub))
            self.nfo_tbl_seasons.setItem(i, 0, it0); self.nfo_tbl_seasons.setItem(i, 1, it1); self.nfo_tbl_seasons.setItem(i, 2, it2); self.nfo_tbl_seasons.setItem(i, 3, it3)
        self.set_nfo_actions_enabled(ok)

    def _get_selected_nfo_season_row(self) -> int:
        return self.nfo_tbl_seasons.currentRow()

    def open_nfo_select_dialog(self):
        row = self._get_selected_nfo_season_row()
        if row < 0:
            ErrorHandler.show_info(self, "Info", "Kies eerst een seizoensmap in de lijst."); return
        root_name = self.current_dir.name if self.current_dir else ""
        if not root_is_complete(root_name, cfg=self.cfg):
            ErrorHandler.show_warning(self, "Root niet compleet", "Deze functie vereist complete rootmetadata."); return
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        season_num_txt = self.nfo_tbl_seasons.item(row, 1).text()
        season_name = self.nfo_tbl_seasons.item(row, 0).text()
        season_path = Path(self.nfo_tbl_seasons.item(row, 3).text())
        try: season_num = int(season_num_txt) if season_num_txt else None
        except Exception: season_num = None
        if season_num is None:
            ErrorHandler.show_warning(self, "Geen seizoennummer", f"Selectie heeft geen geldig seizoennummer."); return
        tvdb_key = self.cfg.get("tvdb_key", "").strip()
        if not tvdb_key:
            ErrorHandler.show_warning(self, "TVDB", "Vul je TVDB API Key in via Instellingen…"); return
        self._ensure_tvdb()
        if self.tvdb_client is None:
            ErrorHandler.show_warning(self, "TVDB", "TVDB-client kon niet worden geïnitialiseerd."); return
        season_type = self.nfo_cmb_season_type.currentText().strip().lower()
        ctx = self._resolve_series_season_context(
            title=title or "",
            year=year,
            imdb_tt=imdb_tt,
            season_num=season_num,
            season_type=season_type,
        )
        tvdbs_id = ctx.get("tvdb_season_id")
        tmdb_series_id = ctx.get("tmdb_series_id")
        tvdbs_id, episodes_dict = self._fetch_episode_payloads_with_fallback(
            tvdbs_id=tvdbs_id,
            tmdb_series_id=tmdb_series_id,
            season_num=season_num,
            season_type=season_type,
            log_prefix="NFO episodes",
        )
        items, diags = detect_episodes_in_season_dir(season_path, season_fallback=season_num, cfg=self.cfg)
        if not items:
            msg = "Geen afleveringen herkend in deze map.\n\nDiagnose:" + ("\n- " + "\n- ".join(diags) if diags else "\n- (geen details)")
            ErrorHandler.show_warning(self, "Detectie — geen resultaten", msg); return
        dlg = NfoSelectDialog(root_name=root_name, title=title, year=year or 0, imdb_tt=imdb_tt or "",
                              season_name=season_name, season_num=season_num, season_type=season_type,
                              tvdbs_id=tvdbs_id, episodes_dict=episodes_dict, parse_items=items, parent=self)
        if not dlg.exec():
            return
        sel = dlg.selected_items or []
        if not sel:
            ErrorHandler.show_info(self, "Geen selectie", "Er zijn geen afleveringen geselecteerd."); return

        # For each selected item, assemble metadata and write .nfo into current working directory
        try:
            output_dir = os.getcwd() or "."
        except Exception:
            output_dir = "."

        omdb_key = self.cfg.get("omdb_key", "") or ""
        successes = []; failures = []
        for it in sel:
            try:
                # Build parsed dict with best-effort fields
                parsed: Dict[str, Optional[str]] = {
                    "raw": it.source_text,
                    "show": title or None,
                    "season": str(self.nfo_tbl_seasons.item(row,1).text()) if self.nfo_tbl_seasons.item(row,1).text() else None,
                    "episode": None,
                    "ep_title": it.title_hint or None,
                    "year": str(self.nfo_lbl_year.text()) if self.nfo_lbl_year.text() and self.nfo_lbl_year.text() != "—" else None,
                    "imdb": self.nfo_lbl_imdb.text() if (self.nfo_lbl_imdb.text() and self.nfo_lbl_imdb.text() != "—") else None
                }
                # determine episode number
                ep_num = None
                if it.episodes:
                    ep_num = int(it.episodes[0])
                else:
                    # try fuzzy match against episodes_dict
                    if episodes_dict:
                        fuzz = fuzzy_match_episode_by_title(it.title_hint or "", episodes_dict, cutoff=0.65)
                        ep_num = int(fuzz) if fuzz else None
                if ep_num:
                    parsed["episode"] = str(ep_num)

                # Prefer episode title from TVDB if available
                tvdb_episode_id = None
                ep_meta = None
                try:
                    if ep_num and episodes_dict and int(ep_num) in episodes_dict:
                        ep_meta = episodes_dict.get(int(ep_num)) or {}
                        if not parsed.get("ep_title"):
                            parsed["ep_title"] = ep_meta.get('title') or parsed.get("ep_title")
                        if ep_meta.get('airdate') and not parsed.get("year"):
                            parsed["year"] = str(ep_meta.get("airdate"))[:4]
                        tvdb_episode_id = ep_meta.get("tvdbs_id")
                except Exception:
                    pass

                # Fetch IMDB JSON-LD (if we have an imdb id). Note: series imdb in root may not be episode imdb.
                imdb_json = None
                if parsed.get("imdb") and isinstance(parsed.get("imdb"), str) and is_valid_imdb_id(parsed.get("imdb")):
                    imdb_json = fetch_imdb_jsonld(parsed["imdb"])
                # Fetch OMDb episode info: prefer using series imdb + season+episode if available
                omdb_json = None
                if omdb_key:
                    if parsed.get("imdb") and parsed.get("season") and parsed.get("episode"):
                        try:
                            series_imdb_for_omdb = parsed.get("imdb")
                            omdb_json = omdb_get_episode_by_series_imdb(series_imdb_for_omdb, int(parsed["season"]), int(parsed["episode"]), omdb_key)
                        except Exception:
                            omdb_json = None
                    if omdb_json is None:
                        if parsed.get("ep_title"):
                            omdb_json = omdb_get_by_title(parsed.get("ep_title"), parsed.get("year"), omdb_key)
                        if not omdb_json and parsed.get("show"):
                            omdb_json = omdb_get_by_title(parsed.get("show"), parsed.get("year"), omdb_key)

                # Derive final merged data
                filled = derive_episode_data(parsed, imdb_json, omdb_json)

                # Build NFO document
                doc = build_episode_nfo(filled, imdb_json, omdb_json)

                # Enrich with TVDB meta, OMDb and IMDb
                enrich_nfo_doc_with_meta(doc, ep_meta, omdb_json, imdb_json)

                # Determine filename
                series_imdb_for_fname = filled.get("series_imdb") or filled.get("imdb")
                fname = make_full_filename(filled, series_imdb_for_fname, tvdb_episode_id)
                out_path = os.path.join(output_dir, fname)

                # Write (no dry-run for UI; always write)
                write_nfo(doc, out_path, dry_run=False)
                successes.append(out_path)
            except Exception as e:
                log.exception("Failed to generate NFO for %s", it.path)
                failures.append((str(it.path), str(e)))

        # Show result summary
        msg_lines = []
        msg_lines.append(f"Aantal NFO's weggeschreven: {len(successes)}")
        if successes:
            msg_lines.append("Voorbeelden:")
            for p in successes[:10]:
                msg_lines.append(f"- {p}")
        if failures:
            msg_lines.append("")
            msg_lines.append(f"Fouten: {len(failures)}")
            for fpath, err in failures[:10]:
                msg_lines.append(f"- {fpath}: {err}")
        ErrorHandler.show_info(self, "NFO resultaat", "\n".join(msg_lines))

    # Settings etc.
    def open_settings(self):
        dlg = SettingsDialog(self.cfg, self)
        if dlg.exec():
            self.omdb_client = OMDbClientMeta(self.cfg.get("omdb_key", ""), requester=Requester(min_interval=0.6), cache=OMDbCache())
            self.tvdb_client = None
            self._rebuild_meta_orchestrator()
            self.build_fs_model(initial=False)
            self.statusBar().showMessage(self._root_status_message())
            self.update_root_tab()
            self.update_seasons_tab_list(keep_selection=False)
            self.update_episodes_tab_list(keep_selection=False)
            self.update_nfo_tab_list(keep_selection=False)

    def refresh_library(self):
        self.build_fs_model(initial=False)
        idx = self.tree.currentIndex()
        if idx and idx.isValid(): self.on_tree_clicked(idx)
        self.update_seasons_tab_list(keep_selection=False)
        self.update_episodes_tab_list(keep_selection=False)
        self.update_nfo_tab_list(keep_selection=False)
        self.statusBar().showMessage(f"{'Series' if self.active_media_mode() == 'series' else 'Films'} library ververst")

    def on_main_tab_changed(self, _index: int):
        self.build_fs_model(initial=False)
        self.update_root_tab()
        self.update_seasons_tab_list(keep_selection=False)
        self.update_episodes_tab_list(keep_selection=False)
        self.update_nfo_tab_list(keep_selection=False)
        self.statusBar().showMessage(self._root_status_message())

    def on_tree_clicked(self, idx):
        p = Path(self.fs_model.filePath(idx))
        if not p.is_dir(): return
        self.current_dir = p
        self.update_root_tab()
        self.update_seasons_tab_list(keep_selection=False)
        self.update_episodes_tab_list(keep_selection=False)
        self.update_nfo_tab_list(keep_selection=False)


    def _ensure_cwd(self):
        try:
            d = os.getcwd()
            return d if d else "."
        except Exception:
            return "."

    def _get_selected_nfo_season_row(self) -> int:
        try:
            return self.nfo_tbl_seasons.currentRow()
        except Exception:
            return -1

    def on_generate_tvshow_nfo_to_cwd(self):
        """Genereer een tvshow.nfo met basisvelden en (optioneel) OMDb-plot/genres. Schrijft naar CWD."""
        if not self.current_dir:
            ErrorHandler.show_info(self, "Info", "Selecteer eerst een serieroot in de boom."); return
        root_name = self.current_dir.name
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        if not title:
            ErrorHandler.show_warning(self, "Ontbrekende titel", "Kan serietitel niet afleiden uit de rootnaam."); return
        # Document
        doc = minidom.Document()
        root = doc.createElement("tvshow"); doc.appendChild(root)
        xml_add_text(doc, root, "title", title)
        if year: xml_add_text(doc, root, "year", str(year))
        if imdb_tt:
            uid = doc.createElement("uniqueid"); uid.appendChild(doc.createTextNode(imdb_tt))
            uid.setAttribute("type", "imdb"); uid.setAttribute("default", "true"); root.appendChild(uid)
        # OMDb optioneel
        try:
            omdb_key = self.cfg.get("omdb_key", "") or ""
            omdb_json = omdb_get_by_title(title, str(year) if year else None, omdb_key) if omdb_key else None
            if omdb_json:
                g = omdb_json.get("Genre")
                if g:
                    for gg in [s.strip() for s in str(g).split(',') if s.strip()]:
                        xml_add_text(doc, root, "genre", gg)
                p = omdb_json.get("Plot") or omdb_json.get("plot")
                if p:
                    xml_add_text(doc, root, "plot", p)
        except Exception:
            pass
        base = f"{title} ({year})" if year else title
        if imdb_tt:
            base += f" - {{imdb-{imdb_tt}}}"
        fname = sanitize_for_filename(base + " - tvshow.nfo")
        out_path = os.path.join(self._ensure_cwd(), fname)
        write_nfo(doc, out_path, dry_run=False)
        ErrorHandler.show_info(self, "NFO resultaat", f"tvshow.nfo geschreven: {out_path}")

    def on_generate_season_nfo_to_cwd(self):
        row = self._get_selected_nfo_season_row()
        if row < 0:
            ErrorHandler.show_info(self, "Info", "Kies eerst een seizoensmap in de lijst."); return
        root_name = self.current_dir.name if self.current_dir else ""
        if not root_is_complete(root_name, cfg=self.cfg):
            ErrorHandler.show_warning(self, "Root niet compleet", "Vul eerst titel/jaar/IMDb in de rootnaam."); return
        title, year, imdb_tt, imdb_tag = parse_root_meta(root_name, cfg=self.cfg)
        season_num_txt = self.nfo_tbl_seasons.item(row, 1).text() if self.nfo_tbl_seasons.item(row,1) else ""
        try:
            season_num = int(season_num_txt) if season_num_txt else None
        except Exception:
            season_num = None
        if season_num is None:
            ErrorHandler.show_warning(self, "Geen seizoennummer", "Selectie heeft geen geldig seizoennummer."); return
        # TVDB season id
        tvdb_key = self.cfg.get("tvdb_key", "").strip()
        if tvdb_key:
            self._ensure_tvdb()
            season_type = self.nfo_cmb_season_type.currentText().strip().lower()
            series_id = self.tvdb_client.search_series_by_imdb(imdb_tt) if imdb_tt else None
            mapping_key = (imdb_tt, season_type)
            mapping = self.tvdb_mapping_cache.get(mapping_key) if hasattr(self, 'tvdb_mapping_cache') else None
            if not mapping and series_id:
                mapping = self.tvdb_client.fetch_seasons_map(series_id, season_type=season_type) or {}
                self.tvdb_mapping_cache[mapping_key] = mapping
            tvdbs_id = (mapping or {}).get(season_num)
        else:
            tvdbs_id = None
        doc = minidom.Document(); root = doc.createElement("season"); doc.appendChild(root)
        xml_add_text(doc, root, "showtitle", title)
        xml_add_text(doc, root, "season", str(season_num))
        if year: xml_add_text(doc, root, "year", str(year))
        if imdb_tt:
            uid = doc.createElement("uniqueid"); uid.appendChild(doc.createTextNode(imdb_tt))
            uid.setAttribute("type", "imdb"); uid.setAttribute("default", "false"); root.appendChild(uid)
        if tvdbs_id:
            uid2 = doc.createElement("uniqueid"); uid2.appendChild(doc.createTextNode(str(tvdbs_id)))
            uid2.setAttribute("type", "tvdb"); uid2.setAttribute("default", "true"); root.appendChild(uid2)
        base = f"{title} Season {season_num:02d} ({year})" if year else f"{title} Season {season_num:02d}"
        if imdb_tt:
            base += f" - {{imdb-{imdb_tt}}}"
        if tvdbs_id:
            base += f" - {{tvdbs-{tvdbs_id}}}"
        fname = sanitize_for_filename(base + " - season.nfo")
        out_path = os.path.join(self._ensure_cwd(), fname)
        write_nfo(doc, out_path, dry_run=False)
        ErrorHandler.show_info(self, "NFO resultaat", f"season.nfo geschreven: {out_path}")

    def on_generate_episode_nfos_to_cwd(self):
        return self.open_nfo_select_dialog()


class SettingsDialog(QDialog):
    def __init__(self, cfg: ConfigManager, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Instellingen")
        self.cfg = cfg
        form = QFormLayout()
        self.omdb = QLineEdit(self.cfg.get("omdb_key", ""))
        self.tvdb = QLineEdit(self.cfg.get("tvdb_key", ""))
        self.pin = QLineEdit("" if self.cfg.get("tvdb_pin") is None else str(self.cfg.get("tvdb_pin")))
        self.movies_root = QLineEdit(self.cfg.get("movies_root", self.cfg.get("library_root", "")))
        self.series_root = QLineEdit(self.cfg.get("series_root", self.cfg.get("library_root", "")))
        self.order = QLineEdit(self.cfg.get("season_order", "official"))
        self.specs = QLineEdit(self.cfg.get("specials_mode", "auto"))
        self.dtfmt = QLineEdit(self.cfg.get("date_format", "yyyy-mm-dd"))
        self.min_year = QLineEdit(str(self.cfg.get("min_series_year", 1920)))
        self.scan_sub = QLineEdit(str(self.cfg.get("scan_subdirs_one_level", True)))
        self.exts = QLineEdit(self.cfg.get("video_exts", ConfigManager.DEFAULTS["video_exts"]))
        self.tmdb_api_key = QLineEdit(self.cfg.get("tmdb_api_key", ""))
        self.tmdb_read_token = QLineEdit(self.cfg.get("tmdb_read_token", ""))
        form.addRow("OMDb API Key", self.omdb); form.addRow("TVDB API Key", self.tvdb); form.addRow("TVDB PIN (optioneel)", self.pin)
        form.addRow("TMDb API Key (v3)", self.tmdb_api_key)
        form.addRow("TMDb Read Token (v4)", self.tmdb_read_token)
        form.addRow("Films root (UNC toegestaan)", self.movies_root)
        form.addRow("Series root (UNC toegestaan)", self.series_root)
        form.addRow("Season order (official/dvd/absolute)", self.order)
        form.addRow("Specials mode (auto/tvmaze/season0)", self.specs)
        form.addRow("Datumformat (yyyy-mm-dd/yyyymmdd)", self.dtfmt)
        form.addRow("Ondergrens jaar (min_series_year)", self.min_year)
        form.addRow("Scan submappen (1 niveau)", self.scan_sub)
        form.addRow("Video-extensies (comma)", self.exts)
        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.save); btns.rejected.connect(self.reject)
        layout = QVBoxLayout(self); layout.addLayout(form); layout.addWidget(btns)
    def save(self):
        movies_root = self.movies_root.text().strip()
        series_root = self.series_root.text().strip()
        if movies_root and not is_valid_library_root(movies_root):
            ErrorHandler.show_warning(self, "Ongeldig pad", f"Films root bestaat niet: {movies_root}"); return
        if series_root and not is_valid_library_root(series_root):
            ErrorHandler.show_warning(self, "Ongeldig pad", f"Series root bestaat niet: {series_root}"); return
        self.cfg.set("omdb_key", self.omdb.text().strip())
        self.cfg.set("tvdb_key", self.tvdb.text().strip())
        self.cfg.set("tvdb_pin", self.pin.text().strip() or None)
        self.cfg.set("tmdb_api_key", self.tmdb_api_key.text().strip())
        self.cfg.set("tmdb_read_token", self.tmdb_read_token.text().strip())
        self.cfg.set("movies_root", movies_root)
        self.cfg.set("series_root", series_root)
        self.cfg.set("library_root", series_root or self.cfg.get("library_root", "") or movies_root)
        self.cfg.set("season_order", self.order.text().strip() or "official")
        self.cfg.set("specials_mode", self.specs.text().strip() or "auto")
        self.cfg.set("date_format", self.dtfmt.text().strip() or "yyyy-mm-dd")
        try:
            my = int(self.min_year.text().strip())
        except Exception:
            my = 1920
        self.cfg.set("min_series_year", my)
        scan_val = self.scan_sub.text().strip().lower()
        self.cfg.set("scan_subdirs_one_level", scan_val in ("1","true","yes","y","on"))
        self.cfg.set("video_exts", self.exts.text().strip() or ConfigManager.DEFAULTS["video_exts"])
        self.accept()

def is_valid_library_root(path_str: str) -> bool:
    if not path_str:
        return False
    try:
        p = Path(path_str).resolve(); return p.exists() and p.is_dir()
    except Exception:
        return False

class OMDbLookupWorker(QObject):
    progress = Signal(str); finished = Signal(dict); failed = Signal(str)
    def __init__(self, omdb_client: OMDbClientMeta, title: str, year_hint: Optional[int] = None, media_type: str = "series"):
        super().__init__()
        self.omdb_client = omdb_client
        self.title = title
        self.year_hint_in = year_hint
        self.media_type = media_type
        self._cancel = False
    @Slot()
    def run(self):
        try:
            self.progress.emit("OMDb zoekopdracht uitvoeren…")
            if self._cancel: return
            candidates = self.omdb_client.search(self.title, media_type=self.media_type) or []
            self.progress.emit("OMDb exact ophalen…")
            if self._cancel: return
            exact = self.omdb_client.fetch_meta_exact(self.title, year_hint=self.year_hint_in, media_type=self.media_type)
            if exact and exact.get("imdb_id") and all(c.get("imdb_id") != exact["imdb_id"] for c in candidates):
                candidates.insert(0, exact)
            self.finished.emit({"candidates": candidates, "year_hint": self.year_hint_in, "media_type": self.media_type})
        except Exception as e:
            self.failed.emit(str(e))
    def cancel(self):
        self._cancel = True

class SeasonPlanDialog(QDialog):
    def __init__(self, root_name: str, title: str, year: int, imdb_tt: str,
                 season_name: str, season_num: int, season_type: str,
                 tvdbs_id: int, proposal: str, full_path: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Seizoen — Controle & toepassen")
        self.resize(800, 520)
        self.proposal = proposal
        self.full_path = full_path
        self.result_apply = False
        self.equal_name = (self.full_path.name == self.proposal)
        grp_root = QGroupBox("Bovenliggende seriemap (root)")
        form_root = QFormLayout(); form_root.addRow("Rootnaam", QLabel(root_name))
        form_root.addRow("Titel", QLabel(title)); form_root.addRow("Jaar", QLabel(str(year)))
        form_root.addRow("IMDb-ID", QLabel(imdb_tt)); grp_root.setLayout(form_root)
        grp_season = QGroupBox("Geselecteerde seizoensmap")
        form_season = QFormLayout(); form_season.addRow("Huidige naam", QLabel(season_name))
        form_season.addRow("Seizoensnummer", QLabel(str(season_num)))
        form_season.addRow("Season order", QLabel(season_type)); form_season.addRow("TVDBS-ID", QLabel(str(tvdbs_id)))
        grp_season.setLayout(form_season)
        grp_prop = QGroupBox("Voorgestelde nieuwe naam")
        vbox_prop = QVBoxLayout(); self.txt_prop = QTextEdit(); self.txt_prop.setReadOnly(True); self.txt_prop.setPlainText(proposal)
        if self.equal_name:
            self.txt_prop.setStyleSheet("QTextEdit { background-color: #eaffea; color: #0a6b0a; font-weight: 600; border: 1px solid #0a6b0a; }")
            equal_hint = QLabel("✓ Voorgestelde naam is gelijk aan de huidige. Bij toepassen wordt automatisch een unieke suffix toegevoegd (bijv. '__1').")
            equal_hint.setStyleSheet("color: #0a6b0a;"); equal_hint.setWordWrap(True)
            vbox_prop.addWidget(equal_hint)
        vbox_prop.addWidget(self.txt_prop); grp_prop.setLayout(vbox_prop)
        btns = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel, self)
        btns.button(QDialogButtonBox.Apply).clicked.connect(self.on_apply)
        btns.button(QDialogButtonBox.Cancel).clicked.connect(self.reject)
        lay = QVBoxLayout(self); lay.addWidget(grp_root); lay.addWidget(grp_season); lay.addWidget(grp_prop); lay.addWidget(btns)

    def on_apply(self):
        try:
            target = unique_safe_target_dir(self.full_path.parent, self.proposal)
            safe_rename(self.full_path, target)
            ErrorHandler.show_info(self, "Succes", f"Hernoemd:\n{self.full_path.name}\n→\n{target.name}")
            self.result_apply = True; self.accept()
        except PermissionError as e:
            win_msg = ""
            try:
                we = getattr(e, 'winerror', None)
                if we is not None:
                    win_msg = f"\nWinError: {we}"
            except Exception:
                pass
            hint = (
                "Hernoemen is geblokkeerd omdat een onderliggende map of bestand in gebruik is (bijv. geopend in Verkenner of een mediaplayer).\n"
                "Sluit alle vensters/processen die deze map/bestanden gebruiken en probeer opnieuw."
            )
            ErrorHandler.show_error(self, "Toegang geweigerd", hint + win_msg, details=str(e)); self.result_apply = False
        except FileExistsError as e:
            ErrorHandler.show_error(self, "Doel bestaat al", "Een map met deze naam bestaat al.", details=str(e)); self.result_apply = False
        except Exception as e:
            ErrorHandler.show_error(self, "Onverwachte fout", f"Hernoeming mislukt: {self.proposal}", details=str(e)); self.result_apply = False

# ---------------------------------------------------------------
# Kandidaten-dialoog (OMDb)
# ---------------------------------------------------------------
class CandidateSelectDialog(QDialog):
    def __init__(self, candidates: List[Dict], prefer_year: Optional[int] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Kies serie (OMDb)"); self.resize(600, 360)
        self.selected: Optional[Dict] = None
        tbl = QTableWidget(self); tbl.setColumnCount(3)
        tbl.setHorizontalHeaderLabels(["Titel", "Jaar", "IMDb-ID"])
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows); tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        def sort_key(it: Dict):
            prio = -1 if (prefer_year and it.get("year") == prefer_year) else 0
            return (prio, (it.get("title") or "").lower(), it.get("year") or 0)
        candidates = sorted(candidates, key=sort_key)
        tbl.setRowCount(len(candidates))
        for i, it in enumerate(candidates):
            t = QTableWidgetItem(it.get("title") or ""); y = QTableWidgetItem("" if it.get("year") is None else str(it.get("year")))
            imdb = QTableWidgetItem(it.get("imdb_id") or "")
            tbl.setItem(i, 0, t); tbl.setItem(i, 1, y); tbl.setItem(i, 2, imdb)
        header = tbl.horizontalHeader(); header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents); header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        btns.accepted.connect(self.accept); btns.rejected.connect(self.reject)
        def on_double_click(_):
            row = tbl.currentRow()
            if 0 <= row < len(candidates): self.selected = candidates[row]; self.accept()
        tbl.itemDoubleClicked.connect(on_double_click)
        lay = QVBoxLayout(self); lay.addWidget(tbl); lay.addWidget(btns)
        if candidates: tbl.selectRow(0)
        def finalize():
            if self.selected is None:
                row = tbl.currentRow()
                if 0 <= row < len(candidates): self.selected = candidates[row]
        self.accepted.connect(finalize)

# ---------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------
def main():
    logging.basicConfig(level=logging.INFO)
    app = QApplication(sys.argv)
    cfg = ConfigManager()
    w = SeriesToolsWindow(cfg)
    w.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()

# ===== tvshow.nfo & season.nfo builders (nieuw) =====

def build_tvshow_nfo_from_series(series_title: str, series_year: Optional[int],
                                 imdb_tt: Optional[str], tvdb_series_id: Optional[int],
                                 omdb_series_json: Optional[Dict[str, Any]],
                                 named_seasons: Optional[Dict[int, str]] = None) -> minidom.Document:
    doc = minidom.Document()
    root = doc.createElement("tvshow")
    doc.appendChild(root)
    xml_add_text(doc, root, "title", series_title)
    if omdb_series_json and omdb_series_json.get("Plot"):
        xml_add_text(doc, root, "plot", str(omdb_series_json.get("Plot")))
    if omdb_series_json and omdb_series_json.get("Genre"):
        for g in [x.strip() for x in str(omdb_series_json.get("Genre")).split(',') if x.strip()]:
            xml_add_text(doc, root, "genre", g)
    if omdb_series_json and omdb_series_json.get("imdbRating"):
        ratings_el = doc.createElement("ratings")
        rating_el = doc.createElement("rating")
        rating_el.setAttribute("name", "imdb")
        rating_el.setAttribute("max", "10")
        rating_el.setAttribute("default", "true")
        xml_add_text(doc, rating_el, "value", str(omdb_series_json.get("imdbRating")))
        if omdb_series_json.get("imdbVotes"):
            from re import sub as _sub
            xml_add_text(doc, rating_el, "votes", _sub(r"[^0-9]", "", str(omdb_series_json.get("imdbVotes"))))
        ratings_el.appendChild(rating_el)
        root.appendChild(ratings_el)
    # uniqueids (1 default)
    default = "imdb" if imdb_tt else ("tvdb" if tvdb_series_id else None)
    if imdb_tt:
        uid = doc.createElement("uniqueid")
        uid.appendChild(doc.createTextNode(imdb_tt))
        uid.setAttribute("type", "imdb")
        uid.setAttribute("default", "true" if default == "imdb" else "false")
        root.appendChild(uid)
    if tvdb_series_id:
        uid = doc.createElement("uniqueid")
        uid.appendChild(doc.createTextNode(str(tvdb_series_id)))
        uid.setAttribute("type", "tvdb")
        uid.setAttribute("default", "true" if default == "tvdb" else "false")
        root.appendChild(uid)
    if named_seasons:
        for snum, sname in sorted(named_seasons.items(), key=lambda kv: kv[0]):
            el = doc.createElement("namedseason")
            el.setAttribute("number", str(snum))
            el.appendChild(doc.createTextNode(sname))
            root.appendChild(el)
    return doc


def build_season_nfo_from_tvdb(season_number: int, tvdb_season_id: Optional[int],
                               season_title: Optional[str], season_plot: Optional[str],
                               series_imdb: Optional[str] = None) -> minidom.Document:
    doc = minidom.Document()
    root = doc.createElement("season")
    doc.appendChild(root)
    xml_add_text(doc, root, "title", season_title or f"Season {season_number:02d}")
    if season_plot:
        xml_add_text(doc, root, "plot", season_plot)
    if tvdb_season_id:
        uid = doc.createElement("uniqueid")
        uid.appendChild(doc.createTextNode(str(tvdb_season_id)))
        uid.setAttribute("type", "tvdb")
        uid.setAttribute("default", "true")
        root.appendChild(uid)
    if series_imdb:
        uid = doc.createElement("uniqueid")
        uid.appendChild(doc.createTextNode(series_imdb))
        uid.setAttribute("type", "imdb")
        uid.setAttribute("default", "false")
        root.appendChild(uid)
    return doc


def tvshow_nfo_filename(series_title: str, series_year: Optional[int], imdb_tt: Optional[str], tvdb_series_id: Optional[int]) -> str:
    def _san(s: str) -> str:
        return re.sub(r'[\\/:*?"<>\n]', '_', s).strip()
    show = _san(series_title or "Unknown Show")
    yr = f" ({series_year})" if series_year else ""
    imdbf = f"imdb-{imdb_tt}" if imdb_tt else "imdb-unknown"
    tvdbf = f"tvdb-{tvdb_series_id}" if tvdb_series_id else "tvdb-unknown"
    return f"{show}{yr} - {{{{{imdbf}}}}} - {{{{{tvdbf}}}}} - tvshow.nfo"


def season_nfo_filename(series_title: str, series_year: Optional[int], season_number: int,
                        tvdb_season_id: Optional[int], season_title: Optional[str]) -> str:
    def _san(s: str) -> str:
        return re.sub(r'[\\/:*?"<>\n]', '_', s).strip()
    show = _san(series_title or "Unknown Show")
    yr = f" ({series_year})" if series_year else ""
    sname = _san(season_title or f"Season {season_number:02d}")
    tvdbs = f"tvdbs-{tvdb_season_id}" if tvdb_season_id else "tvdbs-unknown"
    return f"{show}{yr} - S{season_number:02d} - {sname} - {{{{{tvdbs}}}}} - season.nfo"


def _selftest_compile_only():
    import py_compile, sys
    try:
        py_compile.compile(__file__, doraise=True)
        print("[SELFTEST] OK")
        return 0
    except Exception as e:
        print("[SELFTEST] FAIL:", e)
        return 1

if __name__ == "__main__":
    import sys as _sys
    if "--selftest" in _sys.argv:
        _sys.exit(_selftest_compile_only())
    else:
        try:
            main()
        except NameError:
            from PySide6.QtWidgets import QApplication
            app = QApplication(_sys.argv)
            cfg = ConfigManager()
            w = SeriesToolsWindow(cfg)
            w.show()
            _sys.exit(app.exec())