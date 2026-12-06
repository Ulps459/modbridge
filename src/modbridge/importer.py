"""Import register lists (Excel .xlsx or CSV) into a device profile.

Flow: read_table() -> suggest_mapping() -> build_profile() -> profile_yaml()/save_profile().

Nothing is guessed silently:
- Address counting (0/1), 3xxxx/4xxxx prefixes, hex and byte/word order are
  explicit settings chosen by the user.
- Every row gets a status (ok / Hinweis / Fehler) with the reason; rows with errors
  are not imported.
- A point only becomes writable if the list also provides limits (min/max).
  "R/W" without limits is imported read-only with a hint.

Untrusted files: size, row and column limits; for .xlsx the unpacked size is checked
before opening (zip bombs) and openpyxl uses defusedxml (XML attacks). Formulas and
macros are never executed - only stored cell values are read.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError

from modbridge.common import format_validation_error
from modbridge.profiles.model import REGISTER_COUNT, SLUG_PATTERN, DataType, Point, Profile

MAX_FILE_BYTES = 5_000_000
MAX_UNPACKED_BYTES = 50_000_000
MAX_ROWS = 5000
MAX_COLS = 60
HEADER_SCAN_ROWS = 25

FIELDS = (
    "address",
    "name",
    "type",
    "register",
    "scale",
    "unit",
    "access",
    "min",
    "max",
    "range",
    "options",
    "length",
)
FIELD_LABELS = {
    "address": "Adresse",
    "name": "Bezeichnung",
    "type": "Datentyp",
    "register": "Registertyp",
    "scale": "Faktor/Skalierung",
    "unit": "Einheit",
    "access": "Zugriff (R/W)",
    "min": "Minimum",
    "max": "Maximum",
    "range": "Wertebereich (von … bis)",
    "options": "Bedeutung der Werte (0=…, 1=…)",
    "length": "Länge (Register)",
}

# Typical column headings (normalized: lowercase, no spaces/punctuation)
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "address": (
        "adresse",
        "address",
        "addr",
        "registeradresse",
        "modbusadresse",
        "modbusaddress",
        "startadresse",
        "startaddress",
        "start",
        "regaddr",
        "offset",
        "register",
        "reg",
        "nr",
    ),
    "name": (
        "bezeichnung",
        "name",
        "beschreibung",
        "description",
        "parameter",
        "signal",
        "variable",
        "text",
        "messwert",
        "datenpunkt",
        "funktion",
    ),
    "type": ("datentyp", "datatype", "typ", "type", "format", "datenformat", "dtype"),
    "register": (
        "registertyp",
        "registertype",
        "functioncode",
        "fc",
        "bereich",
        "area",
        "objekttyp",
        "objecttype",
        "regtyp",
    ),
    "scale": (
        "faktor",
        "factor",
        "skalierung",
        "scale",
        "scaling",
        "gain",
        "multiplikator",
        "multiplier",
        "aufloesung",
        "auflosung",
        "resolution",
        "skalierungsfaktor",
    ),
    "unit": ("einheit", "unit", "units", "dimension"),
    "access": (
        "zugriff",
        "access",
        "rw",
        "lesenschreiben",
        "mode",
        "attribut",
        "readwrite",
        "zugriffsart",
    ),
    "min": ("min", "minimum", "untergrenze", "low", "minwert", "minvalue"),
    "max": ("max", "maximum", "obergrenze", "high", "maxwert", "maxvalue"),
    "range": (
        "wertebereich",
        "rangeofvalues",
        "range",
        "valuerange",
        "einstellbereich",
        "grenzen",
        "limits",
        "grenzwerte",
    ),
    # second choice only (see _matches): "Beschreibung" is the name if there is no better one
    "options": (
        "description",
        "beschreibung",
        "bedeutung",
        "werte",
        "values",
        "meaning",
        "enum",
        "kommentar",
        "comment",
        "bemerkung",
        "remark",
        "remarks",
        "hinweis",
        "notes",
    ),
    "length": (
        "laenge",
        "lange",
        "length",
        "anzahl",
        "count",
        "size",
        "words",
        "anzahlregister",
        "registercount",
        "quantity",
    ),
}

_TYPES = {
    "uint16": ("uint16", "u16", "unsigned16", "unsigned", "word", "uint", "ushort", "ui16"),
    "int16": ("int16", "s16", "i16", "signed16", "signed", "short", "int", "sint16", "si16"),
    "int8": ("int8", "s8", "i8", "sint8", "si8", "signed8"),
    "uint32": ("uint32", "u32", "udint", "dword", "ulong", "unsigned32", "ui32"),
    "int32": ("int32", "s32", "i32", "dint", "long", "signed32", "sint32", "si32"),
    "float32": ("float32", "float", "f32", "real", "ieee754", "single", "fl32", "flt"),
    "float64": ("float64", "f64", "double", "lreal", "fl64"),
    "uint64": ("uint64", "u64", "ulint", "qword", "unsigned64"),
    "int64": ("int64", "s64", "i64", "lint", "signed64"),
    "bool": ("bool", "bit", "boolean", "binary", "digital"),
    "string": ("string", "str", "ascii", "char", "text", "chars"),
}
_TYPE_LOOKUP = {alias: t for t, aliases in _TYPES.items() for alias in aliases}

_REGISTERS = {
    "holding": (
        "holding",
        "holdingregister",
        "hr",
        "4x",
        "fc3",
        "fc03",
        "03",
        "3",
        "halteregister",
        "fc16",
        "fc6",
        "fc06",
    ),
    "input": ("input", "inputregister", "ir", "3x", "fc4", "fc04", "04", "4", "eingangsregister"),
    "coil": ("coil", "coils", "0x", "fc1", "fc01", "01", "1", "fc5", "fc05", "spule"),
    "discrete_input": (
        "discreteinput",
        "discrete",
        "di",
        "1x",
        "fc2",
        "fc02",
        "02",
        "2",
        "digitaleingang",
    ),
}
_REGISTER_LOOKUP = {alias: r for r, aliases in _REGISTERS.items() for alias in aliases}

# Modbus function codes, as lists like "0x03 0x10" name them
_FUNCTION_CODES = {
    1: "coil",
    5: "coil",
    15: "coil",
    2: "discrete_input",
    3: "holding",
    6: "holding",
    16: "holding",
    22: "holding",
    23: "holding",
    4: "input",
}
_BYTE_TYPES = {"uint8", "u8", "byte", "ui8"}  # one register, value in the low byte

_READ = {"r", "ro", "read", "lesen", "l", "readonly", "nurlesen"}
_WRITE = {"rw", "wr", "w", "write", "readwrite", "lesenschreiben", "ls", "schreiben", "wo"}
_WRITE_ONLY = {"w", "wo", "write", "writeonly", "schreiben", "nurschreiben"}


class ImportProblem(ValueError):
    """Import problem; message is meant for the user (German)."""


def _norm(text: str) -> str:
    text = str(text).lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    text = text.replace("ß", "ss")
    return re.sub(r"[^a-z0-9]", "", text)


def slugify(text: str, max_len: int = 40) -> str:
    text = str(text).lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text[:max_len].strip("_") or "punkt"


# --- reading files ---------------------------------------------------------------------


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _read_csv(data: bytes) -> list[list[str]]:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - cp1252 decodes almost anything
        raise ImportProblem("CSV-Datei: Zeichenkodierung nicht erkannt")
    sample = text[:20000]
    try:
        dialect: type[csv.Dialect] = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:

        class _Fallback(csv.excel):  # own class: never modify the shared csv.excel
            delimiter = ";" if sample.count(";") > sample.count(",") else ","

        dialect = _Fallback
    rows = []
    for row in csv.reader(io.StringIO(text), dialect):
        rows.append([_cell(c) for c in row[:MAX_COLS]])
        if len(rows) > MAX_ROWS:
            raise ImportProblem(f"Zu viele Zeilen (höchstens {MAX_ROWS})")
    return rows


def _check_zip(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            unpacked = sum(i.file_size for i in zf.infolist())
    except zipfile.BadZipFile as err:
        raise ImportProblem("Keine gültige Excel-Datei (.xlsx)") from err
    if unpacked > MAX_UNPACKED_BYTES:
        raise ImportProblem("Excel-Datei entpackt zu groß – bitte als CSV speichern")


def _read_xlsx(data: bytes) -> dict[str, list[list[str]]]:
    import openpyxl  # imported lazily: only needed for Excel files

    _check_zip(data)
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as err:  # openpyxl raises many different types
        raise ImportProblem(f"Excel-Datei nicht lesbar: {err}") from err
    sheets: dict[str, list[list[str]]] = {}
    try:
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                rows.append([_cell(c) for c in row[:MAX_COLS]])
                if len(rows) > MAX_ROWS:
                    raise ImportProblem(
                        f"Tabelle „{ws.title}“: zu viele Zeilen (höchstens {MAX_ROWS})"
                    )
            while rows and not any(rows[-1]):
                rows.pop()
            sheets[ws.title] = rows
    finally:
        wb.close()
    return sheets


def read_table(filename: str, data: bytes) -> dict[str, list[list[str]]]:
    """Sheets of the file as {name: rows}; CSV has one sheet called 'CSV'."""
    if len(data) > MAX_FILE_BYTES:
        raise ImportProblem(f"Datei zu groß (höchstens {MAX_FILE_BYTES // 1_000_000} MB)")
    suffix = Path(filename).suffix.lower()
    if suffix == ".xlsx":
        sheets = _read_xlsx(data)
    elif suffix in (".csv", ".txt"):
        sheets = {"CSV": _read_csv(data)}
    elif suffix in (".xls", ".xlsm", ".ods"):
        raise ImportProblem(
            f"Format {suffix} wird nicht gelesen – bitte als .xlsx oder .csv speichern"
        )
    else:
        raise ImportProblem("Nur .xlsx- oder .csv-Dateien")
    sheets = {name: rows for name, rows in sheets.items() if any(any(r) for r in rows)}
    if not sheets:
        raise ImportProblem("Die Datei enthält keine Daten")
    return sheets


# --- header and column mapping --------------------------------------------------------------


def _matches(heading: str) -> dict[str, int]:
    """{field: score} for a column heading; higher score = better match.

    "options" (meaning of the values) only matches exactly and with a low score: a
    column "Beschreibung" stays the name unless another column is the better name.
    """
    h = _norm(heading)
    found: dict[str, int] = {}
    if not h:
        return found
    for fname, synonyms in _SYNONYMS.items():
        for i, syn in enumerate(synonyms):
            score = 0
            if h == syn:
                score = 100 - i
            elif h.startswith(syn) and len(syn) >= 3:
                score = 50 - i
            if fname == "options":
                score = 30 - i if h == syn else 0
            if score > found.get(fname, 0):
                found[fname] = score
    return found


def _field_for(heading: str) -> tuple[str, int] | None:
    """Best (field, score) for a column heading."""
    found = _matches(heading)
    if not found:
        return None
    fname = max(found, key=lambda f: found[f])
    return fname, found[fname]


def detect_header(rows: list[list[str]]) -> int:
    """Index of the row that looks most like a header (most recognized headings)."""
    best_idx, best_hits = 0, 0
    for idx, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        hits = len({f[0] for c in row if (f := _field_for(c))})
        if hits > best_hits:
            best_idx, best_hits = idx, hits
    return best_idx


def suggest_mapping(header: list[str]) -> dict[str, int | None]:
    """Best column per field; each column is used at most once."""
    candidates = []
    for col, heading in enumerate(header):
        for fname, score in _matches(heading).items():
            candidates.append((score, fname, col))
    mapping: dict[str, int | None] = dict.fromkeys(FIELDS)
    used: set[int] = set()
    for _score, fname, col in sorted(candidates, reverse=True):
        if mapping[fname] is None and col not in used:
            mapping[fname] = col
            used.add(col)
    return mapping


# --- building the profile ---------------------------------------------------------------


class ImportSettings(BaseModel):
    profile_id: str = Field(pattern=SLUG_PATTERN, min_length=1, max_length=60)
    manufacturer: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=80)
    port: int = Field(default=502, ge=1, le=65535)
    unit_id: int = Field(default=1, ge=0, le=255)
    address_base: Literal[0, 1] = 0
    strip_prefix: bool = False  # 30001/40001 notation: prefix gives the register type
    byte_order: Literal["big", "little"] = "big"
    word_order: Literal["big", "little"] = "big"
    default_register: Literal["holding", "input", "coil", "discrete_input"] = "holding"
    default_type: str = "uint16"
    # limits of the list (min/max/range) are register values before the factor
    limits_raw: bool = False
    poll: str = Field(default="normal", min_length=1)
    header_row: int = Field(default=0, ge=0)
    mapping: dict[str, int | None] = Field(default_factory=dict)


@dataclass
class RowResult:
    row: int  # 1-based row number as shown in Excel
    status: Literal["ok", "hinweis", "fehler"]
    messages: list[str] = field(default_factory=list)
    point: dict[str, Any] | None = None


@dataclass
class ImportResult:
    rows: list[RowResult]
    profile: dict[str, Any] | None
    errors: list[str]

    @property
    def counts(self) -> dict[str, int]:
        c = {"ok": 0, "hinweis": 0, "fehler": 0}
        for r in self.rows:
            c[r.status] += 1
        return c


def _function_codes(text: str) -> set[int] | None:
    """Function codes of a cell like "0x03 0x10"; None if it is something else."""
    codes = set()
    for token in re.split(r"[\s,;/+&|]+", text.lower().strip()):
        token = token.removeprefix("fc")
        try:
            if token.startswith("0x"):
                code = int(token, 16)
            elif token.endswith("h"):
                code = int(token[:-1], 16)
            else:
                code = int(token)
        except ValueError:
            return None
        if code not in _FUNCTION_CODES:
            return None
        codes.add(code)
    return codes


def _register_from_text(text: str) -> str | None:
    """Register type from a name ("Holding", "4x") or function codes ("0x03 0x10")."""
    reg = _REGISTER_LOOKUP.get(_norm(text))
    if reg is not None:
        return reg
    found = {_FUNCTION_CODES[c] for c in _function_codes(text) or ()}
    return found.pop() if len(found) == 1 else None


def _only_fc16(rows: list[list[str]], settings: ImportSettings) -> bool:
    """The list names FC16 for writing holding registers, but nowhere FC06."""
    col = settings.mapping.get("register")
    if col is None:
        return False
    seen: set[int] = set()
    for row in rows[settings.header_row + 1 :]:
        if col < len(row) and _REGISTER_LOOKUP.get(_norm(row[col])) is None:
            seen |= _function_codes(row[col]) or set()
    return 16 in seen and 6 not in seen


def _number(text: str) -> float:
    t = text.strip().replace(" ", "").lstrip("*x×").replace(",", ".")
    if "/" in t:
        num, den = t.split("/", 1)
        return (float(num) if num else 1.0) / float(den)
    return float(t)


_RANGE = re.compile(
    r"^\s*(-?\d+(?:[.,]\d+)?)\s*(?:…|\.{2,}|–|—|-|bis|to|~)\s*(-?\d+(?:[.,]\d+)?)\s*$",
    re.IGNORECASE,
)
_OPTION = re.compile(r"(?<![\w.,])(\d{1,5})\s*[=:]\s*([^,;\n=:]+?)\s*(?=[,;\n(]|$|\d{1,5}\s*[=:])")


def _parse_range(text: str) -> tuple[float, float] | None:
    """ "0…1000", "0...1", "-10 - 50", "0 bis 100" -> (low, high); anything else -> None."""
    m = _RANGE.match(text.replace("\ufffd", "…"))
    if not m:
        return None
    lo, hi = (float(g.replace(",", ".")) for g in m.groups())
    return (lo, hi) if lo < hi else None


def _parse_options(text: str) -> dict[int, str]:
    """ "0=Off, 1=Auto, 2=Man. On" -> {0: "Off", 1: "Auto", 2: "Man. On"}; else {}."""
    found: dict[int, str] = {}
    for m in _OPTION.finditer(text):
        label = m.group(2).strip(" .()")
        if label and int(m.group(1)) not in found:
            found[int(m.group(1))] = label[:60]
    return found if len(found) >= 2 else {}


def _num(x: float) -> str:
    return f"{x:g}"


def _parse_address(text: str, settings: ImportSettings) -> tuple[int, str | None]:
    """(address as written in the profile, register type from a prefix or None)."""
    t = text.strip().replace(" ", "")
    if re.fullmatch(r"0x[0-9a-fA-F]+", t):
        value = int(t, 16)
    elif re.fullmatch(r"[0-9a-fA-F]+h", t, re.IGNORECASE):
        value = int(t[:-1], 16)
    elif re.fullmatch(r"\d+(\.0+)?", t):
        value = int(float(t))
    else:
        raise ValueError(f"Adresse {text!r} nicht lesbar")
    register = None
    if settings.strip_prefix:
        for prefix, rtype in ((40000, "holding"), (30000, "input"), (10000, "discrete_input")):
            if prefix < value < prefix + 10000:
                return value - prefix, rtype
            if prefix * 10 < value < prefix * 10 + 100000:  # 6-digit notation 400001
                return value - prefix * 10, rtype
        if 0 < value < 10000:
            return value, "coil"
    return value, register


def _row_to_point(row: list[str], settings: ImportSettings, used_ids: set[str]) -> RowResult:
    m = settings.mapping

    def get(fname: str) -> str:
        col = m.get(fname)
        return row[col].strip() if col is not None and col < len(row) else ""

    res = RowResult(row=0, status="ok")
    name = get("name")
    address_text = get("address")
    if not address_text:
        raise LookupError  # empty / section row -> skipped
    if not name:
        name = f"Register {address_text}"
        res.messages.append("keine Bezeichnung – Adresse als Name verwendet")

    try:
        address, prefix_register = _parse_address(address_text, settings)
    except ValueError as err:
        res.status = "fehler"
        res.messages.append(str(err))
        return res

    register = prefix_register or settings.default_register
    reg_text = get("register")
    if reg_text:
        reg = _register_from_text(reg_text)
        if reg is None:
            res.status = "fehler"
            res.messages.append(f"Registertyp {reg_text!r} unbekannt")
            return res
        register = reg

    type_text = get("type")
    dtype = settings.default_type
    if type_text:
        found = _TYPE_LOOKUP.get(_norm(type_text))
        if found is None and _norm(type_text) in _BYTE_TYPES:
            found = "uint16"
            res.messages.append(f"{type_text} als uint16 übernommen (ein Register)")
        if found is None:
            res.status = "fehler"
            if "[" in type_text:
                res.messages.append(
                    f"Datentyp {type_text!r}: Felder (Arrays) werden nicht unterstützt"
                )
            else:
                res.messages.append(f"Datentyp {type_text!r} unbekannt")
            return res
        dtype = found
    if register in ("coil", "discrete_input"):
        dtype = "bool"

    # a length column that contradicts the data type: never guess which one is right
    words = REGISTER_COUNT.get(DataType(dtype))
    length_given = get("length")
    if words is not None and length_given and type_text and "[" not in type_text:
        try:
            listed = int(_number(length_given))
        except (ValueError, ZeroDivisionError):
            listed = words
        if listed != words:
            text = f"Länge {listed} passt nicht zu {dtype} ({words} Register)"
            if dtype == "float64":
                res.status = "fehler"
                res.messages.append(f"{text} – Datentyp {type_text!r} unklar")
                return res
            res.messages.append(f"{text} – Datentyp und Adresse prüfen")

    point: dict[str, Any] = {
        "name": name[:80],
        "register": register,
        "address": address,
        "type": dtype,
        "poll": settings.poll,
    }

    if dtype == "string":
        length_text = get("length")
        try:
            point["length"] = int(_number(length_text))
        except (ValueError, ZeroDivisionError):
            res.status = "fehler"
            res.messages.append("Text (string) braucht eine Länge in Registern")
            return res

    scale_text = get("scale")
    if scale_text and dtype not in ("string", "bool"):
        try:
            scale = _number(scale_text)
        except (ValueError, ZeroDivisionError):
            res.status = "fehler"
            res.messages.append(f"Faktor {scale_text!r} nicht lesbar")
            return res
        if scale == 0:
            res.status = "fehler"
            res.messages.append("Faktor 0 ist ungültig")
            return res
        if scale != 1:
            point["scale"] = scale

    unit = get("unit")
    if unit and unit not in ("-", "–"):
        point["unit"] = unit[:20]

    access_text = _norm(get("access"))
    wants_write = access_text in _WRITE
    if access_text and not wants_write and access_text not in _READ:
        res.messages.append(f"Zugriff {get('access')!r} unbekannt – nur lesbar übernommen")
    is_integer = dtype in ("uint16", "int16", "uint32", "int32", "uint64", "int64")
    options = _parse_options(get("options")) if get("options") else {}
    if options and (is_integer or dtype == "bool") and "scale" not in point:
        if dtype == "bool":
            options = {k: v for k, v in options.items() if k in (0, 1)}
        if len(options) >= 2:
            point["options"] = options
    if wants_write:
        try:
            lo = _number(get("min")) if get("min") else None
            hi = _number(get("max")) if get("max") else None
        except (ValueError, ZeroDivisionError):
            lo = hi = None
        if (lo is None or hi is None) and get("range"):
            limits = _parse_range(get("range"))
            if limits is not None:
                lo, hi = limits
        scale = point.get("scale", 1)
        if "options" in point and dtype != "bool":
            keys = sorted(point["options"])
            if lo is not None and hi is not None:
                keys = [k for k in keys if lo <= k <= hi] or keys
            point["access"] = "rw"
            point["write"] = {"allowed": keys}
        elif dtype == "bool":
            point["access"] = "rw"
        elif dtype == "int8":
            res.messages.append("int8 ist nur lesbar – R/W nicht übernommen")
        elif lo is not None and hi is not None and lo < hi and dtype != "string":
            if settings.limits_raw and scale != 1:
                a, b = sorted((lo * scale, hi * scale))
                lo, hi = round(a, 10), round(b, 10)
            point["access"] = "rw"
            point["write"] = {"min": lo, "max": hi}
            unit_text = f" {point['unit']}" if point.get("unit") else ""
            if scale != 1:
                kind = (
                    "Rohwerte der Liste umgerechnet" if settings.limits_raw else "wie in der Liste"
                )
                res.messages.append(
                    f"schreibbar {_num(lo)}…{_num(hi)}{unit_text} ({kind}, Faktor {_num(scale)}) "
                    "– Grenzen prüfen"
                )
        else:
            res.messages.append(
                "R/W ohne Min/Max – nur lesbar übernommen (Schreiben im Profil freischalten)"
            )
        if access_text in _WRITE_ONLY:
            if point.get("access") == "rw":
                point["access"] = "w"
                res.messages.append("nur schreibbar – wird nicht abgefragt, kein Rücklesen")
            else:
                res.messages.append(
                    "Laut Liste nur schreibbar: das Gerät beantwortet Abfragen dazu "
                    "vermutlich nicht – Punkt löschen oder mit Grenzen als 'w' eintragen"
                )

    base_id = slugify(name)
    pid, n = base_id, 2
    while pid in used_ids:
        pid = f"{base_id}_{n}"
        n += 1
    point["id"] = pid

    try:
        validated = Point.model_validate(point)
    except ValidationError as err:
        res.status = "fehler"
        res.messages.append(format_validation_error(err).strip().lstrip("- "))
        return res
    if isinstance(validated.address, int) and validated.address < settings.address_base:
        res.status = "fehler"
        res.messages.append(f"Adresse kleiner als Zählbeginn {settings.address_base}")
        return res
    used_ids.add(pid)
    res.point = point
    if res.messages:
        res.status = "hinweis"
    return res


def build_profile(rows: list[list[str]], settings: ImportSettings) -> ImportResult:
    """Convert the data rows below the header into a validated profile."""
    if settings.mapping.get("address") is None:
        return ImportResult([], None, ["Spalte für die Adresse zuordnen"])
    results: list[RowResult] = []
    points: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for idx in range(settings.header_row + 1, len(rows)):
        try:
            res = _row_to_point(rows[idx], settings, used_ids)
        except LookupError:
            continue
        res.row = idx + 1
        results.append(res)
        if res.point is not None:
            points.append(res.point)
    errors: list[str] = []
    profile: dict[str, Any] | None = None
    if not points:
        errors.append("Keine gültige Zeile gefunden – Spaltenzuordnung und Kopfzeile prüfen")
    else:
        profile = {
            "id": settings.profile_id,
            "manufacturer": settings.manufacturer,
            "model": settings.model,
            "version": 1,
            "defaults": {
                "port": settings.port,
                "unit_id": settings.unit_id,
                "address_base": settings.address_base,
                "byte_order": settings.byte_order,
                "word_order": settings.word_order,
            },
            "points": points,
        }
        if _only_fc16(rows, settings):
            profile["defaults"]["write_function"] = "fc16"
        try:
            Profile.model_validate(profile)
        except ValidationError as err:
            errors.append("Profil ungültig:\n" + format_validation_error(err))
            profile = None
    return ImportResult(results, profile, errors)


def profile_yaml(profile: dict[str, Any], source: str) -> str:
    header = (
        f"# Importiert aus „{source}“ am {date.today().isoformat()}.\n"
        "# Adressen, Datentypen und Faktoren bitte gegen die Herstellerdoku prüfen,\n"
        "# zuerst nur lesend betreiben. Schreibbare Punkte nur mit Min/Max.\n"
    )
    body = yaml.safe_dump({"profile": profile}, allow_unicode=True, sort_keys=False, width=100)
    return header + body


def save_profile(
    profile: dict[str, Any], source: str, profile_dir: Path, overwrite: bool = False
) -> Path:
    """Write the profile to profile_dir/<id>.yaml (id is a validated slug)."""
    Profile.model_validate(profile)
    profile_dir.mkdir(parents=True, exist_ok=True)
    target = profile_dir / f"{profile['id']}.yaml"
    if target.exists() and not overwrite:
        raise ImportProblem(f"Profil {profile['id']!r} existiert bereits")
    target.write_text(profile_yaml(profile, source), encoding="utf-8", newline="\n")
    return target
