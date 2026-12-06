import os
from pathlib import Path

# Всяка настройка може да се смени с променлива на средата BGT_<ИМЕ> (така се настройва Docker образът).
# Без променливи важат стойностите за Windows компютъра.
_env = os.environ.get

BASE = Path(__file__).resolve().parent

# Локални тайни и настройки извън git: файлът local.env (редове BGT_ИМЕ=стойност).
# Променливите на средата са с предимство пред него.
_local = BASE / "local.env"
if _local.exists():
    for _ln in _local.read_text(encoding="utf-8").splitlines():
        _k, _sep, _v = _ln.strip().partition("=")
        if _sep and _k and not _k.startswith("#"):
            os.environ.setdefault(_k.strip(), _v.strip())
DATA_DIR = Path(_env("BGT_DATA_DIR", BASE / "data"))
FILES_DIR = Path(_env("BGT_FILES_DIR", BASE / "files"))
CATALOG_DB = DATA_DIR / "catalog.db"

# Източници за индекса: (име на сайта, jsonl файл)
SOURCES = [
    ("zamunda", FILES_DIR / "zamunda.jsonl"),
    ("arenabg", FILES_DIR / "arenabg.jsonl"),
]

# Международен каталог torrents-csv (infohash,name,size_bytes,created_unix,seeders,leechers,completed,…).
# Няма категории, затова влизат само редовете, които приличат на видео. Файл, който липсва, се пропуска.
CSV_SOURCES = [
    ("torrents-csv", FILES_DIR / "torrents.csv"),
]
CSV_URL = "https://codeberg.org/heretic/torrents-csv-data/raw/branch/main/torrents.csv"
CSV_MIN_SIZE = 100 * 1024 ** 2
CSV_VIDEO_RE = (r"(?i)\b(2160p|1080[pi]|720p|480p|576p|blu-?ray|b[dr]rip|web-?dl|web-?rip|hdtv|dvdrip|hdrip|"
                r"x26[45]|h\.?26[45]|hevc|xvid|divx|remux|s\d{1,2}e\d{1,3}|s\d{2}\b)")
CSV_SERIES_RE = r"(?i)\bs\d{1,2}(e\d{1,3})?\b"

# Локална библиотека: дисковете M: и N: (в Docker — папките, монтирани като /media/M/ и /media/N/).
# Пътят завършва с разделител, защото към него се лепят относителни пътища.
DRIVE_M = _env("BGT_DRIVE_M", "M:\\")
DRIVE_N = _env("BGT_DRIVE_N", "N:\\")
KODI_DB = Path(_env("BGT_KODI_DB", BASE / "MyVideos131.db"))
LIBRARY_ROOTS = [DRIVE_M, DRIVE_N]
# Kodi пътища -> локални дискове (по-дългият префикс първо)
KODI_PATH_MAP = [
    ("nfs://192.168.1.10/srv/nfs/shared/movies/m2/", DRIVE_N),
    ("nfs://192.168.1.10/srv/nfs/shared/movies/m/", DRIVE_M),
]
VIDEO_EXT = {".mkv", ".avi", ".mp4", ".m4v", ".ts", ".m2ts", ".iso", ".wmv",
             ".mpg", ".mpeg", ".vob", ".mov", ".divx", ".webm", ".flv"}

# qBittorrent WebUI
QBIT_URL = _env("BGT_QBIT_URL", "http://192.168.1.10:19080")
QBIT_USER = _env("BGT_QBIT_USER", "")   # празно = без вход (IP whitelist)
QBIT_PASS = _env("BGT_QBIT_PASS", "")
QBIT_SAVEPATH = _env("BGT_QBIT_SAVEPATH", "/mnt/SSD1TG")
QBIT_TAGS = "bg_torrent"

# Публични тракери: за scrape на сийдъри и за добавяне към магнета
TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://explodie.org:6969/announce",
]
SEED_CACHE_TTL = 3600  # секунди

# Категории, чиито заглавия се разпознават като филм/епизод
VIDEO_CATEGORIES = {"Филми", "Сериали", "Анимации", "Blu-ray", "Видео"}
VIDEO_KINDS = {"movie", "episode", "season"}
# Книги и софтуер: (cat1, cat2) -> група; празен cat2 = цялата горна категория
BOOK_CATEGORIES = {("Книги", ""), ("Други", "e-Books")}
SOFT_CATEGORIES = {("Програми", ""), ("Андроид", "Приложения"), ("Mobile", "")}
GAME_CATEGORIES = {("Игри", ""), ("Андроид", "Игри")}

# Всичко, което не е видео, се тегли в отделна папка (локален път + същата папка, видяна от qBittorrent).
# По подразбиране N:\Other = /mnt/SSD1TG/Other (виж REMOTE_PATH_MAP).
OTHER_DIR = _env("BGT_OTHER_DIR", DRIVE_N + "Other")
QBIT_OTHER_SAVEPATH = _env("BGT_QBIT_OTHER_SAVEPATH", "/mnt/SSD1TG/Other")
# Книгите, които имаш: OTHER_DIR/<Books|Audiobooks|Comics|Magazines> + допълнителни папки (разделени с ;)
# и по желание библиотека на Calibre (пълен път до metadata.db).
BOOK_DIRS = [p for p in _env("BGT_BOOK_DIRS", "").split(";") if p.strip()]
CALIBRE_DB = _env("BGT_CALIBRE_DB", "")
# Подпапка по тип
KIND_SUBDIRS = {"book": "Books", "audiobook": "Audiobooks", "comic": "Comics", "magazine": "Magazines",
                "software": "Software", "game": "Games"}

# Пътища на сървъра (qBittorrent) -> локални мрежови дискове
# Работи се само с M: и N:. /mnt/SSD1TG (папката на qBittorrent) е същата папка като N:.
REMOTE_PATH_MAP = [
    ("/mnt/SSD1TG/", DRIVE_N),
]

# Субтитри
SUBS_DB = DATA_DIR / "subs.db"
SUBS_CACHE = DATA_DIR / "subs_cache"
SUB_EXT = {".srt", ".sub", ".ass", ".ssa", ".smi", ".vtt"}
SUB_LANG_SUFFIX = ".bg"          # Movie.mkv -> Movie.bg.srt
SUBS_AUTO_MIN_SCORE = 4          # мин. оценка за автоматичен избор
SUBS_POLL_SECONDS = 60           # проверка за завършени торенти с чакащи субтитри
SEVEN_ZIP = r"C:\Program Files\7-Zip\7z.exe"
HTTP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")

# Prowlarr: живо търсене във всички добавени там тракери (празен URL = изключено)
PROWLARR_URL = _env("BGT_PROWLARR_URL", "http://192.168.1.10:9696")
PROWLARR_KEY = _env("BGT_PROWLARR_KEY", "")   # в local.env
PROWLARR_TIMEOUT = 60

# GitHub API (софтуер): без токен 60 заявки/час, с токен 5000. Токен без права (public_repo не е нужен).
GITHUB_TOKEN = _env("BGT_GITHUB_TOKEN", "")   # в local.env
# F-Droid: предпочитани архитектури за APK (Onyx Boox и повечето телефони са ARM)
FDROID_ABIS = _env("BGT_FDROID_ABIS", "arm64-v8a,armeabi-v7a").split(",")

HOST = _env("BGT_HOST", "0.0.0.0")
PORT = int(_env("BGT_PORT", "8765"))
