"""The pages must work without asking another site for anything."""

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
# Whatever a browser loads by itself; plain links (<a href>) are fine
EXTERNAL = re.compile(r"""<(?:script|link|img|iframe|source|video|audio)\b[^>]*(?:src|href)=["'](?:https?:)?//|url\(\s*["']?(?:https?:)?//|@import""", re.I)


def test_pages_load_nothing_from_other_sites():
    files = [f for f in FRONTEND.iterdir() if f.suffix in (".html", ".css", ".js")]
    assert files
    assert [f.name for f in files if EXTERNAL.search(f.read_text())] == []


def test_every_font_in_the_stylesheet_is_bundled():
    fonts = re.findall(r"url\((fonts/[^)]+)\)", (FRONTEND / "styles.css").read_text())
    assert fonts and all((FRONTEND / f).is_file() for f in fonts)
