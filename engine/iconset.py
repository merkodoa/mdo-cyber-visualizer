"""Package the custom TAK iconset (thesis section Custom Iconset).

The icons in iconset/icons are rendered by iconset/build_icons.mjs and committed;
this module only packs them, without external libraries.

    python -m engine.iconset

writes two archives to iconset/build:
    MDO-effects.zip       the iconset itself, for a manual import in WinTAK
    MDO-effects-DP.zip    the same iconset wrapped in a Data Package, for upload to the TAK server

CoT messages refer to an icon as  <usericon iconsetpath="UID/GROUP/file.png"/>.
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

# The UID identifies the content: change it whenever the set of icons changes,
# because clients keep an iconset they already have.
ICONSET_UID = "b0c4a1d2-5e36-4f7a-8d19-73c2e6a90f54"
PACKAGE_UID = "5d7f9b1e-2c48-4a60-9b3e-16f0a8d4c72b"
ICONSET_NAME = "MDO Cyber Effects"
ICONSET_GROUP = "MDO"
ICON_TYPE = "a-u-G"  # CoT type used for markers that carry a custom icon

ROOT = Path(__file__).resolve().parent.parent
ICON_DIR = ROOT / "iconset" / "icons"
BUILD_DIR = ROOT / "iconset" / "build"

ICONS = tuple(sorted(p.name for p in ICON_DIR.glob("*.png")))

ZIP_TIME = (2026, 1, 1, 0, 0, 0)  # constant, so that the same icons give the same archive


def iconset_path(file_name: str) -> str:
    """Value for the iconsetpath attribute of <usericon>."""
    return f"{ICONSET_UID}/{ICONSET_GROUP}/{file_name}"


def suspected(file_name: str) -> str:
    """Variant of an effect icon with a dashed frame: dos.png -> dos_suspected.png."""
    return file_name.removesuffix(".png") + "_suspected.png"


def iconset_xml() -> str:
    lines = [
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>",
        f'<iconset version="1" name="{ICONSET_NAME}" default_group="{ICONSET_GROUP}" '
        f'uid="{ICONSET_UID}" skip_resize="false">',
        *(f'  <icon name="{name}" type2525b="{ICON_TYPE}"/>' for name in ICONS),
        "</iconset>",
    ]
    return "\n".join(lines) + "\n"


def manifest_xml(entry: str) -> str:
    return f"""<MissionPackageManifest version="2">
  <Configuration>
    <Parameter name="uid" value="{PACKAGE_UID}"/>
    <Parameter name="name" value="{ICONSET_NAME}"/>
  </Configuration>
  <Contents>
    <Content ignore="false" zipEntry="{entry}"/>
  </Contents>
</MissionPackageManifest>
"""


def _zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return path


def build() -> tuple[Path, Path]:
    """Write the iconset and the Data Package that contains it."""
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    iconset = _zip(BUILD_DIR / "MDO-effects.zip", {
        "iconset.xml": iconset_xml().encode(),
        **{f"{ICONSET_GROUP}/{name}": (ICON_DIR / name).read_bytes() for name in ICONS},
    })
    entry = f"iconset/{iconset.name}"
    package = _zip(BUILD_DIR / "MDO-effects-DP.zip", {
        "MANIFEST/manifest.xml": manifest_xml(entry).encode(), entry: iconset.read_bytes()})
    return iconset, package


def main() -> None:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    iconset, package = build()
    print(f"[+] {len(ICONS)} icons, iconset uid {ICONSET_UID}")
    print(f"    manual import: {iconset}\n    TAK server:    {package}")


if __name__ == "__main__":
    main()
