"""Rebuild the bundled CJK font subsets (a maintenance script, not used at runtime).

Usage:
    python scripts/subset_fonts.py <folder with NotoSansCJKsc-Regular.otf and -Bold.otf>

The full fonts (Noto Sans CJK SC 2.004, https://github.com/notofonts/noto-cjk,
Sans/OTF/SimplifiedChinese) are 33 MB together.  The subsets keep Latin, Greek,
Cyrillic, punctuation, symbols, kana, full-width forms, the 6,763 hanzi of
GB 2312, the traditional hanzi of Big5 level 1, and every character of the
plugin's catalogs, which brings each weight to about 4.3 MB.  Characters outside
the subset are drawn with an installed system font when there is one (see
``plugin/render.py``).

Needs ``fonttools`` (already a plugin dependency).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FONT_DIR = ROOT / "assets" / "fonts"
RANGES = [
    (0x20, 0x7E), (0xA0, 0x24F), (0x2B0, 0x2FF), (0x370, 0x3FF), (0x400, 0x4FF),
    (0x2000, 0x206F), (0x20A0, 0x20CF), (0x2100, 0x218F), (0x2190, 0x21FF),
    (0x2200, 0x22FF), (0x2460, 0x24FF), (0x2500, 0x257F), (0x25A0, 0x25FF),
    (0x2600, 0x26FF), (0x2700, 0x27BF), (0x3000, 0x303F), (0x3040, 0x30FF),
    (0x31F0, 0x31FF), (0xFE30, 0xFE4F), (0xFF00, 0xFFEF),
]


def _decode_all(encoding: str, rows: range, cells: list[int]) -> set[str]:
    found: set[str] = set()
    for high in rows:
        for low in cells:
            try:
                found.add(bytes([high, low]).decode(encoding))
            except UnicodeDecodeError:
                continue
    return found


def characters() -> str:
    chars = _decode_all("gb2312", range(0xA1, 0xF8), list(range(0xA1, 0xFF)))
    big5 = _decode_all("big5", range(0xA4, 0xC7), [*range(0x40, 0x7F), *range(0xA1, 0xFF)])
    chars |= {char for char in big5 if "一" <= char <= "鿿"}
    for start, end in RANGES:
        chars |= {chr(code) for code in range(start, end + 1)}
    for catalog in (ROOT / "locales").glob("*.json"):
        chars |= set(json.dumps(json.loads(catalog.read_text(encoding="utf-8")), ensure_ascii=False))
    return "".join(sorted(chars))


def main() -> None:
    source = Path(sys.argv[1])
    text_file = FONT_DIR / ".subset-chars.txt"
    text_file.write_text(characters(), encoding="utf-8")
    try:
        for weight in ("Regular", "Bold"):
            subprocess.run(
                [
                    sys.executable, "-m", "fontTools.subset",
                    str(source / f"NotoSansCJKsc-{weight}.otf"),
                    f"--text-file={text_file}",
                    f"--output-file={FONT_DIR / f'NotoSansCJKsc-{weight}-subset.otf'}",
                    "--layout-features=*",
                    "--no-hinting",
                ],
                check=True,
            )
    finally:
        text_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
