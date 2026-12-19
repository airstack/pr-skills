"""Source checkout only. Released runtimes embed both Markdown files here."""

from pathlib import Path

_BOARD = Path(__file__).parent / "templates" / "board"
DEFAULTS = {
    name: (_BOARD / f"{name}.md").read_text(encoding="utf-8")
    for name in ("issue", "decision")
}
