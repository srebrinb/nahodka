"""Свободен / официален софтуер: winget (Windows), GitHub Releases, F-Droid (Android, вкл. Onyx Boox).

Търсенето връща пакети; файловете (инсталатори, assets, APK) се взимат при поискване (/api/soft/files),
защото GitHub без токен позволява само 60 заявки на час. Тегли се във OTHER_DIR/Software; когато източникът
дава SHA256 (winget, GitHub), файлът се проверява и при разминаване се изтрива.
"""
import re
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlparse

import requests

import config
import fetch

TIMEOUT = 20
S = requests.Session()
S.headers["User-Agent"] = config.HTTP_UA


def _dest(*parts):
    return Path(config.OTHER_DIR) / config.KIND_SUBDIRS["software"] / Path(*[fetch.safe_name(p, 120) for p in parts])


def _vkey(v):
    """Ключ за сравняване на версии: '26.06' > '9.20', '1.10' > '1.9'."""
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"[.\-+_ ]", str(v))]


# ---------------------------------------------------------------- winget

WG_DB = config.DATA_DIR / "winget.db"
WG_CDN = "https://cdn.winget.microsoft.com/cache/"
WG_MAX_AGE = 7 * 86400
_wg_lock = threading.Lock()
_wg_state = {"updating": False, "error": ""}


def winget_refresh(force=False):
    """Сваля официалния индекс на winget (source.msix -> Public/index.db). ~25 MB, ~50 MB разархивиран."""
    if not force and WG_DB.exists() and time.time() - WG_DB.stat().st_mtime < WG_MAX_AGE:
        return False
    if not _wg_lock.acquire(blocking=False):
        return False
    _wg_state["updating"] = True
    try:
        config.DATA_DIR.mkdir(exist_ok=True)
        msix, tmp = WG_DB.with_suffix(".msix"), WG_DB.with_suffix(".tmp")
        with S.get(WG_CDN + "source.msix", stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(msix, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
        with zipfile.ZipFile(msix) as z, z.open("Public/index.db") as src, open(tmp, "wb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
        tmp.replace(WG_DB)
        msix.unlink(missing_ok=True)
        _wg_state["error"] = ""
        return True
    except Exception as e:
        _wg_state["error"] = str(e)[:200]
        return False
    finally:
        _wg_state["updating"] = False
        _wg_lock.release()


def _wg():
    return sqlite3.connect(f"file:{WG_DB}?mode=ro", uri=True)


def search_winget(q):
    if not WG_DB.exists():
        threading.Thread(target=winget_refresh, daemon=True).start()
        raise RuntimeError("индексът на winget се сваля (около минута) – опитай пак след малко")
    if time.time() - WG_DB.stat().st_mtime > WG_MAX_AGE:
        threading.Thread(target=winget_refresh, daemon=True).start()
    words = [w for w in re.findall(r"[\w.+#-]+", q.lower()) if w]
    if not words:
        return []
    where = " AND ".join("lower(i.id || ' ' || n.name) LIKE ?" for _ in words)
    with _wg() as c:
        rows = c.execute(f"SELECT i.id, n.name, v.version FROM manifest m JOIN ids i ON i.rowid=m.id "
                         f"JOIN names n ON n.rowid=m.name JOIN versions v ON v.rowid=m.version WHERE {where}",
                         [f"%{w}%" for w in words]).fetchall()
    pk = {}
    for pid, name, ver in rows:
        p = pk.setdefault(pid, {"name": name, "versions": []})
        p["versions"].append(ver)
    ql = q.lower().strip()
    out = []
    for pid, p in pk.items():
        latest = max(p["versions"], key=_vkey)
        nm = p["name"].lower()
        rank = (0 if nm == ql or pid.lower().split(".")[-1] == ql.replace(" ", "") else
                1 if nm.startswith(ql) else 2, len(nm))
        out.append((rank, {"provider": "winget", "id": pid, "name": p["name"], "version": latest,
                           "desc": pid, "url": f"https://winstall.app/apps/{quote(pid)}",
                           "extra": f"{len(set(p['versions']))} версии", "platform": "Windows"}))
    return [x for _, x in sorted(out, key=lambda t: t[0])[:25]]


def _wg_manifest_path(pid, version):
    with _wg() as c:
        r = c.execute("SELECT m.pathpart FROM manifest m JOIN ids i ON i.rowid=m.id JOIN versions v ON "
                      "v.rowid=m.version WHERE i.id=? AND v.version=?", (pid, version)).fetchone()
        if not r:
            raise ValueError("Няма такава версия в winget")
        parts, pp = [], r[0]
        while pp is not None:
            parent, part = c.execute("SELECT parent, pathpart FROM pathparts WHERE rowid=?", (pp,)).fetchone()
            parts.append(part)
            pp = parent
    return "/".join(reversed(parts)).lstrip("/")


def _unq(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
    return v


def parse_manifest(text):
    """Минимален парсер на обединения winget манифест: ключовете от първо ниво + списъка Installers.
    Ключовете от първо ниво (InstallerType, Scope, …) се наследяват от инсталаторите."""
    root, inst, cur, section = {}, [], None, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(\w+):\s*(.*)$", line)
        if m:
            section, cur = m.group(1), None
            if m.group(2):
                root[section] = _unq(m.group(2))
            continue
        if section != "Installers":
            continue
        m = re.match(r"^- (\w+):\s*(.*)$", line)
        if m:
            cur = {}
            inst.append(cur)
        else:
            m = re.match(r"^  (\w+):\s*(.*)$", line)
        if m and cur is not None and m.group(2):
            cur[m.group(1)] = _unq(m.group(2))
    for i in inst:
        for k in ("InstallerType", "Scope", "InstallerLocale", "NestedInstallerType"):
            if k not in i and k in root:
                i[k] = root[k]
    return root, inst


def _wg_load(pid, version):
    r = S.get(WG_CDN + _wg_manifest_path(pid, version), timeout=TIMEOUT)
    r.raise_for_status()
    return parse_manifest(r.content.decode("utf-8", "replace"))


def files_winget(pid):
    with _wg() as c:
        vers = [v for (v,) in c.execute("SELECT v.version FROM manifest m JOIN ids i ON i.rowid=m.id JOIN versions v "
                                        "ON v.rowid=m.version WHERE i.id=?", (pid,))]
    if not vers:
        raise ValueError("Няма такъв пакет в winget")
    version = max(vers, key=_vkey)
    root, inst = _wg_load(pid, version)
    files = []
    for n, i in enumerate(inst):
        if not i.get("InstallerUrl"):
            continue
        label = " · ".join(x for x in (i.get("Architecture"), i.get("InstallerType"), i.get("Scope"),
                                       i.get("InstallerLocale")) if x)
        files.append({"key": f"{version}|{n}", "name": _url_name(i["InstallerUrl"]), "label": label,
                      "size": 0, "sha256": bool(i.get("InstallerSha256"))})
    info = {k: root.get(k, "") for k in ("PackageName", "Publisher", "ShortDescription", "License", "PackageUrl")}
    info["version"] = version
    return {"files": files, "info": info}


def _url_name(url):
    name = unquote(PurePosixPath(urlparse(url).path).name)
    return name if re.search(r"\.\w{2,5}$", name) else ""


def get_winget(pid, key, title):
    version, _, n = key.partition("|")
    if not n.isdigit():
        raise ValueError("Невалиден ключ")
    root, inst = _wg_load(pid, version)
    i = inst[int(n)]
    url = i.get("InstallerUrl", "")
    if not url.startswith("https://"):
        raise ValueError("winget: адресът не е https")
    ext = {"msi": "msi", "wix": "msi", "msix": "msix", "appx": "appx", "zip": "zip"}.get(i.get("InstallerType", ""), "exe")
    name = _url_name(url) or f"{pid}-{version}-{i.get('Architecture', '')}.{ext}"
    dest = _dest(f"{root.get('PackageName') or pid} {version}", name)
    return fetch.start(title or pid, i.get("Architecture", ""), dest, lambda: (url, i.get("InstallerSha256")), S)


# ---------------------------------------------------------------- GitHub Releases

GH = "https://api.github.com"


def _gh(path, **params):
    h = {"Accept": "application/vnd.github+json"}
    if config.GITHUB_TOKEN:
        h["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    r = S.get(GH + path, params=params, headers=h, timeout=TIMEOUT)
    if r.status_code == 403 and r.headers.get("X-RateLimit-Remaining") == "0":
        reset = int(r.headers.get("X-RateLimit-Reset") or 0)
        raise RuntimeError(f"лимит на GitHub API до {time.strftime('%H:%M', time.localtime(reset))} "
                           "(сложи BGT_GITHUB_TOKEN в local.env за 5000 заявки/час)")
    r.raise_for_status()
    return r.json()


def search_github(q):
    j = _gh("/search/repositories", q=f"{q} archived:false", per_page=15)
    return [{"provider": "github", "id": it["full_name"], "name": it["full_name"], "desc": it.get("description") or "",
             "version": "", "url": it["html_url"], "extra": f"★ {it['stargazers_count']:,}".replace(",", " "),
             "platform": ""} for it in j.get("items") or []]


_PLAT = [("Android", r"\.apk$|android"), ("Windows", r"\.(exe|msi|msix)$|win(dows)?[-_.]?(x?64|32|arm)?|\bwin\b"),
         ("macOS", r"\.(dmg|pkg)$|mac|darwin|osx"), ("Linux", r"\.(deb|rpm|appimage|flatpak|snap)$|linux"),
         ("код", r"source|[-_.]src\b")]


def _plat(name):
    return next((p for p, rx in _PLAT if re.search(rx, name, re.I)), "")


def files_github(full):
    rels = _gh(f"/repos/{full}/releases", per_page=6)
    rel = next((r for r in rels if not r.get("draft") and not r.get("prerelease")), None) or \
        next((r for r in rels if not r.get("draft")), None)
    if not rel:
        raise ValueError("Няма издания (releases) в това хранилище")
    tag = rel.get("tag_name", "")
    files = [{"key": f"{tag}|{a['id']}", "name": a["name"], "label": _plat(a["name"]), "size": a.get("size", 0),
              "sha256": bool((a.get("digest") or "").startswith("sha256:"))} for a in rel.get("assets") or []]
    return {"files": files[:60], "info": {"PackageName": full, "version": rel.get("tag_name", ""),
                                          "ShortDescription": rel.get("name") or "",
                                          "PackageUrl": rel.get("html_url", ""),
                                          "Published": (rel.get("published_at") or "")[:10]}}


def get_github(full, key, title):
    tag, _, aid = key.rpartition("|")
    if not aid.isdigit() or not tag or len(tag) > 100:
        raise ValueError("Невалиден ключ")
    repo = full.split("/")[1]
    # файлът трябва да е от точно това издание (и версията влиза в името на папката)
    rel = _gh(f"/repos/{full}/releases/tags/{quote(tag, safe='')}")
    a = next((x for x in rel.get("assets") or [] if str(x["id"]) == aid), None)
    if not a:
        raise ValueError("Файлът не е в това издание")
    url = a.get("browser_download_url", "")
    if not url.startswith(f"https://github.com/{full}/releases/download/"):
        raise ValueError("Неочакван адрес на файла")
    digest = a.get("digest") or ""
    sha = digest[7:] if digest.startswith("sha256:") else None
    return fetch.start(title or repo, _plat(a["name"]), _dest(f"{repo} {tag}", a["name"]), lambda: (url, sha), S)


# ---------------------------------------------------------------- F-Droid

def search_fdroid(q):
    j = S.get("https://search.f-droid.org/api/search_apps", params={"q": q}, timeout=TIMEOUT).json()
    out = []
    for a in (j.get("apps") or [])[:15]:
        pkg = a.get("url", "").rstrip("/").rsplit("/", 1)[-1]
        if re.fullmatch(r"[\w.]+", pkg):
            out.append({"provider": "fdroid", "id": pkg, "name": a.get("name") or pkg, "desc": a.get("summary") or "",
                        "version": "", "url": f"https://f-droid.org/packages/{pkg}/", "extra": "",
                        "platform": "Android"})
    return out


# Локален индекс (index-v2.json, ~76 MB -> data/fdroid.db, няколко MB): архитектура и SHA256 за всяко APK.
# Без него API v1 не казва архитектурата, а suggestedVersionCode често е сборката за x86 (726 от ~5100 пакета
# имат отделни APK по архитектура) – неизползваема на Onyx Boox (ARM).
FD_DB = config.DATA_DIR / "fdroid.db"
FD_INDEX = "https://f-droid.org/repo/index-v2.json"
_fd_state = {"updating": False, "error": ""}


def fdroid_refresh(force=False):
    """Пуска отделен процес (паметта за 76 MB JSON се освобождава веднага след това)."""
    if not force and FD_DB.exists() and time.time() - FD_DB.stat().st_mtime < WG_MAX_AGE:
        return False
    if _fd_state["updating"]:
        return False
    _fd_state["updating"] = True
    try:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--fdroid-index"],
                           capture_output=True, text=True, timeout=900)
        _fd_state["error"] = "" if r.returncode == 0 else (r.stderr or r.stdout)[-300:]
        return r.returncode == 0
    except Exception as e:
        _fd_state["error"] = str(e)[:200]
        return False
    finally:
        _fd_state["updating"] = False


def _build_fdroid_index():
    import json
    config.DATA_DIR.mkdir(exist_ok=True)
    js, tmp = FD_DB.with_suffix(".json"), FD_DB.with_suffix(".tmp")
    with S.get(FD_INDEX, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(js, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    with open(js, encoding="utf-8") as f:
        d = json.load(f)
    tmp.unlink(missing_ok=True)
    c = sqlite3.connect(tmp)
    c.execute("CREATE TABLE versions(pkg TEXT, vc INTEGER, vname TEXT, abi TEXT, size INTEGER, sha256 TEXT, "
              "file TEXT, added INTEGER)")
    c.executemany("INSERT INTO versions VALUES(?,?,?,?,?,?,?,?)", [
        (pkg, v["manifest"]["versionCode"], v["manifest"].get("versionName", ""),
         ",".join(v["manifest"].get("nativecode") or []), v["file"].get("size", 0), v["file"].get("sha256", ""),
         v["file"]["name"].lstrip("/"), v.get("added", 0))
        for pkg, p in d["packages"].items() for v in p.get("versions", {}).values()])
    c.execute("CREATE INDEX ix_pkg ON versions(pkg, vc)")
    c.commit()
    c.close()
    tmp.replace(FD_DB)
    js.unlink(missing_ok=True)


def _abi_rank(abi):
    """По-малко = по-добре за ARM устройство (Onyx Boox): arm64 > armv7 > универсално > x86."""
    abis = abi.split(",") if abi else []
    for n, want in enumerate(config.FDROID_ABIS):
        if want in abis:
            return n
    return len(config.FDROID_ABIS) if not abis else 99


def _fd_versions(pkg):
    if not FD_DB.exists():
        threading.Thread(target=fdroid_refresh, daemon=True).start()
        return None
    with sqlite3.connect(f"file:{FD_DB}?mode=ro", uri=True) as c:
        return c.execute("SELECT vc, vname, abi, size, sha256, file FROM versions WHERE pkg=? ORDER BY vc DESC",
                         (pkg,)).fetchall()


def files_fdroid(pkg):
    rows = _fd_versions(pkg)
    if rows is None:  # индексът още се сваля: без архитектура и SHA256
        j = S.get(f"https://f-droid.org/api/v1/packages/{pkg}", timeout=TIMEOUT)
        if j.status_code == 404:
            raise ValueError("Няма такъв пакет в F-Droid")
        rows = [(p["versionCode"], p.get("versionName", ""), "?", 0, "", "") for p in j.json().get("packages") or []]
    if not rows:
        raise ValueError("Няма такъв пакет в F-Droid")
    latest = rows[0][1]
    best = min((r for r in rows if r[1] == latest), key=lambda r: (_abi_rank(r[2]), -r[0]))
    files = []
    for vc, vname, abi, size, sha, _ in rows[:9]:
        label = f"{vname} · {abi.replace(',', ', ') if abi else 'всички архитектури'}"
        if vc == best[0] and abi != "?":
            label += " (препоръчана за ARM / Boox)"
        files.append({"key": str(vc), "name": f"{pkg}_{vc}.apk", "label": label, "size": size, "sha256": bool(sha)})
    files.sort(key=lambda f: f["key"] != str(best[0]))   # препоръчаната най-отгоре
    return {"files": files, "info": {"PackageName": pkg, "version": latest,
                                     "ShortDescription": "подписан APK от F-Droid",
                                     "PackageUrl": f"https://f-droid.org/packages/{pkg}/"}}


def get_fdroid(pkg, key, title):
    if not key.isdigit():
        raise ValueError("Невалиден ключ")
    row = next((r for r in _fd_versions(pkg) or [] if str(r[0]) == key), None)
    vname, abi, sha = (row[1], row[2], row[4] or None) if row else (key, "", None)
    url = f"https://f-droid.org/repo/{pkg}_{key}.apk"
    name = f"{title or pkg} {vname}{' ' + abi.split(',')[0] if abi else ''} ({key}).apk"
    return fetch.start(title or pkg, "APK", _dest("Android", name), lambda: (url, sha), S)


# ---------------------------------------------------------------- общо

PROVIDERS = {
    "winget": ("winget", search_winget, files_winget, get_winget, re.compile(r"[\w.+-]{2,120}")),
    "github": ("GitHub", search_github, files_github, get_github, re.compile(r"[\w.-]{1,100}/[\w.-]{1,100}")),
    "fdroid": ("F-Droid", search_fdroid, files_fdroid, get_fdroid, re.compile(r"[A-Za-z][\w]*(\.[\w]+)+")),
}


def _check(provider, id):
    if provider not in PROVIDERS or not PROVIDERS[provider][4].fullmatch(id) or ".." in id:
        raise ValueError("Невалиден източник или id")
    return PROVIDERS[provider]


def search_all(q):
    q = q.strip()
    if len(q) < 2:
        return [], {}
    results, errors = [], {}
    with ThreadPoolExecutor(len(PROVIDERS)) as ex:
        futs = {k: ex.submit(v[1], q) for k, v in PROVIDERS.items()}
        for k, f in futs.items():
            try:
                for it in f.result(timeout=TIMEOUT + 10):
                    it["source"] = PROVIDERS[k][0]
                    results.append(it)
            except Exception as e:
                errors[PROVIDERS[k][0]] = str(e)[:200]
    # на смени по източник: winget, F-Droid, GitHub
    by = {k: [r for r in results if r["provider"] == k] for k in PROVIDERS}
    out = []
    while any(by.values()):
        for k in ("winget", "fdroid", "github"):
            if by[k]:
                out.append(by[k].pop(0))
    return out, errors


def files(provider, id):
    return _check(provider, id)[2](id)


def get(provider, id, key, title=""):
    return _check(provider, id)[3](id, key, title)


if __name__ == "__main__":
    if "--fdroid-index" in sys.argv:
        _build_fdroid_index()
