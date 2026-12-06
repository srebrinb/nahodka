"""Локална библиотека: файлове в M:/N: + каталога на Kodi.  Пускане: python library.py"""
import json
import os
import sqlite3
import threading
import time
from collections import defaultdict
from pathlib import PurePath

import config
from common import library_keys, norm, parse_name

CACHE = config.DATA_DIR / "library.json"
DISC_DIRS = {"video_ts", "bdmv", "certificate", "audio_ts"}


def _kodi_to_local(p):
    if "stack://" in p:  # филм в няколко части -> първата
        p = p.split("stack://", 1)[1].split(" , ")[0]
    for prefix, drive in config.KODI_PATH_MAP:
        if p.startswith(prefix):
            local = PurePath(drive + p[len(prefix):].replace("/", os.sep))
            low = [x.lower() for x in local.parts]
            disc = next((i for i, x in enumerate(low) if x in DISC_DIRS), None)
            return str(PurePath(*local.parts[:disc])) if disc else str(local)
    return None


def scan_disks(log=print):
    items = {}
    for root in config.LIBRARY_ROOTS:
        if not os.path.isdir(root):
            log(f"липсва {root}")
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            parts = PurePath(dirpath).parts
            low = [x.lower() for x in parts]
            disc = next((i for i, x in enumerate(low) if x in DISC_DIRS), None)
            if disc is not None:
                # DVD/Blu-ray структура -> един запис за папката на диска
                path = str(PurePath(*parts[:disc]))
                it = items.setdefault(path, {"path": path, "size": 0, "names": [parts[disc - 1]]})
                for f in filenames:
                    try:
                        it["size"] += os.path.getsize(os.path.join(dirpath, f))
                    except OSError:
                        pass
                continue
            for f in filenames:
                stem, ext = os.path.splitext(f)
                if ext.lower() not in config.VIDEO_EXT:
                    continue
                full = os.path.join(dirpath, f)
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = 0
                if "sample" in f.lower() and size < 300 * 1024 ** 2:
                    continue
                names = [stem]
                if os.path.normcase(dirpath.rstrip("\\/")) != os.path.normcase(root.rstrip("\\/")):
                    names.append(parts[-1])
                items[full] = {"path": full, "size": size, "names": names}
        log(f"{root}: {len(items)} записа досега")
    return items


def read_kodi():
    if not config.KODI_DB.exists():
        return []
    db = sqlite3.connect(f"file:{config.KODI_DB}?mode=ro", uri=True)
    rows = db.execute("""
        SELECT m.c00, m.c16, substr(m.premiered,1,4), p.strPath, f.strFilename,
               (SELECT value FROM uniqueid u WHERE u.media_id=m.idMovie AND u.media_type='movie'
                AND u.type='imdb')
        FROM movie m JOIN files f ON f.idFile=m.idFile JOIN path p ON p.idPath=f.idPath""").fetchall()
    db.close()
    out = []
    for title, orig, year, path, fname, imdb in rows:
        local = _kodi_to_local(fname if fname.startswith("stack://") else path + fname)
        out.append({"title": title, "orig": orig, "year": int(year) if year and year.isdigit() else None,
                    "imdb": imdb, "kodi_path": path + fname, "local": local})
    return out


def build(log=print):
    t0 = time.time()
    items = scan_disks(log)
    by_norm = {os.path.normcase(k): v for k, v in items.items()}
    for k in read_kodi():
        it = by_norm.get(os.path.normcase(k["local"])) if k["local"] else None
        if it is None:
            it = {"path": k["local"] or k["kodi_path"], "size": 0, "names": [], "missing": True}
            items[it["path"]] = it
        it["kodi"] = {"title": k["title"], "orig": k["orig"], "year": k["year"], "imdb": k["imdb"]}
    out = []
    for it in items.values():
        parses = [parse_name(n) for n in it["names"]]
        kodi = it.get("kodi")
        # от файла/папката; Kodi заглавието само допълва (често е объркано)
        best = next((p for p in parses if p.get("year") or p.get("season") is not None),
                    parses[0] if parses else {})
        it.update({
            "title": best.get("title") or (kodi or {}).get("title") or it["path"],
            "year": best.get("year") or (kodi or {}).get("year"),
            "season": best.get("season"), "episode": best.get("episode"),
            "res": best.get("res", ""),
            "parses": [{"title": p["title"], "year": p.get("year"), "season": p.get("season"),
                        "episode": p.get("episode")} for p in parses],
        })
        out.append(it)
    out.sort(key=lambda x: x["path"].lower())
    config.DATA_DIR.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps({"built": time.time(), "items": out}, ensure_ascii=False), encoding="utf-8")
    log(f"Библиотека: {len(out)} записа за {time.time() - t0:.0f}s")
    return out


class Library:
    def __init__(self):
        self.items, self.built = [], 0
        self.strong, self.weak = defaultdict(set), defaultdict(set)
        self.scanning = False
        self.lock = threading.Lock()
        if CACHE.exists():
            d = json.loads(CACHE.read_text(encoding="utf-8"))
            self._load(d["items"], d["built"])

    def _load(self, items, built):
        strong, weak = defaultdict(set), defaultdict(set)
        for i, it in enumerate(items):
            kodi = it.get("kodi") or {}
            for p in it.get("parses", []):
                s, w = library_keys([p["title"]], [p.get("year"), kodi.get("year")],
                                    p.get("season"), p.get("episode"))
                for k in s:
                    strong[k].add(i)
                for k in w:
                    weak[k].add(i)
            if kodi:
                years = [kodi.get("year")] + [p.get("year") for p in it.get("parses", [])]
                s, w = library_keys([kodi.get("title"), kodi.get("orig")], years)
                for k in s:
                    strong[k].add(i)
                for k in w:
                    weak[k].add(i)
        with self.lock:
            self.items, self.built, self.strong, self.weak = items, built, strong, weak

    def rescan(self):
        if self.scanning:
            return False

        def run():
            try:
                self._load(build(), time.time())
            finally:
                self.scanning = False

        self.scanning = True
        threading.Thread(target=run, daemon=True).start()
        return True

    def match(self, keys, names):
        """-> ('yes'|'maybe'|None, [items])"""
        hit = set()
        for k in keys:
            hit |= self.strong.get(k, set())
        if hit:
            return "yes", [self.items[i] for i in sorted(hit)]
        for n in names:
            if len(n) >= 4:
                hit |= self.weak.get(n, set())
        if hit:
            return "maybe", [self.items[i] for i in sorted(hit)]
        return None, []

    def duplicates(self):
        """Филми, които ги има на повече от едно място."""
        groups = defaultdict(list)
        for it in self.items:
            if it.get("missing") or it.get("season") is not None:
                continue
            groups[(norm(it["title"]), it.get("year"))].append(it)
        # файлове в една папка са части на един филм (CD1/CD2), не дубликати
        return [g for g in groups.values() if len({os.path.dirname(i["path"]).lower() for i in g}) > 1]


if __name__ == "__main__":
    build()
