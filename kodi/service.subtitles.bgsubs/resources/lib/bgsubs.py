"""BG субтитри: търсене, оценка, теглене, почистване. Без зависимост от Kodi (тества се и извън него).

Пренесено от subtitles.py на BG Torrent търсачката; guessit е заменен с parse_release().
"""
import html
import io
import math
import os
import re
import threading
import unicodedata
import zipfile
from urllib.parse import quote, urlencode

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
SUB_EXT = {".srt", ".sub", ".ass", ".ssa", ".smi", ".vtt"}

S = requests.Session()
S.headers["User-Agent"] = UA

# Реклами, вмъкнати от сайтовете (НЕ кредити на преводачи)
AD_RE = re.compile(r"opensubtitles|osdb\.link|getray\.app|tryray\.app|advertise your product|"
                   r"become vip|vip member|support us and become", re.I)

# ---------------------------------------------------------------- имена

_BG = dict(zip("абвгдежзийклмнопрстуфхцчшщъьюяѝ",
               ["a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p",
                "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "sht", "a", "y", "yu", "ya", "i"]))
_STOP_PREFIX = re.compile(r"^(the|a|an)\s+")
_EP_RE = re.compile(r"\bs(\d{1,2})\s*ep?\.?\s*(\d{1,3})\b|\b(\d{1,2})x(\d{2,3})[a-z]?\b", re.I)
_EPONLY_RE = re.compile(r"\bep\.?\s*(\d{1,3})\b", re.I)
_SEASON_RE = re.compile(r"\bs(\d{1,2})\b|\bseason\s*(\d{1,2})\b", re.I)
_YEAR_RE = re.compile(r"\b(19\d\d|20\d\d)\b")
_QUALITY_RE = re.compile(r"\b(2160p|1080[pi]|720p|576p|540p|480p|bluray|blu-ray|bdrip|brrip|bdremux|remux|"
                         r"web-?dl|webrip|web|hdtv|hdtvrip|pdtv|dvdrip|dvd[59r]?|tvrip|dvbrip|hdrip|"
                         r"x26[45]|h ?26[45]|hevc|xvid|divx|av1|remastered|extended|unrated|limited|"
                         r"proper|repack|internal|bgaudio|dual|multi)\b", re.I)
_SRC_FAMILY = [("bluray", r"blu-?ray|bdrip|brrip|bdremux|bd5|bd9|bdr"),
               ("web", r"web-?dl|webrip|web|amzn|nf|hmax|dsnp"),
               ("dvd", r"dvdrip|dvd5|dvd9|dvdr|dvd"), ("hdtv", r"hdtv|pdtv|tvrip|dvbrip|hdtvrip")]


def norm(s):
    """Ключ за сравнение: латиница, малки букви, без интервали и пунктуация."""
    if not s:
        return ""
    s = s.lower().replace("&", " and ")
    s = "".join(_BG.get(c) or c for c in s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[\W_]+", " ", s).strip()
    return _STOP_PREFIX.sub("", s).replace(" ", "")


def parse_release(name):
    """'Blade.Runner.2049.2017.1080p.BluRay-GRP' -> {title, year, season, episode}"""
    s = re.sub(r"[._]+", " ", name or "").strip()
    season = episode = year = None
    cut = len(s)
    m = _EP_RE.search(s)
    if m:
        season, episode = int(m.group(1) or m.group(3)), int(m.group(2) or m.group(4))
        cut = min(cut, m.start())
    else:
        m = _SEASON_RE.search(s)
        if m and m.start() > 0:
            season = int(m.group(1) or m.group(2))
            cut = min(cut, m.start())
        e = _EPONLY_RE.search(s)
        if e and e.start() > 0:  # "Arabela ep06" -> сезон 1
            season, episode = season or 1, int(e.group(1))
            cut = min(cut, e.start())
    q =_QUALITY_RE.search(s)
    if q and q.start() > 0:
        cut = min(cut, q.start())
    # годината е последната преди качеството/епизода (Blade Runner 2049 2017 -> 2017)
    years = [y for y in _YEAR_RE.finditer(s) if 0 < y.start() < cut]
    if years:
        year = int(years[-1].group(1))
        cut = min(cut, years[-1].start())
    title = re.sub(r"[\s\-\(\[\{]+$", "", s[:cut]).strip()
    return {"title": title or s, "year": year, "season": season, "episode": episode}


def target_from_path(path):
    """Цел за търсене от пътя на видеото (име на файла; ако е безлично — папката)."""
    path = (path or "").replace("\\", "/").rstrip("/")
    stem = os.path.splitext(path.rsplit("/", 1)[-1])[0]
    parent = path.rsplit("/", 2)[-2] if path.count("/") >= 1 else ""
    p = parse_release(stem)
    release = stem
    if p["year"] is None and p["season"] is None and parent:
        pp = parse_release(parent)
        if pp["year"] is not None or pp["season"] is not None:
            pp["episode"] = p["episode"] if p["episode"] is not None else pp["episode"]
            p, release = pp, "%s %s" % (parent, stem)
    p["release"] = release
    return p


# ---------------------------------------------------------------- доставчици

def _text(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace("\xa0", " ").strip()


def _int(s):
    m = re.search(r"\d+", s or "")
    return int(m.group()) if m else 0


def search_opensubtitles(title, year=None, season=None, episode=None):
    url = "https://www.opensubtitles.org/en/search/sublanguageid-bul/moviename-" + quote(title)
    if season is not None:
        url += "/season-%d" % season
        if episode is not None:
            url += "/episode-%d" % episode
    r = S.get(url + "/simplexml", timeout=20)
    r.raise_for_status()
    out = []
    for block in re.findall(r"<subtitle>(.*?)</subtitle>", r.text, re.S):
        def tag(name):
            m = re.search(r"<%s>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</%s>" % (name, name), block, re.S)
            return html.unescape(m.group(1).strip()) if m else ""
        movie = tag("movie")
        my = re.search(r"\((\d{4})\)\s*$", movie)
        mt = re.match(r'^"([^"]+)"', movie)
        rating = tag("subrating")
        out.append({
            "provider": "opensubtitles", "id": tag("idsubtitle"),
            "title": mt.group(1) if mt else re.sub(r"\s*\(\d{4}\)\s*$", "", movie),
            "year": int(my.group(1)) if my else None, "release": tag("releasename"),
            "cds": _int(tag("files")) or 1, "fps": "", "downloads": 0,
            "rating": float(rating) if re.fullmatch(r"[\d.]+", rating) else 0.0,
            "uploader": tag("user"), "date": tag("subadddate")[:10],
        })
    return out


def search_subsunacs(title, year=None, season=None, episode=None):
    body = urlencode({"m": title, "l": "0", "c": "", "y": str(year or 0), "action": "Търси",
                      "a": "", "d": "", "u": "", "g": "", "t": "Submit", "imdbcheck": ""},
                     encoding="cp1251", errors="ignore")
    r = S.post("https://subsunacs.net/search.php", data=body, timeout=20,
               headers={"Content-Type": "application/x-www-form-urlencoded",
                        "Referer": "https://subsunacs.net/search.php"})
    r.raise_for_status()
    t = r.content.decode("cp1251", "replace")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S):
        m = re.search(r'<a href="/subtitles/([^"/]+)/" class="tooltip" title="([^"]*)">(.*?)</a>'
                      r'(?:<span class="smGray">(.*?)</span>)?', row, re.S)
        if not m:
            continue
        tip = html.unescape(m.group(2))
        info = re.search(r"Инфо:\s*</b>(.*?)</div>", tip, re.S)
        date = re.search(r"Дата:\s*</b>\s*([\d.]+)", tip)
        tds = [_text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        out.append({
            "provider": "subsunacs", "id": m.group(1), "title": _text(m.group(3)),
            "year": _int(m.group(4)) or None,
            "release": _text((info.group(1) if info else "").replace("<br>", " | ")).strip(" |"),
            "cds": _int(tds[1]) if len(tds) > 1 else 1, "fps": tds[2] if len(tds) > 2 else "",
            "uploader": tds[5] if len(tds) > 5 else "", "downloads": _int(tds[6]) if len(tds) > 6 else 0,
            "rating": 0.0, "date": date.group(1) if date else "",
        })
    return out


def search_sab(title, year=None, season=None, episode=None):
    url = "http://subs.sab.bz/index.php?act=search&movie=" + quote(title.encode("cp1251", "ignore"))
    r = S.get(url, timeout=20)
    r.raise_for_status()
    t = r.content.decode("cp1251", "replace")
    out = []
    for row in re.findall(r'<tr class="subs-row">(.*?)</tr>', t, re.S):
        m = re.search(r'attach_id=(\d+)"[^>]*onMouseover="ddrivetip\(\'(.*?)\',\'#\w+\'\)"[^>]*>(.*?)</a>'
                      r"\s*(?:\((\d{4})\))?", row, re.S)
        if not m:
            continue
        tds = [_text(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        tip = html.unescape(m.group(2).replace("\\'", "'"))
        info = re.search(r"Доп\. инфо</b>:\s*(.*?)<br", tip, re.S)
        # колони: ... | заглавие | дата | език | CD | fps | качил | imdb | тегления
        i = next((k for k, x in enumerate(tds) if x.startswith(_text(m.group(3)))), 3)
        lang = tds[i + 2] if len(tds) > i + 2 else ""
        if lang and "Български" not in lang:
            continue
        out.append({
            "provider": "sab", "id": m.group(1), "title": _text(m.group(3)),
            "year": int(m.group(4)) if m.group(4) else None,
            "release": _text(info.group(1)) if info else "",
            "date": tds[i + 1] if len(tds) > i + 1 else "", "cds": _int(tds[i + 3]) if len(tds) > i + 3 else 1,
            "fps": tds[i + 4] if len(tds) > i + 4 else "", "uploader": tds[i + 5] if len(tds) > i + 5 else "",
            "downloads": _int(tds[i + 7]) if len(tds) > i + 7 else 0, "rating": 0.0,
        })
    return out


PROVIDERS = {"opensubtitles": search_opensubtitles, "subsunacs": search_subsunacs, "sab": search_sab}
PROVIDER_LABEL = {"opensubtitles": "OpenSubtitles", "subsunacs": "Subsunacs", "sab": "SAB"}


def download_url(provider, sid):
    sid = str(sid)
    if provider == "opensubtitles" and sid.isdigit():
        return "https://dl.opensubtitles.org/en/download/subad/" + sid, "https://www.opensubtitles.org/"
    if provider == "subsunacs" and re.fullmatch(r"[\w.\-]+", sid):
        return "https://subsunacs.net/subtitles/%s/" % sid, "https://subsunacs.net/search.php"
    if provider == "sab" and sid.isdigit():
        return ("http://subs.sab.bz/index.php?act=download&attach_id=" + sid,
                "http://subs.sab.bz/index.php?act=search")
    raise ValueError("unknown provider/id")


# ---------------------------------------------------------------- оценка

def _tokens(s):
    return {t for t in re.split(r"[\W_]+", (s or "").lower()) if t}


def _family(s):
    s = (s or "").lower()
    for fam, rx in _SRC_FAMILY:
        if re.search(r"\b(%s)\b" % rx, s):
            return fam
    return None


def _group(name):
    m = re.search(r"-([A-Za-z0-9]+)(?:\.[a-z0-9]{2,4})?$", name or "")
    return m.group(1).lower() if m else None


def release_match(res, tgt):
    """True, ако субтитърът е за същата release група (за иконата „синхронизирани“)."""
    g = _group(tgt.get("release"))
    return bool(g and g in _tokens(res.get("release")))


def score(res, tgt):
    s = 0.0
    text = "%s %s" % (res["title"], res["release"])
    if tgt.get("year") and res.get("year"):
        s += 3 if abs(tgt["year"] - res["year"]) <= 1 else -6
    nt, nr = norm(tgt.get("title")), norm(res["title"])
    s += 3 if nt == nr else (1 if nt and nt in norm(text) else -3)
    eps = [(int(a or c), int(b or d)) for a, b, c, d in _EP_RE.findall(text)]
    if tgt.get("episode") is not None:
        want = (tgt.get("season") or 1, tgt["episode"])
        if want in eps:
            s += 6
        elif eps:
            return -99
        else:
            s -= 4  # търсим епизод, а резултатът не казва кой
    elif eps and tgt.get("season") is None:
        s -= 10
    tr, rr = tgt.get("release") or "", res["release"] or ""
    if release_match(res, tgt):
        s += 4
    if _family(tr) and _family(tr) == _family(rr):
        s += 2
    for q in ("2160p", "1080p", "720p"):
        if q in tr.lower() and q in rr.lower():
            s += 1
    s += min(2.0, math.log10(res.get("downloads", 0) + 1) / 2)
    return round(s, 1)


def search_all(tgt, providers=None):
    """-> (резултати, сортирани по оценка; грешки по доставчик)"""
    title = tgt.get("title") or ""
    results, errors, threads = [], {}, []

    def run(name, fn):
        try:
            results.extend(fn(title, tgt.get("year"), tgt.get("season"), tgt.get("episode")))
        except Exception as e:
            errors[name] = str(e)[:200]

    for name, fn in PROVIDERS.items():
        if providers is not None and name not in providers:
            continue
        th = threading.Thread(target=run, args=(name, fn))
        th.start()
        threads.append(th)
    for th in threads:
        th.join(40)
    for r in results:
        r["score"] = score(r, tgt)
    results = [r for r in results if r["score"] > -50]
    results.sort(key=lambda r: (-r["score"], -(r.get("downloads") or 0)))
    return results, errors


# ---------------------------------------------------------------- теглене и обработка

def fetch(provider, sid):
    """-> (bytes, име на файла)"""
    url, ref = download_url(provider, sid)
    r = S.get(url, timeout=40, headers={"Referer": ref})
    r.raise_for_status()
    ctype = r.headers.get("Content-Type", "")
    if "text/html" in ctype or r.content[:15].lower().startswith((b"<!doctype", b"<html")):
        raise RuntimeError("%s returned a page instead of a file (limit or captcha)" % provider)
    m = re.search(r'filename\*?="?([^";]+)', r.headers.get("Content-Disposition", ""))
    return r.content, (m.group(1) if m else "%s_%s" % (provider, sid))


def archive_kind(data):
    if data[:2] == b"PK":
        return "zip"
    if data[:4] == b"Rar!":
        return "rar"
    if data[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z"
    return None


def unzip_subs(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return [(os.path.basename(n), z.read(n)) for n in z.namelist()
                if os.path.splitext(n)[1].lower() in SUB_EXT and not n.endswith("/")]


def to_text(b):
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if b.startswith(bom):
            return b.decode(enc, "replace")
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp1251", "replace")


def clean_ads(text, ext):
    """Маха вмъкнатите реклами. За SRT — цели реплики с преномериране."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    removed = 0
    if ext == ".srt":
        blocks = [b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
        keep = [b for b in blocks if not AD_RE.search(b)]
        removed = len(blocks) - len(keep)
        out = []
        for i, b in enumerate(keep, 1):
            lines = b.split("\n")
            if lines[0].strip().isdigit():
                lines[0] = str(i)
            out.append("\n".join(lines))
        text = "\n\n".join(out) + "\n"
    else:
        lines = text.split("\n")
        keep = [ln for ln in lines if not AD_RE.search(ln)]
        removed = len(lines) - len(keep)
        text = "\n".join(keep)
    return text, removed


def pick_file(files, tgt):
    """От [(име, bytes)] — файлът, който най-добре пасва на целта (епизод/CD)."""
    if len(files) == 1:
        return files[0]
    best, best_s = files[0], -1e9
    for name, data in files:
        s = score({"title": tgt.get("title") or "", "release": name, "year": None, "downloads": 0}, tgt)
        if s > best_s:
            best, best_s = (name, data), s
    return best
