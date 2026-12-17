"""Local Markdown only. A report can support a readiness check but grants no authority."""

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import msgspec

from aos.core.api import Name, Refused
from aos.core.local_config import primary, settings
from aos.core.registry import digest

from .markdown import parse, skeleton

KINDS = ("sessions", "analyze", "improve")


def role_name(value):
    try:
        return msgspec.convert("pr-" + value.removeprefix("pr-"), Name)
    except msgspec.ValidationError as exc:
        raise Refused("reports.invalid_role") from exc


def origin(workspace):
    """Verify the active execution before using its private route for matching."""
    who = workspace.receiver
    if not who:
        raise Refused("reports.bound_seat_required")
    with workspace.authority(readonly=True) as authority:
        status = authority.call("seat.status", {"seat": who.seat})
        if status.exit_code:
            raise Refused(status.code)
        run = msgspec.json.decode(
            authority.state.read("execution/" + who.execution)[1] or b"{}"
        )
        if not run.get("active") or run["seat"] != who.seat:
            raise Refused("reports.receiver_changed")
        fields = {
            "fleet": authority.state.fleet,
            "epoch": str(authority.state.epoch),
            "agent": who.seat,
            "execution": who.execution,
            "role": role_name(status.data["role"]),
            "lane": status.data["lane"] or "",
        }
        if run.get("started_ms"):
            fields["started"] = datetime.fromtimestamp(
                run["started_ms"] / 1000, UTC
            ).isoformat()
        if run.get("native"):
            fields["session_digest"] = digest(run["native"])
        if run["route"].startswith("t3:"):
            fields["thread_digest"] = digest(run["route"][3:])
        return fields


def match(fields, execution, session, thread):
    if execution:
        return fields.get("execution") == execution
    return any(
        value
        and (fields.get(key) == value or fields.get(key + "_digest") == digest(value))
        for key, value in (("session", session), ("thread", thread))
    )


def safe(path):
    if path.is_symlink() or path.resolve() != path:
        raise Refused("reports.linked_path")
    return path


@dataclass(frozen=True)
class Reports:
    root: Path
    required: frozenset
    repo: str

    def directory(self, kind=None, *, create=False):
        path = safe(self.root)
        if kind:
            if kind not in KINDS:
                raise Refused("reports.invalid_kind")
            path = safe(path / kind)
        if create:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path

    def new(self, fields, title):
        now = datetime.now(UTC)
        if len(title) > 240 or (title and not title.isprintable()):
            raise Refused("reports.invalid_title")
        lane = fields["lane"]
        suffix = "-".join(
            part for part in (fields["role"], lane, fields.get("execution")) if part
        )
        directory = safe(self.directory("sessions", create=True) / f"{now:%Y-%m-%d}")
        directory.mkdir(mode=0o700, exist_ok=True)
        path = directory / f"{now:%H%M%S%f}-{suffix}.md"
        meta = {
            "kind": "session",
            **fields,
            "title": title,
            "repo": self.repo,
            "usage": "unknown",
            "ended": now.isoformat(),
            "prs_opened": "",
            "prs_merged": "",
            "issues_filed": "",
        }
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600),
            "w",
            encoding="utf8",
        ) as out:
            out.write(skeleton(meta))
        return path

    def read(self, path):
        path = safe(path.absolute())
        if (
            not path.is_relative_to(self.root)
            or not path.is_file()
            or path.suffix != ".md"
        ):
            raise Refused("reports.invalid_path")
        with path.open("rb") as f:
            raw = f.read(1_048_577)
        if len(raw) > 1_048_576 or b"\0" in raw:
            raise Refused("reports.invalid_file")
        return parse(path, raw.decode())

    def load(self, kind="sessions", since=None, role=None):
        directory = self.directory(kind)
        if not directory.exists():
            return []
        if not directory.is_dir():
            raise Refused("reports.invalid_directory")
        rows = []
        for path in directory.rglob("*.md"):
            row = self.read(path)
            if (
                since
                and row.date < since
                or role
                and row.fields.get("role") != role_name(role)
            ):
                continue
            rows.append(row)
        return sorted(rows, key=lambda row: (row.date, row.path))


def local(workspace):
    home = primary(workspace.root.parent) if workspace.managed else workspace.root
    cfg = settings(home, home)
    if not workspace.managed:
        from aos.core.local_config import FIELD

        for filename in ("pr-skills.env", "pr-skills.local.env"):
            path = safe(home / "config" / filename)
            if path.is_file():
                cfg.update(FIELD.findall(path.read_text()))
    roles = frozenset(role_name(x) for x in cfg.get("AOS_SESSION_REPORTS", "").split())
    path = os.environ.get("AOS_REPORTS_DIR") or cfg.get("AOS_REPORTS_DIR")
    base = os.environ.get("AOS_DIR") or cfg.get("AOS_DIR") or workspace.root
    root = Path(path).expanduser() if path else Path(base).expanduser() / "reports"
    return Reports(home / root, roles, home.name)
