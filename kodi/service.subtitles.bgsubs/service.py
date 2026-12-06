"""Kodi subtitle service: BG субтитри от opensubtitles.org, subsunacs.net и subs.sab.bz."""
import os
import re
import sys
from urllib.parse import parse_qsl, quote_plus, unquote, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ADDON_NAME = ADDON.getAddonInfo("name")
sys.path.insert(0, os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo("path")), "resources", "lib"))

import bgsubs  # noqa: E402

HANDLE = int(sys.argv[1])
TEMP = xbmcvfs.translatePath("special://temp/bgsubs/")
MAX_RESULTS = 50
MIN_GOOD_SCORE = 4


def log(msg, level=xbmc.LOGINFO):
    xbmc.log("[%s] %s" % (ADDON_ID, msg), level)


def notify(msg, error=False):
    xbmcgui.Dialog().notification(ADDON_NAME, msg,
                                  xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO, 5000)


def tr(string_id):
    return ADDON.getLocalizedString(string_id)


def _num(label):
    v = xbmc.getInfoLabel(label)
    return int(v) if v and v.isdigit() else None


def playing_path():
    try:
        path = xbmc.Player().getPlayingFile()
    except RuntimeError:
        return ""
    if path.startswith("stack://"):  # филм на части -> първата
        path = path[len("stack://"):].split(" , ")[0]
    m = re.match(r"^(?:rar|zip|archive)://([^/]+)/(.*)$", path)
    if m:  # видео в архив -> име на вътрешния файл, папка на архива
        path = unquote(m.group(1)).rsplit("/", 1)[0] + "/" + m.group(2)
    return unquote(path)


def library_target(release):
    """Цел от данните на библиотеката (може да са грешни при зле разпознат филм)."""
    show = xbmc.getInfoLabel("VideoPlayer.TVshowtitle")
    title = show or xbmc.getInfoLabel("VideoPlayer.OriginalTitle") or xbmc.getInfoLabel("VideoPlayer.Title")
    if not title:
        return None
    return {"title": title, "year": None if show else _num("VideoPlayer.Year"),
            "season": _num("VideoPlayer.Season") if show else None,
            "episode": _num("VideoPlayer.Episode") if show else None, "release": release}


def enabled_providers():
    return [p for p in bgsubs.PROVIDERS if ADDON.getSettingBool("use_" + p)]


def build_targets(params):
    path = playing_path()
    file_tgt = bgsubs.target_from_path(path) if path else None
    release = file_tgt["release"] if file_tgt else ""
    if params.get("action") == "manualsearch":
        tgt = bgsubs.parse_release(unquote(params.get("searchstring", "")))
        tgt["release"] = release
        if file_tgt and tgt["season"] is None and tgt["episode"] is None:
            tgt["season"], tgt["episode"] = file_tgt["season"], file_tgt["episode"]
        return [tgt]
    lib_tgt = library_target(release)
    targets = [file_tgt, lib_tgt] if ADDON.getSettingBool("prefer_filename") else [lib_tgt, file_tgt]
    targets = [t for t in targets if t and t.get("title")]
    if len(targets) == 2 and bgsubs.norm(targets[0]["title"]) == bgsubs.norm(targets[1]["title"]):
        # еднакво заглавие -> една заявка, с повече данни (година/епизод от който ги има)
        a, b = targets
        for k in ("year", "season", "episode"):
            if a.get(k) is None:
                a[k] = b.get(k)
        targets = [a]
    return targets


def search(params):
    targets = build_targets(params)
    if not targets:
        return
    providers = enabled_providers()
    merged, errors = {}, {}
    for tgt in targets:
        log("search %r" % tgt)
        results, errs = bgsubs.search_all(tgt, providers)
        errors.update(errs)
        for r in results:
            key = (r["provider"], r["id"])
            if key not in merged or r["score"] > merged[key][0]["score"]:
                merged[key] = (r, tgt)
        if any(r["score"] >= MIN_GOOD_SCORE for r in results):
            break  # първото заглавие даде добри резултати — второто не е нужно
    for name, err in errors.items():
        log("%s: %s" % (name, err), xbmc.LOGWARNING)
    if errors and not merged:
        notify(tr(32021) % ", ".join(errors), error=True)
    ranked = sorted(merged.values(), key=lambda x: (-x[0]["score"], -(x[0].get("downloads") or 0)))
    for r, tgt in ranked[:MAX_RESULTS]:
        name = r["title"] + (" (%d)" % r["year"] if r.get("year") else "")
        if r["release"]:  # релийзът е най-полезното за избор -> първи
            name = "%s · %s" % (r["release"], name)
        label2 = "[%s] %s" % (bgsubs.PROVIDER_LABEL[r["provider"]], name)
        if r.get("cds", 1) > 1:
            label2 += " · %d CD" % r["cds"]
        li = xbmcgui.ListItem(label="Bulgarian", label2=label2)
        stars = sum(r["score"] >= x for x in (4, 6, 8, 10, 12))
        li.setArt({"icon": str(stars), "thumb": "bg"})
        li.setProperty("sync", "true" if bgsubs.release_match(r, tgt) else "false")
        li.setProperty("hearing_imp", "false")
        q = {"action": "download", "provider": r["provider"], "id": r["id"], "title": tgt.get("title") or "",
             "release": tgt.get("release") or "",
             "season": "" if tgt.get("season") is None else tgt["season"],
             "episode": "" if tgt.get("episode") is None else tgt["episode"]}
        xbmcplugin.addDirectoryItem(HANDLE, "plugin://%s/?%s" % (ADDON_ID, urlencode(q)), li, isFolder=False)


def _walk_archive(url, found):
    dirs, files = xbmcvfs.listdir(url)
    for f in files:
        if os.path.splitext(f)[1].lower() in bgsubs.SUB_EXT:
            fh = xbmcvfs.File(url + f)
            try:
                found.append((f, bytes(fh.readBytes())))
            finally:
                fh.close()
    for d in dirs:
        _walk_archive(url + d.rstrip("/") + "/", found)


def extract_with_vfs(data, kind):
    """RAR/7z през VFS добавките на Kodi (vfs.libarchive; за RAR и vfs.rar)."""
    arc = os.path.join(TEMP, "archive." + kind)
    with open(arc, "wb") as f:
        f.write(data)
    for scheme in (("archive", "rar") if kind == "rar" else ("archive",)):
        found = []
        try:
            _walk_archive("%s://%s/" % (scheme, quote_plus(arc)), found)
        except Exception as e:
            log("%s:// failed: %s" % (scheme, e), xbmc.LOGWARNING)
        if found:
            return found
    return []


def reset_temp():
    if xbmcvfs.exists(TEMP):
        for f in xbmcvfs.listdir(TEMP)[1]:
            xbmcvfs.delete(os.path.join(TEMP, f))
    else:
        xbmcvfs.mkdirs(TEMP)


def download(params):
    tgt = {"title": params.get("title", ""), "release": params.get("release", ""), "year": None,
           "season": int(params["season"]) if params.get("season", "").isdigit() else None,
           "episode": int(params["episode"]) if params.get("episode", "").isdigit() else None}
    reset_temp()
    try:
        data, fname = bgsubs.fetch(params["provider"], params["id"])
    except Exception as e:
        log("download failed: %s" % e, xbmc.LOGERROR)
        notify(tr(32022), error=True)
        return
    kind = bgsubs.archive_kind(data)
    if kind == "zip":
        files = bgsubs.unzip_subs(data)
    elif kind:
        files = extract_with_vfs(data, kind)
        if not files:
            notify(tr(32023), error=True)
            return
    else:
        files = [(fname, data)] if os.path.splitext(fname)[1].lower() in bgsubs.SUB_EXT else []
    if not files:
        notify(tr(32024), error=True)
        return
    name, raw = bgsubs.pick_file(files, tgt)
    ext = os.path.splitext(name)[1].lower()
    text, removed = bgsubs.clean_ads(bgsubs.to_text(raw), ext)
    log("picked %s of %d file(s), ads removed: %d" % (name, len(files), removed))
    out = os.path.join(TEMP, re.sub(r'[\\/:*?"<>|]+', "_", os.path.splitext(name)[0]) + ext)
    with open(out, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
    xbmcplugin.addDirectoryItem(HANDLE, out, xbmcgui.ListItem(label=out), isFolder=False)


def main():
    params = dict(parse_qsl(sys.argv[2].lstrip("?")))
    action = params.get("action")
    try:
        if action in ("search", "manualsearch"):
            search(params)
        elif action == "download":
            download(params)
    except Exception as e:
        log("%s failed: %r" % (action, e), xbmc.LOGERROR)
        notify(str(e)[:100], error=True)
    xbmcplugin.endOfDirectory(HANDLE)


main()
