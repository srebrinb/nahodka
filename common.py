"""Разпознаване на имена и ключове за съпоставяне торент <-> библиотека."""
import re
import unicodedata
from urllib.parse import unquote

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


_LOOSE_SUB = (("kh", "h"), ("ph", "f"), ("ck", "k"), ("q", "k"), ("w", "v"), ("x", "ks"), ("sht", "st"),
              ("tz", "ts"), ("dzh", "dj"), ("zh", "j"))


def loose(s):
    """Ключ, който прощава разликите в транслитерацията: съгласните остават, групите гласни (и j/y) стават
    една 'a'. 'Приятелят' == 'Prijateljat' == 'pratalat', 'Макфадън' == 'Makfadyn'."""
    s = norm(s)
    for a, b in _LOOSE_SUB:
        s = s.replace(a, b)
    s = re.sub(r"[aeiouyj]+", "a", s)
    return re.sub(r"(.)\1+", r"\1", s)


def translit(s):
    """Кирилица -> латиница, интервалите остават („под игото“ -> „pod igoto“)."""
    return "".join(_BG.get(c, _BG.get(c.lower(), c)) for c in s or "")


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


# ---------------------------------------------------------------- книги и софтуер (без guessit)

_CYR_RE = re.compile(r"[а-яА-Я]")
_YEAR_ANY = re.compile(r"\b((?:19|20)\d\d)\b")
_BOOK_FMT = re.compile(r"\b(epub|pdf|fb2|mobi|azw3?|djvu|cbr|cbz|m4b|mp3|flac|docx?|rtf|txt|lit)\b", re.I)
_AUDIO_RE = re.compile(r"audio\s*-?book|аудио\s*-?книга|\bm4b\b|\bmp3\b|\bflac\b|прочит", re.I)
_MAG_RE = re.compile(r"magazine|списани|spisanie|weekly\s+(comic\s+)?pack|\bissue\b|\bброй\b|\bbroi\b|"
                     r"\bno\.?\s?\d+\b|pc gamer|national geographic|bg-science|\b(19|20)\d\d \d\d \d\d\b", re.I)
_COMIC_RE = re.compile(r"\bcomics?\b|комикс|\bmanga\b|манга|\bmarvel\b|\bdc\b|\bcb[rz]\b", re.I)
_BOOK_JUNK = re.compile(r"[\(\[][^\)\]]*[\)\]]|„|“|\"|«|»|\b(e-?book|книга|audio\s*-?book|аудио\s*-?книга|"
                        r"book\s*\d+|bg|pdf|epub|fb2|mobi|azw3?|djvu|m4b|mp3|docx?|rtf|txt)\b", re.I)
_NAME_WORD = re.compile(r"^([A-ZА-Я][\w'’.-]*|[A-ZА-Я]\.?)$")


def _name_like(s):
    """„Фрида Макфадън“, „Ж. Желев“, „J. R. R. Tolkien“: 2–4 думи с главна буква, без цифри."""
    w = s.split()
    return 2 <= len(w) <= 4 and not re.search(r"\d", s) and all(_NAME_WORD.match(x) for x in w)


def book_kind(text):
    if _MAG_RE.search(text):
        return "magazine"
    if _AUDIO_RE.search(text):
        return "audiobook"
    if _COMIC_RE.search(text):
        return "comic"
    return "book"


def parse_book(title, desc="", cat2=""):
    """'Frida Makfadyn - Prijateljat' + 'Фрида Макфадън - Приятелят (2025)' ->
    {kind, title, author, year, fmt}. Описанието (обикновено на кирилица) е с предимство."""
    both = f"{title} {desc}"
    kind = "audiobook" if "audio" in cat2.lower() and not _MAG_RE.search(both) else book_kind(both)
    src = desc if desc and _CYR_RE.search(desc) and len(desc) < 200 else title
    m = _YEAR_ANY.search(src) or _YEAR_ANY.search(title)
    year = int(m.group(1)) if m else None
    fm = _BOOK_FMT.search(both)
    clean = re.sub(r"\s+", " ", _BOOK_JUNK.sub(" ", src))
    clean = re.sub(r"(\s*[-–—]\s*){2,}", " - ", clean).strip(" -–—,.")
    if kind == "magazine":
        return {"kind": kind, "title": clean or title, "author": "", "year": year,
                "fmt": fm.group(1).upper() if fm else ""}
    if year:
        clean = re.sub(rf"\b{year}\b", " ", clean).strip(" -–—,.")
    parts = [p.strip(" ,.") for p in re.split(r"\s+[-–—]\s+", clean) if p.strip(" ,.")]
    author, work = "", clean
    by = re.match(r"(.+?)\s+by\s+(.+)$", clean, re.I)   # „Dune by Frank Herbert“
    if by and _name_like(by.group(2)):
        author, work = by.group(2), by.group(1)
    elif len(parts) >= 2:
        if _name_like(parts[0]):            # Замунда: „Автор - Заглавие“
            author, work = parts[0], " - ".join(parts[1:])
        elif _name_like(parts[-1]):         # АренаBG: „Заглавие – Автор“
            author, work = parts[-1], " - ".join(parts[:-1])
    return {"kind": kind, "title": re.sub(r"\s+", " ", work).strip() or title, "author": author,
            "year": year, "fmt": fm.group(1).upper() if fm else ""}


_VER_RE = re.compile(r"(?:\bv(?:er(?:sion)?)?\.?\s?|\bbuild\s|\bb)(\d+(?:[ ._-]\d+)*[a-z]?)\b|"
                     r"\b(\d{1,4}(?:[ .]\d+){1,4})\b", re.I)
_SOFT_JUNK = re.compile(r"\b(final|portable|multilingual|multi\d*|incl|keygen|keymaker|crack(ed)?|pre-?cracked|"
                        r"patch(ed)?|repack|retail|setup|x86|x64|x32|win(32|64)?|32-?bit|64-?bit|iso|bg|eng?|"
                        r"premium|pro\s*mod|mod|apk|full|activated)\b.*$", re.I)
# „The Talos Principle-CPY“, „GRID 2 PS3-STRiKE“: група на сцената (поне 2 главни букви)
_SCENE_GRP = re.compile(r"(\s+PS[2-5])?-(?=\w*[A-Z]\w*[A-Z])[A-Za-z0-9]{2,10}$")
_PLATFORM = [("Android", re.compile(r"android|\bapk\b", re.I)), ("Mac", re.compile(r"\bmac(os)?\b|osx", re.I)),
             ("Linux", re.compile(r"linux|wine|proton", re.I)), ("PS", re.compile(r"\bps[2-5]?\b|playstation", re.I)),
             ("Xbox", re.compile(r"xbox", re.I)), ("x64", re.compile(r"x64|x86[-_ ]?64|amd64|win64|64-?bit", re.I)),
             ("x86", re.compile(r"x86|win32|32-?bit", re.I))]


def parse_soft(title, desc="", cat2=""):
    """'Battle Brothers: Supporter Edition v1.4.0.44 + DLC [GOG]' -> {title, ver, platform, year}."""
    if "%" in title:
        title = unquote(title)
    if " " not in title.strip():     # „LibreOffice_24.8.4_Win_x86-64.msi“ — име на файл
        title = re.sub(r"\.(msi|exe|zip|7z|rar|dmg|pkg|deb|rpm|apk|appimage|iso|tar\.\w+)$", "", title, flags=re.I)
        title = re.sub(r"_+", " ", title)
    src = desc if desc and len(desc) < 200 else title
    name = re.split(r"\s[\(\[]|\s\+\s|\s[-–]\s|\{", src)[0]
    m = _VER_RE.search(name)
    ver = ""
    if m:
        ver = (m.group(1) or m.group(2) or "").replace(" ", ".").replace("_", ".")
        # „Adobe Dimension 2020“: самотна година е част от името
        if not m.group(1) and re.fullmatch(r"(19|20)\d\d", ver):
            ver = ""
        else:
            name = name[:m.start()]
    if not ver:
        vm = _VER_RE.search(src[len(name):] if src.startswith(name) else src)
        if vm and vm.group(1):
            ver = vm.group(1).replace(" ", ".")
    name = _SOFT_JUNK.sub("", name)
    name = _SCENE_GRP.sub("", name)
    name = re.sub(r"[\s:.,-]+$", "", re.sub(r"\s+", " ", name)).strip() or title
    plat = cat2 if cat2 in ("Linux", "Mac", "PS", "Xbox") else ""
    if not plat:
        plat = next((p for p, rx in _PLATFORM if rx.search(f"{title} {desc}")), "")
    ym = re.search(r"\((19|20)\d\d\)", src)
    return {"title": name, "ver": ver, "platform": plat, "year": int(ym.group(0)[1:5]) if ym else None}


_UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}


def parse_size(s):
    try:
        num, unit = str(s).split()
        return int(float(num) * _UNITS[unit.upper()])
    except Exception:
        return 0
