"""The guide (help.html) is written out in German and English: both must stay in step."""

from html.parser import HTMLParser
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "modbridge" / "web" / "static"
PAGES = {"./", "scanner", "import", "explorer", "audit", "setup", "settings"}


class _Outline(HTMLParser):
    """Per language: the structure (tags, ids, link targets) without the texts."""

    def __init__(self) -> None:
        super().__init__()
        self.outline: dict[str, list[str]] = {}
        self._lang: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "article":
            self._lang = a["data-lang"]
            self.outline[self._lang] = []
        elif self._lang and tag in ("section", "h1", "h2", "h3", "table", "tr", "li", "p", "a"):
            self.outline[self._lang].append(f"{tag} {a.get('id') or a.get('href') or ''}".strip())

    def handle_endtag(self, tag: str) -> None:
        if tag == "article":
            self._lang = None


def _outline() -> dict[str, list[str]]:
    parser = _Outline()
    parser.feed((STATIC / "help.html").read_text(encoding="utf-8"))
    return parser.outline


def test_guide_has_the_same_structure_in_both_languages():
    outline = _outline()
    assert set(outline) == {"de", "en"}
    assert outline["de"] == outline["en"]
    assert sum(item.startswith("section ") for item in outline["de"]) >= 8


def test_guide_links_lead_somewhere():
    items = _outline()["de"]
    ids = {item.split(" ", 1)[1] for item in items if item.startswith("section ")}
    for item in items:
        if item.startswith("a "):
            href = item[2:]
            assert href[1:] in ids if href.startswith("#") else href in PAGES, href


def test_other_pages_link_to_existing_sections():
    ids = {item.split(" ", 1)[1] for item in _outline()["de"] if item.startswith("section ")}
    found = 0
    for file in STATIC.iterdir():
        if file.suffix in (".html", ".js") and file.name != "help.html":
            text = file.read_text(encoding="utf-8")
            for part in text.split('"help#')[1:]:
                assert part.split('"', 1)[0] in ids, file.name
                found += 1
    assert found >= 3
