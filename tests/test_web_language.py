"""The English web UI: every text of the pages and scripts needs a dictionary entry.

The source texts are German; static/lang-en.js maps them to English. A text that is
missing there would simply stay German - these tests find such gaps.
"""

import ast
import json
import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "modbridge"
STATIC = SOURCE / "web" / "static"
TEXT_ATTRS = ("title", "placeholder", "aria-label")
# <article data-lang="…">: the guide (help.html) is written out in both languages
SKIPPED_TAGS = ("script", "style", "pre", "article")

# texts that are the same in both languages (names, units, technical terms)
NEUTRAL = {
    "modbridge",
    "Port",
    "Ports",
    "Host",
    "ID",
    "Name",
    "Unit-ID",
    "Unit-IDs",
    "Scanner",
    "Import",
    "Audit-Log",
    "Register-Explorer",
    "Explorer",
    "Modbus TCP",
    "Byte-Order",
    "Word-Order (32/64 Bit)",
    "Holding",
    "Input",
    "Coil",
    "Discrete Input",
    "Holding (FC03)",
    "Input (FC04)",
    "Coil (FC01)",
    "Discrete Input (FC02)",
    "big (AB)",
    "little (BA)",
    "big (ABCD)",
    "little (CDAB)",
    "Register",
    "Offset",
    "Watchdog",
    "Modbus-Proxy",
    "SunSpec",
    "Status",
    "Hex",
    "Bits",
    "ASCII",
    "Read-back",
    "Dry-Run",
    "optional",
    "normal",
    "online",
    "offline",
    "192.168.x.x",
    "192.168.1.0/24",
    "DE",
    "EN",
    "ABCD",
    "CDAB",
    "BADC",
    "DCBA",
    "uint16",
    "int16",
    "uint32",
    "int32",
    "float32",
    "uint64",
    "int64",
    "string",
    "bitfield",
    "bool",
    "fast",
    "slow",
    "devices.yaml",
    "devices:",
    "write_enabled: false",
}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def dictionary() -> dict[str, str]:
    text = (STATIC / "lang-en.js").read_text(encoding="utf-8")
    start, end = text.index("{", text.index("window.MB_EN =")), text.rindex("}")
    data = json.loads(text[start : end + 1])
    assert isinstance(data, dict)
    return data


def has_words(text: str) -> bool:
    """Something to translate: a word of at least two letters (not a number or sign)."""
    return bool(re.search(r"[A-Za-zÄÖÜäöüß]{2}", text))


class _Texts(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []
        self._skip = 0
        self._title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIPPED_TAGS:
            self._skip += 1
        self._title = tag == "title"
        if not self._skip:
            self.texts += [v for k, v in attrs if k in TEXT_ATTRS and v]

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_TAGS:
            self._skip -= 1
        self._title = False

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._title:
            data = data.removeprefix("modbridge – ")
        self.texts.append(data)


def html_texts() -> dict[str, str]:
    """Normalized text -> file it was found in."""
    found: dict[str, str] = {}
    for page in sorted(STATIC.glob("*.html")):
        parser = _Texts()
        parser.feed(page.read_text(encoding="utf-8"))
        for text in parser.texts:
            if has_words(text):
                found.setdefault(norm(text), page.name)
    return found


def _template_key(source: str, start: int) -> tuple[str, int]:
    """Key of the template literal that begins after the backtick at `start`."""
    parts, current, i, n = [], "", start, 0
    while source[i] != "`":
        if source.startswith("${", i):
            depth, i = 1, i + 2
            while depth:
                depth += {"{": 1, "}": -1}.get(source[i], 0)
                i += 1
            parts.append(current)
            current = ""
            n += 1
        elif source[i] == "\\":
            current += "\n" if source[i + 1] == "n" else source[i + 1]
            i += 2
        else:
            current += source[i]
            i += 1
    parts.append(current)
    key = parts[0] + "".join(f"{{{k}}}{part}" for k, part in enumerate(parts[1:]))
    return norm(key), n


def script_texts() -> dict[str, tuple[str, int]]:
    """Normalized key -> (file, number of values) for MB.T`...` and MB.t("...")."""
    found: dict[str, tuple[str, int]] = {}
    for script in sorted(STATIC.glob("*.js")):
        if script.name.startswith("lang-"):
            continue
        source = script.read_text(encoding="utf-8")
        for m in re.finditer(r"(?<![\w.$])(?:MB\.)?T`", source):
            key, values = _template_key(source, m.end())
            found.setdefault(key, (script.name, values))
        for m in re.finditer(r'MB\.t\("((?:[^"\\]|\\.)*)"\)', source):
            found.setdefault(norm(json.loads(f'"{m.group(1)}"')), (script.name, 0))
    return found


def test_dictionary_is_json_with_normalized_keys():
    data = dictionary()
    assert len(data) > 200
    for key, value in data.items():
        assert key == norm(key), key
        assert isinstance(value, str) and value.strip(), key


def test_every_page_text_has_an_english_text():
    data = dictionary()
    missing = {t: f for t, f in html_texts().items() if t not in data and t not in NEUTRAL}
    assert not missing, missing


def test_every_script_text_has_an_english_text():
    data = dictionary()
    texts = script_texts()
    assert len(texts) > 60
    missing = {t: f for t, (f, _) in texts.items() if t not in data}
    assert not missing, missing


def test_values_are_kept_in_the_english_text():
    """`{0}`, `{1}` … of the German text must all appear in the English one."""
    data = dictionary()
    for key, (file, values) in script_texts().items():
        wanted = {f"{{{i}}}" for i in range(values)}
        assert set(re.findall(r"\{\d+\}", data[key])) == wanted, (file, key)


# --- texts written by the server ----------------------------------------------------
# Error messages, hints and notes come from the Python code in German. The web UI looks
# them up in static/lang-en-server.js (MB.server in app.js).

# modules whose texts never reach the web UI (own programs, log only)
SERVER_SKIPPED_FILES = {"simulator.py", "addon.py", "diagnostics.py", "__init__.py"}
# texts that are no messages: comments written into files, names, log lines, programming errors
SERVER_SKIPPED_TEXTS = {
    "bitfields are expanded per bit",
    "unexpected node",
    "web ({0})",
    "Register {0}",
    "Punkt {0} gelöscht",
    "Punkt {0} hinzugefügt",
    "Punkt {0} geändert",
}


def server_dictionary() -> dict[str, str]:
    text = (STATIC / "lang-en-server.js").read_text(encoding="utf-8")
    start, end = text.index("{", text.index("window.MB_EN_SERVER =")), text.rindex("}")
    data = json.loads(text[start : end + 1])
    assert isinstance(data, dict)
    return data


def _text_of(node: ast.expr) -> str | None:
    """A text or f-string as dictionary key: every value becomes {0}, {1}, ..."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out, n = "", 0
        for part in node.values:
            if isinstance(part, ast.Constant):
                out += str(part.value)
            else:
                out += f"{{{n}}}"
                n += 1
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _text_of(node.left)  # "Ungültig:\n" + details: the fixed beginning
    return None


def _message_nodes(tree: ast.AST) -> Iterator[ast.expr]:
    """Where messages are made: raised, collected in a list, returned or stored."""
    for node in ast.walk(tree):
        name = getattr(getattr(node, "func", None), "id", "")
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            yield from node.exc.args
        elif isinstance(node, ast.Call) and (
            name == "HTTPException" or getattr(node.func, "attr", "") == "append"
        ):
            yield from node.args
        elif isinstance(node, ast.Call) and name == "JSONResponse":
            for arg in node.args:
                if isinstance(arg, ast.Dict):
                    yield from (v for v in arg.values if v is not None)
        elif isinstance(node, (ast.Return, ast.Assign)) and node.value is not None:
            yield node.value


def server_texts() -> dict[str, str]:
    """Normalized German message -> file it was found in."""
    found: dict[str, str] = {}
    for file in sorted(SOURCE.rglob("*.py")):
        if file.name in SERVER_SKIPPED_FILES:
            continue
        for node in _message_nodes(ast.parse(file.read_text(encoding="utf-8"))):
            for line in (_text_of(node) or "").split("\n"):  # the UI looks up line by line
                key = norm(line).rstrip(":").strip()
                if key.startswith("#") or key in SERVER_SKIPPED_TEXTS:
                    continue
                words = re.sub(r"\{\d+\}", "", key)
                if not re.search(r"[A-Za-zÄÖÜäöüß]{3}", words):
                    continue
                if " " not in key and not re.search(r"[ÄÖÜäöüß]", key):
                    continue  # a single plain word: an identifier, not a message
                found.setdefault(key, file.name)
    return found


def test_server_dictionary_is_json_with_normalized_keys():
    data = server_dictionary()
    assert len(data) > 150
    for key, value in data.items():
        assert key == norm(key), key
        assert isinstance(value, str) and value.strip(), key
        # every value of the German text appears in the English one
        assert set(re.findall(r"\{\d+\}", value)) == set(re.findall(r"\{\d+\}", key)), key


def test_every_server_message_has_an_english_text():
    data = server_dictionary()
    texts = server_texts()
    assert len(texts) > 150
    missing = {t: f for t, f in texts.items() if t not in data}
    assert not missing, missing


def test_pages_load_the_dictionary_first():
    for page in sorted(STATIC.glob("*.html")):
        text = page.read_text(encoding="utf-8")
        assert text.index("static/lang-en.js") < text.index("static/app.js"), page.name
        assert text.index("static/lang-en-server.js") < text.index("static/app.js"), page.name


if __name__ == "__main__":  # helper while writing the dictionary: list what is missing
    known = dictionary() if (STATIC / "lang-en.js").exists() else {}
    wanted = {**{t: (f, 0) for t, f in html_texts().items()}, **script_texts()}
    for text in wanted:
        if text not in known and text not in NEUTRAL:
            print(json.dumps(text, ensure_ascii=False))
