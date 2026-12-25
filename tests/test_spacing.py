"""The dashboard's spacing keeps to the sizes named in index.css."""
import re
from pathlib import Path

SRC = Path(__file__).parent.parent / "frontend/src"
STEPS = {"0", "px", "1", "2", "3", "4", "6"}
TOKENS = {"[var(--clear-nav)]"}
EXCEPT = {("DeviceCard.jsx", "pt-3.5"), ("DeviceCard.jsx", "-mt-0.5")}
UTILITY = re.compile(r"(?<![\w-])-?(?:[pm][xytblrse]?|gap(?:-[xy])?|space-[xy])-(\[[^\]]+\]|\d[\d.]*|px)(?![\w.])")
RULE = re.compile(r"(?<![\w-])(?:padding|margin|gap|row-gap|column-gap)(?:-(?:top|right|bottom|left))?:\s*([^;}]+)")
RAW = re.compile(r"(?<![\w-])(?!0\b|1px\b)[\d.]+(?:px|rem|em)\b")


def test_pages_use_the_steps():
    odd = [f"{f.name}: {m[0]}" for f in SRC.rglob("*.jsx") for m in UTILITY.finditer(f.read_text())
           if m[1] not in STEPS | TOKENS and (f.name, m[0]) not in EXCEPT]
    assert not odd


def test_the_stylesheet_uses_the_tokens():
    odd = [m[0] for m in RULE.finditer((SRC / "index.css").read_text()) if RAW.search(m[1])]
    assert not odd


def test_no_spacing_is_set_inline():
    odd = [f"{f.name}: {m[0]}" for f in SRC.rglob("*.jsx")
           for m in re.finditer(r"(?:padding|margin|gap)\w*: ['\"]?\d[^,}]*", f.read_text())]
    assert not odd
