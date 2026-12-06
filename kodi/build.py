"""Пакетира Kodi добавката в zip за „Install from zip file“.  Пускане:  python kodi/build.py"""
import re
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADDON = HERE / "service.subtitles.bgsubs"


def make_icon(path):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (256, 256), "#14161a")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((16, 16, 240, 240), radius=28, fill="#1d2026", outline="#4c9aff", width=6)
    try:
        big = ImageFont.truetype("arialbd.ttf", 104)
        small = ImageFont.truetype("arialbd.ttf", 44)
    except OSError:
        big = small = ImageFont.load_default()
    d.text((128, 100), "BG", font=big, fill="#e6e8eb", anchor="mm")
    d.text((128, 186), "SUBS", font=small, fill="#4c9aff", anchor="mm")
    img.save(path)


def main():
    icon = ADDON / "icon.png"
    if not icon.exists():
        make_icon(icon)
    version = re.search(r'<addon[^>]*\bversion="([^"]+)"', (ADDON / "addon.xml").read_text(encoding="utf-8")).group(1)
    out = HERE / f"{ADDON.name}-{version}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(ADDON.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                z.write(f, f"{ADDON.name}/{f.relative_to(ADDON).as_posix()}")
    print(out)


if __name__ == "__main__":
    main()
