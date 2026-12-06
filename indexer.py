"""Импорт на jsonl дъмповете в SQLite + FTS5.  Пускане:  python indexer.py"""
import csv
import json
import re
import sqlite3
import time
from multiprocessing import Pool

import config
from common import desc_alts, norm, parse_book, parse_name, parse_size, parse_soft

SCHEMA = """
CREATE TABLE torrents(
  id INTEGER PRIMARY KEY, hash TEXT UNIQUE, source TEXT, title TEXT, description TEXT,
  upload_date TEXT, cat1 TEXT, cat2 TEXT, size INTEGER, bgaudio INTEGER,
  kind TEXT, ptitle TEXT, ntitle TEXT, alts TEXT, year INTEGER, season INTEGER, episode INTEGER,
  res TEXT, vcodec TEXT, src TEXT, gkey TEXT, author TEXT);
CREATE INDEX ix_gkey ON torrents(gkey);
CREATE INDEX ix_date ON torrents(upload_date);
CREATE INDEX ix_kind ON torrents(kind);
CREATE VIRTUAL TABLE torrents_fts USING fts5(
  title, description, keys, content='', tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS seeds(hash TEXT PRIMARY KEY, seeders INTEGER, leechers INTEGER,
  completed INTEGER, checked REAL);
"""


def content_group(cat1, cat2):
    """book | software | game | None (видео и всичко останало)"""
    for grp, cats in (("book", config.BOOK_CATEGORIES), ("software", config.SOFT_CATEGORIES),
                      ("game", config.GAME_CATEGORIES)):
        if (cat1, "") in cats or (cat1, cat2) in cats:
            return grp
    return None


def make_row(args):
    source, d = args
    magnet = d.get("magnet") or ""
    h = magnet.split("btih:")[-1][:40].lower()
    if len(h) != 40:
        return None
    cats = d.get("categories_path") or [""]
    cat1, cat2 = cats[0], (cats[1] if len(cats) > 1 else "")
    title, desc = d.get("title") or "", d.get("description") or ""
    author = ""
    grp = content_group(cat1, cat2)
    if grp == "book":
        b = parse_book(title, desc, cat2)
        kind, ptitle, author, year = b["kind"], b["title"], b["author"], b["year"]
        nt, s, e = norm(ptitle), None, None
        alts = [norm(title)] if norm(title) != nt else []
        if kind == "magazine" or len(nt) < 3:   # броевете на списания не се групират
            gkey = "m|" + norm(title)
        else:
            sur = norm(author.split()[-1]) if author else ""
            gkey = f"{kind[0]}|{nt}|{sur}"
        res, vc, src = b["fmt"], "", ""
    elif grp in ("software", "game"):
        p = parse_soft(title, desc, cat2)
        kind, ptitle, year, s, e = grp, p["title"], p["year"], None, None
        nt, alts = norm(ptitle), []
        gkey = f"{kind[0]}|{nt}" if len(nt) >= 3 else "x|" + norm(title)
        res, vc, src = p["ver"], p["platform"], ""
    elif cat1 in config.VIDEO_CATEGORIES:
        p = parse_name(title)
        alts, dyear = desc_alts(desc)
        nt = norm(p["title"])
        alts = [a for a in alts if a != nt]
        year = p.get("year") or (dyear if p["kind"] == "movie" else None)
        s, e = p.get("season"), p.get("episode")
        if p["kind"] == "episode":
            gkey = f"{nt}|S{s:02d}E{e:02d}"
        elif p["kind"] == "season":
            gkey = f"{nt}|S{s:02d}"
        elif year:
            gkey = f"{nt}|{year}"
        else:  # без година името е твърде несигурно за групиране
            gkey = "x|" + norm(title)
        kind, ptitle, res, vc, src = p["kind"], p["title"], p["res"], p["vcodec"], p["src"]
    else:
        nt, alts, year, s, e = norm(title), [], None, None, None
        gkey, kind, ptitle, res, vc, src = "x|" + nt, "other", title, "", "", ""
    return (h, source, title, desc, d.get("upload_date") or "", cat1, cat2,
            parse_size(d.get("size")), int(bool(d.get("bgaudio"))), kind, ptitle, nt,
            "|".join(alts), year, s, e, res, vc, src, gkey, author)


def csv_records(seeds):
    """Редовете от torrents-csv, които приличат на видео; сийдърите от дъмпа отиват в seeds."""
    video, series = re.compile(config.CSV_VIDEO_RE), re.compile(config.CSV_SERIES_RE)
    for source, path in config.CSV_SOURCES:
        if not path.exists():
            continue
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    size, name, h = int(r["size_bytes"] or 0), r["name"] or "", r["infohash"].lower()
                    if size < config.CSV_MIN_SIZE or not video.search(name):
                        continue
                    seeds.append((h, int(r["seeders"] or 0), int(r["leechers"] or 0), int(r["completed"] or 0),
                                  float(r["scraped_date"] or 0)))
                    yield source, {
                        "magnet": "btih:" + h, "title": name, "size": f"{size} B",
                        "categories_path": ["Сериали" if series.search(name) else "Филми"],
                        "upload_date": time.strftime("%Y-%m-%d", time.gmtime(int(r["created_unix"] or 0)))}
                except (KeyError, ValueError, TypeError, OverflowError, OSError):
                    pass


def records(seeds):
    yield from jsonl_records()
    yield from csv_records(seeds)


def jsonl_records():
    for source, path in config.SOURCES:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        yield source, json.loads(line)
                    except json.JSONDecodeError:
                        pass


def main():
    config.DATA_DIR.mkdir(exist_ok=True)
    tmp = config.CATALOG_DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    # пазим кеша със сийдъри от стария индекс
    if config.CATALOG_DB.exists():
        db.execute("ATTACH ? AS old", (str(config.CATALOG_DB),))
        try:
            db.execute("INSERT INTO seeds SELECT * FROM old.seeds")
        except sqlite3.Error:
            pass
        db.commit()
        db.execute("DETACH old")
    t0, n = time.time(), 0
    sql = ("INSERT OR IGNORE INTO torrents(hash,source,title,description,upload_date,cat1,cat2,size,"
           "bgaudio,kind,ptitle,ntitle,alts,year,season,episode,res,vcodec,src,gkey,author) "
           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
    csv_seeds = []
    with Pool() as pool:
        batch = []
        for row in pool.imap(make_row, records(csv_seeds), chunksize=500):
            if row:
                batch.append(row)
            if len(batch) >= 5000:
                db.executemany(sql, batch)
                n += len(batch)
                batch.clear()
                print(f"\r{n:,} записа, {time.time() - t0:.0f}s", end="", flush=True)
        db.executemany(sql, batch)
        n += len(batch)
    print(f"\r{n:,} записа, {time.time() - t0:.0f}s")
    # по-пресните числа от нашия scrape остават; тези от дъмпа само попълват липсващите
    db.executemany("INSERT OR IGNORE INTO seeds VALUES(?,?,?,?,?)", csv_seeds)
    print("FTS индекс...")
    db.execute("INSERT INTO torrents_fts(rowid,title,description,keys) "
               "SELECT id, title, description, ptitle || ' ' || ntitle || ' ' || replace(alts,'|',' ') "
               "FROM torrents")
    db.commit()
    db.execute("INSERT INTO torrents_fts(torrents_fts) VALUES('optimize')")
    db.commit()
    db.close()
    tmp.replace(config.CATALOG_DB)
    print(f"Готово за {time.time() - t0:.0f}s -> {config.CATALOG_DB}")


def reparse():
    """Преизчислява на място всички невидео редове (книги, софтуер, игри) — без пълно реиндексиране.
    FTS не се пипа: там вече са заглавието и описанието."""
    db = sqlite3.connect(config.CATALOG_DB)
    if "author" not in {r[1] for r in db.execute("PRAGMA table_info(torrents)")}:
        db.execute("ALTER TABLE torrents ADD COLUMN author TEXT")
    rows = db.execute("SELECT id, hash, source, title, description, upload_date, cat1, cat2, size, bgaudio "
                      "FROM torrents").fetchall()
    rows = [r for r in rows if r[6] not in config.VIDEO_CATEGORIES]
    t0, upd = time.time(), []
    for rid, h, src, title, desc, date, c1, c2, size, bg in rows:
        row = make_row((src, {"magnet": "btih:" + h, "title": title, "description": desc, "upload_date": date,
                              "categories_path": [c1, c2], "size": "0 B", "bgaudio": bg}))
        if row:
            upd.append((*row[9:], rid))
    db.executemany("UPDATE torrents SET kind=?, ptitle=?, ntitle=?, alts=?, year=?, season=?, episode=?, "
                   "res=?, vcodec=?, src=?, gkey=?, author=? WHERE id=?", upd)
    db.execute("CREATE INDEX IF NOT EXISTS ix_kind ON torrents(kind)")
    db.commit()
    for k, n in db.execute("SELECT kind, count(*) FROM torrents GROUP BY 1 ORDER BY 2 DESC"):
        print(f"  {k:10} {n:,}")
    db.close()
    print(f"{len(upd):,} реда за {time.time() - t0:.0f}s")


if __name__ == "__main__":
    import sys
    reparse() if "--reparse" in sys.argv else main()
