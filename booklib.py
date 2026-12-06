"""Библиотека с книги: какво вече имаш в OTHER_DIR (Books, Audiobooks, Comics, Magazines), в BOOK_DIRS и
по желание в Calibre. Съпоставяне с торентите и архивите по „свободен“ ключ (common.loose), който прощава
разликите в транслитерацията.

  yes   = заглавие + фамилия на автора
  maybe = само заглавие (ключ ≥ 6 знака)
"""
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

import config
import fetch
from common import loose, parse_book

BOOK_EXT = re.compile(r"\.(epub|pdf|fb2(\.zip)?|mobi|azw3?|djvu?|cb[rz7]|txt\.zip|docx?|rtf|odt|lit|kepub\.epub)$",
                      re.I)
AUDIO_EXT = re.compile(r"\.(mp3|m4b|m4a|ogg|opus|flac|aac)$", re.I)
TTL = 120  # секунди: папките са малки, сканира се при нужда


def _surname(author):
    w = re.findall(r"[^\W\d_]+", author or "")
    return loose(w[-1]) if w else ""


def keys(title, author):
    """-> (силни, слаби) ключове за едно заглавие."""
    t = loose(re.sub(r"[\(\[].*?[\)\]]", " ", title or ""))
    strong, weak = set(), set()
    if len(t) >= 3:
        sur = _surname(author)
        if sur:
            strong.add(f"{t}|{sur}")
        if len(t) >= 6:
            weak.add(t)
    return strong, weak


class BookLibrary:
    def __init__(self):
        self.items, self.built = [], 0
        self._lock = threading.Lock()
        self._strong, self._weak = {}, {}
        self.qb = None  # qbit.QBit, задава се от app.py

    def roots(self):
        base = Path(config.OTHER_DIR)
        out = [base / config.KIND_SUBDIRS[k] for k in ("book", "audiobook", "comic", "magazine")]
        return out + [Path(p) for p in config.BOOK_DIRS]

    def _ensure(self):
        if time.time() - self.built > TTL or fetch.last_done > self.built:
            with self._lock:
                if time.time() - self.built > TTL or fetch.last_done > self.built:
                    self._scan()

    def invalidate(self):
        self.built = 0

    def _add(self, items, path, title, author, kind, size=0, source="файл"):
        items.append({"path": str(path), "title": title, "author": author, "kind": kind, "size": size,
                      "source": source})

    def _scan(self):
        items = []
        for root in self.roots():
            kind = next((k for k, d in config.KIND_SUBDIRS.items() if root.name == d), "book")
            if not root.is_dir():
                continue
            audio_dirs = set()
            for dirpath, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for f in files:
                    p = Path(dirpath) / f
                    if f.endswith(".part"):
                        continue
                    if AUDIO_EXT.search(f):           # аудиокнига = папката с аудио файловете
                        audio_dirs.add(Path(dirpath))
                        continue
                    if not BOOK_EXT.search(f):
                        continue
                    b = parse_book(BOOK_EXT.sub("", f))
                    author = b["author"]
                    # „Автор/Заглавие.epub“: авторът е името на папката
                    if not author and Path(dirpath) != root:
                        author = Path(dirpath).name
                    try:
                        size = p.stat().st_size
                    except OSError:
                        size = 0
                    self._add(items, p, b["title"], author, kind, size)
            for d in audio_dirs:
                if d == root:
                    continue
                b = parse_book(d.name)
                author = b["author"] or (d.parent.name if d.parent != root else "")
                self._add(items, d, b["title"], author, "audiobook")
        items += self._calibre()
        have = {os.path.normcase(i["path"]) for i in items}
        # от qBittorrent само това, което сканирането не е видяло (нито самия път, нито файл в папката му)
        items += [i for i in self._qbit() if not any(
            h == os.path.normcase(i["path"]) or h.startswith(os.path.normcase(i["path"]) + os.sep) for h in have)]
        strong, weak = {}, {}
        for it in items:
            s, w = keys(it["title"], it["author"])
            for k in s:
                strong.setdefault(k, []).append(it)
            for k in w:
                weak.setdefault(k, []).append(it)
        self.items, self._strong, self._weak, self.built = items, strong, weak, time.time()

    def _qbit(self):
        """Завършените торенти в QBIT_OTHER_SAVEPATH. Нужно е, защото SMB споделянето (N:) често показва остарял
        списък на папката: нова папка от qBittorrent не се вижда при обхождане, макар че файлът е там."""
        if not self.qb:
            return []
        import subjobs
        base = config.QBIT_OTHER_SAVEPATH.rstrip("/") + "/"
        sub2kind = {d: k for k, d in config.KIND_SUBDIRS.items()}
        out = []
        try:
            tl = [t for t in self.qb.torrent_list() if t.get("progress", 0) >= 1
                  and ((t.get("save_path") or "").rstrip("/") + "/").startswith(base)]
        except Exception:
            return []
        for t in tl[:300]:
            kind = sub2kind.get(t["save_path"][len(base):].strip("/").split("/")[0], "")
            if kind not in ("book", "audiobook", "comic", "magazine"):
                continue
            local = subjobs.to_local(t.get("content_path") or "") or t.get("content_path") or t["name"]
            b = parse_book(BOOK_EXT.sub("", t["name"]))
            self._add(out, local, b["title"], b["author"], kind, t.get("size", 0), source="qBittorrent")
            try:  # и отделните файлове (сборници: „Автор - Заглавие.epub“ вътре в папката)
                files = self.qb._req("GET", "torrents/files", params={"hash": t["hash"]}).json()
            except Exception:
                files = []
            for f in [f for f in files if BOOK_EXT.search(f["name"])][:30]:
                fb = parse_book(BOOK_EXT.sub("", f["name"].rsplit("/", 1)[-1]))
                if fb["title"] != b["title"]:
                    self._add(out, f"{local}{os.sep}{f['name'].split('/', 1)[-1]}", fb["title"],
                              fb["author"] or b["author"], kind, f.get("size", 0), source="qBittorrent")
        return out

    def _calibre(self):
        db = config.CALIBRE_DB
        if not db or not Path(db).exists():
            return []
        root = Path(db).parent
        try:
            c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
            rows = c.execute("SELECT b.title, b.path, (SELECT group_concat(a.name, ' & ') FROM books_authors_link l "
                             "JOIN authors a ON a.id=l.author WHERE l.book=b.id) FROM books b").fetchall()
            c.close()
        except sqlite3.Error:
            return []
        out = []
        for title, path, authors in rows:
            first = (authors or "").split(" & ")[0]
            self._add(out, root / path, title, first, "book", source="Calibre")
        return out

    def match(self, title_author_pairs):
        """[(заглавие, автор), …] -> ('yes'|'maybe'|None, [items])"""
        self._ensure()
        yes, maybe = {}, {}
        for title, author in title_author_pairs:
            s, w = keys(title, author)
            for k in s:
                for it in self._strong.get(k, []):
                    yes[it["path"]] = it
            for k in w:
                for it in self._weak.get(k, []):
                    maybe[it["path"]] = it
        if yes:
            return "yes", list(yes.values())
        if maybe:
            return "maybe", list(maybe.values())
        return None, []

    def count(self):
        self._ensure()
        return len(self.items)


LIB = BookLibrary()
