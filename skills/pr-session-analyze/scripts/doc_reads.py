#!/usr/bin/env python3
"""doc_reads.py — do seats read a cited doc whole, or only the cited section?

  doc_reads.py <digest.json> [--repo .] [--top 25]

Every Read or Bash call in the digest's sessions and subagents that names a skill file or a
repo doc the skills cite counts as one of (a repo doc is the path each `AOS_DOC_*` key of the
`--repo` checkout's config names, or its default, as the skills render it: #87):
whole (Read with no offset/limit, `cat`), section (Read with offset/limit, `sed -n` by
pattern or line range, head/tail), grep (grep, wc, ls), or copy (`cat` into a file, which
puts nothing in context). A whole read is "own" when the file is the seat's own skill or
the pr-protocol SKILL.md or the runbook every seat reads whole; any other whole read is
"cross": a seat that followed a cite and read the whole file. A seat whose section reads
of one file add up to COVER (80%) of the file's size read it whole in slices: those count
as whole too (the `chunked` column).

A file with many cross reads and many lines is the one to split: move the cited part to
its own reference file and cite that. Tokens are chars/4 of the tool result.

"Required reads" (#75): for each fleet role and model, how many seats read every file
its built-in required reads name in pr-protocol, and its runbook, whole or in slices. A low share
means seats act without the shared rules. "by the command" counts seats whose
`aos-read-protocol.py` run printed the reads (`READ|done|`): since #145 the command prints the
text, so a run is a read.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pr-protocol" / "scripts"))
import aos_env  # noqa: E402
import aos_protocol  # noqa: E402
import aos_tokens  # noqa: E402

SKILL_DOC = re.compile(r"((?:\.agents|\.claude)/skills/[A-Za-z0-9_./-]+\.md)")
_DOCS: tuple[str, ...] | None = None  # the repo docs of the --repo checkout; main sets it
COVER = 0.8
PROTOCOL_DIR = ".agents/skills/pr-protocol/"
READ_CMD = "aos-read-protocol.py"
READ_RUN = re.compile(r"(?:aos-read-protocol\.py|\baos['\"]?\s+protocol)['\"]?\s+['\"]?(pr-[a-z-]+)")
READ_DONE = re.compile(r"READ\|done\|files=\d+")  # the source text has `files={...}`: a `cat` of it does not match
# A subagent carries its parent's role unless it loaded its own skill: only this one is a role of its own.
SUB_ROLES = {"sub:pr-review-subagent", "sub:pr-reviewer"}
EVERY_SEAT = (".agents/skills/pr-protocol/SKILL.md",)
# The runbook aos-read-protocol.py writes under the fleet dir: `runtime/<harness>[-t3]-<role>-<hash8>.md` (#89).
RUNBOOK = re.compile(r"/runtime/[a-z]+(?:-t3)?-(pr-[a-z-]+)-[0-9a-f]{8}\.md")


def repo_docs(repo: str | Path) -> tuple[str, ...]:
    """The repo docs the skills cite, as the checkout `repo` maps them: one path per `AOS_DOC_*` key (#87)."""
    cfg = aos_env.config(Path(repo))
    return tuple(sorted({aos_tokens.split(aos_env.doc(Path(repo), k, cfg))[0] for k in aos_tokens.KEYS}))


def docs_in(text: str, docs: tuple[str, ...] | None = None) -> set[str]:
    global _DOCS
    if docs is None:
        if _DOCS is None:
            _DOCS = repo_docs(".")
        docs = _DOCS
    text = text or ""
    out = {f"runbook:{m}" for m in RUNBOOK.findall(text)}
    for m in SKILL_DOC.findall(text):
        m = re.sub(r"^.*?((?:\.agents|\.claude)/skills/)", r"\1", m)
        out.add(m.replace(".claude/skills/", ".agents/skills/"))
    for d in docs:
        if re.search(rf"(?:^|[\s'\"=(/]){re.escape(d)}(?![\w./-])", text):
            out.add(d)
    return out


def read_kind(tool: str, inp: dict, doc: str) -> str:
    if tool == "Read":
        return "section" if ("offset" in inp or "limit" in inp) else "whole"
    name = f"-{doc[len('runbook:') :]}-" if doc.startswith("runbook:") else doc.rsplit("/", 1)[-1]
    parts = [p for p in re.split(r"&&|;|\|\||\n", inp.get("command") or "") if name in p]
    t = " ".join(parts)
    if re.search(r"\bcat\b[^|]*>\s*\S", t):
        return "copy"
    if re.search(r"\b(head|tail) -", t) or re.search(r"\b(sed|awk) -n ['\"]?(/|\d+,\d+p)", t):
        return "section"
    if re.search(r"\b(grep|rg|wc|ls)\b", t):
        return "grep"
    if re.search(r"\bcat\b", t):
        return "whole"
    return "other"


def chunked_whole(section_tokens: int, file_tokens: int) -> bool:
    return file_tokens > 0 and section_tokens >= COVER * file_tokens


def is_own(role: str, doc: str) -> bool:
    return doc in EVERY_SEAT or doc.startswith("runbook:") or f"/skills/{role.removeprefix('sub:')}/" in doc


def top_model(rec: dict) -> str:
    models = rec.get("models") or {}
    return max(models, key=models.get).removeprefix("claude-") if models else "?"


def scan(digest: dict, file_tokens=lambda doc: 0, seat_reads: list | None = None) -> dict:
    """Read stats per doc. With `seat_reads`, also append (role, model, docs read whole, roles READ_CMD listed)."""
    stats: dict = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    seats = []
    for s in digest["sessions"]:
        seats.append((s["path"], s["role"], top_model(s)))
        seats += [(a["path"], "sub:" + a["role"], top_model(a)) for a in s.get("subagents") or []]
    for path, role, model in seats:
        if not os.path.exists(path):
            continue
        calls, sliced, whole, listed, cmd_calls = {}, defaultdict(int), set(), set(), {}
        with open(path) as fh:
            for line in fh:
                if '"tool_use"' not in line and '"tool_result"' not in line:
                    continue
                try:
                    content = (json.loads(line).get("message") or {}).get("content")
                except ValueError:
                    continue
                for b in content if isinstance(content, list) else []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use" and b.get("name") in ("Read", "Bash"):
                        inp = b.get("input") or {}
                        run = READ_RUN.search(inp.get("command") or "") if b["name"] == "Bash" else None
                        if run:
                            cmd_calls[b["id"]] = run.group(1)
                        hits = docs_in(inp.get("file_path", "") if b["name"] == "Read" else inp.get("command", ""))
                        if hits:
                            calls[b["id"]] = (b["name"], inp, hits)
                    elif b.get("type") == "tool_result" and b.get("tool_use_id") in cmd_calls:
                        if READ_DONE.search(json.dumps(b.get("content"))):
                            listed.add(cmd_calls[b["tool_use_id"]])
                    if b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                        tool, inp, hits = calls.pop(b["tool_use_id"])
                        c = b.get("content")
                        tok = (
                            len(
                                c
                                if isinstance(c, str)
                                else "".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
                            )
                            // 4
                            // len(hits)
                        )
                        for doc in hits:
                            k = read_kind(tool, inp, doc)
                            if k == "whole":
                                whole.add(doc)
                                k = "own" if is_own(role, doc) else "cross"
                            elif k == "section":
                                sliced[doc] += tok
                            stats[doc][k][0] += 1
                            stats[doc][k][1] += tok
        for doc, tok in sliced.items():
            if chunked_whole(tok, file_tokens(doc)):
                whole.add(doc)
                stats[doc]["chunked"][0] += 1
                stats[doc]["chunked"][1] += tok
        if seat_reads is not None:
            seat_reads.append((role, model, whole, listed))
    return stats


def required(role: str, protocol: Path | None = None) -> list[str] | None:
    """The pr-protocol files in a role's built-in required reads (#145), relative to pr-protocol; None when it is not a
    fleet role. A section entry counts as its file."""
    import aos_models

    role = {"pr-review-subagent": "pr-reviewer", "pr-review-owner": "pr-owner"}.get(role, role)
    if not aos_protocol.is_role(role, protocol or aos_protocol.PROTOCOL):
        return None
    prefix = ".agents/skills/pr-protocol/"
    files: list[str] = []
    for e in aos_models.builtin_reads(aos_models.reads_key(role)):
        f = e.split("#", 1)[0]
        if f.startswith(prefix) and f[len(prefix) :] not in files:
            files.append(f[len(prefix) :])
    return files


def required_rows(seat_reads: list, protocol: Path | None = None) -> list[list]:
    """[role, model, seats, read all, protocol SKILL.md, runbook, role refs, by READ_CMD] per fleet role and model."""
    groups: dict = defaultdict(lambda: [0] * 6)
    for role, model, whole, listed in seat_reads:
        if role.startswith("sub:") and role not in SUB_ROLES:
            continue
        files = required(role.removeprefix("sub:"), protocol)
        if files is None:
            continue
        runbook = "runbook:" + role.removeprefix("sub:")
        need = [PROTOCOL_DIR + f for f in files] + [runbook]
        have = {d for d in need if d in whole}
        g = groups[(role, model)]
        g[0] += 1
        g[1] += have == set(need)
        g[2] += need[0] in have
        g[3] += runbook in have
        refs = set(need[1:-1])
        g[4] = g[4] + (refs <= have) if refs else "-"  # a role with no refs of its own
        # a run for another role counts when it listed every file this role needs
        g[5] += any(set(files) <= set(required(r, protocol) or []) for r in listed)
    return [[r, m, *g] for (r, m), g in sorted(groups.items())]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("digest")
    p.add_argument("--repo", default=".")
    p.add_argument("--top", type=int, default=25)
    a = p.parse_args(argv)
    global _DOCS
    _DOCS = repo_docs(a.repo)

    def file_tokens(doc):
        try:
            return os.path.getsize(os.path.join(a.repo, doc)) // 4
        except OSError:
            return 0

    seat_reads: list = []
    with open(a.digest) as f:
        stats = scan(json.load(f), file_tokens, seat_reads)

    def lines(doc):
        try:
            with open(os.path.join(a.repo, doc)) as fh:
                return sum(1 for _ in fh)
        except OSError:
            return 0

    total = {k: sum(v[k][1] for v in stats.values()) for k in ("own", "cross", "section", "chunked")}
    print(
        f"Whole reads of a seat's own files: {total['own'] / 1e6:.2f}M tokens; cross whole reads (a cite "
        f"followed by a whole read): {total['cross'] / 1e6:.2f}M; section reads: {total['section'] / 1e6:.2f}M, "
        f"of which whole files read in slices: {total['chunked'] / 1e6:.2f}M"
    )
    print("\n| doc | lines | cross whole | cross tokens | own whole | section | chunked | grep |")
    print("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for doc, v in sorted(stats.items(), key=lambda kv: -kv[1]["cross"][1])[: a.top]:
        print(
            f"| {doc} | {lines(doc)} | {v['cross'][0]} | {v['cross'][1] / 1e3:.0f}k | {v['own'][0]} | "
            f"{v['section'][0]} | {v['chunked'][0]} | {v['grep'][0]} |"
        )
    print("\n## Required reads (#75)\n")
    print("Seats that read each pr-protocol file of their built-in required reads, whole or in slices. \"by the "
          f"command\": seats whose `{READ_CMD}` run printed the reads (since #145 a run is a read).\n")  # fmt: skip
    print("| role | model | seats | read all | protocol SKILL.md | runbook | role refs | by the command |")
    print("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in required_rows(seat_reads):
        print("| " + " | ".join(str(x) for x in r) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
