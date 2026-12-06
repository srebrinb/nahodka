"""Уеб интерфейс.  Пускане:  python app.py   ->  http://127.0.0.1:8765"""
import os
import re
import sqlite3
import threading
import time
from collections import Counter

import uvicorn
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse

import booklib
import books
import config
import fetch
import prowlarr
import software
import subjobs
import subtitles
import trackers
from common import norm, torrent_keys
from library import Library
from qbit import QBit

app = FastAPI()
lib = Library()
qb = QBit()
jobs = subjobs.Jobs(qb)
booklib.LIB.qb = qb

live_cache = {}  # hash -> ред от последните живи търсения (за /api/add)

PAGE = 30
RES_SD = ("", "360p", "480p", "540p", "576p")
_CYR = re.compile(r"[а-яА-Я]")
# филтър „Тип“ в UI -> стойности на torrents.kind
KIND_FILTER = {"video": ("movie", "episode", "season"), "movie": ("movie",), "series": ("episode", "season"),
               "book": ("book",), "audiobook": ("audiobook",), "comic": ("comic",), "magazine": ("magazine",),
               "books": ("book", "audiobook", "comic", "magazine"), "software": ("software",),
               "game": ("game",), "other": ("other",)}
# тип -> Newznab категория за Prowlarr (живо търсене)
KIND_NEWZNAB = {"video": [2000, 5000], "movie": [2000], "series": [5000], "book": [7000], "audiobook": [3030, 7000],
                "comic": [7030], "magazine": [7010], "books": [7000, 3030], "software": [4000], "game": [1000]}


BOOK_KINDS = {"book", "audiobook", "comic", "magazine"}


def gkey_name(g):
    """Заглавната част на gkey: 'b|zaglavie|avtor' -> 'zaglavie', 'ime|2010' -> 'ime'."""
    head, _, rest = g.partition("|")
    return rest.split("|")[0] if len(head) == 1 and head in "xbacmsg" else head


def db():
    c = sqlite3.connect(config.CATALOG_DB)
    c.row_factory = sqlite3.Row
    return c


def fts_query(q):
    """Всяка дума с префикс; кирилицата се търси и транслитерирана (ботев -> botev)."""
    parts = []
    for t in re.findall(r"\w+", q, re.UNICODE):
        tr = norm(t)
        parts.append(f'("{t}"* OR "{tr}"*)' if tr and tr != t.lower() else f'"{t}"*')
    # изрично AND: FTS5 не приема неявно AND след израз в скоби
    return " AND ".join(parts)


def filters(cat, bg, res, kind=""):
    where, args = [], []
    if kind in KIND_FILTER:
        ks = KIND_FILTER[kind]
        where.append(f"t.kind IN ({','.join('?' * len(ks))})")
        args += ks
    if cat:
        c1, _, c2 = cat.partition("/")
        where.append("t.cat1=?")
        args.append(c1)
        if c2:
            where.append("t.cat2=?")
            args.append(c2)
    if bg:
        where.append("t.bgaudio=1")
    if res == "sd":
        where.append(f"t.res IN ({','.join('?' * len(RES_SD))})")
        args += RES_SD
    elif res:
        where.append("t.res=?")
        args.append(res)
    return where, args


def cached_seeds(c, hashes):
    out = {}
    for i in range(0, len(hashes), 900):
        part = hashes[i:i + 900]
        for r in c.execute(f"SELECT * FROM seeds WHERE hash IN ({','.join('?' * len(part))})", part):
            out[r["hash"]] = {"s": r["seeders"], "l": r["leechers"], "c": r["completed"], "t": r["checked"]}
    return out


def row_dict(r):
    return {k: r[k] for k in ("hash", "source", "title", "upload_date", "cat1", "cat2", "size",
                              "bgaudio", "res", "vcodec", "src", "kind", "description", "author")}


def group_info(rows):
    first = rows[0]
    names = Counter(r["ptitle"] for r in rows)
    keys, nmset = set(), set()
    alt_bg = None
    for r in rows:
        if r["kind"] not in config.VIDEO_KINDS:  # библиотеката засега е само видео
            continue
        alts = [a for a in (r["alts"] or "").split("|") if a]
        k, n = torrent_keys(r["ntitle"], alts, r["year"], r["season"], r["episode"], r["kind"])
        keys |= k
        nmset |= n
        if not alt_bg and r["description"]:
            for part in r["description"].split(" / "):
                if _CYR.search(part):
                    alt_bg = re.sub(r"\s*[\(\[].*$", "", part).strip()
                    break
    status, items = lib.match(keys, nmset) if keys or nmset else (None, [])
    if first["kind"] in BOOK_KINDS:  # книгите: OTHER_DIR / BOOK_DIRS / Calibre
        status, items = booklib.LIB.match({(r["ptitle"], r["author"]) for r in rows if r["kind"] in BOOK_KINDS})
    authors = Counter(r["author"] for r in rows if r["author"])
    return {
        "author": authors.most_common(1)[0][0] if authors else "",
        "gkey": first["gkey"], "title": names.most_common(1)[0][0], "alt": alt_bg,
        "year": first["year"], "season": first["season"], "episode": first["episode"],
        "kind": first["kind"], "cat": f'{first["cat1"]} / {first["cat2"]}'.strip(" /"),
        "lib": status,
        "lib_items": [{"path": i["path"], "size": i.get("size", 0), "missing": i.get("missing", False),
                       "kodi": (i.get("kodi") or {}).get("title"), "res": i.get("res", "")}
                      for i in items[:20]],
    }


@app.get("/")
def index():
    return FileResponse(config.BASE / "static" / "index.html")


@app.get("/api/search")
def search(q: str = "", cat: str = "", bg: bool = False, res: str = "", hide_owned: bool = False,
           sort: str = "rel", page: int = 0, kind: str = ""):
    c = db()
    where, args = filters(cat, bg, res, kind)
    fq = fts_query(q)
    if fq:
        sql = ("SELECT t.* FROM torrents_fts JOIN torrents t ON t.id=torrents_fts.rowid "
               "WHERE torrents_fts MATCH ?" + "".join(f" AND {w}" for w in where) +
               " ORDER BY bm25(torrents_fts, 10.0, 2.0, 5.0) LIMIT 5000")
        rows = c.execute(sql, [fq, *args]).fetchall()
    else:
        sql = ("SELECT t.* FROM torrents t" + (" WHERE " + " AND ".join(where) if where else "") +
               " ORDER BY t.upload_date DESC LIMIT 5000")
        rows = c.execute(sql, args).fetchall()

    order, matched = [], {}
    for r in rows:
        g = r["gkey"]
        if g not in matched:
            matched[g] = []
            order.append(g)
        matched[g].append(r)
    if sort == "new":
        order.sort(key=lambda g: max(r["upload_date"] for r in matched[g]), reverse=True)

    groups, skipped, i = [], 0, 0
    need = (page + 1) * PAGE
    while i < len(order) and len(groups) < need:
        g = order[i]
        i += 1
        members = matched[g]
        name = gkey_name(g)
        if len(name) >= 2:
            more = c.execute("SELECT t.* FROM torrents t WHERE t.gkey=?" +
                             "".join(f" AND {w}" for w in where) +
                             " ORDER BY t.upload_date DESC LIMIT 80", [g, *args]).fetchall()
            if more:
                members = more
        info = group_info(members)
        if hide_owned and info["lib"] == "yes":
            skipped += 1
            continue
        info["versions"] = [row_dict(r) for r in members]
        groups.append(info)
    groups = groups[page * PAGE:]

    hashes = [v["hash"] for g in groups for v in g["versions"]]
    seeds = cached_seeds(c, hashes)
    qinfo = qb.torrents()
    for g in groups:
        for v in g["versions"]:
            v["seeds"] = seeds.get(v["hash"])
            v["qbit"] = qinfo.get(v["hash"])
    c.close()
    return {"groups": groups, "more": i < len(order), "total_rows": len(rows),
            "total_groups": len(order), "hidden_owned": skipped}


@app.get("/api/live")
def live(q: str = "", bg: bool = False, res: str = "", hide_owned: bool = False, sort: str = "rel",
         kind: str = ""):
    """Живо търсене през Prowlarr; към всяка група се добавят и версиите от локалния индекс."""
    if not prowlarr.enabled():
        raise HTTPException(400, "Prowlarr не е настроен (config.py)")
    if len(q.strip()) < 2:
        raise HTTPException(400, "Живото търсене иска поне 2 символа")
    try:
        rows = prowlarr.search(q.strip(), KIND_NEWZNAB.get(kind))
    except Exception as e:
        raise HTTPException(502, f"Prowlarr: {e}")
    if len(live_cache) > 20000:
        live_cache.clear()
    for r in rows:
        live_cache[r["hash"]] = r
    if kind in KIND_FILTER:
        rows = [r for r in rows if r["kind"] in KIND_FILTER[kind]]
    if bg:
        rows = [r for r in rows if r["bgaudio"]]
    if res:
        rows = [r for r in rows if (r["res"] in RES_SD if res == "sd" else r["res"] == res)]

    order, matched = [], {}
    for r in rows:
        if r["gkey"] not in matched:
            matched[r["gkey"]] = []
            order.append(r["gkey"])
        matched[r["gkey"]].append(r)
    if sort == "new":
        order.sort(key=lambda g: max(r["upload_date"] for r in matched[g]), reverse=True)
    else:
        order.sort(key=lambda g: max(r["seeders"] or 0 for r in matched[g]), reverse=True)

    c = db()
    where, args = filters("", bg, res, kind)
    qinfo = qb.torrents()
    groups, skipped = [], 0
    for g in order:
        members = matched[g]
        have = {r["hash"] for r in members}
        name = gkey_name(g)
        local = [] if len(name) < 2 else [r for r in c.execute(
            "SELECT t.* FROM torrents t WHERE t.gkey=?" + "".join(f" AND {w}" for w in where) +
            " ORDER BY t.upload_date DESC LIMIT 80", [g, *args]) if r["hash"] not in have]
        info = group_info(members + local)
        if hide_owned and info["lib"] == "yes":
            skipped += 1
            continue
        info["versions"] = []
        for r in members:
            v = row_dict(r)
            v["live"] = True
            v["seeds"] = None if r["seeders"] is None else {"s": r["seeders"], "l": r["leechers"] or 0}
            v["qbit"] = qinfo.get(r["hash"]) if r["has_hash"] else None
            info["versions"].append(v)
        seeds = cached_seeds(c, [r["hash"] for r in local])
        for r in local:
            v = row_dict(r)
            v["seeds"], v["qbit"] = seeds.get(r["hash"]), qinfo.get(r["hash"])
            info["versions"].append(v)
        groups.append(info)
    c.close()
    return {"groups": groups, "more": False, "total_rows": len(rows), "total_groups": len(order),
            "hidden_owned": skipped}


@app.post("/api/seeds")
def seeds(hashes: list[str] = Body(..., embed=True), force: bool = Body(False, embed=True)):
    hashes = [h.lower() for h in hashes if re.fullmatch(r"[0-9a-fA-F]{40}", h)][:2000]
    c = db()
    have = cached_seeds(c, hashes)
    now = time.time()
    stale = [h for h in hashes if force or h not in have or now - have[h]["t"] > config.SEED_CACHE_TTL]
    if stale:
        fresh = trackers.scrape(stale)
        c.executemany("INSERT OR REPLACE INTO seeds VALUES(?,?,?,?,?)",
                      [(h, s, l, co, now) for h, (s, l, co) in fresh.items()])
        c.commit()
        for h, (s, l, co) in fresh.items():
            have[h] = {"s": s, "l": l, "c": co, "t": now}
    c.close()
    return have


def savepath_for(kind):
    """Видеото отива в основната папка; всичко останало в OTHER (по подпапки по тип)."""
    if kind in config.VIDEO_KINDS:
        return config.QBIT_SAVEPATH
    sub = config.KIND_SUBDIRS.get(kind)
    return config.QBIT_OTHER_SAVEPATH.rstrip("/") + ("/" + sub if sub else "")


@app.post("/api/add")
def add(hash: str = Body(..., embed=True), auto_subs: bool = Body(False, embed=True)):
    c = db()
    r = c.execute("SELECT title, kind FROM torrents WHERE hash=?", (hash.lower(),)).fetchone()
    c.close()
    lv = live_cache.get(hash.lower())  # резултат от живото търсене: носи истинския магнет / .torrent адрес
    r = lv or r
    if not r:
        raise HTTPException(404, "Няма такъв торент")
    if hash.lower() in qb.torrents(max_age=0):
        return {"ok": True, "msg": "Вече е в qBittorrent"}
    try:
        ok, msg = qb.add(hash.lower(), r["title"], savepath=savepath_for(r["kind"]),
                         url=lv["live_url"] if lv else None)
    except Exception as e:
        raise HTTPException(502, f"qBittorrent: {e}")
    # без истински hash торентът не може да се проследи за субтитри
    auto_subs = auto_subs and r["kind"] in config.VIDEO_KINDS and (not lv or lv["has_hash"])
    if ok and auto_subs:
        jobs.add(hash, r["title"])
    where_to = "" if r["kind"] in config.VIDEO_KINDS else f" → {savepath_for(r['kind'])}"
    return {"ok": ok, "msg": ("Добавен в qBittorrent" + where_to + (" + авто субтитри" if auto_subs else ""))
            if ok else f"qBittorrent отказа: {msg}"}


# ---------------------------------------------------------------- отворени архиви (книги)

@app.get("/api/books/search")
def books_search(q: str = "", kind: str = "books"):
    results, errors = books.search_all(q, kind)
    return {"results": results[:150], "errors": errors, "dir": config.OTHER_DIR}


@app.post("/api/books/get")
def books_get(provider: str = Body(...), id: str = Body(...), fmt: str = Body(...),
              title: str = Body(""), author: str = Body(""), kind: str = Body("book")):
    try:
        return books.start_download(provider, id, fmt, title, author, kind)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/soft/search")
def soft_search(q: str = ""):
    results, errors = software.search_all(q)
    return {"results": results, "errors": errors, "dir": os.path.join(config.OTHER_DIR, config.KIND_SUBDIRS["software"])}


@app.get("/api/soft/files")
def soft_files(provider: str, id: str):
    try:
        return software.files(provider, id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e)[:300])


@app.post("/api/soft/get")
def soft_get(provider: str = Body(...), id: str = Body(...), key: str = Body(...), title: str = Body("")):
    try:
        return software.get(provider, id, key, title)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, str(e)[:300])


@app.get("/api/books/jobs")
def books_jobs():
    return fetch.list_jobs()


# ---------------------------------------------------------------- свалени + субтитри

@app.get("/api/downloads")
def downloads(all: bool = False, limit: int = 60):
    try:
        params = {"sort": "added_on", "reverse": "true"}
        if not all:
            params["tag"] = config.QBIT_TAGS
        tl = qb.torrent_list(**params)[:limit]
    except Exception as e:
        raise HTTPException(502, f"qBittorrent: {e}")
    pend = {}
    for j in jobs.list():
        pend.setdefault(j["hash"], []).append(j)
    out = []
    for t in tl:
        vids = subjobs.torrent_videos(t)
        out.append({
            "hash": t["hash"], "name": t["name"], "progress": t["progress"], "state": t["state"],
            "size": t["size"], "added_on": t["added_on"], "eta": t.get("eta"), "dlspeed": t.get("dlspeed"),
            "local": subjobs.to_local(t.get("content_path") or ""),
            "videos": [{"path": v, "name": os.path.basename(v), "subs": subtitles.existing_subs(v)} for v in vids[:50]],
            "jobs": pend.get(t["hash"].lower(), [])[:3],
        })
    return out


def _torrent(info_hash):
    t = next(iter(qb.torrent_list(hashes=info_hash.lower())), None)
    if not t:
        raise HTTPException(404, "Торентът не е в qBittorrent")
    return t


@app.get("/api/subs/search")
def subs_search(path: str = "", hash: str = "", title: str = "", year: int = 0,
                season: int = -1, episode: int = -1):
    if path:
        if not subjobs.is_allowed_video(path):
            raise HTTPException(400, "Невалиден път до видео")
        tgt = subtitles.target_from_path(path)
        existing = subtitles.existing_subs(path)
    elif hash:
        tgt, existing = subjobs.torrent_target(_torrent(hash)), []
    else:
        raise HTTPException(400, "path или hash")
    # ръчни корекции от формата
    if title:
        tgt["title"] = title
    if year:
        tgt["year"] = year
    if season >= 0:
        tgt["season"] = season or None
    if episode >= 0:
        tgt["episode"] = episode or None
    results, errors = subtitles.search_all(tgt)
    return {"target": tgt, "results": results[:80], "errors": errors, "existing": existing}


@app.post("/api/subs/apply")
def subs_apply(provider: str = Body(...), id: str = Body(...), release: str = Body(""),
               path: str = Body(""), hash: str = Body("")):
    try:
        subtitles.download_url(provider, id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    choice = {"provider": provider, "id": id, "release": release}
    try:
        if path:
            if not subjobs.is_allowed_video(path):
                raise HTTPException(400, "Невалиден път до видео")
            return {"ok": True, "msg": subtitles.place(path, provider, id)[0]}
        t = _torrent(hash)
        if subjobs.torrent_videos(t):
            return {"ok": True, "msg": jobs.apply_to_torrent(t, choice)}
        jobs.add(hash, t["name"], choice)
        return {"ok": True, "msg": "Ще се сложат, когато торентът се изтегли"}
    except HTTPException:
        raise
    except Exception as e:
        return {"ok": False, "msg": str(e)[:300]}


@app.post("/api/subs/auto")
def subs_auto(hash: str = Body(..., embed=True)):
    t = _torrent(hash)
    if subjobs.torrent_videos(t):
        try:
            return {"ok": True, "msg": jobs.apply_to_torrent(t)}
        except Exception as e:
            return {"ok": False, "msg": str(e)[:300]}
    jobs.add(hash, t["name"])
    return {"ok": True, "msg": "Ще се търсят автоматично, когато торентът се изтегли"}


@app.on_event("startup")
def _start_jobs():
    jobs.start()
    threading.Thread(target=software.winget_refresh, daemon=True).start()  # индексът на winget (веднъж седмично)
    threading.Thread(target=software.fdroid_refresh, daemon=True).start()  # индексът на F-Droid (седмично)
    # библиотека от друга машина (напр. копирана от Windows в Docker) или липсваща -> сканира се наново
    if not any(it["path"].startswith(tuple(config.LIBRARY_ROOTS)) for it in lib.items):
        lib.rescan()


_cat_cache = {}


@app.get("/api/status")
def status():
    # броенето по категории минава през целия каталог (~2–4 s) -> кеш, докато catalog.db не се смени
    mtime = config.CATALOG_DB.stat().st_mtime
    if _cat_cache.get("mtime") != mtime:
        c = db()
        n = c.execute("SELECT count(*) FROM torrents").fetchone()[0]
        cats = [f"{a}/{b}" if b else a for a, b, _ in c.execute(
            "SELECT cat1, cat2, count(*) n FROM torrents GROUP BY 1,2 HAVING n>=50 ORDER BY 1, n DESC")]
        c.close()
        _cat_cache.update(mtime=mtime, n=n, cats=cats)
    n, cats = _cat_cache["n"], _cat_cache["cats"]
    tops = sorted({x.split("/")[0] for x in cats})
    qinfo = qb.torrents()
    return {"torrents": n, "categories": tops, "subcategories": cats,
            "library": len(lib.items), "books": booklib.LIB.count(), "library_built": lib.built, "scanning": lib.scanning,
            "live": prowlarr.enabled(), "qbit_ok": qb._info_t > 0, "qbit_count": len(qinfo), "savepath": config.QBIT_SAVEPATH,
            "other_dir": config.OTHER_DIR}


@app.post("/api/library/rescan")
def rescan():
    return {"started": lib.rescan()}


@app.get("/api/library/dupes")
def dupes():
    return [{"title": g[0]["title"], "year": g[0].get("year"),
             "items": [{"path": i["path"], "size": i.get("size", 0), "res": i.get("res", "")} for i in g]}
            for g in sorted(lib.duplicates(), key=lambda g: g[0]["title"].lower())]


if __name__ == "__main__":
    print(f"http://127.0.0.1:{config.PORT}")
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")
