from pathlib import Path

from helpers import assert_balanced_html

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = REPO_ROOT / "examples" / "quote-buddy-analysis.html"


def test_example_report_is_balanced_html():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert "<html" in text
    assert_balanced_html(text)


def test_example_report_has_no_external_fonts_and_sections_inside_container():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert "fonts.googleapis.com" not in text
    assert 'rel="noopener noreferrer"' in text
    container = text.index('<div class="container">')
    footer = text.index("<footer>")
    region = text[container:footer]
    assert "投资人视角" in region
    assert "大厂视角" in region