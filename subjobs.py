"""Субтитри за торенти: пътища от qBittorrent и опашка за още нетеглени торенти."""
import json
import os
import sqlite3
import threading
import time

import config
import subtitles
from common import parse_name


def to_local(remote):
    """Първият съществуващ локален път; ако няма такъв — първият кандидат."""
    cands = [local + remote[len(prefix):].replace("/", os.sep)
             for prefix, local in config.REMOTE_PATH_MAP if remote.startswith(prefix)]
    return next((c for c in cands if os.path.exists(c)), cands[0] if cands else None)


def allowed_roots():
    return [r.lower() for r in config.LIBRARY_ROOTS] + [l.lower() for _, l in config.REMOTE_PATH_MAP]


def is_allowed_video(path):
    p = os.path.abspath(path)
    return (os.path.splitext(p)[1].lower() in config.VIDEO_EXT and os.path.isfile(p)
            and any(p.lower().startswith(r) for r in allowed_roots()))


def torrent_videos(t):
    """Видео файловете на завършен торент (локални пътища)."""
    local = to_local(t.get("content_path") or "")
    if not local or t.get("progress", 0) < 1 or not os.path.exists(local):
        return []
    if os.path.isfile(local):
        return [local] if os.path.splitext(local)[1].lower() in config.VIDEO_EXT else []
    out = []
    for dp, _, fns in os.walk(local):
        for fn in fns:
            full = os.path.join(dp, fn)
            if os.path.splitext(fn)[1].lower() not in config.VIDEO_EXT:
                continue
            if "sample" in fn.lower() and os.path.getsize(full) < 300 * 1024 ** 2:
                continue
            out.append(full)
    return sorted(out)


def torrent_target(t):
    p = parse_name(t.get("name") or "")
    return subtitles.target_from_parse(p, t.get("name") or "")


class Jobs:
    def __init__(self, qb):
        self.qb = qb
        config.DATA_DIR.mkdir(exist_ok=True)
        with self._db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, hash TEXT, name TEXT,
                         choice TEXT, status TEXT, msg TEXT, created REAL, updated REAL)""")

    def _db(self):
        return sqlite3.connect(config.SUBS_DB)

    def add(self, info_hash, name, choice=None):
        """choice=None -> автоматичен избор; иначе {"provider","id"}."""
        with self._db() as c:
            c.execute("INSERT INTO jobs(hash,name,choice,status,msg,created,updated) VALUES(?,?,?,?,?,?,?)",
                      (info_hash.lower(), name, json.dumps(choice) if choice else None, "pending",
                       "чака торентът да се изтегли", time.time(), time.time()))

    def list(self, info_hash=None):
        with self._db() as c:
            c.row_factory = sqlite3.Row
            q = "SELECT * FROM jobs" + (" WHERE hash=?" if info_hash else "") + " ORDER BY id DESC LIMIT 200"
            return [dict(r) for r in c.execute(q, (info_hash,) if info_hash else ())]

    def _set(self, jid, status, msg):
        with self._db() as c:
            c.execute("UPDATE jobs SET status=?, msg=?, updated=? WHERE id=?", (status, msg, time.time(), jid))

    def apply_to_torrent(self, t, choice=None):
        """Слага субтитри за всички видеа на завършен торент. -> съобщение"""
        videos = torrent_videos(t)
        if not videos:
            raise RuntimeError("няма видео файлове (или торентът не е завършен)")
        msgs = []
        if choice:
            # ръчен избор: към видеото, което най-добре пасва (при сезон — по епизод)
            if len(videos) > 1:
                res = {"title": t["name"], "release": choice.get("release") or "", "year": None, "downloads": 0}
                videos = [max(videos, key=lambda v: subtitles.score(res, subtitles.target_from_path(v)))]
            msgs.append(subtitles.place(videos[0], choice["provider"], choice["id"])[0])
            return "; ".join(msgs)
        for v in videos[:40]:
            if subtitles.existing_subs(v):
                msgs.append(f"{os.path.basename(v)}: вече има субтитри")
                continue
            tgt = subtitles.target_from_path(v)
            results, _ = subtitles.search_all(tgt)
            best = next((r for r in results if r["score"] >= config.SUBS_AUTO_MIN_SCORE), None)
            if not best:
                msgs.append(f"{os.path.basename(v)}: няма подходящи")
                continue
            try:
                msgs.append(subtitles.place(v, best["provider"], best["id"], tgt)[0] + f" [{best['provider']}]")
            except Exception as e:
                msgs.append(f"{os.path.basename(v)}: {e}")
        return "; ".join(msgs)

    def tick(self):
        pending = [j for j in self.list() if j["status"] == "pending"]
        if not pending:
            return
        info = {t["hash"].lower(): t for t in self.qb.torrent_list()}
        for j in pending:
            t = info.get(j["hash"])
            if not t:
                self._set(j["id"], "error", "торентът вече не е в qBittorrent")
                continue
            if not torrent_videos(t):
                continue  # още се тегли / мести
            try:
                msg = self.apply_to_torrent(t, json.loads(j["choice"]) if j["choice"] else None)
                self._set(j["id"], "done", msg)
            except Exception as e:
                self._set(j["id"], "error", str(e)[:300])

    def start(self):
        def loop():
            while True:
                try:
                    self.tick()
                except Exception as e:
                    print("subs worker:", e)
                time.sleep(config.SUBS_POLL_SECONDS)
        threading.Thread(target=loop, daemon=True).start()
