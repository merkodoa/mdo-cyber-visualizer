"""Build the custom TAK iconset (Data Package ZIP) used by the CoT mapping tests.

The icons are simple placeholder glyphs drawn without external libraries,
so the iconset can be rebuilt anywhere. Replace the PNGs with final artwork
later; keep the file names so the CoT messages stay valid.

Usage:
    python -m engine.iconset                    # -> iconset/build/MDO-iconset.zip
    python -m engine.iconset --name-style path  # icon names include the group folder

CoT messages refer to an icon as  <usericon iconsetpath="UID/GROUP/file.png"/>.
"""

from __future__ import annotations

import argparse
import struct
import zipfile
import zlib
from pathlib import Path

ICONSET_UID = "6f1c2a4e-8b7d-4c3e-9a51-2d0e7f3b9c11"
ICONSET_NAME = "MDO Cyber"
ICONSET_GROUP = "MDO"
ICON_TYPE = "a-u-G"  # CoT type used for markers that carry a custom icon

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "iconset" / "build"

SIZE = 64
RGBA = tuple[int, int, int, int]


def iconset_path(file_name: str) -> str:
    """Value for the iconsetpath attribute of <usericon>."""
    return f"{ICONSET_UID}/{ICONSET_GROUP}/{file_name}"


def _png(pixels: list[list[RGBA]]) -> bytes:
    height, width = len(pixels), len(pixels[0])
    raw = b"".join(b"\x00" + b"".join(bytes(p) for p in row) for row in pixels)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _draw(inside, fill: RGBA, border: RGBA, border_width: float = 3.0) -> bytes:
    """Rasterise a shape given as inside(x, y) -> distance-to-edge (>0 inside)."""
    clear: RGBA = (0, 0, 0, 0)
    pixels = []
    for y in range(SIZE):
        row = []
        for x in range(SIZE):
            d = inside(x + 0.5 - SIZE / 2, y + 0.5 - SIZE / 2)
            row.append(clear if d < 0 else border if d < border_width else fill)
        pixels.append(row)
    return _png(pixels)


def _diamond(x: float, y: float) -> float:  # incident: amber diamond
    return (SIZE / 2 - 2) - (abs(x) + abs(y))


def _square(x: float, y: float) -> float:  # mission function: blue square
    return (SIZE / 2 - 4) - max(abs(x), abs(y))


def _circle(x: float, y: float) -> float:  # MFCR summary: purple circle
    return (SIZE / 2 - 3) - (x * x + y * y) ** 0.5


ICONS = {
    "incident.png": (_diamond, (255, 165, 0, 255), (0, 0, 0, 255)),
    "mission_function.png": (_square, (40, 110, 220, 255), (255, 255, 255, 255)),
    "mfcr.png": (_circle, (130, 60, 190, 255), (255, 255, 255, 255)),
}


def iconset_xml(name_style: str) -> str:
    lines = [
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>",
        f'<iconset version="1" name="{ICONSET_NAME}" default_group="{ICONSET_GROUP}" '
        f'uid="{ICONSET_UID}" skip_resize="false">',
    ]
    for file_name in ICONS:
        name = f"{ICONSET_GROUP}/{file_name}" if name_style == "path" else file_name
        lines.append(f'  <icon name="{name}" type2525b="{ICON_TYPE}"/>')
    lines.append("</iconset>")
    return "\n".join(lines) + "\n"


def build(name_style: str = "file") -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    out = BUILD_DIR / "MDO-iconset.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("iconset.xml", iconset_xml(name_style))
        for file_name, (shape, fill, border) in ICONS.items():
            png = _draw(shape, fill, border)
            zf.writestr(f"{ICONSET_GROUP}/{file_name}", png)
            (BUILD_DIR / file_name).write_bytes(png)  # loose copies for a quick visual check
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name-style", choices=["file", "path"], default="file",
                    help="'file': <icon name=\"incident.png\">; 'path': <icon name=\"MDO/incident.png\">")
    args = ap.parse_args()
    out = build(args.name_style)
    print(f"[+] iconset written: {out}")
    print(f"    uid   = {ICONSET_UID}")
    print(f"    usage = <usericon iconsetpath=\"{iconset_path('incident.png')}\"/>")


if __name__ == "__main__":
    main()
