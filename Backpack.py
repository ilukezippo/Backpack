"""
Backpack – Game & App Backup
Find, back up, restore and cloud-sync PC game saves and app data.

Save locations come from the Ludusavi manifest (built from PCGamingWiki and
hosted on GitHub), with a live PCGamingWiki lookup as a fallback.
Needs only the Python standard library, plus py7zr for 7z backups
(without it, backups are saved as ZIP).
"""

import os
import re
import io
import sys
import json
import glob
import fnmatch
import tempfile
import stat
import queue
import shutil
import zipfile
import struct
import zlib
import threading
import datetime
import subprocess
import traceback
import webbrowser
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from tkinter import filedialog as _filedialog, messagebox as _messagebox, simpledialog as _simpledialog

# -----------------------------------------------------------------------------
# App metadata
# -----------------------------------------------------------------------------
APP_NAME = "Backpack"
APP_TAGLINE = "Game & App Backup"
APP_VERSION = "v1.5"
APP_TITLE = f"{APP_NAME} – {APP_TAGLINE}"
DATE_APP = "2026/12/05"

GITHUB_REPO_URL = "https://github.com/ilukezippo/Backpack"
GITHUB_RELEASES_PAGE = GITHUB_REPO_URL + "/releases"
GITHUB_ISSUES_PAGE = GITHUB_REPO_URL + "/issues"
GITHUB_API_LATEST = "https://api.github.com/repos/ilukezippo/Backpack/releases/latest"
DONATE_PAGE = "https://buymeacoffee.com/ilukezippo"
WEBSITE_URL = "https://ilukezippo.github.io/"

PCGW_API = "https://www.pcgamingwiki.com/w/api.php"
MANIFEST_URL = "https://raw.githubusercontent.com/mtkennerly/ludusavi-manifest/master/data/manifest.yaml"
MANIFEST_MAX_AGE_DAYS = 7
INDEX_FORMAT = 2   # 2: adds cloud-save stores ("c") and Steam app id ("s")

# A real User-Agent. Requests with Python's default "Python-urllib/x.y"
# are commonly rejected (HTTP 403), which is what broke the suggestions.
USER_AGENT = f"Backpack-Backup/{APP_VERSION.lstrip('v')} (+{GITHUB_REPO_URL})"

IS_WINDOWS = os.name == "nt"

# -----------------------------------------------------------------------------
# Language (English / Arabic) and layout direction
# -----------------------------------------------------------------------------
LANG = "en"
RTL = False
LEFT, RIGHT, W, E, JUST = "left", "right", "w", "e", "left"
AR = {}   # English text -> Arabic, filled in at the end of this file


def set_language(lang):
    global LANG, RTL, LEFT, RIGHT, W, E, JUST
    LANG = "ar" if lang == "ar" else "en"
    RTL = LANG == "ar"
    LEFT, RIGHT = ("right", "left") if RTL else ("left", "right")
    W, E = ("e", "w") if RTL else ("w", "e")
    JUST = "right" if RTL else "left"


def T(text, **kw):
    """Translate an English UI string (a template when keyword values are given)."""
    if text is None:
        return text
    if LANG == "ar":
        text = AR.get(text, text)
    return text.format(**kw) if kw else text


class _Wrapped:
    """messagebox / filedialog / simpledialog with translated titles and messages."""

    def __init__(self, mod):
        self._mod = mod

    def __getattr__(self, name):
        fn = getattr(self._mod, name)

        def call(*args, **kw):
            args = [T(a) if isinstance(a, str) else a for a in args]
            for k in ("title", "message", "prompt"):
                if isinstance(kw.get(k), str):
                    kw[k] = T(kw[k])
            return fn(*args, **kw)
        return call


messagebox = _Wrapped(_messagebox)
filedialog = _Wrapped(_filedialog)
simpledialog = _Wrapped(_simpledialog)
SCALE = 1.0   # UI scale for high-DPI screens, set when the window is created


def px(n):
    return int(round(n * SCALE))


# -----------------------------------------------------------------------------
# Data folder + settings
# -----------------------------------------------------------------------------
def _data_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "Backpack")
    old = os.path.join(base, "PC Savegame Manager")   # name before v1.3
    if not os.path.isdir(d) and os.path.isdir(old):
        try:
            shutil.copytree(old, d)
        except Exception:
            pass
    os.makedirs(d, exist_ok=True)
    return d


DATA_DIR = _data_dir()
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
INDEX_FILE = os.path.join(DATA_DIR, "games_index.json")
LEGACY_CACHE_FILE = os.path.join(os.path.expanduser("~"), ".pc_savegame_manager_cache.json")
DEFAULT_BACKUP_DIR = os.path.join(os.path.expanduser("~"), "GameSaveBackups")


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json_atomic(path, data, indent=None):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)


class Settings:
    """Small JSON settings store. Migrates the v1.x cache file once."""

    def __init__(self):
        self.data = _read_json(SETTINGS_FILE, None)
        if self.data is None:
            self.data = {}
            legacy = _read_json(LEGACY_CACHE_FILE, {})
            if isinstance(legacy, dict):
                if legacy.get("last_backup_dir"):
                    self.data["backup_dir"] = legacy["last_backup_dir"]
                pcgw = {k: v for k, v in legacy.items()
                        if isinstance(v, dict) and v.get("hints")}
                if pcgw:
                    self.data["pcgw_cache"] = pcgw
            self.save()

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.save()

    def save(self):
        try:
            _write_json_atomic(SETTINGS_FILE, self.data, indent=2)
        except Exception:
            pass


# -----------------------------------------------------------------------------
# HTTP
# -----------------------------------------------------------------------------
def http_get(url, timeout=15, headers=None):
    h = {"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    return urllib.request.urlopen(req, timeout=timeout)


def http_get_json(url, timeout=15):
    with http_get(url, timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def describe_net_error(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code} {e.reason}"
    if isinstance(e, urllib.error.URLError):
        return f"network error ({e.reason})"
    return str(e) or e.__class__.__name__


# -----------------------------------------------------------------------------
# Ludusavi manifest -> compact game index
# -----------------------------------------------------------------------------
def _split_yaml_key(s):
    """Split 'key: value' / '"quoted key": value' -> (key, value or '')."""
    if s.startswith('"'):
        i, n = 1, len(s)
        while i < n:
            c = s[i]
            if c == "\\":
                i += 2
                continue
            if c == '"':
                break
            i += 1
        raw = s[: i + 1]
        try:
            key = json.loads(raw)
        except Exception:
            key = raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        rest = s[i + 1:]
        if rest.startswith(":"):
            rest = rest[1:]
        return key, rest.strip()
    if s.startswith("'"):
        i, n = 1, len(s)
        while i < n:
            if s[i] == "'":
                if i + 1 < n and s[i + 1] == "'":
                    i += 2
                    continue
                break
            i += 1
        key = s[1:i].replace("''", "'")
        rest = s[i + 1:]
        if rest.startswith(":"):
            rest = rest[1:]
        return key, rest.strip()
    idx = s.find(": ")
    if idx >= 0:
        return s[:idx], s[idx + 2:].strip()
    if s.endswith(":"):
        return s[:-1], ""
    return s, ""


def _yaml_scalar(v):
    v = v.strip()
    if v.startswith('"') or v.startswith("'"):
        return _split_yaml_key(v + ":")[0]
    return v


def parse_manifest(lines):
    """
    Line-based reader for the Ludusavi manifest (regular, machine-written YAML).
    Keeps only what a Windows backup needs: file paths (with tags) that apply
    to Windows, install-folder names, and aliases.
    """
    games, aliases = {}, {}
    name = None
    game = None
    section = None
    path = None
    tags, conds, sub = [], [], None

    def flush_path():
        nonlocal path
        if game is not None and path is not None:
            applies = (not conds) or any(c.get("os") in (None, "windows") for c in conds)
            if applies and "<xdg" not in path:
                t = ("s" if "save" in tags else "") + ("c" if "config" in tags else "")
                game["f"].append([path, t])
        path = None

    def flush_game():
        flush_path()
        if name is not None and game is not None and game["f"]:
            games[name] = game

    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line or line == "---" or line.lstrip().startswith("#"):
            continue
        s = line.lstrip(" ")
        ind = len(line) - len(s)

        if ind == 0:
            flush_game()
            name = _split_yaml_key(s)[0]
            game = {"f": [], "d": []}
            section = None
            continue
        if game is None:
            continue

        if ind == 2:
            flush_path()
            key, val = _split_yaml_key(s)
            section = key if key in ("files", "installDir", "cloud", "steam") else None
            if key == "alias" and val:
                aliases[name] = _yaml_scalar(val)
            continue

        if section == "installDir":
            if ind == 4:
                game["d"].append(_split_yaml_key(s)[0])
        elif section == "cloud":
            if ind == 4:
                k, v = _split_yaml_key(s)
                if _yaml_scalar(v) == "true":
                    game.setdefault("c", []).append(k)
        elif section == "steam":
            if ind == 4:
                k, v = _split_yaml_key(s)
                if k == "id" and _yaml_scalar(v).isdigit():
                    game["s"] = int(_yaml_scalar(v))
        elif section == "files":
            if ind == 4:
                flush_path()
                path = _split_yaml_key(s)[0]
                tags, conds, sub = [], [], None
            elif ind == 6:
                sub = _split_yaml_key(s)[0]
            elif ind == 8 and s.startswith("- "):
                item = s[2:].strip()
                if sub == "tags":
                    tags.append(item)
                elif sub == "when":
                    k, v = _split_yaml_key(item)
                    conds.append({k: _yaml_scalar(v)} if v else {})
            elif ind == 10 and sub == "when" and conds:
                k, v = _split_yaml_key(s)
                conds[-1][k] = _yaml_scalar(v)
    flush_game()

    aliases = {a: t for a, t in aliases.items() if t in games}
    return games, aliases


def norm_name(s):
    s = s.lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


class GameIndex:
    """All games with known Windows save locations, plus fast name search."""

    def __init__(self, games, aliases, fetched=0, etag=""):
        self.games = games
        self.aliases = aliases
        self.fetched = fetched
        self.etag = etag
        self._lower = {}
        self._norm = {}
        names = list(games.keys()) + list(aliases.keys())
        for n in names:
            self._lower.setdefault(n.lower(), n)
            self._norm.setdefault(norm_name(n), n)
        # (normalized, acronym, display) sorted by length so shorter titles rank first
        self._search = sorted(((norm_name(n), self._acronym(norm_name(n)), n) for n in names),
                              key=lambda t: (len(t[0]), t[0]))

    _ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9",
              "x": "10", "xi": "11", "xii": "12"}

    @classmethod
    def _acronym(cls, nn):
        """'grand theft auto v' -> ('gtav', 'gta5'); 'red dead redemption 2' -> ('rdr2', 'rdr2')."""
        words = nn.split()
        if len(words) < 2:
            return ()
        a = "".join(w if (w.isdigit() or w in cls._ROMAN) else w[0] for w in words)
        b = "".join(cls._ROMAN.get(w, w) if (w.isdigit() or w in cls._ROMAN) else w[0] for w in words)
        return (a,) if a == b else (a, b)

    def __len__(self):
        return len(self.games)

    def lookup(self, name):
        """Exact-ish match -> (display name, canonical name, entry) or None."""
        if not name:
            return None
        n = name.strip()
        hit = self._lower.get(n.lower()) or self._norm.get(norm_name(n))
        if not hit:
            return None
        canon = self.aliases.get(hit, hit)
        entry = self.games.get(canon)
        return (hit, canon, entry) if entry else None

    def suggest(self, query, limit=12):
        q = norm_name(query)
        if not q:
            return []
        exact, starts, words, contains = [], [], [], []
        qw = " " + q
        qa = q.replace(" ", "")
        for nn, acrs, disp in self._search:
            if q not in nn:
                if len(qa) >= 2 and any(a.startswith(qa) for a in acrs):
                    (exact if qa in acrs else words).append(disp)
                continue
            if nn == q:
                exact.append(disp)
            elif nn.startswith(q):
                starts.append(disp)
            elif qw in " " + nn:
                words.append(disp)
            else:
                contains.append(disp)
            if len(exact) + len(starts) >= limit:
                break
        out = []
        for d in exact + starts + words + contains:
            if d not in out:
                out.append(d)
            if len(out) >= limit:
                break
        return out

    # persistence -------------------------------------------------------
    def save(self, path=INDEX_FILE):
        _write_json_atomic(path, {
            "format": INDEX_FORMAT, "fetched": self.fetched, "etag": self.etag,
            "games": self.games, "aliases": self.aliases,
        })

    @classmethod
    def load(cls, path=INDEX_FILE):
        data = _read_json(path, None)
        if not data or data.get("format") != INDEX_FORMAT or not data.get("games"):
            return None
        return cls(data["games"], data.get("aliases", {}), data.get("fetched", 0), data.get("etag", ""))


def download_index(old=None, progress=None):
    """
    Download the manifest and build the index. Uses the ETag so an unchanged
    manifest is not downloaded again. Returns a GameIndex.
    """
    headers = {}
    if old is not None and old.etag:
        headers["If-None-Match"] = old.etag
    try:
        resp = http_get(MANIFEST_URL, timeout=60, headers=headers)
    except urllib.error.HTTPError as e:
        if e.code == 304 and old is not None:
            old.fetched = datetime.datetime.now().timestamp()
            old.save()
            return old
        raise
    with resp:
        total = int(resp.headers.get("Content-Length") or 0)
        etag = resp.headers.get("ETag", "")
        buf = io.BytesIO()
        got = 0
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            buf.write(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    text = buf.getvalue().decode("utf-8", errors="replace")
    games, aliases = parse_manifest(text.splitlines())
    if len(games) < 1000:
        raise RuntimeError("The downloaded game list looks incomplete.")
    idx = GameIndex(games, aliases, datetime.datetime.now().timestamp(), etag)
    idx.save()
    return idx


# -----------------------------------------------------------------------------
# Windows folders, game install folders
# -----------------------------------------------------------------------------
def _known_folder(guid_str):
    """SHGetKnownFolderPath: handles Documents moved to OneDrive, etc."""
    if not IS_WINDOWS:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        u = uuid.UUID(guid_str)
        g = GUID(u.fields[0], u.fields[1], u.fields[2],
                 (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))
        p = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) != 0:
            return None
        val = p.value
        ctypes.windll.ole32.CoTaskMemFree(p)
        return val
    except Exception:
        return None


FOLDERID_DOCUMENTS = "FDD39AD0-238F-46AF-ADB4-6C85480369C7"
FOLDERID_SAVED_GAMES = "4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4"
FOLDERID_LOCAL_APPDATA_LOW = "A520A1A4-1780-4FF6-BD18-167343C5AF16"


def _reg_values(root_name, subkey, value_names):
    if not IS_WINDOWS:
        return {}
    try:
        import winreg
        root = getattr(winreg, root_name)
        out = {}
        with winreg.OpenKey(root, subkey) as k:
            for v in value_names:
                try:
                    out[v] = winreg.QueryValueEx(k, v)[0]
                except OSError:
                    pass
        return out
    except Exception:
        return {}


def _reg_subkeys(root_name, subkey):
    if not IS_WINDOWS:
        return []
    try:
        import winreg
        root = getattr(winreg, root_name)
        names = []
        with winreg.OpenKey(root, subkey) as k:
            i = 0
            while True:
                try:
                    names.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
        return names
    except Exception:
        return []


def _drives():
    if not IS_WINDOWS:
        return []
    return [f"{c}:\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]


def _steam_roots():
    roots = []
    for hive, key, val in (("HKEY_CURRENT_USER", r"Software\Valve\Steam", "SteamPath"),
                           ("HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                           ("HKEY_LOCAL_MACHINE", r"SOFTWARE\Valve\Steam", "InstallPath")):
        p = _reg_values(hive, key, [val]).get(val)
        if p:
            roots.append(os.path.normpath(p))
    for d in _drives():
        for sub in (r"Program Files (x86)\Steam", r"Program Files\Steam", "Steam", "SteamLibrary"):
            roots.append(os.path.join(d, sub))
    libs = []
    for r in roots:
        vdf = os.path.join(r, "steamapps", "libraryfolders.vdf")
        try:
            with open(vdf, "r", encoding="utf-8", errors="replace") as f:
                for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                    libs.append(os.path.normpath(m.group(1).replace("\\\\", "\\")))
        except Exception:
            pass
    out = []
    for p in roots + libs:
        if os.path.isdir(p) and p.lower() not in (o.lower() for o in out):
            out.append(p)
    return out


def _known_installs():
    """Exact install folders from Epic and GOG: {folder name lower: path}."""
    out = {}
    progdata = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    for item in glob.glob(os.path.join(progdata, "Epic", "EpicGamesLauncher", "Data", "Manifests", "*.item")):
        try:
            loc = _read_json(item, {}).get("InstallLocation")
            if loc and os.path.isdir(loc):
                out[os.path.basename(os.path.normpath(loc)).lower()] = loc
        except Exception:
            pass
    for base in (r"SOFTWARE\WOW6432Node\GOG.com\Games", r"SOFTWARE\GOG.com\Games"):
        for sk in _reg_subkeys("HKEY_LOCAL_MACHINE", base):
            loc = _reg_values("HKEY_LOCAL_MACHINE", base + "\\" + sk, ["path"]).get("path")
            if loc and os.path.isdir(loc):
                out[os.path.basename(os.path.normpath(loc)).lower()] = loc
    return out


class PathContext:
    """Everything needed to turn manifest placeholders into real paths."""

    def __init__(self):
        home = os.path.expanduser("~")
        env = os.environ.get
        self.home = home
        self.appdata = env("APPDATA") or os.path.join(home, "AppData", "Roaming")
        self.localappdata = env("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        self.locallow = _known_folder(FOLDERID_LOCAL_APPDATA_LOW) or os.path.join(home, "AppData", "LocalLow")
        self.documents = _known_folder(FOLDERID_DOCUMENTS) or os.path.join(home, "Documents")
        self.saved_games = _known_folder(FOLDERID_SAVED_GAMES) or os.path.join(home, "Saved Games")
        self.public = env("PUBLIC") or r"C:\Users\Public"
        self.programdata = env("PROGRAMDATA") or r"C:\ProgramData"
        self.windir = env("WINDIR") or r"C:\Windows"
        self.username = env("USERNAME") or os.path.basename(home)

        self.steam_roots = _steam_roots()
        roots = [os.path.join(r, "steamapps", "common") for r in self.steam_roots]
        for d in _drives():
            for sub in ("Program Files", "Program Files (x86)", "Games", "GOG Games",
                        "Epic Games", r"Program Files\Epic Games", r"Program Files (x86)\GOG Galaxy\Games",
                        "XboxGames", r"Program Files\ModifiableWindowsApps"):
                roots.append(os.path.join(d, sub))
        self.game_roots = []
        self._listings = []
        for r in roots:
            if os.path.isdir(r) and r.lower() not in (g.lower() for g in self.game_roots):
                self.game_roots.append(r)
                try:
                    self._listings.append((r, {n.lower(): n for n in os.listdir(r)}))
                except Exception:
                    pass
        self.installs = _known_installs()

        self.fixed = {
            "<home>": home, "<winAppData>": self.appdata, "<winLocalAppData>": self.localappdata,
            "<winLocalAppDataLow>": self.locallow, "<winDocuments>": self.documents,
            "<winPublic>": self.public, "<winProgramData>": self.programdata, "<winDir>": self.windir,
            "<osUserName>": self.username, "<storeUserId>": "*", "<storeGameId>": "*",
        }

    def install_dirs(self, names):
        found = []
        for n in names:
            nl = n.lower()
            if nl in self.installs:
                found.append(self.installs[nl])
            for root, listing in self._listings:
                if nl in listing:
                    found.append(os.path.join(root, listing[nl]))
        out = []
        for f in found:
            if f.lower() not in (o.lower() for o in out):
                out.append(f)
        return out


_ctx_lock = threading.Lock()
_ctx = None


def path_context(refresh=False):
    global _ctx
    with _ctx_lock:
        if _ctx is None or refresh:
            _ctx = PathContext()
        return _ctx


_GLOB_CHARS = ("*", "?")


def _probe(pattern):
    """Return existing paths matching a concrete path that may contain * / ?."""
    p = os.path.normpath(pattern)
    if not any(c in p for c in _GLOB_CHARS):
        return [p] if os.path.exists(p) else []
    first = min(p.find(c) for c in _GLOB_CHARS if c in p)
    prefix = os.path.dirname(p[:first])
    if not prefix or not os.path.isdir(prefix):
        return []
    esc = p.replace("[", "[[]")
    try:
        return [os.path.normpath(x) for x in glob.glob(esc, recursive="**" in p)]
    except Exception:
        return []


def expand_manifest_path(path, entry, ctx):
    """Manifest path with <placeholders> -> list of concrete patterns."""
    p = path
    for k, v in ctx.fixed.items():
        if k in p:
            p = p.replace(k, v)
    if "<" not in p:
        return [p]
    out = []
    if "<base>" in p or "<game>" in p:
        for base in ctx.install_dirs(entry.get("d", [])):
            q = p.replace("<base>", base).replace("<game>", os.path.basename(base))
            if "<root>" in q:
                q = q.replace("<root>", os.path.dirname(os.path.dirname(os.path.dirname(base))))
            if "<" not in q:
                out.append(q)
    elif "<root>" in p:
        for r in ctx.steam_roots:
            q = p.replace("<root>", r)
            if "<" not in q:
                out.append(q)
    return out


def collapse_nested(paths):
    """Drop paths that live inside another path in the list."""
    keep = []
    for p in sorted(set(paths), key=lambda x: (len(x), x.lower())):
        pl = p.lower().rstrip("\\/")
        if any(pl == k.lower().rstrip("\\/") or pl.startswith(k.lower().rstrip("\\/") + os.sep)
               for k in keep):
            continue
        keep.append(p)
    return sorted(keep, key=str.lower)


def find_saves_in_manifest(entry, ctx=None, include_config=True):
    """-> (existing paths, number of locations checked)."""
    ctx = ctx or path_context()
    found, checked = [], 0
    for path, tags in entry.get("f", []):
        if not include_config and tags == "c":
            continue
        for concrete in expand_manifest_path(path, entry, ctx):
            checked += 1
            found.extend(_probe(concrete))
    return collapse_nested(found), checked


CLOUD_STORE_NAMES = {"steam": "Steam", "gog": "GOG", "epic": "Epic", "origin": "EA", "uplay": "Ubisoft"}


def steam_cloud_dirs(ctx):
    """{app id: True} for every game with Steam Cloud data cached on this PC (userdata/<user>/<appid>/remotecache.vdf)."""
    if getattr(ctx, "_steam_cloud", None) is None:
        active = set()
        for root in ctx.steam_roots:
            for vdf in glob.glob(os.path.join(root, "userdata", "*", "*", "remotecache.vdf")):
                appid = os.path.basename(os.path.dirname(vdf))
                if appid.isdigit():
                    active.add(int(appid))
        ctx._steam_cloud = active
    return ctx._steam_cloud


def cloud_status(entry, ctx=None):
    """
    -> ("active", "Steam")  Steam is syncing this game's saves on this PC
       ("supported", "Steam, GOG Galaxy")  the game supports cloud saves on these stores
       ("none", "")  no cloud saves known
    """
    ctx = ctx or path_context()
    stores = entry.get("c", [])
    if entry.get("s") and entry["s"] in steam_cloud_dirs(ctx):
        return "active", "Steam"
    if stores:
        order = sorted(stores, key=lambda st: (st != "steam", st))   # Steam first
        return "supported", ", ".join(CLOUD_STORE_NAMES.get(st, st.title()) for st in order)
    return "none", ""


# -----------------------------------------------------------------------------
# PCGamingWiki live lookup (fallback)
# -----------------------------------------------------------------------------
class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._buf = io.StringIO()

    def handle_data(self, data):
        self._buf.write(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "td", "tr", "li", "p", "div"):
            self._buf.write("\n")

    def get_text(self):
        return self._buf.getvalue()


def pcgw_suggest(query, limit=12):
    params = {"action": "opensearch", "search": query, "limit": limit, "namespace": 0, "format": "json"}
    data = http_get_json(PCGW_API + "?" + urllib.parse.urlencode(params), timeout=10)
    return list(data[1]) if len(data) >= 2 else []


def pcgw_save_hints(game_name):
    """-> (matched title, list of raw Windows path hints)."""
    params = {"action": "opensearch", "search": game_name, "limit": 1, "namespace": 0, "format": "json"}
    data = http_get_json(PCGW_API + "?" + urllib.parse.urlencode(params))
    if len(data) < 2 or not data[1]:
        return None, []
    title = data[1][0]
    params = {"action": "parse", "page": title, "prop": "sections", "format": "json", "redirects": 1}
    sections = http_get_json(PCGW_API + "?" + urllib.parse.urlencode(params)).get("parse", {}).get("sections", [])
    idx = None
    for s in sections:
        if "save game data location" in s.get("line", "").strip().lower():
            idx = s.get("index")
            break
    if idx is None:
        return title, []
    params = {"action": "parse", "page": title, "prop": "text", "section": idx, "format": "json", "redirects": 1}
    html = http_get_json(PCGW_API + "?" + urllib.parse.urlencode(params)).get("parse", {}).get("text", {}).get("*", "")
    return title, extract_windows_paths_from_html(html)


def extract_windows_paths_from_html(html):
    parser = _TextExtractor()
    parser.feed(html)
    text = parser.get_text()
    rx = re.compile(r"(?:[A-Za-z]:\\|%[A-Za-z_]+%\\|~\\)[^\n\r<>|?\"]+")
    out = set()
    for m in rx.finditer(text):
        p = m.group(0).strip().rstrip(". ;:\"')(\\")
        if p.count("\\") >= 1:
            out.add(p)
    return sorted(out)


def expand_pcgw_hint(h):
    ctx = path_context()
    env = {
        "%USERPROFILE%": ctx.home, "%APPDATA%": ctx.appdata, "%LOCALAPPDATA%": ctx.localappdata,
        "%PROGRAMDATA%": ctx.programdata, "%PUBLIC%": ctx.public, "%WINDIR%": ctx.windir,
        "%HOMEPATH%": ctx.home, "%USERNAME%": ctx.username,
    }
    p = h
    if p.startswith("~\\"):
        p = os.path.join(ctx.home, p[2:])
    for k, v in env.items():
        p = re.sub(re.escape(k), lambda _m, v=v: v, p, flags=re.I)
    p = p.replace(os.path.join(ctx.home, "Documents"), ctx.documents)
    p = p.replace(os.path.join(ctx.home, "Saved Games"), ctx.saved_games)
    return os.path.normpath(p.replace("/", "\\") if IS_WINDOWS else p)


# -----------------------------------------------------------------------------
# File helpers
# -----------------------------------------------------------------------------
def _excluded(rel, patterns):
    """rel is a '/'-separated path inside the backed-up folder."""
    r = rel.lower()
    return any(fnmatch.fnmatchcase(r, pat.lower()) for pat in patterns)


def walk_files(base, exclude=()):
    """Yield (full path, relative '/' path) for files under base, skipping excluded folders/files."""
    for root, dirs, files in os.walk(base):
        rel_root = os.path.relpath(root, base).replace(os.sep, "/")
        rel_root = "" if rel_root == "." else rel_root + "/"
        if exclude:
            dirs[:] = [d for d in dirs if not _excluded(rel_root + d, exclude)]
        for f in files:
            rel = rel_root + f
            if exclude and _excluded(rel, exclude):
                continue
            yield os.path.join(root, f), rel


def path_size(p, exclude=()):
    try:
        if os.path.isfile(p):
            return os.path.getsize(p), 1
        total = files = 0
        for full, _rel in walk_files(p, exclude):
            try:
                total += os.path.getsize(full)
                files += 1
            except OSError:
                pass
        return total, files
    except OSError:
        return 0, 0


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def open_in_explorer(p):
    try:
        if IS_WINDOWS:
            if os.path.isfile(p):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
            else:
                os.startfile(p)
        else:
            webbrowser.open("file://" + (p if os.path.isdir(p) else os.path.dirname(p)))
    except Exception:
        pass


def safe_name(s):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s).strip().rstrip(".") or "Game"


def is_junction(p):
    try:
        st = os.lstat(p)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        return True
    return os.path.islink(p)


def junction_target(p):
    try:
        t = os.readlink(p)
        return t[4:] if t.startswith("\\\\?\\") else t
    except Exception:
        return ""


# -----------------------------------------------------------------------------
# Backup / restore
# -----------------------------------------------------------------------------
META_NAME = "__pcsm_paths.json"


class Throttle:
    """Calls fn(pct, *extra) at most ~8 times a second (always when forced)."""

    def __init__(self, fn, interval=0.12):
        self.fn, self.interval, self.last = fn, interval, 0.0

    def __call__(self, pct, *extra, force=False):
        if not self.fn:
            return
        now = datetime.datetime.now().timestamp()
        if force or now - self.last >= self.interval:
            self.last = now
            self.fn(min(100.0, max(0.0, pct)), *extra)


# Already-compressed formats are stored as-is in ZIPs: much faster, same size
_STORE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".zip", ".7z", ".rar", ".gz", ".mp4", ".mkv",
              ".mp3", ".m4a", ".ogg", ".bundle", ".dds", ".pak"}

try:   # 7z support (bundled in the .exe; from source: pip install py7zr)
    import py7zr
    from py7zr.io import BytesIOFactory as _P7Bytes
    import py7zr.callbacks as _p7cb
    HAVE_7Z = True
except Exception:
    py7zr = None
    HAVE_7Z = False

BACKUP_EXTS = (".7z", ".zip")
_7Z_FAST_ABOVE = 200 * 1024 * 1024   # bigger backups use a faster level (≈7x faster, ≈6% larger)


def _7z_filters(total_bytes):
    """LZMA2: 7-Zip's "Normal" level for typical saves, a fast level for big app data like Plex."""
    return [{"id": py7zr.FILTER_LZMA2, "preset": 1 if total_bytes > _7Z_FAST_ABOVE else 5}]


def _is_7z(path):
    return path.lower().endswith(".7z")


def _7z_read(path, names):
    """Read a few small members of a .7z into memory -> {name: bytes}."""
    with py7zr.SevenZipFile(path, "r") as z:
        present = set(z.getnames())
        want = [n for n in names if n in present]
        if not want:
            return {}
        f = _P7Bytes(256 * 1024 * 1024)
        z.extract(targets=want, factory=f)
        return {k: v.read() for k, v in f.products.items()}


def make_backup(game_name, paths, backup_root, log, tag="", registry=(), kind="game", progress=None, fmt="7z"):
    """
    paths: list of str, or dicts {"path": str, "exclude": [patterns]}.
    registry: registry keys (e.g. 'HKCU\\Software\\X') exported into the backup.
    fmt: "7z" (smaller) or "zip".
    """
    if fmt == "7z" and not HAVE_7Z:
        log("7z support isn't available (pip install py7zr), saving as ZIP instead.")
        fmt = "zip"
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = safe_name(game_name)
    out_dir = os.path.join(backup_root, name)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{name}_{tag + '_' if tag else ''}{ts}.{fmt}")
    log(f"Creating backup: {out_path}")

    records, regs, count, skipped, size = [], [], 0, 0, 0

    # 1. List everything first, so progress can be shown as a percentage
    plan = []
    for idx, item in enumerate(paths):
        base = os.path.normpath(item["path"] if isinstance(item, dict) else item)
        exclude = list(item.get("exclude", [])) if isinstance(item, dict) else []
        if os.path.isdir(base):
            rec = {"index": idx, "type": "dir", "base": base}
            if exclude:
                rec["exclude"] = exclude
            records.append(rec)
            plan.extend((fpath, f"{idx}/{rel}") for fpath, rel in walk_files(base, exclude))
        elif os.path.isfile(base):
            records.append({"index": idx, "type": "file", "base": base})
            plan.append((base, f"{idx}/{os.path.basename(base)}"))
    sizes = []
    for fpath, _arc in plan:
        try:
            sizes.append(os.path.getsize(fpath))
        except OSError:
            sizes.append(0)
    total = sum(sizes) or 1
    reporter = Throttle(progress)
    try:
        free = shutil.disk_usage(out_dir).free
    except OSError:
        free = None
    if free is not None and free < total * (0.6 if fmt == "7z" else 1.0) + 50 * 1024 * 1024:
        raise RuntimeError(f"Not enough free space on the backup drive: the backup needs up to "
                           f"{human_size(total)}, but only {human_size(free)} is free.")

    # 2. Write the archive. It is written as "<name>.partial" and only renamed when complete,
    #    and its save-location list goes in FIRST, so even an interrupted backup can be recovered.
    final_path, out_path = out_path, out_path + ".partial"
    if fmt == "7z":
        arch = py7zr.SevenZipFile(out_path, "w", filters=_7z_filters(total))
        add_file = lambda fpath, arc: arch.write(fpath, arc)          # noqa: E731
        add_data = lambda data, arc: arch.writestr(data, arc)         # noqa: E731
    else:
        arch = zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6)

        def add_file(fpath, arc):
            ctype = zipfile.ZIP_STORED if os.path.splitext(fpath)[1].lower() in _STORE_EXT else zipfile.ZIP_DEFLATED
            arch.write(fpath, arc, compress_type=ctype)

        add_data = lambda data, arc: arch.writestr(arc, data)          # noqa: E731
    try:
        for i, key in enumerate(registry or ()):
            data = reg_export(key)
            if data is None:
                continue
            arc = f"__reg/{i}.reg"
            add_data(data, arc)
            regs.append({"key": key, "file": arc})
            log(f"Saved registry settings: {key}")
        meta = {
            "game": game_name, "kind": kind, "paths": records, "registry": regs,
            "created": datetime.datetime.now().isoformat(timespec="seconds"), "app": APP_TITLE,
            "files": len(plan),
        }
        add_data(json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"), META_NAME)
        for (fpath, arc), fsize in zip(plan, sizes):
            try:
                add_file(fpath, arc)
                count += 1
            except Exception as e:
                skipped += 1
                log(f"Skipped {fpath}: {e}")
            size += fsize
            reporter(size * 100 / total, count, size)
    finally:
        arch.close()
    os.replace(out_path, final_path)
    out_path = final_path
    reporter(100, count, size, force=True)
    saved = os.path.getsize(out_path)
    log(f"Backup complete: {count:,} file(s), {human_size(size)} → {human_size(saved)} {fmt.upper()}"
        + (f", {skipped} skipped" if skipped else "") + ".")
    return out_path, count


_NOT_OURS = "This backup wasn't made by Backpack or PC Savegame Manager (no save-location data inside)."


class IncompleteBackup(Exception):
    """A ZIP whose writing never finished: the data is there, the closing table of contents isn't."""


class NeedDestinations(Exception):
    """An unfinished old-style backup doesn't say where its files go; the user has to choose."""

    def __init__(self, name, groups):
        super().__init__(name)
        self.name, self.groups = name, groups


def _zip_broken(path):
    try:
        zipfile.ZipFile(path).close()
        return False
    except zipfile.BadZipFile:
        with open(path, "rb") as f:
            return f.read(4) == b"PK\x03\x04"      # starts like a ZIP: it was just never finished


_SALVAGE = {}
entries_skipped = [0]   # bytes the last salvage had to skip over (damaged parts)


def salvage_zip(path, progress=None):
    """
    Read an unfinished ZIP entry by entry from the start, like 'zip -FF' does.
    -> {name: entry}, in archive order. The last entry, if cut off, is left out.
    """
    st = os.stat(path)
    key = (os.path.normcase(path), st.st_size, st.st_mtime)
    if key in _SALVAGE:
        return _SALVAGE[key]
    entries = {}
    size = st.st_size
    reporter = Throttle(progress)
    CHUNK = 32 * 1024 * 1024
    with open(path, "rb", buffering=0) as f:
        buf, buf_at = b"", 0            # read the file in big sequential chunks, not tiny seeks

        def view(at, n):
            nonlocal buf, buf_at
            if at < buf_at or at + n > buf_at + len(buf):
                f.seek(at)
                buf, buf_at = f.read(max(n, CHUNK)), at
            return buf[at - buf_at: at - buf_at + n]

        def resync(start):
            """Find the next plausible file header after a damaged spot (like 'zip -FF')."""
            at = start
            while at + 30 <= size:
                chunk = view(at, CHUNK)
                i = chunk.find(b"PK\x03\x04", 1 if at == start else 0)
                if i < 0:
                    at += max(1, len(chunk) - 3)
                    continue
                cand = at + i
                hh = view(cand, 30)
                if len(hh) == 30:
                    _s, _v, fl, me, _mt, _md, _c, _cs, _us, nl, _xl = struct.unpack("<4sHHHHHIIIHH", hh)
                    if me in (0, 8) and 0 < nl < 1024 and not fl & 0x08:
                        return cand
                at = cand + 1
            return None

        pos = 0
        skipped = 0
        while pos + 30 <= size:
            h = view(pos, 30)
            if len(h) < 30:
                break
            if h[:4] != b"PK\x03\x04":
                nxt = resync(pos)
                if nxt is None:
                    break
                skipped += nxt - pos
                pos = nxt
                continue
            _sig, _ver, flag, method, mtime, mdate, crc, csize, usize, nlen, xlen = struct.unpack("<4sHHHHHIIIHH", h)
            raw = view(pos + 30, nlen)
            extra = view(pos + 30 + nlen, xlen)
            if flag & 0x08 or method not in (0, 8):
                nxt = resync(pos)          # an entry this reader can't size: skip to the next one
                if nxt is None:
                    break
                skipped += nxt - pos
                pos = nxt
                continue
            if csize == 0xFFFFFFFF or usize == 0xFFFFFFFF:       # ZIP64 sizes live in the extra field
                i = 0
                while i + 4 <= len(extra):
                    hid, hlen = struct.unpack("<HH", extra[i:i + 4])
                    if hid == 0x0001:
                        vals = list(struct.unpack("<" + "Q" * (hlen // 8), extra[i + 4:i + 4 + (hlen // 8) * 8]))
                        if usize == 0xFFFFFFFF and vals:
                            usize = vals.pop(0)
                        if csize == 0xFFFFFFFF and vals:
                            csize = vals.pop(0)
                        break
                    i += 4 + hlen
            data_off = pos + 30 + nlen + xlen
            if data_off + csize > size:
                nxt = resync(pos)          # cut off, or a damaged size: look for the next file
                if nxt is None:
                    break                  # the entry that was being written when it stopped
                skipped += nxt - pos
                pos = nxt
                continue
            name = raw.decode("utf-8" if flag & 0x800 else "cp437", errors="replace")
            entries[name] = (data_off, csize, usize, method, crc, mdate, mtime)
            pos = data_off + csize
            reporter(pos * 100 / size, len(entries), pos)
    reporter(100, len(entries), size, force=True)
    entries_skipped[0] = skipped
    _SALVAGE[key] = entries
    return entries


def _salvage_read(path, e, out):
    """Copy one salvaged entry's data into the open file 'out'. Returns False if it is damaged."""
    off, csize, _usize, method, want_crc, _d, _t = e
    crc = 0
    dec = zlib.decompressobj(-15) if method == 8 else None
    with open(path, "rb") as f:
        f.seek(off)
        left = csize
        while left > 0:
            chunk = f.read(min(left, 4 * 1024 * 1024))
            if not chunk:
                return False
            left -= len(chunk)
            if dec:
                chunk = dec.decompress(chunk)
            crc = zlib.crc32(chunk, crc)
            out.write(chunk)
        if dec:
            tail = dec.flush()
            crc = zlib.crc32(tail, crc)
            out.write(tail)
    return (crc & 0xFFFFFFFF) == want_crc


def _salvage_bytes(path, e):
    buf = io.BytesIO()
    try:
        return buf.getvalue() if _salvage_read(path, e, buf) else None
    except (zlib.error, ValueError):
        return None


def _dos_ts(d, t):
    try:
        return datetime.datetime((d >> 9) + 1980, (d >> 5) & 0xF, d & 0x1F,
                                 t >> 11, (t >> 5) & 0x3F, (t & 0x1F) * 2).timestamp()
    except ValueError:
        return None


def read_backup_meta(path, salvage=True):
    if _is_7z(path):
        if not HAVE_7Z:
            raise RuntimeError("Opening .7z backups needs 7z support (pip install py7zr).")
        data = _7z_read(path, [META_NAME]).get(META_NAME)
        if data is None:
            raise RuntimeError(_NOT_OURS)
        return json.loads(data.decode("utf-8"))
    if _zip_broken(path):
        if not salvage:
            raise IncompleteBackup(path)
        e = salvage_zip(path).get(META_NAME)
        data = _salvage_bytes(path, e) if e else None
        if data is None:
            raise IncompleteBackup(path)       # older backups stored this list at the end
        meta = json.loads(data.decode("utf-8"))
        meta["incomplete"] = True
        return meta
    with zipfile.ZipFile(path, "r") as z:
        try:
            return json.loads(z.read(META_NAME).decode("utf-8"))
        except KeyError:
            raise RuntimeError(_NOT_OURS)


def _members(path):
    """-> [(name, uncompressed size)] for every file in the backup."""
    if _is_7z(path):
        with py7zr.SevenZipFile(path, "r") as z:
            return [(fi.filename.replace("\\", "/"), fi.uncompressed or 0) for fi in z.list() if not fi.is_directory]
    if _zip_broken(path):
        return [(n, e[2]) for n, e in salvage_zip(path).items() if not n.endswith("/")]
    with zipfile.ZipFile(path, "r") as z:
        return [(zi.filename, zi.file_size) for zi in z.infolist() if not zi.is_dir()]


def guess_destinations(name, groups):
    """Best guess for where an unfinished old backup's folders go: {index: {"path", "exclude"}} or None."""
    app = next((a for a in APP_CATALOG if safe_name(a["name"]) == name or a["name"] == name), None)
    if app:
        items = resolve_app(app)["items"]
        if not items:   # app not installed yet: use its usual folder
            ctx = path_context()
            p = app["paths"][0] if app.get("paths") else None
            if p:
                for k, v in ctx.fixed.items():
                    p = p.replace(k, v)
                items = [{"path": os.path.normpath(os.path.expandvars(p)), "exclude": list(app.get("exclude", []))}]
        if items and len(groups) <= len(items):
            return {g: items[i] for i, g in enumerate(sorted(groups))}
    return None


class _Exists:
    """os.path.exists for many files, using one directory listing per folder (much faster on Windows)."""

    def __init__(self):
        self.dirs = {}

    def __call__(self, p):
        d, name = os.path.split(p)
        key = os.path.normcase(d)
        names = self.dirs.get(key)
        if names is None:
            try:
                names = {os.path.normcase(n) for n in os.listdir(d)}
            except OSError:
                names = set()
            self.dirs[key] = names
        return os.path.normcase(name) in names


def plan_restore(path, dest_map=None, progress=None):
    """
    -> (meta, [(member name, size, destination)], [existing destinations]).
    For an unfinished old-style ZIP (no save-location list inside) this raises NeedDestinations,
    and is called again with dest_map = {index: {"path": folder, "exclude": [...]}}.
    """
    try:
        meta = read_backup_meta(path)
    except IncompleteBackup:
        groups = sorted({int(n[:n.index("/")]) for n in salvage_zip(path)
                         if "/" in n and n[:n.index("/")].isdigit()})
        if not dest_map:
            raise NeedDestinations(os.path.basename(os.path.dirname(path)), groups)
        meta = {"game": os.path.basename(os.path.dirname(path)), "incomplete": True,
                "kind": "app" if any(safe_name(a["name"]) == os.path.basename(os.path.dirname(path))
                                     for a in APP_CATALOG) else "game",
                "paths": [{"index": g, "type": "dir", "base": dest_map[g]["path"],
                           "exclude": dest_map[g].get("exclude", [])} for g in groups if g in dest_map]}
    index_map = {p["index"]: p for p in meta.get("paths", [])}
    if not index_map and not meta.get("registry"):
        raise RuntimeError("The backup doesn't list any save locations.")
    items, existing = [], []
    exists = _Exists()
    reporter = Throttle(progress)
    members = _members(path)
    total = len(members) or 1
    for k, (name, fsize) in enumerate(members):
        reporter(k * 100 / total, k)
        if name == META_NAME:
            continue
        parts = name.split("/", 1)
        if len(parts) != 2:
            continue
        try:
            rec = index_map.get(int(parts[0]))
        except ValueError:
            continue
        if not rec:
            continue
        base = os.path.normpath(rec["base"])
        if rec["type"] == "dir":
            dest = os.path.normpath(os.path.join(base, *parts[1].split("/")))
            if not (dest.lower() + os.sep).startswith(base.lower().rstrip("\\/") + os.sep):
                continue  # refuse anything that would escape the save folder
        else:
            dest = base
        items.append((name, fsize, dest))
        if exists(dest):
            existing.append(dest)
    return meta, items, existing


if HAVE_7Z:
    class _P7Progress(_p7cb.ExtractCallback):
        """Feeds py7zr's extraction progress into our percentage callback."""

        def __init__(self, total, report):
            self.total, self.report, self.done = total or 1, report, 0

        def report_start_preparation(self):
            pass

        def report_start(self, processing_file_path, processing_bytes):
            pass

        def report_update(self, decompressed_bytes):
            try:
                self.done += int(float(decompressed_bytes))
            except (TypeError, ValueError):
                return
            self.report(min(self.done * 100 / self.total, 100))

        def report_end(self, processing_file_path, wrote_bytes):
            pass

        def report_warning(self, message):
            pass

        def report_postprocess(self):
            pass


def do_restore(path, items, meta=None, log=None, progress=None):
    count = 0
    total = sum(sz for _n, sz, _d in items) or 1
    done = 0
    reporter = Throttle(progress)
    regs = (meta or {}).get("registry", [])

    def restore_registry(read):
        for reg in regs:
            try:
                reg_import(read(reg["file"]))
                if log:
                    log(f"Restored registry settings: {reg['key']}")
            except Exception as e:
                if log:
                    log(f"Couldn't restore registry settings {reg['key']}: {e}")

    if _is_7z(path):
        if not HAVE_7Z:
            raise RuntimeError("Opening .7z backups needs 7z support (pip install py7zr).")
        reg_data = _7z_read(path, [r["file"] for r in regs]) if regs else {}
        restore_registry(lambda name: reg_data[name])
        # 7z is a solid archive: unpack once into a temporary folder, then copy into place
        tmp = tempfile.mkdtemp(prefix="backpack_restore_")
        try:
            names = [n for n, _s, _d in items]
            if names:
                with py7zr.SevenZipFile(path, "r") as z:
                    z.extract(path=tmp, targets=names,
                              callback=_P7Progress(total, lambda pct: reporter(pct * 0.8, count)))
            for name, fsize, dest in items:
                src = os.path.join(tmp, *name.split("/"))
                if not os.path.isfile(src):
                    if log:
                        log(f"Missing in backup: {name}")
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(src, dest)
                count += 1
                done += fsize
                reporter(80 + done * 20 / total, count)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        reporter(100, count, force=True)
        return count

    if _zip_broken(path):     # unfinished ZIP: read entry by entry
        entries = salvage_zip(path)
        restore_registry(lambda name: _salvage_bytes(path, entries[name]))
        for name, fsize, dest in items:
            e = entries.get(name)
            if not e:
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".backpack-tmp"
            try:
                with open(tmp, "wb") as out:
                    good = _salvage_read(path, e, out)
            except (zlib.error, OSError, ValueError):
                good = False
            if good:
                os.replace(tmp, dest)
                ts = _dos_ts(e[5], e[6])
                if ts:
                    try:
                        os.utime(dest, (ts, ts))
                    except OSError:
                        pass
                count += 1
            else:
                os.remove(tmp)
                if log:
                    log(f"Damaged in backup, skipped: {name}")
            done += fsize
            reporter(done * 100 / total, count)
        reporter(100, count, force=True)
        return count

    with zipfile.ZipFile(path, "r") as z:
        restore_registry(z.read)
        for name, fsize, dest in items:
            zi = z.getinfo(name)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(zi) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            try:
                ts = datetime.datetime(*zi.date_time).timestamp()
                os.utime(dest, (ts, ts))
            except Exception:
                pass
            count += 1
            done += fsize
            reporter(done * 100 / total, count)
    reporter(100, count, force=True)
    return count


def list_backups(backup_root):
    out = []
    if not os.path.isdir(backup_root):
        return out
    paths = [p for ext in BACKUP_EXTS + (".zip.partial",)
             for p in glob.glob(os.path.join(backup_root, "*", "*" + ext))]
    for path in paths:
        try:
            st = os.stat(path)
            try:
                meta = read_backup_meta(path, salvage=False)
            except IncompleteBackup:
                meta = {"game": os.path.basename(os.path.dirname(path)), "kind": "incomplete", "files": None}
            except Exception:
                continue
            game = meta.get("game") or os.path.basename(os.path.dirname(path))
            out.append({"path": path, "game": game, "size": st.st_size, "mtime": st.st_mtime,
                        "files": meta.get("files"), "kind": meta.get("kind", "game")})
        except OSError:
            pass
    out.sort(key=lambda b: b["mtime"], reverse=True)
    return out


# -----------------------------------------------------------------------------
# Registry export / import (app settings)
# -----------------------------------------------------------------------------
_HIVES = {"HKCU": "HKEY_CURRENT_USER", "HKEY_CURRENT_USER": "HKEY_CURRENT_USER",
          "HKLM": "HKEY_LOCAL_MACHINE", "HKEY_LOCAL_MACHINE": "HKEY_LOCAL_MACHINE"}


def _split_reg_key(key):
    hive, _, sub = key.partition("\\")
    return _HIVES.get(hive.upper()), sub


def reg_key_exists(key):
    if not IS_WINDOWS:
        return False
    hive, sub = _split_reg_key(key)
    try:
        import winreg
        with winreg.OpenKey(getattr(winreg, hive), sub):
            return True
    except Exception:
        return False


def _run_hidden(args):
    return subprocess.run(args, capture_output=True, text=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def reg_export(key):
    """-> .reg file bytes, or None if the key doesn't exist."""
    if not reg_key_exists(key):
        return None
    fd, tmp = tempfile.mkstemp(suffix=".reg")
    os.close(fd)
    try:
        r = _run_hidden(["reg", "export", key, tmp, "/y"])
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip())
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def reg_import(data):
    fd, tmp = tempfile.mkstemp(suffix=".reg")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    try:
        r = _run_hidden(["reg", "import", tmp])
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip() or "reg import failed")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def running_processes(names):
    """Which of these .exe names are running right now."""
    if not IS_WINDOWS or not names:
        return []
    try:
        out = _run_hidden(["tasklist", "/fo", "csv", "/nh"]).stdout.lower()
    except Exception:
        return []
    return [n for n in names if f'"{n.lower()}"' in out]


# -----------------------------------------------------------------------------
# Apps: settings and data of apps (Plex, Jellyfin, OBS…)
# -----------------------------------------------------------------------------
_COMMON_JUNK = ["logs", "log", "crashes", "crash reports", "crashdumps", "cache", "temp", "tmp"]

APP_CATALOG = [
    {"name": "Plex Media Server",
     "paths": ["<winLocalAppData>/Plex Media Server"],
     "reg_path": ("HKEY_CURRENT_USER", r"Software\Plex, Inc.\Plex Media Server", "LocalAppDataPath",
                  "Plex Media Server"),
     "exclude": ["Cache", "Codecs", "Crash Reports", "Diagnostics", "Logs", "Updates"],
     "registry": [r"HKCU\Software\Plex, Inc.\Plex Media Server"],
     "procs": ["Plex Media Server.exe"],
     "note": "Library database, metadata, settings. Skips cache, codecs, logs and updates."},
    {"name": "Jellyfin Server",
     "paths": ["<winProgramData>/Jellyfin/Server", "<winLocalAppData>/jellyfin"],
     "exclude": ["cache", "log", "logs", "transcodes", "data/transcodes"],
     "procs": ["jellyfin.exe"], "note": "Database, metadata, plugins, settings."},
    {"name": "Emby Server",
     "paths": ["<winAppData>/Emby-Server"],
     "exclude": ["cache", "logs", "transcoding-temp", "system/updates"],
     "procs": ["EmbyServer.exe"], "note": "Database, metadata, plugins, settings."},
    {"name": "Sonarr", "paths": ["<winProgramData>/Sonarr"], "exclude": ["logs", "UpdateLogs", "Sonarr.Update"],
     "procs": ["Sonarr.exe"], "note": "Database and settings."},
    {"name": "Radarr", "paths": ["<winProgramData>/Radarr"], "exclude": ["logs", "UpdateLogs", "Radarr.Update"],
     "procs": ["Radarr.exe"], "note": "Database and settings."},
    {"name": "Prowlarr", "paths": ["<winProgramData>/Prowlarr"], "exclude": ["logs", "UpdateLogs"],
     "procs": ["Prowlarr.exe"], "note": "Database and settings."},
    {"name": "qBittorrent", "paths": ["<winAppData>/qBittorrent", "<winLocalAppData>/qBittorrent"],
     "exclude": ["logs"], "procs": ["qbittorrent.exe"], "note": "Settings and your torrent list."},
    {"name": "OBS Studio", "paths": ["<winAppData>/obs-studio"],
     "exclude": ["logs", "crashes", "updates", "profiler_data", "plugin_config/obs-browser/Cache",
                 "plugin_config/obs-browser/Code Cache", "plugin_config/obs-browser/GPUCache"],
     "procs": ["obs64.exe"], "note": "Scenes, profiles and settings."},
    {"name": "Visual Studio Code (settings)", "paths": ["<winAppData>/Code/User"],
     "exclude": ["workspaceStorage", "History", "globalStorage/*/cache*"],
     "note": "Settings, keybindings and snippets."},
    {"name": "Notepad++", "paths": ["<winAppData>/Notepad++"], "exclude": ["backup"],
     "note": "Settings, themes and sessions."},
    {"name": "Windows Terminal",
     "paths": ["<winLocalAppData>/Packages/Microsoft.WindowsTerminal_8wekyb3d8bbwe/LocalState"],
     "note": "settings.json."},
    {"name": "PowerShell profiles", "paths": ["<winDocuments>/PowerShell", "<winDocuments>/WindowsPowerShell"],
     "exclude": ["Modules"], "note": "Your profile scripts."},
    {"name": "PuTTY", "paths": [], "registry": [r"HKCU\Software\SimonTatham\PuTTY"],
     "note": "Saved sessions and host keys (registry)."},
    {"name": "FileZilla", "paths": ["<winAppData>/FileZilla"], "note": "Site Manager and settings."},
    {"name": "HandBrake", "paths": ["<winAppData>/HandBrake"], "exclude": ["logs"], "note": "Presets and settings."},
    {"name": "ShareX", "paths": ["<winDocuments>/ShareX"], "exclude": ["Logs", "Backup", "Screenshots"],
     "note": "Settings and history (screenshots left out)."},
    {"name": "Everything (search)", "paths": ["<winAppData>/Everything"], "exclude": ["*.db"],
     "note": "Settings, bookmarks and filters."},
    {"name": "7-Zip", "paths": [], "registry": [r"HKCU\Software\7-Zip"], "note": "Settings (registry)."},
    {"name": "MSI Afterburner", "paths": ["%ProgramFiles(x86)%/MSI Afterburner/Profiles"],
     "note": "Overclock and fan profiles."},
]


def resolve_app(app, ctx=None):
    """-> dict with existing paths (as backup items), registry keys that exist, procs, note."""
    ctx = ctx or path_context()
    items, seen = [], set()
    cands = []
    if app.get("reg_path"):
        hive, key, val, suffix = app["reg_path"]
        custom = _reg_values(hive, key, [val]).get(val)
        if custom:
            cands.append(os.path.join(custom, suffix) if suffix and os.path.basename(
                os.path.normpath(custom)).lower() != suffix.lower() else custom)
    for p in app.get("paths", []):
        q = p
        for k, v in ctx.fixed.items():
            q = q.replace(k, v)
        q = os.path.expandvars(q)
        if "<" not in q and "%" not in q:
            cands.append(q)
    for c in cands:
        c = os.path.normpath(os.path.abspath(c))
        if os.path.exists(c) and c.lower() not in seen:
            seen.add(c.lower())
            items.append({"path": c, "exclude": list(app.get("exclude", []))})
    regs = [k for k in app.get("registry", []) if reg_key_exists(k)]
    return {"name": app["name"], "items": items, "registry": regs, "procs": app.get("procs", []),
            "note": app.get("note", ""), "custom": app.get("custom", False)}


# -----------------------------------------------------------------------------
# Cloud sync (junction into a Google Drive / OneDrive / Dropbox folder)
# -----------------------------------------------------------------------------
def merge_newer(src, dst, log):
    """Copy files from src into dst when missing or newer. Never deletes."""
    copied = 0
    for root, _dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        tdir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(tdir, exist_ok=True)
        for f in files:
            s, d = os.path.join(root, f), os.path.join(tdir, f)
            try:
                if not os.path.exists(d) or os.path.getmtime(s) > os.path.getmtime(d) + 1:
                    shutil.copy2(s, d)
                    copied += 1
            except Exception as e:
                log(f"Couldn't copy {s}: {e}")
    return copied


def create_junction(link, target):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True, text=True,
                       creationflags=flags)
    if r.returncode != 0 or not os.path.exists(link):
        try:
            import _winapi
            _winapi.CreateJunction(target, link)
        except Exception:
            msg = (r.stderr or r.stdout or "").strip()
            raise RuntimeError(f"Windows couldn't create the link. {msg}".strip())


def link_to_cloud(save_path, cloud_path, log):
    save_path = os.path.normpath(save_path)
    cloud_path = os.path.normpath(cloud_path)
    sl, cl = save_path.lower(), cloud_path.lower()
    if sl == cl or cl.startswith(sl + os.sep) or sl.startswith(cl + os.sep):
        raise RuntimeError("The save folder and the cloud folder can't be inside each other.")
    if is_junction(save_path):
        tgt = junction_target(save_path)
        if tgt and os.path.normcase(os.path.normpath(tgt)) == os.path.normcase(cloud_path):
            return "already"
        raise RuntimeError(f"The save folder is already linked to another folder:\n{tgt or '(unknown)'}")

    backup_path = save_path + "_backup"
    if os.path.exists(backup_path):
        raise RuntimeError(f"'{backup_path}' already exists. Rename or move it first, so nothing gets overwritten.")

    # 1. Copy saves into the cloud folder first (newer file wins, nothing deleted)
    n = merge_newer(save_path, cloud_path, log)
    log(f"Copied {n} file(s) into the cloud folder.")
    # 2. Keep the original folder as <name>_backup
    os.rename(save_path, backup_path)
    log(f"Kept the original folder as {backup_path}")
    # 3. Link the old path to the cloud folder; undo the rename if it fails
    try:
        create_junction(save_path, cloud_path)
    except Exception:
        try:
            os.rename(backup_path, save_path)
        except Exception:
            pass
        raise
    log(f"Linked {save_path} → {cloud_path}")
    return "linked"


def unlink_from_cloud(save_path, log):
    save_path = os.path.normpath(save_path)
    if not is_junction(save_path):
        raise RuntimeError("This save folder isn't linked to a cloud folder.")
    cloud = junction_target(save_path)
    backup_path = save_path + "_backup"
    os.rmdir(save_path)  # removes only the link, never the cloud files
    if os.path.isdir(backup_path):
        os.rename(backup_path, save_path)
    else:
        os.makedirs(save_path, exist_ok=True)
    if cloud and os.path.isdir(cloud):
        n = merge_newer(cloud, save_path, log)
        log(f"Brought back {n} newer file(s) from the cloud folder.")
    return cloud


# -----------------------------------------------------------------------------
# Look & feel
# -----------------------------------------------------------------------------
DARK = {
    "mode": "dark",
    "bg": "#15161a", "side": "#0f1013", "card": "#1d1e24", "card2": "#25262e", "field": "#121317",
    "border": "#2c2d36", "text": "#ebebee", "muted": "#9a9ba5", "faint": "#6c6d77",
    "accent": "#2b8159", "accent_hi": "#34996b", "accent_lo": "#1d4a37", "accent_press": "#236b4a",
    "accent_dis_fg": "#8fb5a3", "sel": "#1f4b39", "sel_fg": "#ffffff", "odd": "#17181d",
    "hover": "#30313b", "nav_sel": "#1c1d23", "nav_hover": "#16171c",
    "danger": "#d0584f", "warn": "#d9a441", "link": "#5fb98e",
}
LIGHT = {
    "mode": "light",
    "bg": "#f3f4f6", "side": "#e8eaee", "card": "#ffffff", "card2": "#eceef2", "field": "#ffffff",
    "border": "#d8dbe1", "text": "#1a1b1f", "muted": "#5b5f6b", "faint": "#9599a3",
    "accent": "#2b8159", "accent_hi": "#34996b", "accent_lo": "#9fcdb6", "accent_press": "#236b4a",
    "accent_dis_fg": "#eef7f2", "sel": "#cfe9dc", "sel_fg": "#10291d", "odd": "#f7f8fa",
    "hover": "#e1e4e9", "nav_sel": "#ffffff", "nav_hover": "#f1f2f5",
    "danger": "#c2433a", "warn": "#a66f00", "link": "#1f7a50",
}
C = dict(DARK)


def set_theme(name):
    C.clear()
    C.update(LIGHT if name == "light" else DARK)
    _CHECK_IMGS.clear()


def pick_font_family(root):
    fams = set(tkfont.families(root))
    for f in ("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"):
        if f in fams:
            return f
    return "TkDefaultFont"


def pick_icon_family(root):
    fams = set(tkfont.families(root))
    for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if f in fams:
            return f
    return None


ICONS = {  # Segoe Fluent / MDL2 glyph, fallback text
    "backup": ("\uE896", "⇩"), "apps": ("\uE71D", "▦"), "restore": ("\uE777", "↺"), "cloud": ("\uE753", "☁"),
    "about": ("\uE946", "ⓘ"),
}


def enable_windows_dpi():
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def dark_title_bar(win):
    if not IS_WINDOWS:
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1 if C.get("mode") == "dark" else 0)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
    except Exception:
        pass


def resource_path(rel):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def apply_theme(root, fam):
    st = ttk.Style(root)
    st.theme_use("clam")

    def F(size=10, w="bold"):
        # The whole app uses Segoe UI Bold; "underline" adds an underline to it
        return (fam, size, "bold underline" if "underline" in w else "bold")

    line = tkfont.Font(root, font=F(10)).metrics("linespace")

    st.configure(".", background=C["bg"], foreground=C["text"], fieldbackground=C["field"],
                 bordercolor=C["border"], lightcolor=C["border"], darkcolor=C["border"],
                 troughcolor=C["card2"], focuscolor=C["accent"], font=F(10),
                 selectbackground=C["sel"], selectforeground=C["sel_fg"], insertcolor=C["text"])
    st.configure("TFrame", background=C["bg"])
    st.configure("Card.TFrame", background=C["card"])
    st.configure("TLabel", background=C["bg"], foreground=C["text"])
    st.configure("Card.TLabel", background=C["card"])
    st.configure("Muted.TLabel", foreground=C["muted"])
    st.configure("CardMuted.TLabel", background=C["card"], foreground=C["muted"])
    st.configure("CardTitle.TLabel", background=C["card"], font=F(11, "bold"))
    st.configure("H1.TLabel", font=F(20, "bold"))
    st.configure("Sub.TLabel", foreground=C["muted"], font=F(10))

    st.configure("TButton", background=C["card2"], foreground=C["text"], bordercolor=C["border"],
                 lightcolor=C["card2"], darkcolor=C["card2"], padding=(14, 7), relief="flat", font=F(10))
    st.map("TButton",
           background=[("disabled", C["card"]), ("pressed", C["border"]), ("active", C["hover"])],
           lightcolor=[("active", C["hover"])], darkcolor=[("active", C["hover"])],
           foreground=[("disabled", C["faint"])])
    st.configure("Accent.TButton", background=C["accent"], foreground="white", bordercolor=C["accent"],
                 lightcolor=C["accent"], darkcolor=C["accent"], font=F(10, "bold"))
    st.map("Accent.TButton",
           background=[("disabled", C["accent_lo"]), ("pressed", C["accent_press"]), ("active", C["accent_hi"])],
           lightcolor=[("disabled", C["accent_lo"]), ("active", C["accent_hi"])],
           darkcolor=[("disabled", C["accent_lo"]), ("active", C["accent_hi"])],
           bordercolor=[("disabled", C["accent_lo"]), ("active", C["accent_hi"])],
           foreground=[("disabled", C["accent_dis_fg"])])

    st.configure("TEntry", fieldbackground=C["field"], foreground=C["text"], bordercolor=C["border"],
                 lightcolor=C["field"], darkcolor=C["field"], padding=(10, 7), insertcolor=C["text"])
    st.map("TEntry", bordercolor=[("focus", C["accent"])], lightcolor=[("focus", C["accent"])],
           darkcolor=[("focus", C["accent"])])
    st.configure("Search.TEntry", padding=(12, 10))

    st.configure("Treeview", background=C["field"], fieldbackground=C["field"], foreground=C["text"],
                 rowheight=line + 14, borderwidth=0, relief="flat")
    st.map("Treeview", background=[("selected", C["sel"])], foreground=[("selected", C["sel_fg"])])
    st.configure("Treeview.Heading", background=C["card2"], foreground=C["muted"], relief="flat",
                 borderwidth=0, padding=(8, 6), font=F(9, "bold"))
    st.map("Treeview.Heading", background=[("active", C["border"])])
    st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    for orient in ("Vertical", "Horizontal"):
        st.configure(f"{orient}.TScrollbar", background=C["card2"], troughcolor=C["field"],
                     bordercolor=C["field"], arrowcolor=C["muted"], lightcolor=C["card2"],
                     darkcolor=C["card2"], gripcount=0, arrowsize=12)
        st.map(f"{orient}.TScrollbar", background=[("active", C["border"])])
    st.configure("Horizontal.TProgressbar", background=C["accent"], troughcolor=C["card2"],
                 bordercolor=C["card2"], lightcolor=C["accent"], darkcolor=C["accent"], thickness=4)

    # Classic Tk widgets only; a global "*Font" would override the ttk styles above
    for cls in ("Label", "Listbox", "Text", "Button", "Message"):
        root.option_add(f"*{cls}.Font", F(10))
    return F


def card(parent, title=None, subtitle=None, padding=16):
    outer = tk.Frame(parent, bg=C["card"], highlightthickness=1, highlightbackground=C["border"],
                     highlightcolor=C["border"], bd=0)
    inner = ttk.Frame(outer, style="Card.TFrame", padding=padding)
    inner.pack(fill="both", expand=True)
    if title:
        ttk.Label(inner, text=T(title), style="CardTitle.TLabel").pack(anchor=W)
    if subtitle:
        ttk.Label(inner, text=T(subtitle), style="CardMuted.TLabel").pack(anchor=W, pady=(2, 0))
    return outer, inner


def link_label(parent, text, url_or_cmd, bg, font):
    lbl = tk.Label(parent, text=T(text), fg=C["link"], bg=bg, cursor="hand2", font=font)
    cmd = url_or_cmd if callable(url_or_cmd) else (lambda: webbrowser.open(url_or_cmd))
    lbl.bind("<Button-1>", lambda e: cmd())
    lbl.bind("<Enter>", lambda e: lbl.config(fg=C["accent_hi"]))
    lbl.bind("<Leave>", lambda e: lbl.config(fg=C["link"]))
    return lbl


def make_tree(parent, columns, height=8, selectmode="extended", check=False):
    wrap = tk.Frame(parent, bg=C["field"], highlightthickness=1, highlightbackground=C["border"])
    tree = ttk.Treeview(wrap, columns=[c[0] for c in columns], show="tree headings" if check else "headings",
                        height=height, selectmode=selectmode)
    if check:
        tree.column("#0", width=px(44), minwidth=px(44), stretch=False, anchor="center")
    for cid, title, width, stretch, anchor in columns:
        if RTL:
            anchor = {"w": "e", "e": "w"}.get(anchor, anchor)
        tree.heading(cid, text=T(title), anchor=anchor)
        tree.column(cid, width=px(width), stretch=stretch, anchor=anchor)
    if RTL:   # mirror the column order for Arabic
        tree.configure(displaycolumns=[c[0] for c in reversed(columns)])
    sb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    sb.pack(side=RIGHT, fill="y")
    tree.pack(side=LEFT, fill="both", expand=True)
    tree.tag_configure("odd", background=C["odd"])
    return wrap, tree


_CHECK_IMGS = {}


def check_images(root):
    """Two drawn checkbox images (unchecked, checked), cached per Tk root."""
    if _CHECK_IMGS:
        return _CHECK_IMGS["off"], _CHECK_IMGS["on"]
    n = max(14, px(16))
    off = tk.PhotoImage(master=root, width=n, height=n)
    on = tk.PhotoImage(master=root, width=n, height=n)
    b = max(1, n // 14)
    for img, edge in ((off, C["muted"]), (on, C["accent_hi"])):
        img.put(edge, to=(1, 1, n - 1, 1 + b))
        img.put(edge, to=(1, n - 1 - b, n - 1, n - 1))
        img.put(edge, to=(1, 1, 1 + b, n - 1))
        img.put(edge, to=(n - 1 - b, 1, n - 1, n - 1))
    on.put(C["accent"], to=(1 + b, 1 + b, n - 1 - b, n - 1 - b))
    pts = [(0.24, 0.52), (0.43, 0.71), (0.78, 0.31)]
    t = max(2, n // 7)
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        steps = n * 3
        for i in range(steps + 1):
            x = int((x1 + (x2 - x1) * i / steps) * n)
            y = int((y1 + (y2 - y1) * i / steps) * n)
            on.put("white", to=(max(0, x - t // 2), max(0, y - t // 2), min(n, x + (t + 1) // 2),
                                min(n, y + (t + 1) // 2)))
    _CHECK_IMGS.update(off=off, on=on)
    return off, on


class CheckTree:
    """A Treeview with a checkbox in front of every row.

    Click the box (or press Space on selected rows) to tick it; click the box
    column's header to tick or clear everything.
    """

    def __init__(self, parent, columns, height=10, on_change=None):
        self.wrap, self.tree = make_tree(parent, columns, height, selectmode="extended", check=True)
        self.off, self.on = check_images(parent.winfo_toplevel())
        self.checked = set()
        self.on_change = on_change
        t = self.tree
        t.heading("#0", image=self.off, command=self.toggle_all)
        t.bind("<Button-1>", self._click)
        t.bind("<space>", self._space)
        t.bind("<Control-a>", lambda e: (t.selection_set(t.get_children()), "break")[1])

    def clear(self):
        self.tree.delete(*self.tree.get_children())

    def insert(self, iid, values, tags=(), checked=False):
        if checked:
            self.checked.add(iid)
        self.tree.insert("", "end", iid=iid, text="", values=values, tags=tags,
                         image=self.on if iid in self.checked else self.off)

    def set_checked(self, iid, on, notify=True):
        if on:
            self.checked.add(iid)
        else:
            self.checked.discard(iid)
        if self.tree.exists(iid):
            self.tree.item(iid, image=self.on if on else self.off)
        if notify:
            self._changed()

    def visible(self):
        return list(self.tree.get_children())

    def checked_visible(self):
        return [i for i in self.visible() if i in self.checked]

    def check_all(self, on=True):
        for iid in self.visible():
            self.set_checked(iid, on, notify=False)
        self._changed()

    def toggle_all(self):
        vis = self.visible()
        self.check_all(not (vis and all(i in self.checked for i in vis)))

    def _changed(self):
        vis = self.visible()
        self.tree.heading("#0", image=self.on if vis and all(i in self.checked for i in vis) else self.off)
        if self.on_change:
            self.on_change()

    def _click(self, e):
        if self.tree.identify_region(e.x, e.y) == "tree" or self.tree.identify_column(e.x) == "#0":
            iid = self.tree.identify_row(e.y)
            if iid:
                self.set_checked(iid, iid not in self.checked)
                return "break"
        return None

    def _space(self, _e):
        sel = self.tree.selection()
        if sel:
            on = not all(i in self.checked for i in sel)
            for iid in sel:
                self.set_checked(iid, on, notify=False)
            self._changed()
        return "break"


# -----------------------------------------------------------------------------
# Autocomplete dropdown
# -----------------------------------------------------------------------------
class Autocomplete:
    """Dropdown under an Entry. Focus stays in the entry; arrows move the highlight."""

    IGNORE = {"Up", "Down", "Return", "KP_Enter", "Escape", "Tab", "Shift_L", "Shift_R", "Control_L",
              "Control_R", "Alt_L", "Alt_R", "Left", "Right", "Home", "End", "Caps_Lock"}

    def __init__(self, app, entry, fetch, on_pick, font):
        self.app, self.entry, self.fetch, self.on_pick = app, entry, fetch, on_pick
        self.frame = None
        self.lb = None
        self.items = []
        self.after_id = None
        self.seq = 0
        self.font = font
        self.suppress = False
        entry.bind("<KeyRelease>", self._on_key, add="+")
        entry.bind("<Down>", lambda e: self._move(1))
        entry.bind("<Up>", lambda e: self._move(-1))
        entry.bind("<Return>", self._on_return)
        entry.bind("<Escape>", lambda e: self.hide())
        entry.bind("<FocusOut>", lambda e: app.after(150, self._maybe_hide), add="+")

    def _on_key(self, e):
        if e.keysym in self.IGNORE or self.suppress:
            return
        self.refresh()

    def refresh(self, delay=120):
        if self.after_id:
            self.app.after_cancel(self.after_id)
            self.after_id = None
        q = self.app.game_text()
        if len(q) < 2:
            self.hide()
            return
        self.seq += 1
        seq = self.seq
        self.after_id = self.app.after(delay, lambda: self.fetch(q, lambda res: self._show(res, q, seq)))

    def _show(self, results, query, seq):
        self.after_id = None
        if seq != self.seq or self.app.game_text() != query:
            return
        if not results or self.app.focus_get() is not self.entry:
            self.hide()
            return
        self.items = results
        if self.frame is None:
            self.frame = tk.Frame(self.app, bg=C["border"], bd=0)
            self.lb = tk.Listbox(self.frame, bg=C["card2"], fg=C["text"], bd=0, highlightthickness=0,
                                 selectbackground=C["accent"], selectforeground="white",
                                 activestyle="none", font=self.font, exportselection=False)
            self.lb.pack(fill="both", expand=True, padx=1, pady=1)
            self.lb.bind("<ButtonRelease-1>", self._on_click)
            self.lb.bind("<Motion>", self._on_motion)
        self.lb.delete(0, "end")
        for r in results:
            self.lb.insert("end", "  " + r)
        self.lb.configure(height=min(10, len(results)))
        x = self.entry.winfo_rootx() - self.app.winfo_rootx()
        y = self.entry.winfo_rooty() - self.app.winfo_rooty() + self.entry.winfo_height() + 2
        self.frame.place(x=x, y=y, width=self.entry.winfo_width())
        self.frame.lift()

    def visible(self):
        return self.frame is not None and self.frame.winfo_ismapped()

    def hide(self):
        if self.after_id:
            try:
                self.app.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None
        self.seq += 1
        if self.frame is not None:
            self.frame.place_forget()

    def _maybe_hide(self):
        f = self.app.focus_get()
        if f is not self.entry and f is not self.lb:
            self.hide()

    def contains(self, widget):
        return widget is not None and (widget is self.entry or widget is self.lb or widget is self.frame)

    def _move(self, d):
        if not self.visible():
            self.refresh(delay=0)
            return "break"
        n = self.lb.size()
        cur = self.lb.curselection()
        i = (cur[0] + d) if cur else (0 if d > 0 else n - 1)
        i = max(0, min(n - 1, i))
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(i)
        self.lb.see(i)
        return "break"

    def _on_motion(self, e):
        i = self.lb.nearest(e.y)
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(i)

    def _on_return(self, e):
        if self.visible() and self.lb.curselection():
            self._pick(self.lb.curselection()[0])
        else:
            self.hide()
            self.app.on_find()
        return "break"

    def _on_click(self, e):
        i = self.lb.nearest(e.y)
        if 0 <= i < len(self.items):
            self._pick(i)

    def _pick(self, i):
        val = self.items[i]
        self.suppress = True
        self.app.set_game_text(val)
        self.entry.icursor("end")
        self.hide()
        self.entry.focus_set()
        self.app.after(50, lambda: setattr(self, "suppress", False))
        self.on_pick(val)


# -----------------------------------------------------------------------------
# Main application
# -----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        enable_windows_dpi()
        super().__init__()
        self.withdraw()
        global SCALE
        SCALE = max(1.0, self.winfo_fpixels("1i") / 96.0) if IS_WINDOWS else 1.0
        self.title(APP_TITLE)
        self.settings = Settings()
        set_theme(self.settings.get("theme", "dark"))
        set_language(self.settings.get("lang", "en"))
        self.configure(bg=C["bg"])
        try:
            ico = resource_path("logo.ico")
            if IS_WINDOWS and os.path.exists(ico):
                self.iconbitmap(default=ico)
            else:
                self._icon_img = tk.PhotoImage(file=resource_path("logo.png")).subsample(16, 16)
                self.iconphoto(True, self._icon_img)
        except Exception:
            pass

        self.fam = pick_font_family(self)
        self.icon_fam = pick_icon_family(self)
        self.F = apply_theme(self, self.fam)

        self.backup_dir = tk.StringVar(value=self.settings.get("backup_dir", DEFAULT_BACKUP_DIR))
        self.index = None
        self.index_error = ""
        self.found_paths = []
        self.found_game = ""
        self.busy = 0
        self.busy_widgets = []
        self.log_q = queue.Queue()
        self.ui_q = queue.Queue()      # callables from worker threads, run on the UI thread
        self.current_page = None
        self.apps_loaded = False

        self._build_layout()
        self.show_page("backup")

        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(px(1120), int(sw * 0.92)), min(px(760), int(sh * 0.88))
        self.minsize(min(px(980), w), min(px(640), h))
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        self.deiconify()
        dark_title_bar(self)

        self.bind_all("<Button-1>", self._global_click, add="+")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Configure>", lambda e: self.ac.hide() if e.widget is self else None, add="+")
        self.after(100, self._drain_log)
        self.after(50, self.load_index)
        self.after(2500, self.check_latest_app_version_async)

    # ------------------------------------------------------------- utilities
    def log(self, text):
        """Thread-safe: workers call this; the UI thread writes it out."""
        self.log_q.put(f"{datetime.datetime.now():%H:%M:%S}  {text}")

    def post(self, fn):
        """Thread-safe: run fn on the UI thread. Worker threads must never touch Tk directly."""
        self.ui_q.put(fn)

    def _drain_log(self):
        for _ in range(200):
            try:
                fn = self.ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                traceback.print_exc()
        lines = []
        try:
            while True:
                lines.append(self.log_q.get_nowait())
        except queue.Empty:
            pass
        if lines:
            self.log_text.config(state="normal")
            for ln in lines:
                self.log_text.insert("end", ln + "\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")
        self.after(40, self._drain_log)

    def _spin(self):
        """Turns while Backpack is working. It is drawn by the UI thread: if it turns, the app is alive."""
        if self._busy_since is None:
            return
        try:
            self._spin_angle = (self._spin_angle - 12) % 360
            self.spinner.itemconfig(self.spin_arc, start=self._spin_angle)
            secs = int((datetime.datetime.now() - self._busy_since).total_seconds())
            self.elapsed_lbl.config(text=f"{secs // 3600}:{secs // 60 % 60:02d}:{secs % 60:02d}" if secs >= 3600
                                    else f"{secs // 60}:{secs % 60:02d}")
        except tk.TclError:
            return
        self.after(50, self._spin)

    def set_progress(self, pct):
        """Show an exact percentage in the status bar (UI thread only)."""
        if not self.busy:
            return
        if str(self.progress.cget("mode")) != "determinate":
            self.progress.stop()
            self.progress.config(mode="determinate")
        self.progress.config(value=pct)
        self.pct_lbl.config(text=f"{pct:.0f}%")

    def progress_cb(self, label):
        """A worker-thread callback: (pct, count, size?) -> status text + bar."""
        def cb(pct, count=None, size=None):
            extra = ""
            if count is not None:
                extra = "  ·  " + T("{n} files", n=f"{count:,}") + (f", {human_size(size)}" if size is not None else "")
            self.post(lambda: (self.set_progress(pct), self.status(f"{T(label)}  {pct:.0f}%{extra}")))
        return cb

    def status(self, text, kind="info"):
        color = {"info": C["muted"], "ok": C["link"], "warn": C["warn"], "error": C["danger"]}[kind]
        self.status_lbl.config(text=T(text), fg=color)

    def run_async(self, label, work, on_ok=None, on_err=None):
        self.busy += 1
        self._set_busy(True)
        self.status(T(label))

        def worker():
            # Python deletes "e" when the except block ends, so the error must be passed by value:
            # a lambda that refers to "e" later fails, and the app would stay "busy" forever.
            try:
                res = work()
            except BaseException as exc:            # noqa: BLE001 - always report back to the UI
                payload = (exc, traceback.format_exc())
                self.post(lambda p=payload: self._done(False, p, on_ok, on_err))
            else:
                self.post(lambda r=res: self._done(True, r, on_ok, on_err))

        threading.Thread(target=worker, daemon=True).start()

    def _done(self, ok, payload, on_ok, on_err):
        self.busy = max(0, self.busy - 1)
        if not self.busy:
            self._set_busy(False)
            self.status("Ready")
        if ok:
            if on_ok:
                on_ok(payload)
        else:
            e, _tb = payload
            msg = describe_net_error(e)
            self.log(f"Error: {msg}")
            self.status(T("Error: {msg}", msg=msg), "error")
            if on_err:
                on_err(e)
            else:
                messagebox.showerror(APP_NAME, msg, parent=self)

    def _set_busy(self, on):
        if on:
            self.progress.pack(side=RIGHT, padx=(0, 14))
            self.pct_lbl.pack(side=RIGHT, padx=(0, 8))
            self.spinner.pack(side=RIGHT, padx=(0, 6))
            self.elapsed_lbl.pack(side=RIGHT, padx=(0, 8))
            self.pct_lbl.config(text="")
            self.progress.config(mode="indeterminate", value=0)
            self.progress.start(12)
            if self._busy_since is None:
                self._busy_since = datetime.datetime.now()
                self._spin()
        else:
            self.progress.stop()
            self.progress.pack_forget()
            self.pct_lbl.pack_forget()
            self.spinner.pack_forget()
            self.elapsed_lbl.pack_forget()
            self._busy_since = None
        for w in self.busy_widgets:
            try:
                if w.winfo_exists():
                    w.state(["disabled"] if on else ["!disabled"])
            except Exception:
                pass
        if not on:
            self._update_backup_btn()

    def icon(self, key):
        glyph, fallback = ICONS[key]
        return (glyph, (self.icon_fam, 13)) if self.icon_fam else (fallback, self.F(13))

    def _global_click(self, e):
        if hasattr(self, "ac") and not self.ac.contains(e.widget):
            self.ac.hide()

    # ----------------------------------------------------------------- layout
    def _build_layout(self):
        root = tk.Frame(self, bg=C["bg"])
        self.root_frame = root
        root.pack(fill="both", expand=True)

        side = tk.Frame(root, bg=C["side"], width=px(230))
        side.pack(side=LEFT, fill="y")
        side.pack_propagate(False)

        brand = tk.Frame(side, bg=C["side"])
        brand.pack(fill="x", padx=18, pady=(22, 26))
        try:
            img = tk.PhotoImage(file=resource_path("logo.png"))
            self._logo = img.subsample(max(1, img.height() // 40))
            tk.Label(brand, image=self._logo, bg=C["side"]).pack(side=LEFT, padx=(0, 10))
        except Exception:
            pass
        tb = tk.Frame(brand, bg=C["side"])
        tb.pack(side=LEFT)
        tk.Label(tb, text=APP_NAME, bg=C["side"], fg=C["text"], font=self.F(14, "bold")).pack(anchor=W)
        tk.Label(tb, text=T(APP_TAGLINE), bg=C["side"], fg=C["muted"], font=self.F(9), wraplength=px(140), justify=JUST).pack(anchor=W)

        self.nav = {}
        for key, label in (("backup", "Games"), ("apps", "Apps"), ("restore", "Restore"),
                           ("cloud", "Cloud Sync"), ("about", "About")):
            self._nav_item(side, key, label)

        foot = tk.Frame(side, bg=C["side"])
        foot.pack(side="bottom", fill="x", padx=18, pady=16)
        prefs = tk.Frame(foot, bg=C["side"])
        prefs.pack(fill="x", pady=(0, 16))
        dark = C["mode"] == "dark"
        self._pill(prefs, ("☀  " + T("Light")) if dark else ("☾  " + T("Dark")),
                   lambda: self.set_pref("theme", "light" if dark else "dark")).pack(side=LEFT)
        self._pill(prefs, "English" if RTL else "العربية",
                   lambda: self.set_pref("lang", "en" if RTL else "ar")).pack(side=LEFT, padx=6)

        tk.Label(foot, text=T("GAME DATABASE"), bg=C["side"], fg=C["faint"], font=self.F(8, "bold")).pack(anchor=W)
        self.db_lbl = tk.Label(foot, text=T("Loading…"), bg=C["side"], fg=C["muted"], font=self.F(9),
                               justify=JUST, wraplength=px(190), anchor=W)
        self.db_lbl.pack(anchor=W, pady=(4, 2), fill="x")
        link_label(foot, "Update now", lambda: self.load_index(force=True), C["side"], self.F(9)).pack(anchor=W)

        main = tk.Frame(root, bg=C["bg"])
        main.pack(side=LEFT, fill="both", expand=True)

        status = tk.Frame(main, bg=C["side"], height=px(34))
        status.pack(fill="x", side="bottom")
        status.pack_propagate(False)
        self.status_lbl = tk.Label(status, text=T("Ready"), bg=C["side"], fg=C["muted"], font=self.F(9), anchor=W)
        self.status_lbl.pack(side=LEFT, padx=14, fill="x", expand=True)
        self.progress = ttk.Progressbar(status, mode="indeterminate", length=px(200), maximum=100)
        self.pct_lbl = tk.Label(status, text="", bg=C["side"], fg=C["text"], font=self.F(9, "bold"),
                                width=5, anchor=E)
        sz = px(18)
        self.spinner = tk.Canvas(status, width=sz, height=sz, bg=C["side"], highlightthickness=0, bd=0)
        self.spin_arc = self.spinner.create_arc(2, 2, sz - 2, sz - 2, start=0, extent=100, style="arc",
                                                outline=C["accent_hi"], width=max(2, px(2)))
        self.elapsed_lbl = tk.Label(status, text="", bg=C["side"], fg=C["muted"], font=self.F(9), anchor=E)
        self._spin_angle = 0
        self._busy_since = None

        self.pages = {}
        self.page_host = tk.Frame(main, bg=C["bg"])
        self.page_host.pack(fill="both", expand=True, padx=28, pady=(22, 12))

        self._build_backup_page()
        self._build_apps_page()
        self._build_restore_page()
        self._build_cloud_page()
        self._build_about_page()

    def _pill(self, parent, text, cmd):
        """Small rounded-looking toggle button for the sidebar."""
        lbl = tk.Label(parent, text=text, bg=C["card2"], fg=C["text"], font=self.F(9), padx=10, pady=4,
                       cursor="hand2", highlightthickness=1, highlightbackground=C["border"])
        lbl.bind("<Button-1>", lambda e: cmd())
        lbl.bind("<Enter>", lambda e: lbl.config(bg=C["hover"]))
        lbl.bind("<Leave>", lambda e: lbl.config(bg=C["card2"]))
        return lbl

    def _on_close(self):
        if self.busy and not messagebox.askyesno(
                APP_NAME, T("Backpack is still working. If you close it now, the backup or restore in progress "
                            "won't finish.\n\nClose anyway?"), parent=self, icon="warning"):
            return
        self.destroy()

    def set_pref(self, key, value):
        if self.busy:
            self.status("Wait for the current task to finish.", "warn")
            return
        self.settings.set(key, value)
        self.rebuild()

    def rebuild(self):
        """Re-create the whole window after a theme or language change, keeping what the user was doing."""
        state = {
            "game": self.game_text(), "found": list(self.found_paths), "found_game": self.found_game,
            "page": self.current_page or "backup", "log": self.log_text.get("1.0", "end-1c"),
            "cloud_save": self.cloud_save.get(), "cloud_drive": self.cloud_drive.get(),
            "apps_checked": set(self.apps_ct.checked),
        }
        set_theme(self.settings.get("theme", "dark"))
        set_language(self.settings.get("lang", "en"))
        for w in self.winfo_children():
            w.destroy()
        self.busy_widgets = []
        self.pages, self.nav = {}, {}
        self.apps_loaded = False
        self.configure(bg=C["bg"])
        self.F = apply_theme(self, self.fam)
        self._build_layout()

        if state["game"]:
            self.set_game_text(state["game"])
        self.found_game = state["found_game"]
        if state["found"]:
            self._fill_paths(state["found"])
            self.match_lbl.config(text=f"{self.found_game}  ·  " +
                                  T("{n} save location(s) on this PC", n=len(state["found"])))
        self.log_text.config(state="normal")
        self.log_text.insert("end", state["log"] + ("\n" if state["log"] else ""))
        self.log_text.see("end")
        self.log_text.config(state="disabled")
        self.cloud_save.set(state["cloud_save"])
        self.cloud_drive.set(state["cloud_drive"])
        self.apps_ct.checked = state["apps_checked"]
        if self.index is not None:
            self._update_db_label()
        self.show_page(state["page"])
        dark_title_bar(self)

    def _nav_item(self, side, key, label):
        row = tk.Frame(side, bg=C["side"], cursor="hand2")
        row.pack(fill="x", padx=10, pady=2)
        bar = tk.Frame(row, bg=C["side"], width=3)
        bar.pack(side=LEFT, fill="y", pady=8)
        glyph, gfont = self.icon(key)
        ic = tk.Label(row, text=glyph, font=gfont, bg=C["side"], fg=C["muted"], width=2)
        ic.pack(side=LEFT, padx=(10, 6), pady=9)
        tx = tk.Label(row, text=T(label), font=self.F(11), bg=C["side"], fg=C["muted"], anchor=W)
        tx.pack(side=LEFT, fill="x", expand=True)
        parts = (row, ic, tx)

        def paint(hover=False):
            sel = self.current_page == key
            bg = C["nav_sel"] if sel else (C["nav_hover"] if hover else C["side"])
            for p in parts:
                p.config(bg=bg)
            bar.config(bg=C["accent"] if sel else bg)
            ic.config(fg=C["accent_hi"] if sel else (C["text"] if hover else C["muted"]))
            tx.config(fg=C["text"] if sel or hover else C["muted"],
                      font=self.F(11, "bold") if sel else self.F(11))

        for p in parts + (bar,):
            p.bind("<Button-1>", lambda e: self.show_page(key))
            p.bind("<Enter>", lambda e: paint(hover=True))
            p.bind("<Leave>", lambda e: paint(hover=False))
        self.nav[key] = paint

    def show_page(self, key):
        self.current_page = key
        for p in self.pages.values():
            p.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        for paint in self.nav.values():
            paint()
        if hasattr(self, "ac"):
            self.ac.hide()
        if key == "restore":
            self.refresh_backups()
        if key == "apps" and not self.apps_loaded:
            self.refresh_apps()
        if key == "cloud":
            self._cloud_check()

    def _page(self, key, title, subtitle):
        page = tk.Frame(self.page_host, bg=C["bg"])
        self.pages[key] = page
        ttk.Label(page, text=T(title), style="H1.TLabel").pack(anchor=W)
        ttk.Label(page, text=T(subtitle), style="Sub.TLabel").pack(anchor=W, pady=(2, 16))
        return page

    def _placeholder(self, entry, text):
        text = T(text)
        entry._ph_on = False

        def show(_=None):
            if not entry.get():
                entry._ph_on = True
                entry.insert(0, text)
                entry.configure(foreground=C["faint"])

        def hide(_=None):
            if entry._ph_on:
                entry._ph_on = False
                entry.delete(0, "end")
                entry.configure(foreground=C["text"])

        entry.bind("<FocusIn>", hide, add="+")
        entry.bind("<FocusOut>", show, add="+")
        show()

    @staticmethod
    def entry_value(entry):
        return "" if getattr(entry, "_ph_on", False) else entry.get().strip()

    # ----------------------------------------------------------- backup page
    def _build_backup_page(self):
        page = self._page("backup", "Back up a game",
                          "Type a game's name, find where it keeps its saves, and zip them up.")

        outer, c = card(page)
        outer.pack(fill="x")
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        self.game_entry = ttk.Entry(row, style="Search.TEntry", font=self.F(12))
        self.game_entry.pack(side=LEFT, fill="x", expand=True)
        self._placeholder(self.game_entry, "Type a game name…   e.g. Hollow Knight")
        self.find_btn = ttk.Button(row, text=T("Find saves"), style="Accent.TButton", command=self.on_find)
        self.find_btn.pack(side=LEFT, padx=(10, 0), ipady=3)
        self.scan_btn = ttk.Button(row, text=T("Scan my PC"), command=self.on_scan)
        self.scan_btn.pack(side=LEFT, padx=(8, 0), ipady=3)
        self.busy_widgets += [self.find_btn, self.scan_btn]

        self.ac = Autocomplete(self, self.game_entry, self.fetch_suggestions, lambda v: self.on_find(),
                               self.F(11))
        self.match_lbl = ttk.Label(c, text=T("Suggestions appear as you type. Scan my PC finds every game "
                                           "with saves on this computer."), style="CardMuted.TLabel")
        self.match_lbl.pack(anchor=W, pady=(10, 0))

        outer2, c2 = card(page, "Save locations", padding=(16, 14))
        btns = ttk.Frame(c2, style="Card.TFrame")
        btns.pack(side="bottom", fill="x")
        wrap, self.paths_tree = make_tree(c2, [
            ("path", "Location", 520, True, "w"), ("kind", "Type", 70, False, "w"),
            ("files", "Files", 70, False, "e"), ("size", "Size", 90, False, "e"),
        ], height=5)
        wrap.pack(fill="both", expand=True, pady=(10, 10))
        self.paths_tree.bind("<Double-1>", lambda e: self._open_selected_path())
        self.empty_lbl = tk.Label(wrap, text=T("Search for a game to see where its saves are."),
                                  bg=C["field"], fg=C["faint"], font=self.F(10))
        self.empty_lbl.place(relx=0.5, rely=0.55, anchor="center")

        ttk.Button(btns, text=T("Open"), command=self._open_selected_path).pack(side=LEFT)
        ttk.Button(btns, text=T("Add folder…"), command=self._add_folder).pack(side=LEFT, padx=6)
        ttk.Button(btns, text=T("Add file…"), command=self._add_file).pack(side=LEFT)
        ttk.Button(btns, text=T("Remove"), command=self._remove_paths).pack(side=LEFT, padx=6)

        outer3, c3 = card(page, padding=(16, 12))
        r = ttk.Frame(c3, style="Card.TFrame")
        r.pack(fill="x")
        ttk.Label(r, text=T("Backup folder"), style="Card.TLabel").pack(side=LEFT, padx=(0, 10))
        ttk.Entry(r, textvariable=self.backup_dir, width=12).pack(side=LEFT, fill="x", expand=True)
        ttk.Button(r, text=T("Browse…"), command=self.on_browse_backup_dir).pack(side=LEFT, padx=(8, 0))
        ttk.Button(r, text=T("Open"), command=self._open_backup_root).pack(side=LEFT, padx=(6, 0))
        self.backup_btn = ttk.Button(r, text=T("Back up"), style="Accent.TButton", command=self.on_backup)
        self.backup_btn.pack(side=LEFT, padx=(12, 0), ipadx=10)
        self.backup_btn.state(["disabled"])
        self.busy_widgets.append(self.backup_btn)
        r2 = ttk.Frame(c3, style="Card.TFrame")
        r2.pack(fill="x", pady=(10, 0))
        ttk.Label(r2, text=T("File type"), style="Card.TLabel").pack(side=LEFT, padx=(0, 10))
        self._format_toggle(r2).pack(side=LEFT)
        ttk.Label(r2, text=T("7z makes much smaller backups. ZIP opens on any PC without extra apps."),
                  style="CardMuted.TLabel").pack(side=LEFT, padx=12)

        logwrap = tk.Frame(page, bg=C["bg"])
        tk.Label(logwrap, text=T("ACTIVITY"), bg=C["bg"], fg=C["faint"], font=self.F(8, "bold")).pack(anchor=W)
        self.log_text = tk.Text(logwrap, height=4, bg=C["side"], fg=C["muted"], bd=0, highlightthickness=0,
                                font=self.F(9), wrap="word",
                                padx=10, pady=6, state="disabled", insertbackground=C["text"])
        self.log_text.pack(fill="x", pady=(4, 0))

        # Bottom rows first, so the list is what shrinks on small windows
        logwrap.pack(side="bottom", fill="x", pady=(12, 0))
        outer3.pack(side="bottom", fill="x", pady=(14, 0))
        outer2.pack(fill="both", expand=True, pady=(14, 0))

    def backup_format(self):
        fmt = self.settings.get("backup_format", "7z")
        return "7z" if fmt == "7z" and HAVE_7Z else "zip"

    def _format_toggle(self, parent):
        """Segmented 7z | ZIP switch for the backup file type."""
        box = tk.Frame(parent, bg=C["border"], padx=1, pady=1)
        labels = {}

        def paint():
            cur = self.backup_format()
            for fmt, lbl in labels.items():
                on = fmt == cur
                lbl.config(bg=C["accent"] if on else C["card2"], fg="white" if on else C["muted"])

        def pick(fmt):
            if fmt == "7z" and not HAVE_7Z:
                self.status("7z support isn't available in this copy, so backups are saved as ZIP.", "warn")
                return
            self.settings.set("backup_format", fmt)
            paint()
            self.status(T("New backups will be saved as {fmt}.", fmt=fmt.upper()), "ok")

        for fmt, text in (("7z", "7z"), ("zip", "ZIP")):
            lbl = tk.Label(box, text=text, font=self.F(10), padx=12, pady=6, cursor="hand2")
            lbl.pack(side=LEFT)
            lbl.bind("<Button-1>", lambda e, f=fmt: pick(f))
            labels[fmt] = lbl
        paint()
        return box

    def game_text(self):
        return self.entry_value(self.game_entry)

    def set_game_text(self, v):
        if getattr(self.game_entry, "_ph_on", False):
            self.game_entry._ph_on = False
            self.game_entry.configure(foreground=C["text"])
        self.game_entry.delete(0, "end")
        self.game_entry.insert(0, v)

    # ----------------------------------------------------- game index / search
    def load_index(self, force=False):
        self.db_lbl.config(text=T("Updating…") if force else T("Loading…"))

        def work():
            idx = None if force else GameIndex.load()
            fresh = idx is not None and (datetime.datetime.now().timestamp() - idx.fetched
                                         ) < MANIFEST_MAX_AGE_DAYS * 86400
            if fresh:
                return idx, None
            old = idx or GameIndex.load()

            def prog(got, total):
                if total:
                    p = got * 100 / total
                    self.post(lambda: (self.db_lbl.config(text=T("Downloading game list…") + f" {p:.0f}%"),
                                           self.set_progress(p),
                                           self.status(T("Downloading game list…") + f"  {p:.0f}%")))
                else:
                    self.post(lambda: self.db_lbl.config(text=T("Downloading game list…") + f" {human_size(got)}"))

            try:
                return download_index(old, prog), None
            except Exception as e:
                if old is not None:
                    return old, e      # keep using the copy we already have
                raise

        def ok(res):
            idx, warn = res
            self.index = idx
            self._update_db_label()
            if warn:
                self.log(f"Couldn't update the game list ({describe_net_error(warn)}). Using the saved copy.")
            else:
                self.log(f"Game list ready: {len(idx):,} games with known save locations.")
            threading.Thread(target=path_context, daemon=True).start()   # warm up folder detection

        def err(e):
            self.index_error = describe_net_error(e)
            self.db_lbl.config(text=T("Couldn't download the game list ({err}). Using PCGamingWiki directly.",
                                      err=self.index_error))
            self.status("Game list unavailable, using PCGamingWiki directly", "warn")

        self.run_async("Loading game list…", work, ok, err)

    def _update_db_label(self):
        if not self.index:
            return
        age = datetime.datetime.now() - datetime.datetime.fromtimestamp(self.index.fetched or 0)
        when = T("today") if age.days < 1 else (T("yesterday") if age.days == 1 else
                                                 T("{n} days ago", n=age.days))
        self.db_lbl.config(text=T("{n} games", n=f"{len(self.index):,}") + "\n" + T("Updated {when}", when=when))

    def fetch_suggestions(self, query, deliver):
        if self.index is not None:
            deliver(self.index.suggest(query))
            return

        def worker():
            try:
                res = pcgw_suggest(query)
            except Exception as e:
                res = []
                msg = T("PCGamingWiki suggestions failed: {err}", err=describe_net_error(e))
                self.post(lambda: self.status(msg, "error"))
            self.post(lambda: deliver(res))

        threading.Thread(target=worker, daemon=True).start()

    # --------------------------------------------------------- find + backup
    def on_find(self):
        self.ac.hide()
        if self.busy and self.find_btn.instate(["disabled"]):
            return
        game = self.game_text()
        if not game:
            self.status("Type a game name first.", "warn")
            self.game_entry.focus_set()
            return
        index = self.index
        self.log(f"Looking for saves: {game}")

        def work():
            ctx = path_context()
            hit = index.lookup(game) if index else None
            checked = 0
            if hit:
                _disp, canon, entry = hit
                found, checked = find_saves_in_manifest(entry, ctx)
                if found:
                    return {"name": canon, "found": found, "checked": checked, "source": "manifest"}
            # Fallback: live PCGamingWiki lookup (results cached)
            cache = self.settings.get("pcgw_cache", {})
            key = game.lower()
            title, hints = cache.get(key, {}).get("title"), cache.get(key, {}).get("hints")
            if not hints:
                try:
                    title, hints = pcgw_save_hints(game)
                except Exception as e:
                    if hit:
                        return {"name": hit[1], "found": [], "checked": checked, "source": "manifest",
                                "net_error": describe_net_error(e)}
                    raise RuntimeError(f"Couldn't reach PCGamingWiki: {describe_net_error(e)}")
                if hints:
                    cache[key] = {"title": title, "hints": hints}
                    self.settings.set("pcgw_cache", cache)
            found = collapse_nested([p for h in hints for p in _probe(expand_pcgw_hint(h))])
            name = title or (hit[1] if hit else game)
            return {"name": name, "found": found, "checked": checked + len(hints), "source": "pcgw"}

        def ok(res):
            found = res["found"]
            self.found_game = res["name"]
            if res["name"].lower() != game.lower():
                self.set_game_text(res["name"])
            src = T("Ludusavi manifest") if res["source"] == "manifest" else "PCGamingWiki"
            if found:
                self.match_lbl.config(text=f"{res['name']}  ·  " +
                                      T("{n} save location(s) on this PC", n=len(found)) + "  ·  " +
                                      T("source: {src}", src=src))
                self.status(T("Found {n} save location(s) for {name}", n=len(found), name=res['name']), "ok")
                self.log(f"{res['name']}: {len(found)} location(s) found ({res['checked']} checked).")
            else:
                self.match_lbl.config(text=f"{res['name']}  ·  " +
                                      T("no saves found on this PC. If you know where they are, use Add folder…"))
                self.status("No saves found. Is the game installed, and has it been played at least once?", "warn")
                self.log(f"{res['name']}: nothing found in {res['checked']} known location(s).")
                if res.get("net_error"):
                    self.log(f"PCGamingWiki fallback failed: {res['net_error']}")
            self._fill_paths(found)

        self.run_async(T("Finding saves for {name}…", name=game), work, ok)

    def _fill_paths(self, paths):
        self.found_paths = list(paths)
        t = self.paths_tree
        t.delete(*t.get_children())
        if paths:
            self.empty_lbl.place_forget()
        else:
            self.empty_lbl.place(relx=0.5, rely=0.55, anchor="center")
        rows = []
        for i, p in enumerate(paths):
            iid = t.insert("", "end", iid=str(i), values=(p, T("Folder") if os.path.isdir(p) else T("File"), "…", "…"),
                           tags=("odd",) if i % 2 else ())
            rows.append((iid, p))
        self._update_backup_btn()

        def sizes():
            out = [(iid, path_size(p)) for iid, p in rows]

            def apply():
                for iid, (sz, n) in out:
                    if t.exists(iid) and t.set(iid, "path") == dict(rows)[iid]:
                        t.set(iid, "files", f"{n:,}")
                        t.set(iid, "size", human_size(sz))
            self.post(apply)

        threading.Thread(target=sizes, daemon=True).start()

    def _update_backup_btn(self):
        if not self.busy:
            self.backup_btn.state(["!disabled"] if self.found_paths else ["disabled"])

    def _open_selected_path(self):
        sel = self.paths_tree.selection()
        if sel:
            open_in_explorer(self.paths_tree.set(sel[0], "path"))

    def _add_folder(self):
        d = filedialog.askdirectory(parent=self, title="Choose a save folder")
        if d:
            self._add_path(os.path.normpath(d))

    def _add_file(self):
        f = filedialog.askopenfilename(parent=self, title="Choose a save file")
        if f:
            self._add_path(os.path.normpath(f))

    def _add_path(self, p):
        if not self.found_game:
            self.found_game = self.game_text() or os.path.basename(p)
        self._fill_paths(collapse_nested(self.found_paths + [p]))

    def _remove_paths(self):
        sel = {self.paths_tree.set(i, "path") for i in self.paths_tree.selection()}
        if sel:
            self._fill_paths([p for p in self.found_paths if p not in sel])

    def on_browse_backup_dir(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.backup_dir.get() or DEFAULT_BACKUP_DIR)
        if d:
            self.backup_dir.set(os.path.normpath(d))
            self.settings.set("backup_dir", self.backup_dir.get())

    def _open_backup_root(self):
        d = self.backup_dir.get().strip() or DEFAULT_BACKUP_DIR
        os.makedirs(d, exist_ok=True)
        open_in_explorer(d)

    def on_backup(self):
        if not self.found_paths:
            return
        game = self.found_game or self.game_text() or "Game"
        self.backup_many([(game, list(self.found_paths), (), "game")])

    def backup_many(self, jobs, parent=None):
        """jobs: [(name, path items, registry keys, kind)] -> one 7z/ZIP each, with live progress."""
        root = self.backup_dir.get().strip() or DEFAULT_BACKUP_DIR
        self.settings.set("backup_dir", root)
        total = len(jobs)
        fmt = self.backup_format()

        def work():
            os.makedirs(root, exist_ok=True)
            made = []
            for i, (name, items, regs, kind) in enumerate(jobs, 1):
                label = T("Backing up {i}/{n}: {name}", i=i, n=total, name=name) if total > 1 \
                    else T("Backing up {name}", name=name)
                one = self.progress_cb(label)

                def prog(pct, n, size, i=i, one=one):
                    # overall percentage across all jobs; text shows this item's files
                    one(((i - 1) * 100 + pct) / total, n, size)

                made.append(make_backup(name, items, root, self.log, registry=regs, kind=kind, progress=prog,
                                        fmt=fmt))
            return made

        def ok(made):
            files = sum(c for _z, c in made)
            where = made[0][0] if len(made) == 1 else root
            what = jobs[0][0] if len(made) == 1 else T("{n} items", n=len(made))
            self.status(T("Backed up {what} ({n} files)", what=what, n=f"{files:,}"), "ok")
            owner = parent if parent is not None and parent.winfo_exists() else self
            if messagebox.askyesno(APP_NAME, T("Backed up {what} ({n} files) to:\n\n{where}\n\nShow it in Explorer?",
                                               what=what, n=f"{files:,}", where=where), parent=owner):
                open_in_explorer(where)

        self.run_async(T("Backing up {n} item(s)…", n=total) if total > 1 else T("Backing up {name}", name=jobs[0][0]),
                       work, ok)

    # ------------------------------------------------------------- scan PC
    def on_scan(self):
        if self.index is None:
            messagebox.showinfo(APP_NAME, "The game list isn't ready yet. Try again in a moment.", parent=self)
            return
        index = self.index
        total = len(index.games)

        def work():
            ctx = path_context(refresh=True)
            hits, clouds = [], {}
            for i, (name, entry) in enumerate(index.games.items()):
                found, _ = find_saves_in_manifest(entry, ctx, include_config=False)
                if found:
                    hits.append((name, found))
                    clouds[name] = cloud_status(entry, ctx)
                if i % 200 == 0:
                    pct, n = i * 100 / total, len(hits)
                    self.post(lambda pct=pct, n=n: (self.set_progress(pct), self.status(
                        T("Scanning your PC…") + f"  {pct:.0f}%  ·  " + T("{n} game(s) with saves so far", n=n))))
            return hits, clouds

        def ok(res):
            hits, clouds = res
            self.log(f"Scan finished: saves found for {len(hits)} game(s).")
            self.status(T("Scan finished: {n} game(s) with saves on this PC", n=len(hits)), "ok")
            ScanDialog(self, hits, clouds)

        self.log("Scanning this PC for saves of every known game…")
        self.run_async("Scanning your PC…", work, ok)

    # ---------------------------------------------------------- restore page
    def _build_restore_page(self):
        page = self._page("restore", "Restore a backup",
                          "Put saves back where they came from. Files about to be replaced are backed up first.")
        outer, c = card(page, padding=(16, 14))
        outer.pack(fill="both", expand=True)
        top = ttk.Frame(c, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text=T("Backups in your backup folder"), style="CardTitle.TLabel").pack(side=LEFT)
        ttk.Button(top, text=T("Browse backup…"), command=self.browse_zip).pack(side=RIGHT)
        ttk.Button(top, text=T("Refresh"), command=self.refresh_backups).pack(side=RIGHT, padx=6)

        self.restore_filter = tk.StringVar()
        fe = ttk.Entry(c, textvariable=self.restore_filter)
        fe.pack(fill="x", pady=(10, 0))
        self._placeholder(fe, "Filter by name…")
        self.restore_filter_entry = fe
        self.restore_filter.trace_add("write", lambda *a: self._fill_backups())

        wrap, self.backups_tree = make_tree(c, [
            ("game", "Name", 300, True, "w"), ("kind", "Type", 105, False, "w"), ("date", "Created", 160, False, "w"),
            ("files", "Files", 70, False, "e"), ("size", "Size", 90, False, "e"),
        ], height=9, selectmode="browse")
        wrap.pack(fill="both", expand=True, pady=10)
        self.backups_tree.bind("<<TreeviewSelect>>", lambda e: self._on_backup_selected())
        self.backups_tree.bind("<Double-1>", lambda e: self.restore_selected())

        self.restore_info = ttk.Label(c, text="", style="CardMuted.TLabel", justify=JUST, wraplength=760)
        self.restore_info.pack(anchor=W, fill="x")

        bar = ttk.Frame(c, style="Card.TFrame")
        bar.pack(fill="x", pady=(10, 0))
        ttk.Button(bar, text=T("Show in Explorer"), command=self._show_backup).pack(side=LEFT)
        self.restore_btn = ttk.Button(bar, text=T("Restore"), style="Accent.TButton", command=self.restore_selected)
        self.restore_btn.pack(side=RIGHT, ipadx=10)
        self.busy_widgets.append(self.restore_btn)
        self.backups = []
        self.extra_zip = None

    def refresh_backups(self):
        root = self.backup_dir.get().strip() or DEFAULT_BACKUP_DIR

        def ok(items):
            self.backups = items
            self._fill_backups()

        self.run_async("Reading backups…", lambda: list_backups(root), ok)

    def _fill_backups(self):
        t = self.backups_tree
        t.delete(*t.get_children())
        flt = self.entry_value(self.restore_filter_entry).lower()
        items = list(self.backups)
        if self.extra_zip and all(b["path"] != self.extra_zip["path"] for b in items):
            items.insert(0, self.extra_zip)
        n = 0
        for b in items:
            if flt and flt not in b["game"].lower():
                continue
            t.insert("", "end", iid=b["path"], tags=("odd",) if n % 2 else (), values=(
                b["game"], {"app": T("App"), "incomplete": T("Unfinished")}.get(b.get("kind"), T("Game")),
                datetime.datetime.fromtimestamp(b["mtime"]).strftime("%Y-%m-%d  %H:%M"),
                "" if b["files"] is None else f"{b['files']:,}", human_size(b["size"])))
            n += 1
        self.restore_info.config(text=T("Select a backup to see where its files go.") if n else
                                 T("No backups here yet. Make one on the Games or Apps page, or use Browse backup… "
                                   "to pick one from somewhere else."))

    def _sel_backup(self):
        sel = self.backups_tree.selection()
        return sel[0] if sel else None

    def _show_backup(self):
        p = self._sel_backup()
        if p:
            open_in_explorer(p)

    def _on_backup_selected(self):
        p = self._sel_backup()
        if not p:
            return
        self.restore_info.config(text="…")

        def worker():
            try:
                meta = read_backup_meta(p, salvage=False)
                bases = [r["base"] for r in meta.get("paths", [])]
                txt = T("Restores to:") + "\n" + "\n".join("  •  " + b for b in bases[:6])
                if len(bases) > 6:
                    txt += "\n  " + T("… and {n} more", n=len(bases) - 6)
                for reg in meta.get("registry", []):
                    txt += "\n  •  " + T("Registry: {key}", key=reg['key'])
            except IncompleteBackup:
                txt = T("This backup was never finished. Click Restore to recover the files it contains.")
            except Exception as e:
                txt = str(e)

            def show():
                if self._sel_backup() == p:
                    self.restore_info.config(text=txt)
            self.post(show)

        threading.Thread(target=worker, daemon=True).start()

    def browse_zip(self):
        f = filedialog.askopenfilename(parent=self, filetypes=[(T("Backups"), "*.7z *.zip *.partial"), ("7z", "*.7z"),
                                                               ("ZIP", "*.zip")],
                                       initialdir=self.backup_dir.get())
        if not f:
            return
        try:
            meta = read_backup_meta(f, salvage=False)
        except IncompleteBackup:
            meta = {"game": os.path.basename(os.path.dirname(f)), "kind": "incomplete"}
        except Exception as e:
            messagebox.showerror(APP_NAME, str(e), parent=self)
            return
        st = os.stat(f)
        self.extra_zip = {"path": os.path.normpath(f), "game": meta.get("game", "?"), "size": st.st_size,
                          "mtime": st.st_mtime, "files": meta.get("files"), "kind": meta.get("kind", "game")}
        self._fill_backups()
        if self.backups_tree.exists(self.extra_zip["path"]):
            self.backups_tree.selection_set(self.extra_zip["path"])
            self.backups_tree.see(self.extra_zip["path"])

    def restore_selected(self, dest_map=None):
        zp = self._sel_backup()
        if not zp:
            self.status("Select a backup first.", "warn")
            return

        def ok(plan):
            meta, items, existing = plan
            game = meta.get("game", "this game")
            if not items and not meta.get("registry"):
                messagebox.showinfo(APP_NAME, "There's nothing to restore in this backup.", parent=self)
                return
            msg = T("Restore {n} file(s) for {name}?", n=f"{len(items):,}", name=game) if items \
                else T("Restore {name}?", name=game)
            if meta.get("incomplete"):
                msg += "\n\n" + T("This backup was never finished (Backpack was closed, or the PC slept or ran out of "
                                   "space while it was being made). Everything it got to is recovered; files after "
                                   "the point where it stopped are missing.")
                app_def = next((a for a in APP_CATALOG if a["name"] == game or safe_name(a["name"]) == game), None)
                if app_def and app_def.get("registry") and not meta.get("registry"):
                    msg += "\n\n" + T("Its registry settings weren't saved, so the app may ask you to sign in "
                                       "or set some options again.")
            if meta.get("registry"):
                msg += "\n\n" + T("Its registry settings are restored too.")
            app = next((a for a in APP_CATALOG if a["name"] == game), None)
            running = running_processes(app.get("procs", [])) if app else []
            if running:
                msg += "\n\n" + T("{apps} is running. Quit it first, or it may overwrite what you restore.",
                                   apps=", ".join(running))
            if existing:
                msg += "\n\n" + T("{n} file(s) already exist and will be replaced. "
                                   "Your current saves are backed up first, so you can go back.",
                                   n=f"{len(existing):,}")
            if not messagebox.askokcancel(APP_NAME, msg, parent=self, icon="warning" if existing else "question"):
                return
            root = self.backup_dir.get().strip() or DEFAULT_BACKUP_DIR

            def work():
                safety = None
                if existing:
                    bases = [{"path": r["base"], "exclude": r.get("exclude", [])}
                             for r in meta.get("paths", []) if os.path.exists(r["base"])]
                    if bases:
                        safety, _ = make_backup(game, bases, root, self.log, tag="before-restore",
                                                registry=[r["key"] for r in meta.get("registry", [])],
                                                kind=meta.get("kind", "game"), fmt=self.backup_format())
                return do_restore(zp, items, meta, self.log, self.progress_cb(T("Restoring {name}…", name=game))), safety

            def done(res):
                count, safety = res
                self.log(f"Restored {count} file(s) for {game}.")
                self.status(T("Restored {n} file(s) for {name}", n=count, name=game), "ok")
                extra = "\n\n" + T("Your previous saves were kept in:") + f"\n{safety}" if safety else ""
                messagebox.showinfo(APP_NAME, T("Restored {n} file(s).", n=f"{count:,}") + extra, parent=self)
                self.refresh_backups()

            self.run_async(T("Restoring {name}…", name=game), work, done)

        def plan():
            if not _is_7z(zp) and _zip_broken(zp):
                self.log(f"Reading unfinished backup: {zp}")
                t0 = datetime.datetime.now()
                entries = salvage_zip(zp, self.progress_cb(T("Reading the unfinished backup…")))
                self.log(f"Found {len(entries):,} recoverable file(s) in "
                         f"{(datetime.datetime.now() - t0).seconds} s."
                         + (f" Skipped {human_size(entries_skipped[0])} of damaged data." if entries_skipped[0] else ""))
            return plan_restore(zp, dest_map, self.progress_cb(T("Checking where the files go…")))

        def err(e):
            if isinstance(e, NeedDestinations):
                self._ask_destinations(e)
            else:
                messagebox.showerror(APP_NAME, describe_net_error(e), parent=self)

        self.run_async("Checking backup…", plan, ok, err)

    def _ask_destinations(self, need):
        """An unfinished old backup doesn't record its folders: suggest them, or let the user pick."""
        guess = guess_destinations(need.name, need.groups)
        if guess:
            where = "\n".join("  •  " + guess[g]["path"] for g in need.groups)
            ans = messagebox.askyesnocancel(
                APP_NAME, T("This backup of {name} was never finished, so it doesn't say where its files go.\n\n"
                            "Restore them into:\n{where}\n\nChoose No to pick the folder yourself.",
                            name=need.name, where=where), parent=self)
            if ans is None:
                return
            if ans:
                self.restore_selected(guess)
                return
        dest = {}
        for g in need.groups:
            d = filedialog.askdirectory(parent=self, title=T("Restore part {n} of {name} into which folder?",
                                                              n=g + 1, name=need.name))
            if not d:
                return
            dest[g] = {"path": os.path.normpath(d), "exclude": []}
        self.restore_selected(dest)

    # ------------------------------------------------------------- apps page
    def _build_apps_page(self):
        page = self._page("apps", "Back up apps",
                          "Settings and data of apps like Plex Media Server. Tick the ones to back up.")
        outer, c = card(page, padding=(16, 14))
        outer.pack(fill="both", expand=True)

        top = ttk.Frame(c, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text=T("Apps found on this PC"), style="CardTitle.TLabel").pack(side=LEFT)
        ttk.Button(top, text=T("Refresh"), command=self.refresh_apps).pack(side=RIGHT)
        ttk.Button(top, text=T("Remove custom app"), command=self._remove_custom_app).pack(side=RIGHT, padx=6)
        ttk.Button(top, text=T("Add custom app…"), command=self._add_custom_app).pack(side=RIGHT)

        bar = ttk.Frame(c, style="Card.TFrame")
        bar.pack(side="bottom", fill="x", pady=(10, 0))
        self.apps_info = ttk.Label(c, text="", style="CardMuted.TLabel", justify=JUST, wraplength=px(760))
        self.apps_info.pack(side="bottom", anchor=W, fill="x")

        self.apps_ct = CheckTree(c, [("app", "App", 230, False, "w"), ("what", "What's included", 380, True, "w"),
                                     ("size", "Size", 90, False, "e")], height=9, on_change=self._apps_count)
        self.apps_ct.wrap.pack(fill="both", expand=True, pady=10)
        self.apps_ct.tree.bind("<<TreeviewSelect>>", lambda e: self._apps_details())
        self.apps_ct.tree.bind("<Double-1>", lambda e: self._apps_open(e))

        ttk.Button(bar, text=T("Select all"), command=lambda: self.apps_ct.check_all(True)).pack(side=LEFT)
        ttk.Button(bar, text=T("Select none"), command=lambda: self.apps_ct.check_all(False)).pack(side=LEFT, padx=6)
        self.apps_count_lbl = ttk.Label(bar, text="", style="CardMuted.TLabel")
        self.apps_count_lbl.pack(side=LEFT, padx=(8, 0))
        self.apps_btn = ttk.Button(bar, text=T("Back up checked"), style="Accent.TButton", command=self.on_backup_apps)
        self.apps_btn.pack(side=RIGHT, ipadx=10)
        self.busy_widgets.append(self.apps_btn)
        self.apps = {}
        self.app_sizes = {}

    def _all_apps(self):
        custom = [dict(a, custom=True) for a in self.settings.get("custom_apps", [])]
        return APP_CATALOG + custom

    def refresh_apps(self):
        self.apps_loaded = True
        catalog = self._all_apps()

        def work():
            ctx = path_context()
            return [r for r in (resolve_app(a, ctx) for a in catalog) if r["items"] or r["registry"]]

        def ok(found):
            self.apps = {a["name"]: a for a in found}
            self.app_sizes = {}
            ct = self.apps_ct
            keep = {n for n in ct.checked if n in self.apps}
            ct.checked = keep
            ct.clear()
            for i, a in enumerate(found):
                what = T(a["note"]) if a["note"] else ", ".join(os.path.basename(it["path"]) for it in a["items"])
                if a["custom"]:
                    what = T("Custom: {paths}", paths="; ".join(it["path"] for it in a["items"]))
                ct.insert(a["name"], (a["name"], what, "…" if a["items"] else T("registry")),
                          tags=("odd",) if i % 2 else ())
            ct._changed()
            self.apps_info.config(text=T("{n} of {total} supported apps are on this PC. "
                                         "Missing one? Add custom app… lets you pick its folders.",
                                         n=len(found), total=len(catalog)))
            threading.Thread(target=self._calc_app_sizes, args=(found,), daemon=True).start()

        self.run_async("Looking for apps…", work, ok)

    def _calc_app_sizes(self, found):
        for a in found:
            total = sum(path_size(it["path"], it["exclude"])[0] for it in a["items"])
            self.app_sizes[a["name"]] = total

            def apply(n=a["name"], t=total, has=bool(a["items"])):
                if self.apps_ct.tree.exists(n) and has:
                    self.apps_ct.tree.set(n, "size", human_size(t))
                    self._apps_count()
            self.post(apply)

    def _apps_count(self):
        names = [n for n in self.apps if n in self.apps_ct.checked]
        total = sum(self.app_sizes.get(n, 0) for n in names)
        self.apps_count_lbl.config(text=T("{n} checked", n=len(names)) + f"  ·  {human_size(total)}" if names else "")
        self.apps_btn.config(text=T("Back up {n} app(s)", n=len(names)) if names else T("Back up checked"))

    def _apps_details(self):
        sel = self.apps_ct.tree.selection()
        if not sel or sel[0] not in self.apps:
            return
        a = self.apps[sel[0]]
        lines = [f"  •  {it['path']}" for it in a["items"]] + \
            ["  •  " + T("Registry: {key}", key=k) for k in a["registry"]]
        skip = sorted({x for it in a["items"] for x in it["exclude"]})
        txt = T("{name} backs up:", name=a['name']) + "\n" + "\n".join(lines)
        if skip:
            txt += "\n" + T("Left out:") + " " + ", ".join(skip)
        self.apps_info.config(text=txt)

    def _apps_open(self, e):
        if self.apps_ct.tree.identify_column(e.x) == "#0":
            return
        sel = self.apps_ct.tree.selection()
        if sel and sel[0] in self.apps and self.apps[sel[0]]["items"]:
            open_in_explorer(self.apps[sel[0]]["items"][0]["path"])

    def _add_custom_app(self):
        name = simpledialog.askstring(APP_NAME, "Name of the app:", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        if any(a["name"].lower() == name.lower() for a in self._all_apps()):
            messagebox.showerror(APP_NAME, T("There's already an app called {name}.", name=name), parent=self)
            return
        paths = []
        while True:
            d = filedialog.askdirectory(parent=self, title=T("Choose a folder to back up for {name}", name=name))
            if not d:
                break
            paths.append(os.path.normpath(d))
            if not messagebox.askyesno(APP_NAME, T("Added:\n{path}\n\nAdd another folder for {name}?", path=d, name=name),
                                       parent=self):
                break
        if not paths:
            return
        custom = self.settings.get("custom_apps", [])
        custom.append({"name": name, "paths": paths})
        self.settings.set("custom_apps", custom)
        self.apps_ct.checked.add(name)
        self.refresh_apps()

    def _remove_custom_app(self):
        sel = self.apps_ct.tree.selection()
        custom = self.settings.get("custom_apps", [])
        names = {a["name"] for a in custom}
        pick = [n for n in sel if n in names]
        if not pick:
            messagebox.showinfo(APP_NAME, "Select a custom app in the list first. Built-in apps can't be removed.",
                                parent=self)
            return
        if not messagebox.askyesno(APP_NAME, T("Remove {names} from the list?\n\n"
                                               "Nothing on your PC or in your backups is deleted.", names=", ".join(pick)),
                                   parent=self):
            return
        self.settings.set("custom_apps", [a for a in custom if a["name"] not in pick])
        self.refresh_apps()

    def on_backup_apps(self):
        names = [n for n in self.apps if n in self.apps_ct.checked]
        if not names:
            self.status("Tick one or more apps first.", "warn")
            return
        running = running_processes([p for n in names for p in self.apps[n]["procs"]])
        if running and not messagebox.askyesno(
                APP_NAME, T("{apps} is running.\n\nApps can change their database while it's "
                            "being copied, which can leave a broken copy. Quit it first for a safe backup "
                            "(for Plex: right-click its tray icon, Exit).\n\nBack up anyway?", apps=", ".join(running)),
                parent=self, icon="warning"):
            return
        self.backup_many([(n, self.apps[n]["items"], self.apps[n]["registry"], "app") for n in names])

    # ------------------------------------------------------------ cloud page
    def _build_cloud_page(self):
        page = self._page("cloud", "Cloud Sync",
                          "Keep a game's saves in a Google Drive, OneDrive or Dropbox folder, so all your PCs share them.")
        outer, c = card(page, padding=(16, 14))
        outer.pack(fill="x")
        self.cloud_save = tk.StringVar(value=self.settings.get("cloud_save", ""))
        self.cloud_drive = tk.StringVar(value=self.settings.get("cloud_drive", ""))
        grid = ttk.Frame(c, style="Card.TFrame")
        grid.pack(fill="x")

        def gc(i):          # mirror grid columns for Arabic
            return 3 - i if RTL else i

        grid.columnconfigure(gc(1), weight=1)
        for r, (label, var, cmd) in enumerate((
                ("Game's save folder", self.cloud_save, self._browse_cloud_save),
                ("Cloud folder for this game", self.cloud_drive, self._browse_cloud_drive))):
            ttk.Label(grid, text=T(label), style="Card.TLabel").grid(row=r, column=gc(0), sticky=W, padx=12, pady=5)
            e = ttk.Entry(grid, textvariable=var)
            e.grid(row=r, column=gc(1), sticky="ew", pady=5)
            e.bind("<FocusOut>", lambda ev: self._cloud_check(), add="+")
            ttk.Button(grid, text=T("Browse…"), command=cmd).grid(row=r, column=gc(2), padx=8, pady=5)
        ttk.Button(grid, text=T("Use found saves"), command=self._cloud_use_found).grid(row=0, column=gc(3))

        bar = ttk.Frame(c, style="Card.TFrame")
        bar.pack(fill="x", pady=(10, 0))
        self.cloud_state = ttk.Label(bar, text="", style="CardMuted.TLabel")
        self.cloud_state.pack(side=LEFT)
        self.unlink_btn = ttk.Button(bar, text=T("Undo link"), command=self.on_unlink)
        self.unlink_btn.pack(side=RIGHT, padx=(8, 0))
        self.link_btn = ttk.Button(bar, text=T("Link to cloud"), style="Accent.TButton", command=self.on_link)
        self.link_btn.pack(side=RIGHT, ipadx=10)
        self.busy_widgets += [self.link_btn, self.unlink_btn]

        outer2, c2 = card(page, "How it works", padding=(16, 14))
        outer2.pack(fill="both", expand=True, pady=(14, 0))
        steps = [
            ("1", "Install your cloud drive's desktop app and sign in, for example ",
             ("Google Drive for desktop", "https://www.google.com/drive/download/")),
            ("2", "Make a new, empty folder in it for this one game, for example My Drive\\PC Saves\\Elden Ring. "
                  "Never use the top of the drive.", None),
            ("3", "Choose the game's save folder (Use found saves fills it in after Find saves) and the new "
                  "cloud folder. Close the game, then click Link to cloud.", None),
            ("4", "Your saves are copied into the cloud folder (newer files win, nothing is deleted), the original "
                  "folder is kept as <folder>_backup, and the old path becomes a link into the cloud folder. "
                  "The game keeps saving to the same place.", None),
            ("5", "On your other PC, do the same with the same cloud folder. Newer saves already in the cloud are "
                  "never overwritten by older local ones.", None),
            ("↺", "Undo link removes the link, puts your folder back, and copies in anything newer from the cloud.",
             None),
        ]
        for num, text, link in steps:
            row = tk.Frame(c2, bg=C["card"])
            row.pack(fill="x", pady=4)
            tk.Label(row, text=num, bg=C["accent"], fg="white", font=self.F(9, "bold"), width=3).pack(
                side=LEFT, anchor="n", padx=(0, 12), pady=2)
            body = tk.Frame(row, bg=C["card"])
            body.pack(side=LEFT, fill="x", expand=True)
            if link:
                tk.Label(body, text=T(text), bg=C["card"], fg=C["text"], font=self.F(10)).pack(side=LEFT)
                link_label(body, link[0], link[1], C["card"], self.F(10, "underline")).pack(side=LEFT)
            else:
                lbl = tk.Label(body, text=T(text), bg=C["card"], fg=C["text"], font=self.F(10), justify=JUST,
                               anchor=W)
                lbl.pack(anchor=W, fill="x")
                lbl.bind("<Configure>", lambda e, l=lbl: l.config(wraplength=max(200, e.width - 4)))

    def _browse_cloud_save(self):
        d = filedialog.askdirectory(parent=self, title="Choose the game's save folder")
        if d:
            self.cloud_save.set(os.path.normpath(d))
            self._cloud_check()

    def _browse_cloud_drive(self):
        d = filedialog.askdirectory(parent=self, title="Choose the cloud folder for this game")
        if d:
            self.cloud_drive.set(os.path.normpath(d))
            self._cloud_check()

    def _cloud_use_found(self):
        dirs = [p for p in self.found_paths if os.path.isdir(p)]
        files = [os.path.dirname(p) for p in self.found_paths if os.path.isfile(p)]
        pick = (dirs or files or [None])[0]
        if pick:
            self.cloud_save.set(pick)
            self._cloud_check()
        else:
            self.status("Use Find saves on the Backup page first.", "warn")

    def _cloud_check(self):
        p = self.cloud_save.get().strip()
        if not p:
            self.cloud_state.config(text=T("Choose both folders to get started."))
        elif is_junction(p):
            self.cloud_state.config(text=T("Linked  →  {path}", path=junction_target(p) or T("cloud folder")))
        elif os.path.isdir(p):
            self.cloud_state.config(text=T("Not linked yet."))
        else:
            self.cloud_state.config(text=T("That save folder doesn't exist."))

    def on_link(self):
        save, drive = self.cloud_save.get().strip(), self.cloud_drive.get().strip()
        if not save or not os.path.isdir(save):
            messagebox.showerror(APP_NAME, "Choose the game's save folder (it must exist).", parent=self)
            return
        if not drive or not os.path.isdir(drive):
            messagebox.showerror(APP_NAME, "Choose the cloud folder for this game (it must exist).", parent=self)
            return
        depth = len([x for x in os.path.normpath(drive).split(os.sep) if x])
        if depth < 3 and not messagebox.askyesno(
                APP_NAME, "That cloud folder looks like the top of a drive. Use a separate folder for each game."
                          "\n\nContinue anyway?", parent=self, icon="warning"):
            return
        if not messagebox.askokcancel(APP_NAME, T("Close the game first.\n\nSaves in:\n{save}\n\nwill live in:\n{drive}",
                                                  save=save, drive=drive),
                                      parent=self):
            return
        self.settings.set("cloud_save", save)
        self.settings.set("cloud_drive", drive)

        def ok(res):
            self._cloud_check()
            if res == "already":
                messagebox.showinfo(APP_NAME, "This save folder is already linked to that cloud folder.", parent=self)
            else:
                self.status("Linked to the cloud folder", "ok")
                messagebox.showinfo(APP_NAME, "Done. The game now saves into your cloud folder.", parent=self)

        self.run_async("Linking to the cloud folder…", lambda: link_to_cloud(save, drive, self.log), ok)

    def on_unlink(self):
        save = self.cloud_save.get().strip()
        if not save or not is_junction(save):
            messagebox.showinfo(APP_NAME, "This save folder isn't linked to a cloud folder.", parent=self)
            return
        if not messagebox.askokcancel(APP_NAME, "Remove the link and put the save folder back?\n\n"
                                                "Your cloud files are not deleted.", parent=self):
            return

        def ok(_):
            self._cloud_check()
            self.status("Link removed and save folder restored", "ok")

        self.run_async("Removing the link…", lambda: unlink_from_cloud(save, self.log), ok)

    # ------------------------------------------------------------ about page
    def _build_about_page(self):
        page = self._page("about", "About", T("Version {v}", v=APP_VERSION.lstrip('v')) + f"  ·  {DATE_APP}")
        outer, c = card(page, padding=22)
        outer.pack(fill="x")
        top = tk.Frame(c, bg=C["card"])
        top.pack(fill="x")
        try:
            img = tk.PhotoImage(file=resource_path("logo.png"))
            self._about_logo = img.subsample(max(1, img.height() // 84))
            tk.Label(top, image=self._about_logo, bg=C["card"]).pack(side=LEFT, padx=(0, 18))
        except Exception:
            pass
        t = tk.Frame(top, bg=C["card"])
        t.pack(side=LEFT, fill="x", expand=True)
        tk.Label(t, text=f"{APP_NAME}  ·  {T(APP_TAGLINE)}", bg=C["card"], fg=C["text"], font=self.F(16, "bold")).pack(anchor=W)
        tk.Label(t, text=T("A free app to find, back up, restore and cloud-sync PC game saves and app data."),
                 bg=C["card"], fg=C["muted"], font=self.F(10), wraplength=px(620), justify=JUST).pack(anchor=W, pady=(2, 8))
        r = tk.Frame(t, bg=C["card"])
        r.pack(anchor=W)
        tk.Label(r, text=T("By ilukezippo (BoYaqoub)  ·  Feedback: "), bg=C["card"], fg=C["text"],
                 font=self.F(10)).pack(side=LEFT)
        link_label(r, "GitHub Issues", GITHUB_ISSUES_PAGE, C["card"], self.F(10)).pack(side=LEFT)
        r2 = tk.Frame(t, bg=C["card"])
        r2.pack(anchor=W, pady=(4, 0))
        tk.Label(r2, text=T("More free apps by ilukezippo:  "), bg=C["card"], fg=C["text"],
                 font=self.F(10)).pack(side=LEFT)
        link_label(r2, "ilukezippo.github.io", WEBSITE_URL, C["card"], self.F(10)).pack(side=LEFT)

        btns = ttk.Frame(c, style="Card.TFrame")
        btns.pack(fill="x", pady=(18, 0))
        ttk.Button(btns, text=T("Check for updates"), style="Accent.TButton",
                   command=self.manual_check_for_update).pack(side=LEFT)
        ttk.Button(btns, text=T("More apps"), command=lambda: webbrowser.open(WEBSITE_URL)).pack(side=LEFT, padx=(8, 0))
        ttk.Button(btns, text=T("GitHub page"), command=lambda: webbrowser.open(GITHUB_REPO_URL)).pack(side=LEFT, padx=8)
        ttk.Button(btns, text=T("Releases"), command=lambda: webbrowser.open(GITHUB_RELEASES_PAGE)).pack(side=LEFT)
        ttk.Button(btns, text=T("Donate ❤"), command=lambda: webbrowser.open(DONATE_PAGE)).pack(side=LEFT, padx=8)

        outer2, c2 = card(page, "Where save locations come from", padding=22)
        outer2.pack(fill="x", pady=(14, 0))
        for text, url in (
                ("PCGamingWiki, the community wiki that documents where PC games keep their saves.",
                 "https://www.pcgamingwiki.com"),
                ("The Ludusavi manifest by mtkennerly, which packs PCGamingWiki's save locations into one file. "
                 "The app downloads it once and refreshes it weekly.", "https://github.com/mtkennerly/ludusavi-manifest")):
            row = tk.Frame(c2, bg=C["card"])
            row.pack(fill="x", pady=(10, 0))
            tk.Label(row, text=T(text), bg=C["card"], fg=C["text"], font=self.F(10), justify=JUST,
                     wraplength=720).pack(anchor=W)
            link_label(row, url, url, C["card"], self.F(9)).pack(anchor=W)
        tk.Label(c2, text=T("Settings and the game list are kept in {path}", path=DATA_DIR), bg=C["card"], fg=C["faint"],
                 font=self.F(9)).pack(anchor=W, pady=(16, 0))

    # --------------------------------------------------------- update check
    @staticmethod
    def _ver(v):
        return tuple(int(n) for n in re.findall(r"\d+", v)[:4]) or (0,)

    def _latest_tag(self):
        data = http_get_json(GITHUB_API_LATEST, timeout=10)
        return str(data.get("tag_name") or data.get("name") or "").strip()

    def manual_check_for_update(self):
        def ok(tag):
            if tag and self._ver(tag) > self._ver(APP_VERSION):
                if messagebox.askyesno(APP_NAME, T("Version {v} is available.\n\nOpen the download page?", v=tag),
                                       parent=self):
                    webbrowser.open(GITHUB_RELEASES_PAGE)
            else:
                messagebox.showinfo(APP_NAME, T("You have the latest version ({v}).", v=APP_VERSION), parent=self)

        self.run_async("Checking for updates…", self._latest_tag, ok,
                       lambda e: messagebox.showerror(APP_NAME, T("Update check failed: {err}", err=describe_net_error(e)),
                                                      parent=self))

    def check_latest_app_version_async(self):
        def worker():
            try:
                tag = self._latest_tag()
            except Exception:
                return
            if tag and self._ver(tag) > self._ver(APP_VERSION):
                def ask():
                    if messagebox.askyesno(APP_NAME, T("Version {v} is available.\n\nOpen the download page?", v=tag),
                                           parent=self):
                        webbrowser.open(GITHUB_RELEASES_PAGE)
                self.post(ask)

        threading.Thread(target=worker, daemon=True).start()


class ScanDialog(tk.Toplevel):
    """Games with saves on this PC, with checkboxes to back up many at once."""

    def __init__(self, app, hits, clouds=None):
        super().__init__(app)
        self.app = app
        self.clouds = clouds or {}
        self.hits = sorted(hits, key=lambda h: h[0].lower())
        self.by_name = dict(self.hits)
        self.title(T("Games found on this PC"))
        self.configure(bg=C["bg"])
        self.transient(app)
        self.geometry(f"{px(900)}x{px(620)}+{app.winfo_rootx() + px(110)}+{app.winfo_rooty() + px(40)}")
        self.minsize(px(620), px(440))

        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=22, pady=18)
        ttk.Label(body, text=T("{n} games with saves on this PC", n=len(self.hits)), font=app.F(15, "bold")).pack(anchor=W)
        ttk.Label(body, text=T("Tick the games to back up. Each game gets its own backup file. "
                             "Double-click a game to open it on the Backup page."), style="Sub.TLabel",
                  wraplength=px(820)).pack(anchor=W, pady=(2, 4))
        synced = sum(1 for n, _ in self.hits if self.clouds.get(n, ("none",))[0] == "active")
        supported = sum(1 for n, _ in self.hits if self.clouds.get(n, ("none",))[0] == "supported")
        tk.Label(body, text=T("☁ {a} already synced by Steam Cloud on this PC  ·  {b} support cloud saves  ·  "
                              "{c} have no cloud backup", a=synced, b=supported, c=len(self.hits) - synced - supported),
                 bg=C["bg"], fg=C["link"], font=app.F(9)).pack(anchor=W, pady=(0, 10))

        tools = ttk.Frame(body)
        tools.pack(fill="x")
        self.filter = tk.StringVar()
        self.fe = ttk.Entry(tools, textvariable=self.filter)
        self.fe.pack(side=LEFT, fill="x", expand=True)
        app._placeholder(self.fe, "Filter…")
        ttk.Button(tools, text=T("Select all"), command=lambda: self.ct.check_all(True)).pack(side=LEFT, padx=(8, 0))
        ttk.Button(tools, text=T("Select none"), command=lambda: self.ct.check_all(False)).pack(side=LEFT, padx=(6, 0))
        ttk.Button(tools, text=T("Untick Steam Cloud games"), command=self.untick_cloud).pack(side=LEFT, padx=(6, 0))
        self.filter.trace_add("write", lambda *a: self.fill())

        bar = ttk.Frame(body)
        bar.pack(side="bottom", fill="x")
        self.ct = CheckTree(body, [("game", "Game", 380, True, "w"), ("cloud", "Cloud saves", 210, False, "w"),
                                   ("where", "Locations", 80, False, "e"), ("size", "Size", 90, False, "e")],
                            height=12, on_change=self.update_count)
        self.ct.tree.tag_configure("active", foreground=C["link"])
        self.ct.tree.tag_configure("nocloud", foreground=C["warn"])
        self.ct.wrap.pack(fill="both", expand=True, pady=10)
        self.ct.tree.bind("<Double-1>", lambda e: self.open_one(e))

        ttk.Button(bar, text=T("Close"), command=self.destroy).pack(side=RIGHT)
        self.go = ttk.Button(bar, text=T("Back up checked"), style="Accent.TButton", command=self.backup_checked)
        self.go.pack(side=RIGHT, padx=8, ipadx=8)
        self.info = ttk.Label(bar, text="", style="Muted.TLabel")
        self.info.pack(side=LEFT)
        app.busy_widgets.append(self.go)
        self.bind("<Destroy>", lambda e: e.widget is self and self.go in app.busy_widgets
                  and app.busy_widgets.remove(self.go))

        self.sizes = {}
        for name, _ in self.hits:          # everything ticked to start with
            self.ct.checked.add(name)
        self.fill()
        dark_title_bar(self)
        threading.Thread(target=self._calc_sizes, daemon=True).start()

    def _calc_sizes(self):
        for name, paths in self.hits:
            total = sum(path_size(p)[0] for p in paths)
            self.sizes[name] = total

            def apply(n=name, t=total):
                try:
                    if self.winfo_exists() and self.ct.tree.exists(n):
                        self.ct.tree.set(n, "size", human_size(t))
                        self.update_count()
                except tk.TclError:
                    pass
            try:
                self.app.post(apply)
            except Exception:
                return

    def fill(self):
        flt = self.app.entry_value(self.fe).lower()
        self.ct.clear()
        n = 0
        for name, paths in self.hits:
            if flt and flt not in name.lower():
                continue
            sz = self.sizes.get(name)
            state, stores = self.clouds.get(name, ("none", ""))
            if state == "active":
                cloud, tag = "☁ " + T("Synced by Steam Cloud"), "active"
            elif state == "supported":
                cloud, tag = T("Supported: {stores}", stores=stores), ""
            else:
                cloud, tag = T("No cloud backup"), "nocloud"
            tags = (("odd",) if n % 2 else ()) + ((tag,) if tag else ())
            self.ct.insert(name, (name, cloud, len(paths), human_size(sz) if sz is not None else "…"), tags=tags)
            n += 1
        self.ct._changed()

    def untick_cloud(self):
        for name, _ in self.hits:
            if self.clouds.get(name, ("none",))[0] == "active":
                self.ct.set_checked(name, False, notify=False)
        self.ct._changed()

    def update_count(self):
        names = [n for n, _ in self.hits if n in self.ct.checked]
        total = sum(self.sizes.get(n, 0) for n in names)
        self.info.config(text=T("{n} of {total} checked", n=len(names), total=len(self.hits)) +
                         f"  ·  {human_size(total)}")
        self.go.config(text=T("Back up {n} game(s)", n=len(names)) if names else T("Back up checked"))

    def open_one(self, e):
        if self.ct.tree.identify_column(e.x) == "#0":
            return
        sel = self.ct.tree.selection()
        if not sel:
            return
        name = sel[0]
        paths = self.by_name[name]
        self.app.set_game_text(name)
        self.app.found_game = name
        self.app._fill_paths(paths)
        self.app.match_lbl.config(text=f"{name}  ·  " + T("{n} save location(s) on this PC", n=len(paths)))
        self.app.show_page("backup")
        self.destroy()

    def backup_checked(self):
        names = [n for n, _ in self.hits if n in self.ct.checked]
        if not names:
            self.info.config(text=T("Tick one or more games first."))
            return
        self.app.backup_many([(n, self.by_name[n], (), "game") for n in names], parent=self)


# -----------------------------------------------------------------------------
# Arabic translation
# -----------------------------------------------------------------------------
AR.update({
    # sidebar / general
    "Games": "الألعاب", "Apps": "التطبيقات", "Restore": "الاستعادة", "Cloud Sync": "مزامنة سحابية",
    "About": "حول", "Light": "فاتح", "Dark": "داكن", "GAME DATABASE": "قاعدة بيانات الألعاب",
    "Loading…": "جارٍ التحميل…", "Updating…": "جارٍ التحديث…", "Update now": "حدّث الآن",
    "Ready": "جاهز", "Error: {msg}": "خطأ: {msg}", "{n} files": "{n} ملف",
    "Wait for the current task to finish.": "انتظر حتى تنتهي المهمة الحالية.",
    "today": "اليوم", "yesterday": "أمس", "{n} days ago": "قبل {n} يوم",
    "{n} games": "{n} لعبة", "Updated {when}": "آخر تحديث: {when}",
    "Downloading game list…": "جارٍ تنزيل قائمة الألعاب…",
    "Couldn't download the game list ({err}). Using PCGamingWiki directly.":
        "تعذّر تنزيل قائمة الألعاب ({err}). سيتم استخدام PCGamingWiki مباشرة.",
    "Game list unavailable, using PCGamingWiki directly": "قائمة الألعاب غير متاحة، سيتم استخدام PCGamingWiki مباشرة",
    "Loading game list…": "جارٍ تحميل قائمة الألعاب…",
    "PCGamingWiki suggestions failed: {err}": "فشلت اقتراحات PCGamingWiki: {err}",

    # games page
    "Back up a game": "نسخ احتياطي للعبة",
    "Type a game's name, find where it keeps its saves, and zip them up.":
        "اكتب اسم اللعبة، واعثر على مكان حفظها، واجمعها في ملف مضغوط.",
    "Type a game name…   e.g. Hollow Knight": "اكتب اسم اللعبة…   مثال: Hollow Knight",
    "Find saves": "ابحث عن الحفظ", "Scan my PC": "افحص جهازي",
    "Suggestions appear as you type. Scan my PC finds every game with saves on this computer.":
        "تظهر الاقتراحات أثناء الكتابة. «افحص جهازي» يعثر على كل لعبة لها ملفات حفظ على هذا الكمبيوتر.",
    "Save locations": "أماكن الحفظ", "Location": "المكان", "Type": "النوع", "Files": "الملفات", "Size": "الحجم",
    "Search for a game to see where its saves are.": "ابحث عن لعبة لترى أين تُحفظ ملفاتها.",
    "Open": "فتح", "Add folder…": "إضافة مجلد…", "Add file…": "إضافة ملف…", "Remove": "إزالة",
    "Backup folder": "مجلد النسخ الاحتياطي", "Browse…": "استعراض…", "Back up": "نسخ احتياطي",
    "ACTIVITY": "النشاط", "Type a game name first.": "اكتب اسم اللعبة أولاً.",
    "Ludusavi manifest": "قائمة Ludusavi", "source: {src}": "المصدر: {src}",
    "{n} save location(s) on this PC": "{n} مكان حفظ على هذا الجهاز",
    "Found {n} save location(s) for {name}": "تم العثور على {n} مكان حفظ لـ {name}",
    "no saves found on this PC. If you know where they are, use Add folder…":
        "لم يتم العثور على ملفات حفظ على هذا الجهاز. إن كنت تعرف مكانها فاستخدم «إضافة مجلد…»",
    "No saves found. Is the game installed, and has it been played at least once?":
        "لم يتم العثور على ملفات حفظ. هل اللعبة مثبتة، وهل لُعبت مرة واحدة على الأقل؟",
    "Finding saves for {name}…": "جارٍ البحث عن ملفات حفظ {name}…",
    "Folder": "مجلد", "File": "ملف", "Game": "لعبة", "App": "تطبيق",
    "Choose a save folder": "اختر مجلد الحفظ", "Choose a save file": "اختر ملف الحفظ",
    "Backing up {i}/{n}: {name}": "نسخ احتياطي {i}/{n}: {name}", "Backing up {name}": "نسخ احتياطي لـ {name}",
    "{n} items": "{n} عناصر", "Backed up {what} ({n} files)": "تم النسخ الاحتياطي لـ {what} ({n} ملف)",
    "Backed up {what} ({n} files) to:\n\n{where}\n\nShow it in Explorer?":
        "تم النسخ الاحتياطي لـ {what} ({n} ملف) إلى:\n\n{where}\n\nهل تريد عرضه في المستكشف؟",
    "Backing up {n} item(s)…": "جارٍ النسخ الاحتياطي لـ {n} عنصر…",
    "The game list isn't ready yet. Try again in a moment.": "قائمة الألعاب ليست جاهزة بعد. حاول مرة أخرى بعد قليل.",
    "Scanning your PC…": "جارٍ فحص جهازك…",
    "{n} game(s) with saves so far": "{n} لعبة لها ملفات حفظ حتى الآن",
    "Scan finished: {n} game(s) with saves on this PC": "اكتمل الفحص: {n} لعبة لها ملفات حفظ على هذا الجهاز",

    # scan dialog
    "Games found on this PC": "الألعاب الموجودة على هذا الجهاز",
    "{n} games with saves on this PC": "{n} لعبة لها ملفات حفظ على هذا الجهاز",
    "Tick the games to back up. Each game gets its own backup file. Double-click a game to open it on the Backup page.":
        "حدّد الألعاب التي تريد نسخها احتياطيًا. كل لعبة في ملف مضغوط مستقل. انقر نقرًا مزدوجًا على لعبة لفتحها في صفحة الألعاب.",
    "Filter…": "تصفية…", "Locations": "الأماكن", "Close": "إغلاق",
    "Select all": "تحديد الكل", "Select none": "إلغاء التحديد",
    "{n} of {total} checked": "تم تحديد {n} من {total}",
    "Back up {n} game(s)": "نسخ احتياطي لـ {n} لعبة", "Back up checked": "نسخ احتياطي للمحدد",
    "Tick one or more games first.": "حدّد لعبة واحدة أو أكثر أولاً.",
    "Cloud saves": "الحفظ السحابي", "Synced by Steam Cloud": "متزامنة مع Steam Cloud",
    "Supported: {stores}": "مدعوم: {stores}", "No cloud backup": "بدون نسخة سحابية",
    "Untick Steam Cloud games": "إلغاء تحديد ألعاب Steam Cloud",
    "☁ {a} already synced by Steam Cloud on this PC  ·  {b} support cloud saves  ·  {c} have no cloud backup":
        "☁ {a} متزامنة مع Steam Cloud على هذا الجهاز  ·  {b} تدعم الحفظ السحابي  ·  {c} بدون نسخة سحابية",

    # restore page
    "Restore a backup": "استعادة نسخة احتياطية",
    "Put saves back where they came from. Files about to be replaced are backed up first.":
        "أعِد الملفات إلى أماكنها الأصلية. يتم نسخ الملفات التي سيتم استبدالها احتياطيًا أولاً.",
    "Backups in your backup folder": "النسخ الاحتياطية في مجلدك", "Browse backup…": "اختيار نسخة…",
    "Refresh": "تحديث", "Filter by name…": "تصفية بالاسم…", "Name": "الاسم", "Created": "التاريخ",
    "Show in Explorer": "عرض في المستكشف", "Reading backups…": "جارٍ قراءة النسخ الاحتياطية…",
    "Select a backup to see where its files go.": "اختر نسخة احتياطية لترى أين ستُعاد ملفاتها.",
    "No backups here yet. Make one on the Games or Apps page, or use Browse backup… to pick one from somewhere else.":
        "لا توجد نسخ احتياطية هنا بعد. أنشئ واحدة من صفحة الألعاب أو التطبيقات، أو استخدم «اختيار نسخة…».",
    "New backups will be saved as {fmt}.": "ستُحفظ النسخ الجديدة بصيغة {fmt}.",
    "File type": "نوع الملف",
    "Unfinished": "غير مكتملة", "Checking where the files go…": "جارٍ تحديد أماكن الملفات…",
    "This backup was never finished. Click Restore to recover the files it contains.":
        "هذه النسخة لم تكتمل. اضغط «استعادة» لاسترجاع الملفات الموجودة فيها.", "Reading the unfinished backup…": "جارٍ قراءة النسخة غير المكتملة…",
    "This backup was never finished (Backpack was closed, or the PC slept or ran out of space while it was being made). Everything it got to is recovered; files after the point where it stopped are missing.":
        "هذه النسخة لم تكتمل (أُغلق Backpack، أو دخل الجهاز في وضع السكون أو امتلأت المساحة أثناء إنشائها). "
        "سيتم استعادة كل ما تم حفظه، أما الملفات بعد نقطة التوقف فهي غير موجودة.",
    "Its registry settings weren't saved, so the app may ask you to sign in or set some options again.":
        "لم تُحفظ إعدادات السجل، لذلك قد يطلب التطبيق تسجيل الدخول أو ضبط بعض الخيارات مجددًا.",
    "This backup of {name} was never finished, so it doesn't say where its files go.\n\nRestore them into:\n{where}\n\nChoose No to pick the folder yourself.":
        "هذه النسخة من {name} لم تكتمل، لذلك لا تحدد أين تُعاد ملفاتها.\n\nاستعادتها إلى:\n{where}\n\nاختر «لا» لتحديد المجلد بنفسك.",
    "Restore part {n} of {name} into which folder?": "إلى أي مجلد تُستعاد الجزئية {n} من {name}؟",
    "Backpack is still working. If you close it now, the backup or restore in progress won't finish.\n\nClose anyway?":
        "Backpack ما زال يعمل. إذا أغلقته الآن فلن تكتمل عملية النسخ أو الاستعادة الجارية.\n\nهل تريد الإغلاق على أي حال؟",
    "7z makes much smaller backups. ZIP opens on any PC without extra apps.":
        "7z أصغر حجمًا بكثير، وZIP يُفتح على أي جهاز.",
    "7z support isn't available in this copy, so backups are saved as ZIP.":
        "دعم 7z غير متوفر في هذه النسخة، لذلك تُحفظ النسخ بصيغة ZIP.",
    "Restores to:": "تُستعاد إلى:", "… and {n} more": "… و{n} أخرى", "Registry: {key}": "السجل: {key}",
    "Backups": "النسخ الاحتياطية", "Select a backup first.": "اختر نسخة احتياطية أولاً.",
    "There's nothing to restore in this backup.": "لا يوجد ما يمكن استعادته في هذه النسخة.",
    "Restore {n} file(s) for {name}?": "استعادة {n} ملف لـ {name}؟", "Restore {name}?": "استعادة {name}؟",
    "Its registry settings are restored too.": "ستتم استعادة إعدادات السجل أيضًا.",
    "{apps} is running. Quit it first, or it may overwrite what you restore.":
        "{apps} يعمل الآن. أغلقه أولاً، وإلا فقد يكتب فوق ما تستعيده.",
    "{n} file(s) already exist and will be replaced. Your current saves are backed up first, so you can go back.":
        "{n} ملف موجود بالفعل وسيتم استبداله. سيتم نسخ ملفاتك الحالية احتياطيًا أولاً حتى تتمكن من الرجوع إليها.",
    "Restoring {name}…": "جارٍ استعادة {name}…", "Restored {n} file(s) for {name}": "تمت استعادة {n} ملف لـ {name}",
    "Your previous saves were kept in:": "تم الاحتفاظ بملفاتك السابقة في:",
    "Restored {n} file(s).": "تمت استعادة {n} ملف.", "Checking backup…": "جارٍ فحص النسخة الاحتياطية…",

    # apps page
    "Back up apps": "نسخ احتياطي للتطبيقات",
    "Settings and data of apps like Plex Media Server. Tick the ones to back up.":
        "إعدادات وبيانات تطبيقات مثل Plex Media Server. حدّد ما تريد نسخه احتياطيًا.",
    "Apps found on this PC": "التطبيقات على جهازك", "Remove custom app": "إزالة تطبيق",
    "Add custom app…": "إضافة تطبيق…", "What's included": "ما الذي يُنسخ", "App ": "تطبيق",
    "Custom: {paths}": "مخصص: {paths}", "registry": "السجل",
    "{n} of {total} supported apps are on this PC. Missing one? Add custom app… lets you pick its folders.":
        "{n} من {total} تطبيقًا مدعومًا موجود على هذا الجهاز. تطبيقك غير موجود؟ «إضافة تطبيق…» يتيح لك اختيار مجلداته.",
    "Looking for apps…": "جارٍ البحث عن التطبيقات…", "{n} checked": "تم تحديد {n}",
    "Back up {n} app(s)": "نسخ احتياطي لـ {n} تطبيق", "{name} backs up:": "يتم نسخ {name} من:",
    "Left out:": "مستثنى:", "Name of the app:": "اسم التطبيق:",
    "There's already an app called {name}.": "يوجد تطبيق باسم {name} بالفعل.",
    "Choose a folder to back up for {name}": "اختر مجلدًا لنسخه احتياطيًا لـ {name}",
    "Added:\n{path}\n\nAdd another folder for {name}?": "تمت الإضافة:\n{path}\n\nهل تريد إضافة مجلد آخر لـ {name}؟",
    "Select a custom app in the list first. Built-in apps can't be removed.":
        "اختر تطبيقًا مخصصًا من القائمة أولاً. لا يمكن إزالة التطبيقات المدمجة.",
    "Remove {names} from the list?\n\nNothing on your PC or in your backups is deleted.":
        "إزالة {names} من القائمة؟\n\nلن يُحذف أي شيء من جهازك أو من نسخك الاحتياطية.",
    "Tick one or more apps first.": "حدّد تطبيقًا واحدًا أو أكثر أولاً.",
    "{apps} is running.\n\nApps can change their database while it's being copied, which can leave a broken copy. "
    "Quit it first for a safe backup (for Plex: right-click its tray icon, Exit).\n\nBack up anyway?":
        "{apps} يعمل الآن.\n\nقد يغيّر التطبيق قاعدة بياناته أثناء النسخ، مما قد ينتج نسخة تالفة. أغلقه أولاً "
        "لنسخة آمنة (في Plex: انقر بزر الفأرة الأيمن على أيقونته بجانب الساعة ثم Exit).\n\nهل تريد المتابعة على أي حال؟",
    # app notes
    "Library database, metadata, settings. Skips cache, codecs, logs and updates.":
        "قاعدة بيانات المكتبة والبيانات الوصفية والإعدادات. بدون الذاكرة المؤقتة والترميزات والسجلات والتحديثات.",
    "Database, metadata, plugins, settings.": "قاعدة البيانات والبيانات الوصفية والإضافات والإعدادات.",
    "Database and settings.": "قاعدة البيانات والإعدادات.",
    "Settings and your torrent list.": "الإعدادات وقائمة التورنت.",
    "Scenes, profiles and settings.": "المشاهد والملفات الشخصية والإعدادات.",
    "Settings, keybindings and snippets.": "الإعدادات واختصارات لوحة المفاتيح والمقتطفات.",
    "Settings, themes and sessions.": "الإعدادات والسمات والجلسات.",
    "settings.json.": "ملف settings.json.", "Your profile scripts.": "سكربتات ملفك الشخصي.",
    "Saved sessions and host keys (registry).": "الجلسات المحفوظة ومفاتيح الخوادم (السجل).",
    "Site Manager and settings.": "مدير المواقع والإعدادات.", "Presets and settings.": "الإعدادات المسبقة والإعدادات.",
    "Settings and history (screenshots left out).": "الإعدادات والسجل (بدون لقطات الشاشة).",
    "Settings, bookmarks and filters.": "الإعدادات والإشارات المرجعية والفلاتر.",
    "Settings (registry).": "الإعدادات (السجل).", "Overclock and fan profiles.": "ملفات كسر السرعة والمراوح.",

    # cloud page
    "Keep a game's saves in a Google Drive, OneDrive or Dropbox folder, so all your PCs share them.":
        "احفظ ملفات اللعبة في مجلد Google Drive أو OneDrive أو Dropbox لتشاركها جميع أجهزتك.",
    "Game's save folder": "مجلد حفظ اللعبة", "Cloud folder for this game": "المجلد السحابي لهذه اللعبة",
    "Use found saves": "استخدم الحفظ المكتشف", "Undo link": "إلغاء الربط", "Link to cloud": "اربط بالسحابة",
    "How it works": "طريقة العمل",
    "Install your cloud drive's desktop app and sign in, for example ": "ثبّت تطبيق التخزين السحابي وسجّل الدخول، مثل ",
    "Google Drive for desktop": "Google Drive لسطح المكتب",
    "Make a new, empty folder in it for this one game, for example My Drive\\PC Saves\\Elden Ring. Never use the top of the drive.":
        "أنشئ مجلدًا جديدًا فارغًا لهذه اللعبة فقط، مثل My Drive\\PC Saves\\Elden Ring. لا تستخدم المجلد الرئيسي للتخزين.",
    "Choose the game's save folder (Use found saves fills it in after Find saves) and the new cloud folder. Close the game, then click Link to cloud.":
        "اختر مجلد حفظ اللعبة («استخدم الحفظ المكتشف» يملؤه بعد البحث) والمجلد السحابي الجديد. أغلق اللعبة ثم اضغط «اربط بالسحابة».",
    "Your saves are copied into the cloud folder (newer files win, nothing is deleted), the original folder is kept as <folder>_backup, and the old path becomes a link into the cloud folder. The game keeps saving to the same place.":
        "تُنسخ ملفاتك إلى المجلد السحابي (الأحدث يُعتمد ولا يُحذف شيء)، ويُحتفظ بالمجلد الأصلي باسم <folder>_backup، ويصبح المسار القديم رابطًا إلى المجلد السحابي. تواصل اللعبة الحفظ في المكان نفسه.",
    "On your other PC, do the same with the same cloud folder. Newer saves already in the cloud are never overwritten by older local ones.":
        "على جهازك الآخر، كرّر الخطوات مع المجلد السحابي نفسه. لن تُستبدل الملفات الأحدث في السحابة بملفات محلية أقدم.",
    "Undo link removes the link, puts your folder back, and copies in anything newer from the cloud.":
        "«إلغاء الربط» يزيل الرابط ويعيد مجلدك وينسخ إليه أي ملفات أحدث من السحابة.",
    "Choose the game's save folder": "اختر مجلد حفظ اللعبة",
    "Choose the cloud folder for this game": "اختر المجلد السحابي لهذه اللعبة",
    "Use Find saves on the Backup page first.": "استخدم «ابحث عن الحفظ» في صفحة الألعاب أولاً.",
    "Choose both folders to get started.": "اختر المجلدين للبدء.",
    "Linked  →  {path}": "مرتبط  ←  {path}", "cloud folder": "المجلد السحابي", "Not linked yet.": "غير مرتبط بعد.",
    "That save folder doesn't exist.": "مجلد الحفظ هذا غير موجود.",
    "Choose the game's save folder (it must exist).": "اختر مجلد حفظ اللعبة (يجب أن يكون موجودًا).",
    "Choose the cloud folder for this game (it must exist).": "اختر المجلد السحابي لهذه اللعبة (يجب أن يكون موجودًا).",
    "That cloud folder looks like the top of a drive. Use a separate folder for each game.\n\nContinue anyway?":
        "يبدو أن هذا المجلد هو المجلد الرئيسي للتخزين. استخدم مجلدًا منفصلًا لكل لعبة.\n\nهل تريد المتابعة على أي حال؟",
    "Close the game first.\n\nSaves in:\n{save}\n\nwill live in:\n{drive}":
        "أغلق اللعبة أولاً.\n\nملفات الحفظ في:\n{save}\n\nستُحفظ في:\n{drive}",
    "This save folder is already linked to that cloud folder.": "مجلد الحفظ هذا مرتبط بالفعل بذلك المجلد السحابي.",
    "Linked to the cloud folder": "تم الربط بالمجلد السحابي",
    "Done. The game now saves into your cloud folder.": "تم. اللعبة تحفظ الآن في مجلدك السحابي.",
    "Linking to the cloud folder…": "جارٍ الربط بالمجلد السحابي…",
    "This save folder isn't linked to a cloud folder.": "مجلد الحفظ هذا غير مرتبط بمجلد سحابي.",
    "Remove the link and put the save folder back?\n\nYour cloud files are not deleted.":
        "إزالة الرابط وإعادة مجلد الحفظ؟\n\nلن تُحذف ملفاتك السحابية.",
    "Link removed and save folder restored": "تمت إزالة الرابط واستعادة مجلد الحفظ",
    "Removing the link…": "جارٍ إزالة الرابط…",

    # about
    "Version {v}": "الإصدار {v}",
    "A free app to find, back up, restore and cloud-sync PC game saves and app data.":
        "تطبيق مجاني لنسخ ملفات حفظ الألعاب وبيانات التطبيقات احتياطيًا واستعادتها ومزامنتها سحابيًا.",
    "Game & App Backup": "نسخ الألعاب والتطبيقات",
    "By ilukezippo (BoYaqoub)  ·  Feedback: ": "بواسطة ilukezippo (BoYaqoub)  ·  الملاحظات: ",
    "GitHub Issues": "GitHub Issues", "More free apps by ilukezippo:  ": "المزيد من التطبيقات المجانية من ilukezippo:  ",
    "Check for updates": "التحقق من التحديثات", "More apps": "تطبيقات أخرى", "GitHub page": "صفحة GitHub",
    "Releases": "الإصدارات", "Donate ❤": "تبرّع ❤",
    "Where save locations come from": "مصدر أماكن الحفظ",
    "PCGamingWiki, the community wiki that documents where PC games keep their saves.":
        "PCGamingWiki: موسوعة مجتمعية توثّق أين تحفظ ألعاب الكمبيوتر ملفاتها.",
    "The Ludusavi manifest by mtkennerly, which packs PCGamingWiki's save locations into one file. The app downloads it once and refreshes it weekly.":
        "قائمة Ludusavi من mtkennerly، وهي تجمع أماكن الحفظ من PCGamingWiki في ملف واحد. يُنزّلها التطبيق مرة واحدة ويحدّثها أسبوعيًا.",
    "Settings and the game list are kept in {path}": "تُحفظ الإعدادات وقائمة الألعاب في {path}",
    "Version {v} is available.\n\nOpen the download page?": "الإصدار {v} متاح.\n\nهل تريد فتح صفحة التنزيل؟",
    "You have the latest version ({v}).": "لديك أحدث إصدار ({v}).",
    "Checking for updates…": "جارٍ التحقق من التحديثات…", "Update check failed: {err}": "فشل التحقق من التحديثات: {err}",
})


if __name__ == "__main__":
    App().mainloop()
