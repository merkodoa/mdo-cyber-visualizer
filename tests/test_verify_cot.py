"""Checks for the CoT mapping test messages and the iconset builder."""

import datetime as dt
import xml.etree.ElementTree as ET
import zipfile

import pytest

from engine import iconset
from engine.verify_cot import ALL, COLOURS, ROWS, Ctx, argb, build_messages

NOW = dt.datetime(2026, 12, 1, 13, 15, tzinfo=dt.timezone.utc)


def ctx(**kw):
    base = dict(now=NOW, stale=600, colour="amber", to="ATAK-EMU")
    base.update(kw)
    return Ctx(**base)


@pytest.mark.parametrize("row", [*ROWS, "all"])
def test_every_row_is_well_formed_cot(row):
    messages = build_messages(row, ctx())
    assert messages
    for raw in messages:
        event = ET.fromstring(raw)
        assert event.tag == "event"
        assert event.get("uid") and event.get("type")
        assert event.find("point") is not None
        assert event.find("detail") is not None


def test_all_contains_every_listed_row():
    uids = {ET.fromstring(m).get("uid") for m in build_messages("all", ctx())}
    assert "VERIFY-UNIT-1COY.status" in uids and "VERIFY-MFCR" in uids
    assert len(ALL) == 8


def test_amber_matches_thesis_listing():
    assert COLOURS["amber"] == -23296  # value used in Listing lst:cot-status
    assert argb(255, 255, 0, 0) == -65536


def test_stale_row_expires_after_30_seconds():
    event = ET.fromstring(build_messages("stale", ctx())[0])
    assert event.get("stale") == "2026-12-01T13:15:30.000Z"


def test_dest_row_addresses_callsign():
    event = ET.fromstring(build_messages("dest", ctx(to="LOG-1"))[0])
    assert event.find("detail/marti/dest").get("callsign") == "LOG-1"


def test_icon_paths_point_into_iconset():
    event = ET.fromstring(build_messages("incident", ctx())[0])
    path = event.find("detail/usericon").get("iconsetpath")
    assert path == f"{iconset.ICONSET_UID}/{iconset.ICONSET_GROUP}/acm.png"


def test_iconset_zip_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(iconset, "BUILD_DIR", tmp_path)
    out, package = iconset.build()
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        assert "iconset.xml" in names
        for icon in iconset.ICONS:
            assert f"{iconset.ICONSET_GROUP}/{icon}" in names
            assert zf.read(f"{iconset.ICONSET_GROUP}/{icon}").startswith(b"\x89PNG")
        xml = ET.fromstring(zf.read("iconset.xml"))
        assert xml.get("uid") == iconset.ICONSET_UID
        assert [i.get("name") for i in xml.findall("icon")] == list(iconset.ICONS)
    with zipfile.ZipFile(package) as zf:
        manifest = ET.fromstring(zf.read("MANIFEST/manifest.xml"))
        assert zf.read(manifest.find("Contents/Content").get("zipEntry")) == out.read_bytes()
    assert iconset.build()[1].read_bytes() == package.read_bytes()  # same icons, same archive


def test_every_effect_has_both_icon_variants():
    from engine.config import load_config
    for icon in load_config().effect_icons.values():
        assert {icon, iconset.suspected(icon)} <= set(iconset.ICONS)


def test_circle_has_transparent_fill_and_kml_style():
    event = ET.fromstring(build_messages("status", ctx())[0])
    assert event.find("detail/fillColor").get("value") == "0"
    assert event.find("detail/shape/link/Style/LineStyle/color").text == "ffffa500"  # amber, aarrggbb as WinTAK reads it


def test_presence_identifies_engine():
    from engine.verify_cot import SENDER_UID, presence
    event = presence(ctx())
    assert event.get("uid") == SENDER_UID
    assert event.find("detail/contact") is not None and event.find("detail/takv") is not None


def test_delete_row_targets_uid():
    event = ET.fromstring(build_messages("delete", ctx(target="VERIFY-MF1"))[0])
    assert event.get("type") == "t-x-d-d"
    assert event.find("detail/link").get("uid") == "VERIFY-MF1"
    assert event.find("detail/__forcedelete") is not None
