"""Register list import: CSV/Excel reading, column detection, conversion, safety limits."""

import csv
import io
import zipfile

import pytest

from modbridge import importer
from modbridge.importer import (
    ImportProblem,
    ImportSettings,
    build_profile,
    detect_header,
    read_table,
    save_profile,
    slugify,
    suggest_mapping,
)
from modbridge.profiles.loader import load_profile_file

GERMAN_CSV = """Registerliste Wärmepumpe XY
Stand 03/2026

Nr.;Bezeichnung;Adresse;Datentyp;Faktor;Einheit;Zugriff;Min;Max
1;Vorlauftemperatur;1;S16;0,1;°C;R;;
2;Rücklauftemperatur;2;INT16;0,1;°C;R;;
3;Heizungs-Sollwert;10;S16;0,1;°C;R/W;20;55
4;Betriebsart;11;U16;1;;RW;;
5;Energie gesamt;20;UINT32;0,001;kWh;R;;

6;Seriennummer;30;STRING;;;R;;
7;Kaputt;40;U24;;;R;;
8;Vorlauftemperatur;50;S16;1/10;°C;R;;
""".encode("cp1252")


def settings(**kw):
    base = {"profile_id": "test_wp", "manufacturer": "Test", "model": "XY"}
    base.update(kw)
    return ImportSettings(**base)


def table(data=GERMAN_CSV, name="liste.csv"):
    sheets = read_table(name, data)
    return next(iter(sheets.values()))


# --- reading ---------------------------------------------------------------------------


def test_read_german_csv():
    rows = table()
    assert rows[3][:3] == ["Nr.", "Bezeichnung", "Adresse"]
    assert rows[4][1] == "Vorlauftemperatur"
    assert rows[5][1] == "Rücklauftemperatur"  # cp1252 umlauts


def test_header_detection_and_mapping():
    rows = table()
    header = detect_header(rows)
    assert header == 3
    m = suggest_mapping(rows[header])
    assert m["name"] == 1 and m["address"] == 2 and m["type"] == 3 and m["scale"] == 4
    assert m["unit"] == 5 and m["access"] == 6 and m["min"] == 7 and m["max"] == 8


def test_build_profile_from_german_list():
    rows = table()
    h = detect_header(rows)
    res = build_profile(
        rows, settings(header_row=h, mapping=suggest_mapping(rows[h]), address_base=1)
    )
    by_row = {r.row: r for r in res.rows}
    points = {}
    for p in res.profile["points"]:
        points.setdefault(p["name"], p)  # first occurrence (the list has a duplicate name)

    vl = points["Vorlauftemperatur"]
    assert (vl["address"], vl["type"], vl["scale"], vl["unit"]) == (1, "int16", 0.1, "°C")
    assert vl.get("access", "r") == "r"

    soll = points["Heizungs-Sollwert"]
    assert soll["access"] == "rw" and soll["write"] == {"min": 20.0, "max": 55.0}

    art = points["Betriebsart"]  # RW without limits -> read only + hint
    assert art.get("access", "r") == "r"
    assert any("ohne Min/Max" in m for m in by_row[8].messages) and by_row[8].status == "hinweis"

    assert (
        points["Energie gesamt"]["type"] == "uint32" and points["Energie gesamt"]["scale"] == 0.001
    )

    assert by_row[11].status == "fehler" and "Länge" in by_row[11].messages[0]  # string w/o length
    assert by_row[12].status == "fehler" and "U24" in by_row[12].messages[0]
    assert res.counts["fehler"] == 2
    ids = [p["id"] for p in res.profile["points"]]
    assert "vorlauftemperatur" in ids and "vorlauftemperatur_2" in ids  # unique ids
    assert points["Rücklauftemperatur"]["id"] == "ruecklauftemperatur"
    assert res.profile["defaults"]["address_base"] == 1


def test_fraction_scale():
    rows = table()
    h = detect_header(rows)
    res = build_profile(
        rows, settings(header_row=h, mapping=suggest_mapping(rows[h]), address_base=1)
    )
    assert res.profile["points"][-1]["scale"] == pytest.approx(0.1)


def test_missing_address_mapping():
    res = build_profile(table(), settings(mapping={"address": None}))
    assert res.profile is None and "Adresse" in res.errors[0]


def test_address_below_base():
    data = b"Name;Adresse\nA;0\nB;1\n"
    rows = table(data)
    res = build_profile(rows, settings(mapping=suggest_mapping(rows[0]), address_base=1))
    assert res.rows[0].status == "fehler" and "Zählbeginn" in res.rows[0].messages[0]
    assert res.rows[1].status == "ok"


# --- excel -------------------------------------------------------------------------------


def make_xlsx(rows, extra_sheet=None):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Holding Registers"
    for r in rows:
        ws.append(r)
    if extra_sheet:
        ws2 = wb.create_sheet("Info")
        for r in extra_sheet:
            ws2.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_read_xlsx_with_hex_and_prefix():
    data = make_xlsx(
        [
            ["Address", "Description", "Data Type", "Scale", "Unit", "R/W"],
            [40001, "Grid Power", "S32", 1, "W", "R"],
            ["0x0010", "Status Word", "U16", None, None, "R"],
            [30005, "DC Voltage", "U16", 0.1, "V", "R"],
            [1, "Relay", "BIT", None, None, "R"],
        ],
        extra_sheet=[["Hinweis"], ["nur Info"]],
    )
    sheets = read_table("liste.xlsx", data)
    assert list(sheets) == ["Holding Registers", "Info"]
    rows = sheets["Holding Registers"]
    assert rows[1][0] == "40001"  # numbers read without ".0"
    m = suggest_mapping(rows[0])
    res = build_profile(rows, settings(mapping=m, strip_prefix=True, address_base=1))
    p = {x["name"]: x for x in res.profile["points"]}
    assert (p["Grid Power"]["register"], p["Grid Power"]["address"]) == ("holding", 1)
    assert p["Grid Power"]["type"] == "int32"
    assert (p["DC Voltage"]["register"], p["DC Voltage"]["address"]) == ("input", 5)
    assert p["DC Voltage"]["scale"] == 0.1
    assert (p["Relay"]["register"], p["Relay"]["type"]) == ("coil", "bool")
    # hex address 0x10 = 16 -> with strip_prefix below 10000 counts as coil (0xxxx notation)
    assert p["Status Word"]["address"] == 16


def test_xlsx_hex_without_prefix_setting():
    data = make_xlsx([["Adresse", "Name", "Typ"], ["0x0010", "Status", "U16"], ["20h", "X", "U16"]])
    rows = read_table("a.xlsx", data)["Holding Registers"]
    res = build_profile(rows, settings(mapping=suggest_mapping(rows[0])))
    assert [p["address"] for p in res.profile["points"]] == [16, 32]
    assert all(p["register"] == "holding" for p in res.profile["points"])


# --- safety limits -------------------------------------------------------------------------


def test_too_large_file():
    with pytest.raises(ImportProblem, match="zu groß"):
        read_table("a.csv", b"x" * (importer.MAX_FILE_BYTES + 1))


def test_zip_bomb_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", b"0" * (importer.MAX_UNPACKED_BYTES + 1))
    assert len(buf.getvalue()) < importer.MAX_FILE_BYTES  # small on disk ...
    with pytest.raises(ImportProblem, match="entpackt zu groß"):  # ... huge unpacked
        read_table("bombe.xlsx", buf.getvalue())


def test_too_many_rows(monkeypatch):
    monkeypatch.setattr(importer, "MAX_ROWS", 10)
    data = ("a;b\n" * 20).encode()
    with pytest.raises(ImportProblem, match=r"(?i)zu viele Zeilen"):
        read_table("a.csv", data)


@pytest.mark.parametrize(
    ("name", "msg"), [("a.xls", "als .xlsx"), ("a.xlsm", "als .xlsx"), ("a.pdf", "Nur .xlsx")]
)
def test_unsupported_formats(name, msg):
    with pytest.raises(ImportProblem, match=msg):
        read_table(name, b"egal")


def test_broken_xlsx():
    with pytest.raises(ImportProblem, match="Keine gültige Excel"):
        read_table("a.xlsx", b"kein zip")


def test_empty_file():
    with pytest.raises(ImportProblem, match="keine Daten"):
        read_table("a.csv", b";;\n;;\n")


def test_csv_fallback_does_not_touch_global_dialect():
    before = csv.excel.delimiter
    table(b"einzige zeile ohne trenner")
    assert csv.excel.delimiter == before


def test_formula_cells_are_not_evaluated():
    data = make_xlsx([["Adresse", "Name"], ["=1+1", "Formel"], [5, "Normal"]])
    rows = read_table("f.xlsx", data)["Holding Registers"]
    assert rows[1][0] == ""  # formula without stored value: read as empty, never computed
    res = build_profile(rows, settings(mapping=suggest_mapping(rows[0])))
    assert [p["address"] for p in res.profile["points"]] == [5]


# --- saving -------------------------------------------------------------------------------


def test_save_profile_roundtrip(tmp_path):
    rows = table()
    h = detect_header(rows)
    res = build_profile(
        rows, settings(header_row=h, mapping=suggest_mapping(rows[h]), address_base=1)
    )
    path = save_profile(res.profile, "liste.csv", tmp_path)
    assert path.name == "test_wp.yaml"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Importiert aus „liste.csv“")
    loaded = load_profile_file(path)
    assert loaded.id == "test_wp" and len(loaded.points) == len(res.profile["points"])
    with pytest.raises(ImportProblem, match="existiert bereits"):
        save_profile(res.profile, "liste.csv", tmp_path)
    save_profile(res.profile, "liste.csv", tmp_path, overwrite=True)


def test_settings_reject_bad_profile_id():
    with pytest.raises(Exception):  # noqa: B017 - pydantic ValidationError
        settings(profile_id="../../etc/passwd")


@pytest.mark.parametrize(
    ("text", "slug"),
    [("Vorlauf-Temperatur (°C)", "vorlauf_temperatur_c"), ("Größe", "groesse"), ("***", "punkt")],
)
def test_slugify(text, slug):
    assert slugify(text) == slug


# --- function code column, byte types (layout of an energy manager list) ----------------

FC_CSV = b"""Start;End;Size;RW;Function codes;Name;Type;Units;Scale Factor
40010;40011;2;R;0x03;SW-Version;uint32;;
40014;40016;3;R;0x03;MAC LAN;uint8[6];;
40400;40400;1;RW;0x03 0x10;Control;uint8;;
40401;40401;1;RW;0x03 0x10;Analog out;uint16;%;0.1
30001;30001;1;R;04h;Input value;uint16;;
40500;40500;1;R;0x03 0x04;Mixed;uint16;;
40501;40501;1;R;0x2B;Odd;uint16;;
"""


def test_function_code_column_and_uint8():
    rows = table(FC_CSV)
    mapping = suggest_mapping(rows[0])
    assert mapping["register"] == 4
    res = build_profile(rows, settings(header_row=0, mapping=mapping, strip_prefix=True))
    points = {p["name"]: p for p in res.profile["points"]}
    assert points["SW-Version"]["register"] == "holding"
    assert points["SW-Version"]["address"] == 10
    assert points["Control"]["type"] == "uint16"
    assert points["Control"]["register"] == "holding"
    assert points["Analog out"]["scale"] == pytest.approx(0.1)
    assert points["Input value"]["register"] == "input"
    assert set(points) == {"SW-Version", "Control", "Analog out", "Input value"}
    messages = " | ".join(m for r in res.rows for m in r.messages)
    assert "Arrays" in messages
    assert "uint8 als uint16" in messages
    assert messages.count("Registertyp") == 2  # mixed codes and unknown code are refused
    # the list writes with 0x10 only, never 0x06 -> single registers go out as FC16 too
    assert res.profile["defaults"]["write_function"] == "fc16"


def test_write_function_stays_auto_without_function_codes():
    rows = table()
    h = detect_header(rows)
    res = build_profile(rows, settings(header_row=h, mapping=suggest_mapping(rows[h])))
    assert "write_function" not in res.profile["defaults"]
