"""Минимален клиент за qBittorrent WebUI API v2."""
import threading
import time
from urllib.parse import quote

import requests

import config


class QBit:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["Referer"] = config.QBIT_URL
        self.lock = threading.Lock()
        self._info, self._info_t = {}, 0

    def _login(self):
        if config.QBIT_USER:
            self.s.post(f"{config.QBIT_URL}/api/v2/auth/login", timeout=10,
                        data={"username": config.QBIT_USER, "password": config.QBIT_PASS})

    def _req(self, method, path, **kw):
        url = f"{config.QBIT_URL}/api/v2/{path}"
        r = self.s.request(method, url, timeout=15, **kw)
        if r.status_code == 403:
            self._login()
            r = self.s.request(method, url, timeout=15, **kw)
        r.raise_for_status()
        return r

    def torrents(self, max_age=30):
        """{hash: {progress, state, name}} — кешира се за кратко."""
        with self.lock:
            if time.time() - self._info_t > max_age:
                try:
                    data = self._req("GET", "torrents/info").json()
                    self._info = {t["hash"].lower(): {"progress": t["progress"], "state": t["state"],
                                                      "name": t["name"]} for t in data}
                    self._info_t = time.time()
                except requests.RequestException:
                    pass
            return self._info

    def torrent_list(self, **params):
        """Пълна информация, без кеш (за „Свалени“ и субтитрите)."""
        return self._req("GET", "torrents/info", params=params).json()

    def add(self, info_hash, name, savepath=None, url=None):
        """url: готов магнет (към него се добавят публичните тракери) или http адрес на .torrent."""
        trs = "".join(f"&tr={quote(t, safe='')}" for t in config.TRACKERS)
        if url:
            magnet = url + trs if url.startswith("magnet:") else url
        else:
            magnet = f"magnet:?xt=urn:btih:{info_hash}&dn={quote(name)}" + trs
        r = self._req("POST", "torrents/add", data={
            "urls": magnet,
            "savepath": savepath or config.QBIT_SAVEPATH,
            "tags": config.QBIT_TAGS,
        })
        ok = r.text.strip().lower().startswith("ok")
        if ok:
            # трекерите се добавят и изрично — ако торентът вече е съществувал
            try:
                self._req("POST", "torrents/addTrackers",
                          data={"hash": info_hash, "urls": "\n".join(config.TRACKERS)})
            except requests.RequestException:
                pass
        self._info_t = 0
        return ok, r.text.strip()
