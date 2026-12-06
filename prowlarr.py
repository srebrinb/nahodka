"""Живо търсене през Prowlarr (всички добавени там тракери наведнъж)."""
import hashlib
import html
import re

import requests

import config
from indexer import make_row

COLS = ("hash", "source", "title", "description", "upload_date", "cat1", "cat2", "size", "bgaudio", "kind",
        "ptitle", "ntitle", "alts", "year", "season", "episode", "res", "vcodec", "src", "gkey", "author")
# Newznab категории (хилядите) -> горните категории на каталога
CATS = {1: "Игри", 2: "Филми", 3: "Музика", 4: "Програми", 5: "Сериали", 6: "XXX", 7: "Книги"}
# подкатегории, които принадлежат другаде: Audio/Audiobook -> книги, PC/Games -> игри
SUBCATS = {3030: "Книги", 4050: "Игри"}
_BG_AUDIO = re.compile(r"bg[\s._-]*audio|бг[\s._-]*аудио", re.I)
_HASH = re.compile(r"[0-9a-f]{40}")


def enabled():
    return bool(config.PROWLARR_URL and config.PROWLARR_KEY)


def search(q, categories=None):
    """-> списък редове като тези в catalog.db + seeders/leechers/live_url/has_hash.
    categories: Newznab категории (2000 филми, 5000 сериали, 7000 книги, 4000 софтуер, 1000 игри…)."""
    params = [("query", q), ("type", "search"), ("limit", 200)]
    params += [("categories", c) for c in categories or []]
    r = requests.get(f"{config.PROWLARR_URL}/api/v1/search", timeout=config.PROWLARR_TIMEOUT,
                     params=params,
                     headers={"X-Api-Key": config.PROWLARR_KEY})
    r.raise_for_status()
    out, seen = [], set()
    for x in r.json():
        if x.get("protocol") != "torrent":
            continue
        guid = x.get("guid") or ""
        link = x.get("magnetUrl") or x.get("downloadUrl") or ""
        h = (x.get("infoHash") or "").lower()
        has_hash = bool(_HASH.fullmatch(h))
        if not has_hash:  # частен тракер без hash -> условен ключ, тегли се през Prowlarr
            if not link:
                continue
            h = hashlib.sha1(guid.encode("utf-8")).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        cats = x.get("categories") or []
        cid = next((c["id"] for c in cats if c.get("id", 0) < 100000), 0)
        title = html.unescape(x.get("title") or "")   # някои тракери връщат „&amp;“
        row = dict(zip(COLS, make_row((x.get("indexer") or "prowlarr", {
            "magnet": "btih:" + h, "title": title, "description": "",
            "categories_path": [SUBCATS.get(cid) or CATS.get(cid // 1000, "Други"),
                                next((c.get("name") or "" for c in cats if c.get("id") == cid), "")],
            # някои тракери не дават дата и Prowlarr слага „сега“
            "upload_date": (x.get("publishDate") or "")[:10] if x.get("ageMinutes", 0) >= 1 else "",
            "bgaudio": bool(_BG_AUDIO.search(title))}))))
        row["size"] = x.get("size") or 0
        row["seeders"], row["leechers"] = x.get("seeders"), x.get("leechers")
        row["has_hash"] = has_hash
        # истинският магнет носи тракера на сайта; иначе qBittorrent тегли .torrent през Prowlarr
        row["live_url"] = guid if guid.startswith("magnet:") else (None if has_hash else link)
        out.append(row)
    # тракер, който връща едно и също число за всичко (Zamunda: 1/1), всъщност не знае сийдърите:
    # оставят се празни и UI-то ги пита от публичните тракери
    by_src = {}
    for row in out:
        by_src.setdefault(row["source"], []).append(row)
    for rows in by_src.values():
        if len(rows) >= 3 and len({(x["seeders"], x["leechers"]) for x in rows}) == 1:
            for x in rows:
                x["seeders"] = x["leechers"] = None if x["has_hash"] else x["seeders"]
    return out
