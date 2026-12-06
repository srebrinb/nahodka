# Находка (nahodka): търсачка за торенти, тракери и отворени архиви

Локално уеб приложение (Python, FastAPI) за търсене в дъмповете на Замунда и АренаBG.
Показва дали филмът вече го има в M:/N:/Kodi и колко сийдъри има всяка версия, а избраната
версия се праща за теглене в qBittorrent.

## Изисквания на потребителя
- Търсене в двата големи jsonl файла; групиране на версиите на един и същ филм.
- Сийдъри по magnet линка и коя версия на даден филм ще се изтегли най-бързо.
- Проверка дали филмът вече го има в **M:** и **N:** (там има поддиректории и дубликати)
  и в Kodi (`MyVideos131.db`). **В Kodi много филми са с объркани имена**, затова Kodi не е
  основният източник на имена.
- Изпращане за теглене към qBittorrent на `http://192.168.1.10:19080/`, по подразбиране в `/mnt/SSD1TG`.
- Уеб интерфейс; индексира се **всичко** (не само филми).

## Пускане
```
pip install fastapi guessit uvicorn requests      # Python: C:\DevTools\WPy64-31290 (3.12)
python indexer.py   # ~40 мин с torrents-csv (~12 без), 8 ядра -> data/catalog.db (пази кеша със сийдъри)
python library.py   # ~1.5–3.5 мин -> data/library.json (или бутона „Пресканирай“ в UI)
python app.py       # http://127.0.0.1:8765 (слуша на 0.0.0.0, т.е. и в LAN); или start.bat
```
Ползвай `127.0.0.1`, не `localhost`: Python requests под Windows губи ~2 s на заявка заради IPv6 fallback.
Не отваряй `data/catalog.db` с `sqlite3.connect()` преди да съществува, защото така се създава празен файл.
За четене ползвай `file:...?mode=ro`.

## Файлове
| Файл | Роля |
|---|---|
| `config.py` | Всички настройки: източници, дискове, Kodi→диск mapping, qBit, тракери, видео категории |
| `common.py` | `norm()` (BG транслитерация, без диакритика, без водещо the/a/an, без интервали), `parse_name()` (guessit), `desc_alts()`, ключове за съпоставяне, `parse_size()` |
| `indexer.py` | jsonl → SQLite + FTS5 (multiprocessing Pool) |
| `library.py` | Сканира M:/N: + чете Kodi → `library.json`; клас `Library` за съпоставяне и дубликати |
| `trackers.py` | UDP scrape (BEP 15) към публичните тракери, до 74 hash-а на заявка, максимум по тракери |
| `qbit.py` | qBittorrent WebAPI v2: `torrents/info` (кеш 30 s), `torrents/add`, `addTrackers`, вход при 403 |
| `prowlarr.py` | Живо търсене през Prowlarr API (`/api/v1/search`) → редове във формата на каталога |
| `Dockerfile`, `compose.yaml`, `.env.example`, `docker/` | Пускане в контейнер на сървъра заедно с Prowlarr |
| `app.py` | FastAPI: `/api/live`, `/api/search`, `/api/seeds`, `/api/add`, `/api/status`, `/api/library/rescan`, `/api/library/dupes` |
| `subtitles.py` | BG субтитри: търсене в opensubtitles.org / subsunacs.net / subs.sab.bz, оценка спрямо релийза, теглене, разархивиране, UTF-8, махане на реклами, запис `<видео>.bg.srt` |
| `subjobs.py` | Пътища на торентите (`/mnt/SSD1TG/` → `N:\`), видео файлове в торент, опашка `data/subs.db` за торенти, които още се теглят (фонова нишка на 60 s) |
| `books.py` | Отворени архиви: търсене (Читанка, Gutenberg, Standard Ebooks, Internet Archive, LibriVox) и фоново теглене в `OTHER_DIR/<Books|Audiobooks>` |
| `software.py` | Свободен софтуер: winget (локален индекс `data/winget.db`), GitHub Releases, F-Droid; файлове при поискване |
| `fetch.py` | Общи фонови HTTP тегления с прогрес и проверка на SHA256 (книги и софтуер) |
| `booklib.py` | Книгите, които имаш (`OTHER_DIR`, `BOOK_DIRS`, Calibre) и съпоставяне с торенти/архиви (`LIB.match`) |
| `static/index.html` | Целият UI (vanilla JS, тъмна тема): раздели „Търсене“ и „Свалени“, прозорец за субтитри |

## Данни (установени факти)
- `files/zamunda.jsonl` (327 664 реда) и `files/arenabg.jsonl` (32 999 реда). Полета: `title, description,
  upload_date, categories_path[], size ("1.34 GB"), magnet, bgaudio`. Един ред в zamunda има повреден ключ.
- **Магнетите съдържат само info-hash, без тракери.** Затова се добавят публични тракери при scrape и при add.
- При Замунда описанието често съдържа BG заглавие и година: `Cape Fear / Нос Страх (1991)`; IMDb id липсва.
- Горни категории: Филми, Сериали, Музика, Игри, Спорт, Програми, Анимации, Книги, … Само
  `VIDEO_CATEGORIES` (Филми, Сериали, Анимации, Blu-ray, Видео) минават през guessit; останалите са `kind='other'`.
- Kodi `MyVideos131.db`: 475 филма, без сериали, с imdb/tmdb. Пътища:
  `nfs://192.168.1.10/srv/nfs/shared/movies/m/` = **M:\\**, `.../movies/m2/` = **N:\\**.
  Има `stack://` записи (филм на части) и DVD записи (`...\VIDEO_TS\VIDEO_TS.IFO`). И двата вида се свеждат до
  локален път (първата част, съответно папката на диска).
- M: + N: ≈ 2000 видео файла. DVD/BDMV структурите се броят като един запис (папката).
- qBittorrent 5.1.4 (WebAPI 2.11.4). От този компютър работи без вход (IP whitelist). Свалянията отиват в `/mnt/SSD1TG`.

## Схема `data/catalog.db`
- `torrents(id, hash UNIQUE, source, title, description, upload_date, cat1, cat2, size, bgaudio,
  kind[movie|episode|season|other], ptitle, ntitle, alts('|'-разделени norm-нати BG/алт. заглавия),
  year, season, episode, res, vcodec, src, gkey)`
- `torrents_fts`: contentless FTS5 (`title, description, keys`), `unicode61 remove_diacritics 2`.
  `keys` съдържа ptitle + ntitle + alts, затова латиница/транслитерация също се намира.
- `seeds(hash, seeders, leechers, completed, checked)`: кеш със срок `SEED_CACHE_TTL` = 1 ч; запазва се при реиндексиране.

## Ключови решения
- **Групиране (`gkey`)**:
  - филм → `ntitle|year`;
  - епизод → `ntitle|SxxEyy`;
  - сезон → `ntitle|Sxx`;
  - филм без година и не-видео → `x|norm(пълно заглавие)`. Без година guessit дава прекалено общи имена (напр. „bg“ за 45 документалци).
  - При търсене групата се разширява с всички торенти със същия `gkey` (до 80), а не само с текстовите съвпадения.
- **Съпоставяне с библиотеката**:
  - всеки файл получава ключове от името на файла, от името на родителската папка и от Kodi `title`/`originaltitle`;
  - годините се допускат ±1;
  - сериалите получават ключове `|Sxx` и `|SxxEyy`.
  - Резултат: `yes` = силен ключ (заглавие+година/сезон); `maybe` = само заглавие (≥4 символа).
  - Транслитерацията прави „Ботев“ (Kodi) == „Botev“ (торент).
- **Търсене**: всяка дума е префикс (`"дума"*`); кирилските думи се търсят и транслитерирани (`OR`).
  При празна заявка се показват най-новите. Сортирането е по bm25 (тегла 10/2/5) или по дата.
- **Най-бърз (⚡)**: `eta = size / min(seeders + 0.25*leechers, 25)`, като 0 сийдъри = ∞. Пресмята се в JS.
- **Дубликати**: еднакви `norm(title)+year` в **различни папки**. Части CD1/CD2 в една папка не се броят.
- Тракерите се добавят и в магнета (`&tr=`), и с `torrents/addTrackers` (на случай, че торентът вече съществува).

## Субтитри (добавено 2026-11-14)
- **Цел**: търсене на BG субтитри и записването им в папката на филма. Потребителят има акаунт в
  opensubtitles, но API-то често връща само реклама за VIP.
- **Сайтове** (тествани 2026-11-14):
  - **opensubtitles.org**:
    - търсене през публичния `.../search/sublanguageid-bul/moviename-X[/season-N/episode-M]/simplexml`;
    - теглене от `https://dl.opensubtitles.org/en/download/subad/<id>`, което връща ZIP с цели субтитри;
    - рекламата е вмъкната като 1-ва и последна реплика (getray.app / tryray.app) и `clean_ads()` я маха;
    - HTML страниците на сайта са зад анти-бот защита (Anubis), затова се ползва само simplexml.
  - **subsunacs.net**:
    - търсене само с POST към `search.php` (`m`, `y`, `l=0` за BG), страницата е в cp1251;
    - теглене от `/subtitles/<slug>/` с Referer, връща RAR.
  - **subs.sab.bz**:
    - само по HTTP: `index.php?act=search&movie=X` (параметърът за година не работи, годината се филтрира от реда);
    - теглене от `index.php?act=download&attach_id=N` с Referer, връща RAR.
  - **yavka.net**: зад Cloudflare challenge. Нарочно не се ползва и **защитите не се заобикалят**.
    Същото важи за лимити/капчи. Ако сайт върне HTML вместо файл, показва се грешка „опитай друг сайт“.
- RAR/7z се разархивират с `C:\Windows\System32\tar.exe` (libarchive); резервен вариант е `C:\Program Files\7-Zip\7z.exe`.
- Кодирането се определя така: BOM → utf-8 (strict) → cp1251. Записва се като UTF-8 с BOM и CRLF. Ако файлът
  съществува: `.bg.2.srt`, `.bg.3.srt`…
- **Оценка** (`subtitles.score`):
  - година ±1: +3, иначе −6; точно заглавие: +3;
  - епизод: точен +6, грешен = изключен, липсва −4;
  - release група: +4; семейство източник (bluray/web/dvd/hdtv): +2; резолюция: +1;
  - тегления: до +2.
  - Автоматичният избор изисква ≥ `SUBS_AUTO_MIN_SCORE` (4).
- **Поток**:
  - бутон „🔤 Субтитри“ до файловете в „Имаш го“ и в раздела „Свалени“;
  - за торент, който още се тегли, изборът влиза в опашката и се прилага при завършване (qBit тегли в
    `/mnt/SSD1TG/temp` и мести след това, затова не се пише в temp);
  - отметката „Авто субтитри“ (localStorage) при „Изтегли“ създава авто-задача;
  - при сезонен пакет авто режимът търси за всеки епизод, а ръчният избор отива при епизода, който най-добре пасва.
- **Сигурност**:
  - пише се само във видео файлове под `LIBRARY_ROOTS` или `REMOTE_PATH_MAP`;
  - URL за теглене се строи на сървъра от `provider` + `id`, а не се приема от клиента.
- `/mnt/SSD1TG` (папката на qBittorrent) е **същата папка като `N:\`**, затова `REMOTE_PATH_MAP` = `/mnt/SSD1TG/` → `N:\`.
- **Потребителят изрично каза: работи се само с M: и N:, НЕ с `Z:` / `/mnt`.** Z: показва и остаряло
  съдържание: нови папки не се виждат там.

## Kodi добавка за субтитри (добавено 2026-11-14)
- `kodi/service.subtitles.bgsubs/` е subtitle service за **Kodi 21 (Omega) на Android TV (устройство DQ03)**.
  Пакетира се с `python kodi/build.py` → `kodi/service.subtitles.bgsubs-<версия>.zip` (прави и `icon.png` с Pillow).
- `resources/lib/bgsubs.py` е копие на логиката от `subtitles.py` (доставчици, оценка, реклами, кодиране), но
  **без guessit и без xbmc**: имената се разбират от `parse_release()` (regex). При промяна по сайтовете
  се поправят **и двата файла**. Спрямо guessit върху библиотеката съвпада за ~76%+ от файловете; разликите са
  основно при нестандартни имена (номерирани записи, „mpfc - 40“).
- `service.py` е тънкият слой към Kodi (`action=search|manualsearch|download`):
  - заглавието се взима **първо от името на файла/папката**, после от библиотеката (настройка `prefer_filename`),
    защото каталогът на Kodi е с объркани имена; второто заглавие се търси само ако първото не даде оценка ≥ 4;
  - ZIP се отваря с `zipfile`; RAR/7z през `archive://` (vfs.libarchive, optional import), за RAR и `rar://`;
  - субтитърът се записва в `special://temp/bgsubs/` като UTF-8 без BOM; Kodi сам го копира до филма, ако
    „Subtitle storage location“ е „Next to video“.
- Зависимости: `script.module.requests` (идва от официалното хранилище).
- **Тествано само извън Kodi**, с фалшиви `xbmc*` модули: търсене (филм с грешно заглавие в библиотеката, епизод,
  ръчно търсене) и теглене от трите сайта. В истински Kodi не е пускано.

## Още източници (добавено 2026-11-15)
- **Цел на потребителя**: да не влиза в отделните тракери и да търси поотделно.
- **Prowlarr** върви в podman на `192.168.1.10:9696` (ключът е в `config.PROWLARR_KEY`). Добавени тракери:
  Zamunda LIFE и YTS. Нови тракери се добавят само в Prowlarr; приложението ги вижда автоматично.
  - Отметката „На живо“ (localStorage) праща търсенето към `/api/live` вместо към `/api/search`.
  - Резултатите минават през `indexer.make_row`, т.е. имат същия `gkey`, и към всяка група се добавят
    версиите от локалния индекс със същия `gkey`. Филтърът за категория не важи за живото търсене.
  - **Zamunda LIFE връща 1/1 сийдъри за всичко** (не ги знае). Ако всички редове на един тракер са с еднакви
    числа, те се зануляват и UI-то пита публичните тракери. YTS дава истински числа.
  - `/api/add` за жив резултат ползва истинския магнет от тракера (`live_cache`, пази се само в паметта на
    сървъра); за тракер без info-hash qBittorrent тегли .torrent през Prowlarr. Адресите с API ключа не
    стигат до браузъра.
- **torrents-csv** (`files/torrents.csv`, ~1,1 млн. реда, 167 MB, от `config.CSV_URL`, огледало в Codeberg):
  международен каталог без категории и описания. Индексират се само редовете ≥ 100 MB с видео белези в името
  (`CSV_VIDEO_RE`) – около 566 хил. Категорията е „Сериали“ при `Sxx`/`SxxEyy` в името, иначе „Филми“.
  Сийдърите от дъмпа попълват таблицата `seeds`, където няма по-пресни. Обновяване: свали файла пак и
  пусни `python indexer.py`.

## Docker (добавено 2026-12-05)
- `Dockerfile` (python:3.12-slim + `libarchive-tools` за bsdtar), `compose.yaml` (bgtorrent + Prowlarr,
  `network_mode: host`), `.env.example`, `docker/entrypoint.sh` (индексира, ако няма `catalog.db`; с аргументи
  изпълнява тях), `requirements.txt`. Целта е сървърът на потребителя: Ubuntu с **podman**, `192.168.1.10`.
- Всички пътища и адреси в `config.py` се сменят с `BGT_*` променливи; без тях остават стойностите за Windows.
  В контейнера M: = `/media/M/`, N: = `/media/N/` (`BGT_DRIVE_M` / `BGT_DRIVE_N`), данните са в `/data`,
  дъмповете в `/files`, базата на Kodi в `/kodi/MyVideos131.db`.
- Хост папки по подразбиране: M: = `/srv/nfs/shared/movies/m`, N: = `/srv/nfs/shared/movies/m2` (от NFS
  пътищата в Kodi). **Не са проверени на сървъра** (нямам SSH достъп).
- При старт: ако никой файл от `library.json` не е под `LIBRARY_ROOTS` (напр. копиран от Windows), библиотеката
  се сканира наново.
- `library.py` / `subjobs.py` ползват `PurePath` и `os.sep`, а `subtitles.py` търси `bsdtar` и `7z` извън Windows.
- Тествано с Docker Desktop на Windows: тестови M/N папки, копие на индекса, истинските Prowlarr и qBittorrent,
  UDP scrape и субтитри от трите сайта (вкл. RAR). Самият compose на сървъра и `podman compose` не са пускани.
- FTS заявката съединява думите с изрично `AND`: „ботев 2022“ преди даваше `fts5: syntax error` (неявно AND след скоба).

## Известни ограничения / идеи
- Добавяне на **жив** резултат (Knaben, книга) в qBittorrent е пробвано по искане на потребителя (2026-12-06): работи.
- В torrents-csv има аниме и съдържание за възрастни, които влизат като „Филми“.
- Сийдърите са само от **публични** тракери. Частните тракери на сайтовете не са достъпни, така че числата са
  занижени и служат за сравнение. Идея: „проба“ чрез временно добавяне в qBit (таг `probe`, 30–60 s, после изтриване).
- Предавания по дати (Тайните на Чапман, Господари на ефира) падат в една огромна група `|S01`.
- `guessit` понякога реже заглавия („Dani.Legenda.Bog.2020“ → „Dani“).
- Добавянето в qBittorrent е потвърдено от потребителя, че работи.
- Субтитрите са тествани в тестова папка, не върху реални филми. UI на субтитрите не е преглеждан в браузър
  (на машината няма node).
- Многодисковите (CD1/CD2) субтитри не се сливат; взима се най-добре пасващият файл от архива.

## Конвенции
- Текстовете в UI и коментарите са на български.
- Скриптовете за временни проверки се държат извън проекта (в scratchpad).

## Книги, софтуер, игри (добавено 2026-12-06)
- **Цел на потребителя**: освен филми да се търсят и свалят книги, софтуер и др. от торенти и от
  **легални** отворени архиви. Проектът е в GitHub (публичен): https://github.com/srebrinb/nahodka.
  **LibGen / Anna's Archive / Z-Library не се вграждат** (сенчести библиотеки); вместо тях — Читанка,
  Gutenberg, Standard Ebooks, Internet Archive (само свободно свалими), arXiv/DOAB, GitHub Releases, F-Droid.
- Тайните са в `local.env` (git-ignored, редове `BGT_ИМЕ=стойност`, четат се в началото на `config.py`).
  Prowlarr ключът е **само** там. Не връщай ключове в кода.
- Нови `kind`: `book`, `audiobook`, `comic`, `magazine` (от `BOOK_CATEGORIES`), `software`, `game`
  (`SOFT_CATEGORIES` / `GAME_CATEGORIES`); `config.VIDEO_KINDS` = movie/episode/season. Разпознаване без
  guessit: `common.parse_book()` (автор/заглавие от описанието на кирилица „Автор - Заглавие (година)“, АренаBG
  „Заглавие – Автор“, „X by Author“) и `common.parse_soft()` (име, версия, платформа).
  - Колоните се ползват повторно: при книги `res` = формат (EPUB/PDF/…), при софтуер `res` = версия,
    `vcodec` = платформа. Нова колона `author`.
  - `gkey`: `b|заглавие|фамилия` (книга), `a|…` аудио, `c|…` комикс, `m|пълно заглавие` (списания не се
    групират), `s|име` / `g|име` (всички версии заедно). `app.gkey_name()` вади заглавната част.
- `python indexer.py --reparse` преизчислява само невидео редовете на място (~15 s, добавя колоната
  `author`), без 40-минутното реиндексиране. FTS не се пипа.
- Филтър „Тип“ (`kind=` в `/api/search` и `/api/live`); при живо търсене типът става Newznab категории за
  Prowlarr (7000 книги, 3030 аудиокниги, 4000 софтуер, 1000 игри; 4050 PC/Games → „Игри“).
- Теглене: видео → `QBIT_SAVEPATH`; останалото → `QBIT_OTHER_SAVEPATH/<Books|Audiobooks|Comics|Magazines|
  Software|Games>` (`BGT_QBIT_OTHER_SAVEPATH`, по подразбиране `/mnt/SSD1TG/Other` = `N:\Other`).
  `OTHER_DIR` (`BGT_OTHER_DIR`, по подразбиране `DRIVE_N + "Other"`) е локалният път — за директни тегления
  и сканиране на книги (още не се ползва). Потребителят ще направи отделна точка на монтиране по-късно.
- Потребителят чете на лаптоп и на **Onyx Boox** (Android, чете EPUB/FB2/PDF/DjVu) — без предпочитан формат.
- Стъпките (а)–(г) от плана са направени.

## Отворени архиви с книги (`books.py`, добавено 2026-12-06)
- Блокът „📚 Отворени архиви“ в UI се показва над торентите, когато типът е Книги / Е-книги / Аудиокниги.
  `/api/books/search?q=&kind=`, `/api/books/get` (provider, id, fmt, title, author, kind → фонова задача),
  `/api/books/jobs`. Файлът е `OTHER_DIR/<Books|Audiobooks>/<Автор - Заглавие>.<ext>`; съществуващ не се
  презаписва („Вече е свален“), а `owned` се смята по норм. име на файловете в тези папки.
- Източници (проверени 2026-12-06):
  - **Читанка**: `books/search.json`, `texts/search.json`, `search.json` (лица) → `person/<slug>.json` (книгите на
    автора). Теглене **само на книги**: `/book/<id>-<slug>.<epub|fb2.zip|txt.zip>` (редирект към m3.chitanka.info).
    `/text/…` е зад Cloudflare challenge → само линк в браузъра. Записи с `removedNotice` се пропускат.
  - **Project Gutenberg**: OPDS `/ebooks/search.opds/?query=`; теглене `/ebooks/<id>.epub3.images|kf8.images|txt.utf-8`.
    Gutendex (gutendex.com) не отговаряше. Без автор OPDS дава „N downloads“ в content – филтрира се.
  - **Standard Ebooks**: OPDS е само за дарители (401); търси се през публичната страница `/ebooks?query=`.
    Свалянето минава през страница с еднократен `download-token` (и капан „ban your IP“) → **само в браузъра**.
  - **Internet Archive**: `advancedsearch.php` само в курирани библиотечни колекции (`IA_COLLECTIONS`: americana,
    toronto…), без `inlibrary/printdisabled/lendinglibrary` и `access-restricted-item`. **Полето licenseurl не
    се ползва** – попълва се от качващия (пиратски качвания от z-lib са с „public domain“). Кирилицата се търси и
    транслитерирана (`common.translit`). Файлът се избира от `/metadata/<id>` (EPUB / Text PDF / DjVu).
  - **LibriVox**: `api/feed/audiobooks/?title=^…` (после `author=`), ZIP с MP3 от archive.org.
- Сигурност: URL се строи на сървъра; `books.VALID` проверява id/формат преди задачата; ако сайтът върне HTML
  вместо файл → грешка „отвори в браузъра“ (защитите не се заобикалят).
- Тествано: търсене в петте източника; теглене Читанка (EPUB, FB2), Gutenberg (EPUB), IA (PDF) в тестова папка;
  UI в headless Edge през CDP (`websocket` модулът го има), вкл. бутона „⬇ EPUB“ до „✔ EPUB“. LibriVox ZIP не е
  теглен (само адресът). В истинския `N:\Other` още нищо не е записвано.
- JS проверка без node: headless Edge (`msedge --headless --dump-dom`) + `new Function(скрипта)`.

## Свободен софтуер (`software.py`, добавено 2026-12-06)
- Блокът „💾 Свободен софтуер“ се показва при тип Софтуер или Игри (вместо „Отворени архиви“, същият `#arch`).
  `/api/soft/search?q=`, `/api/soft/files?provider=&id=` (файловете се взимат при поискване, бутон „Файлове ▾“),
  `/api/soft/get` (provider, id, key, title). Задачите са общи с книгите: `fetch.py`, `/api/books/jobs`.
  Файловете отиват в `OTHER_DIR/Software/<пакет версия>/<файл>`; APK-тата в `Software/Android/`.
- **winget**: официалният индекс `https://cdn.winget.microsoft.com/cache/source.msix` (~23 MB) → `Public/index.db`
  → `data/winget.db`; обновява се при старт и при търсене, ако е по-стар от 7 дни (~5 s). Таблици: `manifest`
  (id, name, version, pathpart → `pathparts` верига = път към манифеста в CDN). Манифестът е обединен YAML;
  PyYAML го няма, затова `parse_manifest()` е минимален парсер (корен + `Installers`, наследява InstallerType/Scope).
  Тегли се `InstallerUrl` (само https) и се проверява `InstallerSha256`. `source2.msix` (v2) не се ползва:
  данните за версиите там са MSZIP-компресирани.
- **GitHub**: `search/repositories` (без токен 10/мин, 60 заявки/час общо; `BGT_GITHUB_TOKEN` в `local.env`).
  Файлове от последния не-pre-release; SHA256 от полето `digest` на asset-а. Адресът трябва да е
  `https://github.com/<repo>/releases/download/…`.
- **F-Droid**: търсене `search.f-droid.org/api/search_apps`; версиите от локален индекс `data/fdroid.db`
  (от `repo/index-v2.json`, ~76 MB → ~3 MB, седмично, **в отделен процес** `python software.py --fdroid-index`,
  за да се освободи паметта; ~6 s). Таблица `versions(pkg, vc, vname, abi, size, sha256, file, added)`.
  APK `f-droid.org/repo/<pkg>_<versionCode>.apk`, проверява се по SHA256. Без индекса → API v1 (без архитектура).
  **`suggestedVersionCode` от API v1 често е сборката за x86** (726 от ~5100 пакета имат отделни APK по
  архитектура, напр. KOReader: 119461 armv7, 119462 arm64, 119463 x86). Затова „препоръчана“ = последната версия с
  най-добра архитектура по `config.FDROID_ABIS` (`BGT_FDROID_ABIS`, по подразбиране arm64-v8a, armeabi-v7a) –
  Onyx Boox е ARM. Препоръчаната е най-отгоре, архитектурата е в етикета и в името на файла.
- Тествано: търсене в трите (7zip, koreader, libreoffice); теглене 7-Zip от winget и 7zr.exe от GitHub с ✔ SHA256;
  грешен SHA256 → файлът се изтрива; APK от F-Droid; UI в headless Edge (търсене → „Файлове ▾“ → „⬇ Изтегли“).

## „Имаш ли я“ за книги (`booklib.py`, добавено 2026-12-06)
- Сканира `OTHER_DIR/<Books|Audiobooks|Comics|Magazines>` (там отиват и торентите с книги, и тегленията от
  архивите) + `BGT_BOOK_DIRS` (пътища, разделени с `;`) + по желание Calibre (`BGT_CALIBRE_DB` = пълен път до
  `metadata.db`; чете books/authors/books_authors_link). На машината на потребителя **няма Calibre** и
  `N:\Other` още не съществуваше (2026-12-06).
- Файл → `parse_book(име без разширение)`; без автор в името се взима името на папката („Автор/Заглавие.epub“).
  Папка с аудио файлове = една аудиокнига.
- Ключ `common.loose()`: norm + съгласен „скелет“ (групите гласни и j/y → 'a', kh→h, zh→j…), за да съвпадат
  различните транслитерации: „Приятелят“ == „Prijateljat“, „Макфадън“ == „Makfadyn“.
  `yes` = loose(заглавие)|loose(фамилия); `maybe` = само заглавие с ключ ≥ 6 знака (иначе Dune == Dina).
  Книга без автор в името (напр. `Dune.epub`) с кратко заглавие няма да се разпознае.
- Кеш 120 s; пресканира се веднага след завършено теглене (`fetch.last_done`). Видео библиотеката не се пипа.
- `app.group_info` за книжните kind-ове ползва `booklib.LIB.match`, така че „✔ Имаш го“ / „Скрий наличните“
  работят и за книги; архивите маркират `owned` със същото съпоставяне. Статусът показва броя книги.
- Тествано с изкуствена библиотека (латинско име срещу кирилски торент, папка на автор, аудиокнига, Calibre).

## Тест с истински торент с книга (2026-12-06, по искане на потребителя)
- „Pride And Prejudice By Jane Austen“ (обществено достояние, Knaben през Prowlarr, 1.4 MB) → `/api/add` →
  qBittorrent `save_path=/mnt/SSD1TG/Other/Books`, таг `bg_torrent`; авто субтитрите правилно се пропускат.
  Свали се за ~20 s (temp → Other/Books). Торентът остава в qBittorrent (сийдва).
- **SMB (N: = `\192.168.1.10\m2`) показва остарял списък на папката**: новата папка от qBittorrent не се вижда
  при `dir`/`os.walk`, но файлът се отваря по пълния път (`Test-Path` → True). Затова `booklib._qbit()` добавя и
  завършените торенти в `QBIT_OTHER_SAVEPATH` (име + `torrents/files`), независимо от списъка на папката.
  `booklib.LIB.qb` се задава в app.py. Обикновените `.txt` не се броят за книги (в торентите са реклами).
- Тестова книга от Читанка: `N:\Other\Books\Иван Вазов - Под игото.epub` (свалена през UI).

## Тест с истински софтуер от winget (2026-12-06, по искане на потребителя)
- През UI (headless Edge): Софтуер → „7zip“ → 7-Zip (winget) → „Файлове ▾“ → x64 exe → „⬇ Изтегли“ → „✔ свален“.
  Файл `N:\Other\Software\7-Zip 26.06\7z2606-x64.exe` (1 659 704 B); SHA256 9b697f65…42ec, сверен независимо с
  `Get-FileHash` и с манифеста. Инсталаторът на 7-Zip **не е подписан** (Authenticode NotSigned) — нормално за 7-Zip;
  проверката е само по SHA256 от winget. Не е инсталиран.
- `/api/status` вече кешира броенето по категории (до смяна на mtime на catalog.db): беше ~2–5 s при всяко
  извикване, сега ~5 ms. Библиотеката с книги не брои два пъти торент, чиито файлове SMB вече показва.

## Тест с APK от F-Droid (2026-12-06, по искане на потребителя)
- Първият опит свали „препоръчаната“ по API v1 = **x86** сборка на KOReader
  (`N:\Other\Software\Android\KOReader v2026.07.1 (119463).apk`, SHA256 5f68ac48… съвпада с индекса) –
  неизползваема на Boox. Оттам индексът и ARM препоръката. Този x86 файл е оставен на N: (не е изтрит).
- Вторият опит през UI: `KOReader v2026.07.1 arm64-v8a (119462).apk`, „SHA256 ✔“, ~5 s за 29 MB.
- При тестове с headless Edge: циклите за чакане с голям таван понякога „висят“ до тавана; ползвай
  `performance.now()` цикъл с изрична проверка (както в последния тест) — самото UI е бързо (<1 s).
