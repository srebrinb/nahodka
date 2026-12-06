"""Фонови HTTP тегления (книги, софтуер) с прогрес и проверка на SHA256.

resolve() се вика във фоновата нишка и връща (url, sha256 | None): адресът се строи на сървъра.
"""
import hashlib
import os
import threading
import time
import uuid

import requests

import config

TIMEOUT = 30
MAX_BYTES = 4 * 1024 ** 3
S = requests.Session()
S.headers["User-Agent"] = config.HTTP_UA

jobs = {}
_lock = threading.Lock()
last_done = 0.0  # кога последно е завършило теглене (библиотеката с книги се пресканира след това)


def start(title, label, dest, resolve, session=None):
    """dest: Path. Ако файлът вече съществува -> готова задача без теглене."""
    if dest.exists():
        return {"id": None, "status": "done", "path": str(dest), "msg": "Вече е свален"}
    job = {"id": uuid.uuid4().hex[:12], "status": "running", "title": title, "fmt": label, "path": str(dest),
           "done": 0, "total": 0, "msg": "", "sha256": "", "t": time.time()}
    with _lock:
        if len(jobs) > 200:
            for k in sorted(jobs, key=lambda k: jobs[k]["t"])[:100]:
                jobs.pop(k)
        jobs[job["id"]] = job
    threading.Thread(target=_run, args=(job, dest, resolve, session or S), daemon=True).start()
    return job


def _run(job, dest, resolve, session):
    tmp = dest.with_name(dest.name + ".part")
    try:
        url, want = resolve()
        h = hashlib.sha256()
        with session.get(url, stream=True, timeout=TIMEOUT, allow_redirects=True) as r:
            r.raise_for_status()
            if "text/html" in r.headers.get("Content-Type", ""):
                raise RuntimeError("Сайтът върна страница вместо файл (проверка/лимит) – отвори в браузъра")
            job["total"] = int(r.headers.get("Content-Length") or 0)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
                    h.update(chunk)
                    job["done"] += len(chunk)
                    if job["done"] > MAX_BYTES:
                        raise RuntimeError("Файлът е прекалено голям")
        if job["done"] < 512:
            raise RuntimeError("Празен файл")
        got = h.hexdigest()
        if want and got.lower() != want.lower():
            raise RuntimeError(f"SHA256 не съвпада (очакван {want[:12]}…, получен {got[:12]}…) – файлът е изтрит")
        os.replace(tmp, dest)
        global last_done
        last_done = time.time()
        job["sha256"] = "проверен" if want else ""
        job["status"], job["msg"] = "done", f"Записан: {dest}" + (" (SHA256 ✔)" if want else "")
    except Exception as e:
        job["status"], job["msg"] = "error", str(e)[:300]
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def list_jobs():
    with _lock:
        return sorted(jobs.values(), key=lambda j: -j["t"])[:30]


def safe_name(s, limit=150):
    import re
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", s or "")
    return re.sub(r"\s+", " ", s).strip(" .")[:limit]
