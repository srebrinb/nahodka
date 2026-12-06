"""BG субтитри: търсене (opensubtitles.org, subsunacs.net, subs.sab.bz), теглене, почистване, поставяне."""
import html
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from urllib.parse import quote, urlencode

import requests

import config
from common import norm, parse_name

S = requests.Session()
S.headers["User-Agent"] = config.HTTP_UA
_cache, _cache_lock = {}, threading.Lock()
CACHE_TTL = 1800

# Реклами, вмъкнати от сайтовете (НЕ кредити на преводачи)
AD_RE = re.compile(r"opensubtitles|osdb\.link|getray\.app|tryray\.app|advertise your product|"
                   r"become vip|vip member|support us and become", re.I)


def _cached(key, fn):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (time.time(), val)
    return val


def _text(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace("\xa0", " ").strip()


def _int(s):
    m = re.search(r"\d+", s or "")
    return int(m.group()) if m else 0


# ---------------------------------------------------------------- доставчици

def search_opensubtitles(title, year=None, season=None, episode=None):
    url = f"https://www.opensubtitles.org/en/search/sublanguageid-bul/moviename-{quote(title)}"
    if season is not None:
        url += f"/season-{season}"
        if episode is not None:
            url += f"/episode-{episode}"
    r = S.get(url + "/simplexml", timeout=20)
    r.raise_for_status()
    out = []
    for block in re.findall(r"<subtitle>(.*?)</subtitle>", r.text, re.S):
        def tag(name):
            m = re.search(rf"<{name}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{name}>", block, re.S)
            return html.unescape(m.group(1).strip()) if m else ""
        movie = tag("movie")
        my = re.search(r"\((\d{4})\)\s*$", movie)
        mt = re.match(r'^"([^"]+)"', movie)
        out.append({
            "provider": "opensubtitles", "id": tag("idsubtitle"),
            "title": mt.group(1) if mt else re.sub(r"\s*\(\d{4}\)\s*$", "", movie),
            "year": int(my.group(1)) if my else None, "release": tag("releasename"),
            "cds": _int(tag("files")) or 1, "fps": "", "downloads": 0,
            "uploader": tag("user"), "date": tag("subadddate")[:10], "format": tag("format"),
            "page": "https://www.opensubtitles.org" + tag("detail"),
        })
    return out


def search_subsunacs(title, year=None, season=None, episode=None):
    body = urlencode({"m": title, "l": "0", "c": "", "y": str(year or 0), "action": "Търси",
                      "a": "", "d": "", "u": "", "g": "", "t": "Submit", "imdbcheck": ""},
                     encoding="cp1251")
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
            "date": date.group(1) if date else "", "format": "",
            "page": f"https://subsunacs.net/subtitles/{m.group(1)}/!",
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
            "downloads": _int(tds[i + 7]) if len(tds) > i + 7 else 0, "format": "",
            "page": f"http://subs.sab.bz/index.php?act=details&attach_id={m.group(1)}",
        })
    return out


PROVIDERS = {"opensubtitles": search_opensubtitles, "subsunacs": search_subsunacs, "sab": search_sab}


def download_url(provider, sid):
    sid = str(sid)
    if provider == "opensubtitles" and sid.isdigit():
        return f"https://dl.opensubtitles.org/en/download/subad/{sid}", "https://www.opensubtitles.org/"
    if provider == "subsunacs" and re.fullmatch(r"[\w.\-]+", sid):
        return f"https://subsunacs.net/subtitles/{sid}/", "https://subsunacs.net/search.php"
    if provider == "sab" and sid.isdigit():
        return (f"http://subs.sab.bz/index.php?act=download&attach_id={sid}",
                "http://subs.sab.bz/index.php?act=search")
    raise ValueError("непознат доставчик/id")


# ---------------------------------------------------------------- цел и оценка

_SRC_FAMILY = [("bluray", r"blu-?ray|bdrip|brrip|bdremux|bd5|bd9|bdr"), ("web", r"web-?dl|webrip|web|amzn|nf|hmax|dsnp"),
               ("dvd", r"dvdrip|dvd5|dvd9|dvdr|dvd"), ("hdtv", r"hdtv|pdtv|tvrip|dvbrip|hdtvrip")]
_EP_RE = re.compile(r"\bs(\d{1,2})\s*e(\d{1,3})\b|\b(\d{1,2})x(\d{2,3})\b", re.I)


def _tokens(s):
    return {t for t in re.split(r"[\W_]+", (s or "").lower()) if t}


def _family(s):
    s = (s or "").lower()
    for fam, rx in _SRC_FAMILY:
        if re.search(rf"\b({rx})\b", s):
            return fam
    return None


def _group(name):
    m = re.search(r"-([A-Za-z0-9]+)(?:\.[a-z0-9]{2,4})?$", name or "")
    return m.group(1).lower() if m else None


def target_from_path(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    parent = os.path.basename(os.path.dirname(path))
    p = parse_name(stem)
    if not p.get("year") and p.get("season") is None and parent:
        pp = parse_name(parent)
        if pp.get("year") or pp.get("season") is not None:
            p = {**pp, "episode": p.get("episode") or pp.get("episode")}
    return target_from_parse(p, stem if p.get("year") or p.get("season") is not None else f"{parent} {stem}")


def target_from_parse(p, release):
    return {"title": p.get("title"), "year": p.get("year"), "season": p.get("season"),
            "episode": p.get("episode"), "release": release}


def score(res, tgt):
    s = 0.0
    text = f'{res["title"]} {res["release"]}'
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
    g = _group(tr)
    if g and g in _tokens(rr):
        s += 4
    if _family(tr) and _family(tr) == _family(rr):
        s += 2
    for q in ("2160p", "1080p", "720p"):
        if q in tr.lower() and q in rr.lower():
            s += 1
    s += min(2.0, math.log10(res.get("downloads", 0) + 1) / 2)
    return round(s, 1)


def search_all(tgt, providers=None):
    """-> (резултати сортирани по оценка, грешки по доставчик)"""
    title = tgt.get("title") or ""
    results, errors = [], {}
    threads = []

    def run(name, fn):
        key = (name, title.lower(), tgt.get("year"), tgt.get("season"), tgt.get("episode"))
        try:
            results.extend(_cached(key, lambda: fn(title, tgt.get("year"), tgt.get("season"), tgt.get("episode"))))
        except Exception as e:
            errors[name] = str(e)[:200]

    for name, fn in PROVIDERS.items():
        if providers and name not in providers:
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
    url, ref = download_url(provider, sid)
    r = S.get(url, timeout=40, headers={"Referer": ref})
    r.raise_for_status()
    ctype = r.headers.get("Content-Type", "")
    if "text/html" in ctype or r.content[:15].lower().startswith((b"<!doctype", b"<html")):
        raise RuntimeError(f"{provider} върна страница вместо файл (лимит или капча) — опитай друг сайт")
    m = re.search(r'filename\*?="?([^";]+)', r.headers.get("Content-Disposition", ""))
    return r.content, (m.group(1) if m else f"{provider}_{sid}")


def _extract_archive(data, fname):
    """-> [(име, bytes)] на субтитрите вътре."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return [(os.path.basename(n), z.read(n)) for n in z.namelist()
                    if os.path.splitext(n)[1].lower() in config.SUB_EXT and not n.endswith("/")]
    if data[:4] == b"Rar!" or data[:6] == b"7z\xbc\xaf\x27\x1c":
        config.SUBS_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.mkdtemp(dir=config.SUBS_CACHE)
        try:
            arc = os.path.join(tmp, "a.bin")
            out = os.path.join(tmp, "x")
            os.mkdir(out)
            with open(arc, "wb") as f:
                f.write(data)
            # libarchive: tar.exe в Windows, bsdtar в Linux (Docker образа); 7-Zip е резервен вариант
            tar = (os.path.join(os.environ["SystemRoot"], "System32", "tar.exe") if os.name == "nt"
                   else shutil.which("bsdtar"))
            ok = bool(tar) and subprocess.run([tar, "-xf", arc, "-C", out], capture_output=True).returncode == 0
            seven = config.SEVEN_ZIP if os.name == "nt" else shutil.which("7z")
            if not ok and seven and os.path.exists(seven):
                subprocess.run([seven, "x", "-y", f"-o{out}", arc], capture_output=True)
            found = []
            for dp, _, fns in os.walk(out):
                for fn in fns:
                    if os.path.splitext(fn)[1].lower() in config.SUB_EXT:
                        with open(os.path.join(dp, fn), "rb") as f:
                            found.append((fn, f.read()))
            return found
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    ext = os.path.splitext(fname)[1].lower()
    return [(fname, data)] if ext in config.SUB_EXT else []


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
        keep = []
        for b in blocks:
            if AD_RE.search(b):
                removed += 1
            else:
                keep.append(b)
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


def _pick_file(files, tgt):
    if len(files) == 1:
        return files[0]
    best, best_s = files[0], -1e9
    for name, data in files:
        s = score({"title": tgt.get("title") or "", "release": name, "year": None, "downloads": 0}, tgt)
        if s > best_s:
            best, best_s = (name, data), s
    return best


def existing_subs(video):
    d, stem = os.path.dirname(video), os.path.splitext(os.path.basename(video))[0].lower()
    try:
        return [f for f in os.listdir(d) if f.lower().startswith(stem) and
                os.path.splitext(f)[1].lower() in config.SUB_EXT]
    except OSError:
        return []


def place(video, provider, sid, tgt=None):
    """Тегли субтитъра и го слага до видеото като <име>.bg.srt. -> съобщение."""
    tgt = tgt or target_from_path(video)
    data, fname = fetch(provider, sid)
    files = _extract_archive(data, fname)
    if not files:
        raise RuntimeError(f"В архива {fname} няма субтитри")
    name, raw = _pick_file(files, tgt)
    ext = os.path.splitext(name)[1].lower()
    text, removed = clean_ads(to_text(raw), ext)
    base = os.path.splitext(video)[0] + config.SUB_LANG_SUFFIX
    dest, n = base + ext, 2
    while os.path.exists(dest):
        dest, n = f"{base}.{n}{ext}", n + 1
    with open(dest, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(text)
    msg = f"Записан {os.path.basename(dest)}"
    if removed:
        msg += f" (махнати реклами: {removed})"
    if len(files) > 1:
        msg += f"; от архива с {len(files)} файла е избран {name}"
    return msg, dest
