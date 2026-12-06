"""UDP scrape (BEP 15) към публичните тракери."""
import binascii
import random
import socket
import struct
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import config

MAX_PER_REQUEST = 74


def _scrape_one(tracker, hashes, timeout=4):
    u = urlparse(tracker)
    addr = (u.hostname, u.port)
    out = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        tid = random.getrandbits(32)
        s.sendto(struct.pack(">QII", 0x41727101980, 0, tid), addr)
        action, rtid, conn = struct.unpack(">IIQ", s.recv(16))
        if action != 0 or rtid != tid:
            return out
        for i in range(0, len(hashes), MAX_PER_REQUEST):
            chunk = hashes[i:i + MAX_PER_REQUEST]
            tid = random.getrandbits(32)
            s.sendto(struct.pack(">QII", conn, 2, tid) + b"".join(binascii.unhexlify(h) for h in chunk), addr)
            r = s.recv(8 + 12 * len(chunk))
            if struct.unpack(">II", r[:8]) != (2, tid):
                continue
            for j, h in enumerate(chunk):
                off = 8 + 12 * j
                if off + 12 <= len(r):
                    out[h] = struct.unpack(">III", r[off:off + 12])  # seeders, completed, leechers
    except (OSError, struct.error):
        pass
    finally:
        s.close()
    return out


def scrape(hashes):
    """-> {hash: (seeders, leechers, completed)} — максимум по всички тракери."""
    hashes = [h for h in dict.fromkeys(hashes) if len(h) == 40]
    res = {h: (0, 0, 0) for h in hashes}
    if not hashes:
        return res
    udp = [t for t in config.TRACKERS if t.startswith("udp://")]
    with ThreadPoolExecutor(len(udp)) as ex:
        for part in ex.map(lambda t: _scrape_one(t, hashes), udp):
            for h, (se, co, le) in part.items():
                s0, l0, c0 = res[h]
                res[h] = (max(s0, se), max(l0, le), max(c0, co))
    return res
