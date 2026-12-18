"""UI copy: card titles and section headings stay short, so the pages read like a product, not an essay."""
import re
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "ui"
CARD_TITLE = re.compile(r'card_title\(\s*"([^"]+)"')
SECTION = re.compile(r'itd-section">([^<{]+)<')
MAX_WORDS = 3


def _headings() -> list[tuple[str, str]]:
    found = []
    for path in sorted(UI.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        found += [(path.name, title) for pattern in (CARD_TITLE, SECTION) for title in pattern.findall(text)]
    return found


def test_card_titles_and_section_headings_are_three_words_at_most():
    headings = _headings()
    assert len(headings) > 20                                     # the scan really finds the app's headings
    too_long = [(file, title) for file, title in headings if len(title.split()) > MAX_WORDS]
    assert too_long == []
