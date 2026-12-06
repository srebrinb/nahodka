"""Разпознаване на имена и ключове за съпоставяне торент <-> библиотека."""
import re
import unicodedata

from guessit import guessit

_BG = dict(zip("абвгдежзийклмнопрстуфхцчшщъьюяѝ",
               ["a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p",
                "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "sht", "a", "y", "yu", "ya", "i"]))
_RU = {"ы": "y", "э": "e", "ё": "yo"}
_STOP_PREFIX = re.compile(r"^(the|a|an)\s+")


def norm(s):
    """Ключ за сравнение: латиница, малки букви, без интервали и пунктуация."""
    if not s:
        return ""
    s = s.lower().replace("&", " and ")
    s = "".join(_BG.get(c) or _RU.get(c) or c for c in s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[\W_]+", " ", s).strip()
    s = _STOP_PREFIX.sub("", s)
    return s.replace(" ", "")


def _first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


def parse_name(name):
    """guessit -> компактен речник. kind: movie | episode | season."""
    try:
        g = guessit(name)
    except Exception:
        return {"title": name, "kind": "movie"}
    title = g.get("title") or name
    if isinstance(title, list):
        title = " ".join(title)
    season, episode = _first(g.get("season")), _first(g.get("episode"))
    season = season if isinstance(season, int) else None
    episode = episode if isinstance(episode, int) else None
    if g.get("type") == "episode" or season is not None:
        kind = "episode" if episode is not None else "season"
        if season is None:
            season = 1
    else:
        kind = "movie"
    vc = g.get("video_codec")
    return {
        "title": str(title),
        "year": _first(g.get("year")),
        "season": season,
        "episode": episode,
        "kind": kind,
        "res": str(g.get("screen_size") or ""),
        "vcodec": str(_first(vc) or ""),
        "src": str(_first(g.get("source")) or ""),
    }


_YEAR_RE = re.compile(r"[\(\[]((?:19|20)\d\d)[\)\]\-–]")
_DESC_JUNK = re.compile(r"[\(\[][^\)\]]*[\)\]]|\b[sс]\d{1,2}([eе]\d{1,3})?\b|\bеп?\d+\b|\bep\d+\b", re.I)


def desc_alts(desc):
    """'Cape Fear / Нос Страх (1991)' -> (['capefear','nosstrah'], 1991)"""
    if not desc:
        return [], None
    m = _YEAR_RE.search(desc)
    year = int(m.group(1)) if m else None
    alts = []
    for part in desc.split(" / "):
        k = norm(_DESC_JUNK.sub(" ", part))
        if len(k) >= 2 and k not in alts:
            alts.append(k)
    return alts[:4], year


def torrent_keys(ntitle, alts, year, season, episode, kind):
    """Ключове на торент (всички се смятат за 'силни')."""
    names = [n for n in [ntitle, *alts] if n]
    keys = set()
    for n in names:
        if kind in ("episode", "season") and season is not None:
            keys.add(f"{n}|S{season:02d}")
            if episode is not None:
                keys.add(f"{n}|S{season:02d}E{episode:02d}")
        elif year:
            keys.add(f"{n}|{year}")
    return keys, set(names)


def library_keys(names, years, season=None, episode=None):
    """Ключове за един файл от библиотеката. Годините се допускат ±1."""
    strong, weak = set(), set()
    for n in filter(None, (norm(x) for x in names)):
        weak.add(n)
        if season is not None:
            strong.add(f"{n}|S{season:02d}")
            if episode is not None:
                strong.add(f"{n}|S{season:02d}E{episode:02d}")
        for y in years:
            if y:
                for d in (-1, 0, 1):
                    strong.add(f"{n}|{y + d}")
    return strong, weak


_UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}


def parse_size(s):
    try:
        num, unit = str(s).split()
        return int(float(num) * _UNITS[unit.upper()])
    except Exception:
        return 0
