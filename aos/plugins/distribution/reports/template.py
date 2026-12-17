"""Source checkout fallback. Package builds embed this file's HTML in Python."""

from pathlib import Path

HTML = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
