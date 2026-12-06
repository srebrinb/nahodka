# Находка (nahodka)

Локално уеб приложение за търсене и теглене: дъмповете на Замунда и АренаBG, тракерите в Prowlarr и (скоро) отворени архиви с книги и софтуер.

## Пускане

```
pip install fastapi guessit uvicorn requests
python indexer.py      # еднократно (и при нов дъмп), ~40 мин -> data/catalog.db
python indexer.py --reparse   # само преразпознаване на книги/софтуер/игри (~15 s)
python library.py      # сканира M:, N: и Kodi -> data/library.json (може и от бутона в UI)
python app.py          # http://127.0.0.1:8765  (или start.bat)
```

Настройки — `config.py`; тайните (напр. `BGT_PROWLARR_KEY=…`) в `local.env` до него (не влиза в git).
При тип „Книги“ се търси и в отворени архиви (Читанка, Project Gutenberg, Standard Ebooks, Internet Archive,
LibriVox); книгите оттам се свалят директно в `N:\Other\Books` (`BGT_OTHER_DIR`).
При тип „Софтуер“/„Игри“ се търси и във winget, F-Droid и GitHub Releases; файловете се свалят в
`N:\Other\Software` с проверка на SHA256, когато източникът го дава (за GitHub: по желание `BGT_GITHUB_TOKEN`).
Торентите с книги, софтуер и игри се свалят в `BGT_QBIT_OTHER_SAVEPATH` (по подразбиране `/mnt/SSD1TG/Other` = `N:\Other`).
Останало от настройките — `config.py` (qBittorrent адрес/парола/папка, дискове, тракери).

## Как работи

- **Търсене** — SQLite FTS5 по заглавие, описание (там е българското заглавие) и транслитерирано име.
  Версиите на един филм се групират по „нормализирано заглавие + година“ (за сериали — + SxxEyy).
- **Имаш го** — всеки файл в M:/N: се разпознава по името на файла *и* на папката му; Kodi заглавието
  само допълва (често е объркано). „✔“ = съвпадение по заглавие+година (±1), „?“ = само по заглавие.
  Бутонът „Дубликати“ показва филми на повече от едно място.
- **Сийдъри** — UDP scrape към публичните тракери (макс. по всички). Частните тракери на сайтовете не са
  достъпни, затова числата са занижени — ползват се за *сравнение* между версиите.
  ⚡ = най-кратко очаквано време: размер / min(сийдъри + ¼ личъри, 25).
- **Изтегли** — `torrents/add` в qBittorrent с публичните тракери в магнета, папка `/mnt/SSD1TG`, таг `bg_torrent`.
- **Субтитри** — бутон „🔤 Субтитри“ (раздел „Свалени“ и до файловете в „Имаш го“) търси BG субтитри в
  opensubtitles.org, subsunacs.net и subs.sab.bz, подрежда ги по съвпадение с релийза и записва избраните като
  `<филм>.bg.srt` до видеото (UTF-8, рекламите на opensubtitles са изрязани). За торент, който още се тегли,
  изборът се прилага автоматично при завършване. Отметката „Авто субтитри“ прави това без избор.

## Още източници

- **На живо (Prowlarr)** — отметката „На живо“ търси във всички тракери, добавени в Prowlarr
  (`PROWLARR_URL` / `PROWLARR_KEY` в `config.py`), и показва резултатите заедно с версиите от локалния индекс.
  Нов тракер се добавя само в Prowlarr.
- **torrents-csv** — международен каталог. Свали `torrents.csv` от адреса в `config.CSV_URL` във `files/`
  и пусни `python indexer.py`. Влизат само записите, които приличат на видео.

## Docker / podman на сървъра

`compose.yaml` пуска приложението и Prowlarr на сървъра (`192.168.1.10`), с мрежата на хоста.

1. Копирай папката на проекта на сървъра, заедно с `data/catalog.db` (иначе индексът се прави наново, около час),
   `files/` и `MyVideos131.db`:
   `scp -r C:\work\BG_Torrent <user>@192.168.1.10:~/bg_torrent`
2. На сървъра: `cd ~/bg_torrent && cp .env.example .env` и провери в `.env`:
   - `M_DIR` / `N_DIR` – папките, които в Windows са M: и N: (по подразбиране от пътищата в Kodi);
   - `PROWLARR_CONFIG` – папката на досегашния Prowlarr (там са тракерите и API ключът).
3. Спри досегашния Prowlarr контейнер: `podman stop prowlarr && podman rm prowlarr`.
4. `podman compose up -d --build` (или `docker compose up -d --build`).
5. Отвори `http://192.168.1.10:8765`. Библиотеката се сканира автоматично при първия старт.

Индексът се прави наново с `podman compose run --rm bgtorrent python indexer.py`.
Логове: `podman logs -f bgtorrent`. За да тръгват след рестарт на сървъра с podman:
`systemctl --user enable podman-restart` (и `loginctl enable-linger`), или `sudo systemctl enable podman-restart`,
ако контейнерите са пуснати със sudo.

## Kodi добавка

`kodi/service.subtitles.bgsubs` е същото търсене на субтитри като добавка за Kodi 21.
`python kodi/build.py` прави zip за „Install from zip file“. За RAR архивите (subsunacs, sab.bz) в Kodi трябва
да е включена добавката „Archive support“ (vfs.libarchive).
