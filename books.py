"""Отворени архиви с книги и аудиокниги: търсене и теглене в OTHER_DIR.

Само легални източници: Читанка, Project Gutenberg, Standard Ebooks, Internet Archive (само курирани
библиотечни колекции, без заемите) и LibriVox. Защити (Cloudflare, токени, лимити) не се заобикалят:
такъв резултат се отваря в браузъра (direct=False).

URL за теглене се строи на сървъра от provider + id + fmt; от клиента не се приема адрес.
"""
import os
import re
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests

import config
from common import norm, translit

TIMEOUT = 25
MAX_BYTES = 3 * 1024 ** 3
S = requests.Session()
S.headers["User-Agent"] = config.HTTP_UA

_CYR = re.compile(r"[а-яА-Я]")


def _year(v):
    m = re.search(r"\d{4}", str(v or ""))
    return int(m.group(0)) if m else None


def _item(provider, id, title, author="", year=None, lang="", formats=(), url="", kind="book",
          direct=True, links=None, note=""):
    return {"provider": provider, "id": str(id), "title": title or "", "author": author or "",
            "year": year, "lang": lang or "", "formats": list(formats), "url": url, "kind": kind,
            "direct": direct, "links": links or {}, "note": note}


# ---------------------------------------------------------------- Читанка

CH = "https://chitanka.info"
CH_FORMATS = ["epub", "fb2.zip", "txt.zip"]


def _ch_book(b):
    if b.get("removedNotice"):
        return None
    fm = [f for f in CH_FORMATS if f in (b.get("formats") or CH_FORMATS)]
    author = b.get("titleAuthor") or ", ".join(a["name"] for a in b.get("authors") or [])
    return _item("chitanka", f"b{b['id']}-{b['slug']}", b.get("title"), author, _year(b.get("year")),
                 (b.get("lang") or {}).get("code", ""), fm, f"{CH}/book/{b['id']}-{b['slug']}")


def _ch_text(t):
    if t.get("removedNotice"):
        return None
    slug = f"{t['id']}-{t['slug']}"
    author = ", ".join(a["name"] for a in t.get("authors") or [])
    # текстовете са зад Cloudflare проверка -> само в браузъра
    return _item("chitanka", f"t{slug}", t.get("title"), author, _year(t.get("year")),
                 (t.get("lang") or {}).get("code", ""), ["epub", "fb2.zip"], f"{CH}/text/{slug}",
                 direct=False, links={f: f"{CH}/text/{slug}.{f}" for f in ("epub", "fb2.zip")},
                 note="произведение (не книга): тегли се през браузъра")


def search_chitanka(q, kind):
    if kind == "audiobook":
        return []
    out = []
    j = S.get(f"{CH}/books/search.json", params={"q": q}, timeout=TIMEOUT).json()
    out += [_ch_book(b) for b in j.get("books") or []]
    j = S.get(f"{CH}/texts/search.json", params={"q": q}, timeout=TIMEOUT).json()
    out += [_ch_text(t) for t in (j.get("texts") or [])[:30]]
    # автор: книгите на най-близките съвпадения
    if len(norm(q)) >= 4:
        j = S.get(f"{CH}/search.json", params={"q": q}, timeout=TIMEOUT).json()
        nq = norm(q)
        persons = [p for p in (j.get("result") or {}).get("persons") or []
                   if p.get("isAuthor") and (nq in norm(p.get("name")) or nq in norm(p.get("origName")))]
        for p in persons[:2]:
            pj = S.get(f"{CH}/person/{p['slug']}.json", timeout=TIMEOUT).json()
            out += [_ch_book(b) for b in (pj.get("books") or [])[:60]]
    seen, res = set(), []
    for it in out:
        if it and it["id"] not in seen:
            seen.add(it["id"])
            res.append(it)
    return res


def url_chitanka(id, fmt):
    m = re.fullmatch(r"b(\d+-[\w-]+)", id)
    if not m or fmt not in CH_FORMATS:
        raise ValueError("невалиден id/формат за Читанка")
    return f"{CH}/book/{m.group(1)}.{fmt}"


# ---------------------------------------------------------------- Project Gutenberg

PG = "https://www.gutenberg.org"
PG_FORMATS = {"epub": "epub3.images", "azw3": "kf8.images", "txt": "txt.utf-8"}
_ATOM = "{http://www.w3.org/2005/Atom}"


def search_gutenberg(q, kind):
    if kind == "audiobook":
        return []
    r = S.get(f"{PG}/ebooks/search.opds/", params={"query": q}, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for e in ET.fromstring(r.content).iter(_ATOM + "entry"):
        m = re.search(r"/ebooks/(\d+)\.opds$", e.findtext(_ATOM + "id") or "")
        if not m:
            continue
        bid = m.group(1)
        author = e.findtext(_ATOM + "content") or ""
        if re.fullmatch(r"\d+ downloads?", author.strip()):   # без автор OPDS дава броя тегления
            author = ""
        out.append(_item("gutenberg", bid, e.findtext(_ATOM + "title"), author,
                         None, "", list(PG_FORMATS), f"{PG}/ebooks/{bid}"))
    return out


def url_gutenberg(id, fmt):
    if not id.isdigit() or fmt not in PG_FORMATS:
        raise ValueError("невалиден id/формат за Gutenberg")
    return f"{PG}/ebooks/{id}.{PG_FORMATS[fmt]}"


# ---------------------------------------------------------------- Standard Ebooks (само в браузъра)

SE = "https://standardebooks.org"
_SE_LI = re.compile(r'<li typeof="schema:Book" about="(/ebooks/[^"]+)">(.*?)</li>', re.S)


def search_standardebooks(q, kind):
    if kind == "audiobook" or _CYR.search(q):
        return []
    r = S.get(f"{SE}/ebooks", params={"query": q, "per-page": 24}, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for path, body in _SE_LI.findall(r.text):
        name = re.search(r'property="schema:name">([^<]+)<', body)
        authors = re.findall(r'property="schema:author".*?<span property="schema:name">([^<]+)<', body, re.S)
        slug = path[len("/ebooks/"):]
        base = f"{SE}{path}/downloads/{slug.replace('/', '_')}"
        # ръчният клик в браузъра минава през тяхната страница „Download started“ – така е редно
        out.append(_item("standardebooks", slug, _html(name.group(1)) if name else slug,
                         ", ".join(_html(a) for a in authors), None, "en", ["epub", "azw3", "kepub"],
                         f"{SE}{path}", direct=False,
                         links={"epub": base + ".epub", "azw3": base + ".azw3", "kepub": base + ".kepub.epub"},
                         note="Standard Ebooks: тегли се през браузъра"))
    return out


def _html(s):
    return (s.replace("&amp;", "&").replace("&#039;", "'").replace("&quot;", '"')
            .replace("&lt;", "<").replace("&gt;", ">"))


# ---------------------------------------------------------------- Internet Archive

IA = "https://archive.org"
# Само сканирания на библиотеки (стари, обществено достояние). Полето за лиценз се попълва от качващия и
# не е надеждно (има пиратски качвания с „public domain“), затова не се ползва.
IA_COLLECTIONS = ("americana OR toronto OR europeanlibraries OR cdl OR gutenberg OR biodiversity OR bplscas OR "
                  "library_of_congress OR university_of_toronto OR bodleianlibrary OR digitallibraryindia")
IA_FORMATS = {"epub": ("EPUB",), "pdf": ("Text PDF", "Image Container PDF", "Additional Text PDF"),
              "djvu": ("DjVu",)}
_IA_ID = re.compile(r"[A-Za-z0-9._-]{3,100}")


def _ia_words(q):
    parts = []
    for w in re.findall(r"\w+", q):
        w = re.sub(r"[^\w]", "", w)
        alt = translit(w) if _CYR.search(w) else ""
        terms = [w] + ([alt] if alt and alt != w else [])
        parts.append("(" + " OR ".join(f"title:({t}) OR creator:({t})" for t in terms) + ")")
    return " AND ".join(parts)


def _ia_author(s):
    """'Dickens, Charles, 1812-1870' -> 'Charles Dickens'"""
    s = re.sub(r",?\s*\(?\d{4}\s*-\s*(\d{4})?\)?\.?$", "", (s or "").strip())
    m = re.fullmatch(r"([^,]+),\s*([^,]+)", s)
    return f"{m.group(2)} {m.group(1)}" if m else s


def search_archive(q, kind):
    if kind == "audiobook":
        return []
    words = _ia_words(q)
    if not words:
        return []
    query = (f"({words}) AND mediatype:texts AND collection:({IA_COLLECTIONS}) "
             f"AND -collection:(inlibrary OR printdisabled OR lendinglibrary) AND -access-restricted-item:true")
    r = S.get(f"{IA}/advancedsearch.php", timeout=TIMEOUT, params={
        "q": query, "fl[]": ["identifier", "title", "creator", "year", "language", "format"],
        "sort[]": "downloads desc", "rows": 30, "output": "json"})
    r.raise_for_status()
    out = []
    for d in r.json()["response"]["docs"]:
        have = set(d.get("format") or [])
        fm = [f for f, names in IA_FORMATS.items() if have & set(names)]
        if not fm:
            continue
        cr = d.get("creator")
        cr = _ia_author(cr[0] if isinstance(cr, list) else cr)
        lang = d.get("language")
        out.append(_item("archive", d["identifier"], str(d.get("title") or ""), cr or "", _year(d.get("year")),
                         lang[0] if isinstance(lang, list) else (lang or ""), fm,
                         f"{IA}/details/{d['identifier']}"))
    return out


def url_archive(id, fmt):
    if not _IA_ID.fullmatch(id) or fmt not in IA_FORMATS:
        raise ValueError("невалиден id/формат за Internet Archive")
    files = S.get(f"{IA}/metadata/{id}", timeout=TIMEOUT).json().get("files") or []
    for fname in IA_FORMATS[fmt]:
        f = next((f for f in files if f.get("format") == fname), None)
        if f:
            return f"{IA}/download/{id}/{quote(f['name'])}"
    raise ValueError("Няма такъв формат в Internet Archive")


# ---------------------------------------------------------------- LibriVox (свободни аудиокниги)

LV = "https://librivox.org/api/feed/audiobooks/"


def search_librivox(q, kind):
    if kind not in ("audiobook", "books") or _CYR.search(q):
        return []
    out, seen = [], set()
    fields = "{id,title,authors,url_zip_file,totaltime,language,url_librivox,copyright_year}"
    for params in ({"title": "^" + q}, {"author": q.split()[-1]}):
        if out and "author" in params:
            break
        r = S.get(LV, params={**params, "format": "json", "limit": 25, "fields": fields}, timeout=TIMEOUT)
        if r.status_code == 404:  # „няма резултати“
            continue
        r.raise_for_status()
        for b in r.json().get("books") or []:
            if b["id"] in seen or not b.get("url_zip_file"):
                continue
            seen.add(b["id"])
            au = ", ".join(f"{a.get('first_name', '')} {a.get('last_name', '')}".strip() for a in b.get("authors") or [])
            out.append(_item("librivox", b["id"], b.get("title"), au, _year(b.get("copyright_year")),
                             b.get("language", ""), ["mp3.zip"], b.get("url_librivox", ""), kind="audiobook",
                             note=b.get("totaltime", "")))
    return out


def url_librivox(id, fmt):
    if not str(id).isdigit() or fmt != "mp3.zip":
        raise ValueError("невалиден id/формат за LibriVox")
    b = S.get(LV, params={"id": id, "format": "json", "fields": "{url_zip_file}"}, timeout=TIMEOUT).json()["books"][0]
    url = b["url_zip_file"].replace(" ", "%20")
    if not url.startswith(("https://archive.org/", "http://archive.org/")):
        raise ValueError("Неочакван адрес от LibriVox")
    return url


PROVIDERS = {
    "chitanka": ("Читанка", search_chitanka, url_chitanka),
    "gutenberg": ("Project Gutenberg", search_gutenberg, url_gutenberg),
    "standardebooks": ("Standard Ebooks", search_standardebooks, None),
    "archive": ("Internet Archive", search_archive, url_archive),
    "librivox": ("LibriVox", search_librivox, url_librivox),
}


# ---------------------------------------------------------------- търсене във всички

def _owned():
    """Норм. имена (без разширение) на вече свалените книги в OTHER_DIR/Books, Audiobooks…"""
    names = set()
    for sub in ("book", "audiobook", "comic"):
        d = Path(config.OTHER_DIR) / config.KIND_SUBDIRS[sub]
        try:
            for p in d.iterdir():
                names.add(norm(re.sub(r"(\.(fb2|txt|mp3))?\.\w+$", "", p.name)))
        except OSError:
            pass
    return names


def search_all(q, kind="books"):
    q = q.strip()
    if len(q) < 2:
        return [], {}
    results, errors = [], {}
    with ThreadPoolExecutor(len(PROVIDERS)) as ex:
        futs = {name: ex.submit(fn, q, kind) for name, (_, fn, _) in PROVIDERS.items()}
        for name, f in futs.items():
            try:
                results += f.result(timeout=TIMEOUT + 10)
            except Exception as e:
                errors[PROVIDERS[name][0]] = str(e)[:200]
    owned = _owned()
    nq = [norm(w) for w in re.findall(r"\w+", q)]
    for it in results:
        it["source"] = PROVIDERS[it["provider"]][0]
        it["owned"] = norm(file_stem(it["author"], it["title"])) in owned
        hay = norm(f"{it['title']} {it['author']}") + norm(translit(f"{it['title']} {it['author']}"))
        it["_score"] = sum(w in hay for w in nq) * 10 + (5 if it["direct"] else 0) + \
            (3 if it["provider"] == "chitanka" else 0)
    # по източник, най-добрите първи; после на смени, за да не запълни един сайт целия екран
    by = {}
    for it in sorted(results, key=lambda it: -it["_score"]):
        by.setdefault(it["provider"], []).append(it)
    queues = sorted(by.values(), key=lambda lst: -lst[0]["_score"])
    out = []
    while any(queues):
        top = max(qq[0]["_score"] for qq in queues if qq)
        for qq in queues:
            if qq and qq[0]["_score"] >= top - 5:
                out.append(qq.pop(0))
    for it in out:
        del it["_score"]
    return out, errors


# ---------------------------------------------------------------- теглене (фонови задачи)

def file_stem(author, title):
    s = f"{author} - {title}" if author else title
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", s)
    return re.sub(r"\s+", " ", s).strip(" .")[:150] or "book"


# допустими id и формати по източник (проверяват се преди да тръгне задачата)
VALID = {
    "chitanka": (re.compile(r"b\d+-[\w-]+"), CH_FORMATS),
    "gutenberg": (re.compile(r"\d+"), list(PG_FORMATS)),
    "archive": (_IA_ID, list(IA_FORMATS)),
    "librivox": (re.compile(r"\d+"), ["mp3.zip"]),
}

EXT = {"epub": "epub", "fb2.zip": "fb2.zip", "txt.zip": "txt.zip", "azw3": "azw3", "txt": "txt",
       "pdf": "pdf", "djvu": "djvu", "mp3.zip": "zip"}

jobs = {}
_lock = threading.Lock()


def start_download(provider, id, fmt, title, author, kind):
    if provider not in PROVIDERS or not PROVIDERS[provider][2]:
        raise ValueError("Този източник се тегли само през браузъра")
    rx, fmts = VALID[provider]
    if not rx.fullmatch(id) or fmt not in fmts:
        raise ValueError("Невалиден id или формат")
    kind = kind if kind in ("book", "audiobook") else "book"
    dest = Path(config.OTHER_DIR) / config.KIND_SUBDIRS[kind] / f"{file_stem(author, title)}.{EXT[fmt]}"
    if dest.exists():
        return {"id": None, "status": "done", "path": str(dest), "msg": "Вече е свален"}
    jid = uuid.uuid4().hex[:12]
    job = {"id": jid, "status": "running", "title": title, "fmt": fmt, "path": str(dest), "done": 0,
           "total": 0, "msg": "", "t": time.time()}
    with _lock:
        if len(jobs) > 200:
            for k in sorted(jobs, key=lambda k: jobs[k]["t"])[:100]:
                jobs.pop(k)
        jobs[jid] = job
    threading.Thread(target=_run, args=(job, provider, id, fmt, dest), daemon=True).start()
    return job


def _run(job, provider, id, fmt, dest):
    tmp = dest.with_name(dest.name + ".part")
    try:
        url = PROVIDERS[provider][2](id, fmt)
        with S.get(url, stream=True, timeout=TIMEOUT, allow_redirects=True) as r:
            r.raise_for_status()
            ctype = r.headers.get("Content-Type", "")
            if "text/html" in ctype:
                raise RuntimeError("Сайтът върна страница вместо файл (проверка/лимит) – отвори в браузъра")
            job["total"] = int(r.headers.get("Content-Length") or 0)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
                    job["done"] += len(chunk)
                    if job["done"] > MAX_BYTES:
                        raise RuntimeError("Файлът е прекалено голям")
        if job["done"] < 512:
            raise RuntimeError("Празен файл")
        os.replace(tmp, dest)
        job["status"], job["msg"] = "done", f"Записан: {dest}"
    except Exception as e:
        job["status"], job["msg"] = "error", str(e)[:300]
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def list_jobs():
    with _lock:
        return sorted(jobs.values(), key=lambda j: -j["t"])[:30]
