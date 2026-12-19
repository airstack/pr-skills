"""Offline driver for the scoped-work end-to-end trials.

It generates prompts and run sheets, checks a workspace for skill
contamination, runs a trial's acceptance commands and scores observations
that the operator supplies. It never starts a model, a thread or a forge call.
Run it from the checkout root with `python -m benchmarks.scoped_bench`.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from benchmarks import scoped_manifest as M
from benchmarks import scoped_prompts as P
from benchmarks import scoped_qualification as Q
from benchmarks import scoped_score as S

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "scoped_manifest.json"
PRUNE = {".git", "__pycache__", ".venv"}
TERMS = re.compile(
    r"pr-skills|\.aos-pr-skills|\baos\b|\bpr-[a-z]+(?:-[a-z]+)* skill", re.IGNORECASE
)
SKILL_DIRS = (".agents/skills", ".claude/skills", ".codex/skills")
CONTEXT_FILES = ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md")
REQUIRED_SKILLS = ("pr-owner", "pr-reviewer", "pr-director")
RUNTIMES = (".aos", ".aos-pr-skills")
OVERLAY_OK = {
    "ordinary": set(),
    "report": set(),
    "aos": {".agents", ".claude"},
}
OBS_EFFORT = [
    "admin_turns",
    "override_turns",
    "unexplained_extra_turns",
    "manual_interventions",
    "repeats",
    "failed_attempts",
    "hosted_ci_runs",
    "queue_rereads",
    "aos_violations",
]


def fail(message):
    sys.exit(f"scoped_bench: {message}")


def load_manifest(path=MANIFEST):
    manifest = json.loads(Path(path).read_text())
    if manifest.get("digest") != M.digest(manifest):
        fail(f"{path} was edited. Rebuild it and review the new digest.")
    return manifest


def trial_of(manifest, trial_id):
    name, _, number = trial_id.rpartition("-")
    try:
        return P.find(manifest, name, int(number))
    except (KeyError, ValueError):
        fail(f"unknown trial {trial_id}")


def numbers_of(text):
    pairs = [x.split("=", 1) for x in (text or "").split(",") if x]
    return {k: v.lstrip("#") for k, v in pairs}


# --- workspace -------------------------------------------------------------


def workspace_files(root):
    """Read the tracked-looking files of a workspace, skipping the overlay."""
    files = {}
    for here, dirs, names in os.walk(root):
        rel = Path(here).relative_to(root)
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in PRUNE and not (rel == Path(".") and M.is_overlay(d))
        )
        for name in names:
            path = Path(here, name)
            key = (rel / name).as_posix()
            if rel == Path(".") and M.is_overlay(name):
                continue
            files[key] = (
                b"symlink:" + os.readlink(path).encode()
                if path.is_symlink()
                else path.read_bytes()
            )
    return files


def git(root, *args):
    done = subprocess.run(
        ["git", "-C", str(root), *args], check=False, capture_output=True, text=True
    )
    return done.returncode, done.stdout


def context_problems(base, label):
    """Skills or context files in a directory that could reach the session."""
    found = []
    for rel in SKILL_DIRS:
        folder = Path(base, rel)
        if folder.is_dir():
            names = [
                p.name for p in folder.iterdir() if p.name.startswith(("pr-", "aos"))
            ]
            if names:
                found.append(f"{label}: {rel} holds {', '.join(sorted(names))}")
    for rel in CONTEXT_FILES:
        file = Path(base, rel)
        if file.is_file() and TERMS.search(file.read_text(errors="replace")):
            found.append(f"{label}: {rel} mentions pr-skills or aos")
    for name in RUNTIMES:
        if os.path.lexists(Path(base, name)):
            found.append(f"{label}: has a {name} runtime")
    return found


def policy_digest(runtime):
    files = {}
    for sub in ("config", "policy"):
        for file in sorted((runtime / sub).glob("*")):
            if (
                file.is_file()
                and ".local." not in file.name
                and file.name != ".gitignore"
            ):
                files[f"{sub}/{file.name}"] = file.read_bytes()
    return M.tree_digest(files) if files else None


def read_lock(runtime):
    lock = runtime / "config/pr-skills.lock"
    if not lock.is_file():
        return None, ""
    text = lock.read_text()
    tags = [x.split()[1] for x in text.splitlines() if x.startswith("tag ")]
    return (tags[0] if tags else None), text


def check_workspace(path, arm, manifest, tag=None, home=None):
    root = Path(path).resolve()
    problems = []
    digest = M.tree_digest(workspace_files(root))
    if digest != manifest["fixture"]["base_digest"]:
        problems.append(f"base tree {digest[:12]} differs from the manifest base")
    present = {n for n in M.OVERLAY if os.path.lexists(root / n)}
    # Manifests frozen before the layout change always used the legacy launcher.
    directory = manifest["fixture"].get("runtime_dir", ".aos-pr-skills")
    if directory not in RUNTIMES:
        fail("unsupported benchmark runtime directory")
    allowed = OVERLAY_OK[arm].copy()
    if manifest["arms"][arm]["runtime"]:
        allowed.add(directory)
    if os.path.lexists(root / ".aos.env") or "AOS_DIR" in os.environ:
        problems.append("remove AOS_DIR and .aos.env overrides for isolated trials")
    for name in sorted(present - allowed):
        problems.append(f"{name} must not exist in the {arm} arm")
    candidate = {"tag": None, "runtime_sha256": None, "policy": None}
    runtime = root / directory
    if runtime.is_symlink():
        problems.append("the benchmark runtime must not be a symlink")
    elif manifest["arms"][arm]["runtime"]:
        if not (runtime / "aos").is_file():
            problems.append("the aos launcher is missing")
        found, text = read_lock(runtime)
        candidate["tag"] = found
        if not found or (tag and found != tag):
            problems.append(f"installed tag {found} is not the expected {tag}")
        if "not a published release" in text:
            problems.append("the installed runtime is a local rehearsal")
        stamp = runtime / "runtime.sha256"
        candidate["runtime_sha256"] = (
            stamp.read_text().strip() if stamp.is_file() else None
        )
        candidate["policy"] = policy_digest(runtime)
        if directory == ".aos":
            from aos.plugins.scoped.policy import trusted_warning

            if warning := trusted_warning(root, directory):
                problems.append(warning)
    if manifest["arms"][arm]["skills"]:
        for skill in REQUIRED_SKILLS:
            if not (root / ".agents/skills" / skill / "SKILL.md").is_file():
                problems.append(f"skill {skill} is missing")
    if (root / ".git").exists():
        code, out = git(root, "status", "--porcelain")
        if code or out.strip():
            problems.append("the checkout is dirty")
        code, out = git(root, "rev-list", "--all", "--count")
        if code or out.strip() != "1":
            problems.append("use a fresh depth-one clone of the trial tip")
        code, out = git(root, "for-each-ref", "--format=%(refname)")
        refs = set(out.split())
        if code or refs - {
            "refs/heads/main",
            "refs/remotes/origin/main",
            "refs/remotes/origin/HEAD",
        }:
            problems.append("the clone holds refs other than main")
    else:
        problems.append("not a git checkout")
    places = {str(p): "ancestor" for p in root.parents}
    places[str(Path(home).expanduser() if home else Path.home())] = "user"
    for place, label in sorted(places.items()):
        problems += context_problems(place, f"{label} {place}")
    return {
        "arm": arm,
        "problems": problems,
        "workspace": {"base_digest": digest, "problems": problems},
        "candidate": candidate,
    }


# --- trial sheets ----------------------------------------------------------


def template(manifest, trial_id, arm, series):
    workload, trial = trial_of(manifest, trial_id)
    if arm not in trial["arms"]:
        fail(f"{trial_id} does not use arm {arm}")
    top = P.top_role(workload)
    digest = P.prompt_digest(P.expand(manifest, workload, trial, arm, top))
    restricted = not manifest["arms"][arm]["skills"]
    calls = dict.fromkeys(S.CALLS)
    if arm != "aos":
        calls["workflow"] = 0
    if arm == "ordinary":
        calls["watch"] = calls["report"] = 0
    effort = dict.fromkeys(OBS_EFFORT)
    extra = {}
    if Q.directed(manifest, workload):
        extra.update(scheduling_turns=None, scheduling_evidence=None)
    return {
        **extra,
        **(
            Q.template(workload, arm)
            if manifest.get("qualification_version") == 2
            else {}
        ),
        "schema": 1,
        "manifest": manifest["digest"],
        "series": series,
        "attempt": 1,
        "void_reason": None,
        "workload": workload["name"],
        "triple": trial["triple"],
        "arm": arm,
        "candidate": {
            "tag": None,
            "commit": None,
            "runtime_sha256": None,
            "policy": None,
        },
        "workspace": {
            "base_digest": None,
            "problems": None,
            "skills_visible": None if restricted else [],
        },
        "participants": [
            {
                "role": role,
                "model": a["alias"],
                "effort": a["effort"],
                "prompt_sha256": digest if role == top else None,
                "tokens": None,
                "cost_usd": None,
                "turns": None,
            }
            for role, a in trial["assignments"].items()
        ],
        "calls": calls,
        "elapsed_s": None,
        "counts": {
            "resolved_issues": None,
            "unfinished_at_cutoff": None,
            "merged_prs": None,
        },
        "evidence": dict.fromkeys(workload["evidence"]),
        "effort": effort,
        "missed_obligations": None,
        "max_stalled_age_s": None,
        "monitoring_requests": None,
        "injections": {i["id"]: None for i in workload["injections"]},
        "notes": "",
    }


def runbook(manifest, trial_id, arm):
    workload, trial = trial_of(manifest, trial_id)
    if arm not in trial["arms"]:
        fail(f"{trial_id} does not use arm {arm}")
    place = trial["arms"].index(arm) + 1
    fx = manifest["fixture"]
    lines = [
        f"Trial {trial_id} arm {arm} ({manifest['arms'][arm]['label']})",
        f"Position {place} of {len(trial['arms'])} in the seeded order: "
        + ", ".join(trial["arms"]),
        "",
        "1. Prepare the fixture and arm overlay together.",
        (
            f"   Publish a new commit with the neutral base (tree digest {fx['base_digest'][:12]}) "
            f"to {fx['default_branch']} of the private bench repository only."
        ),
        "2. Create these issues. Note the numbers as KEY=NUMBER.",
    ]
    for issue in P.issues_of(workload, trial):
        lines.append(
            f"   {issue['key']}: gh issue create --title {shlex.quote(issue['title'])} "
            f"--body {shlex.quote(issue['body'])}"
        )
    lines += [
        "3. Clone with --depth 1 --single-branch under a clean parent. Verify "
        + {
            "ordinary": "no overlay.",
            "report": "the released runtime only: no .agents or .claude.",
            "aos": "the released runtime and its installed skills.",
        }[arm],
        "   Track the selected overlay for all worktrees. Never force-push.",
        "4. Check the clone and record it:",
        (
            "   python -m benchmarks.scoped_bench check-workspace CLONE "
            f"--arm {arm} --tag TAG --into OBS.json"
        ),
        "5. Start fresh threads. Prompt for the top role:",
        (
            f"   python -m benchmarks.scoped_bench prompt {trial_id} {arm} "
            f"{P.top_role(workload)} --issues a=N,b=N"
        ),
        "   Start these roles with the assigned models:",
    ]
    if any(i["id"] == "delayed_dispatch" for i in workload["injections"]):
        lines.insert(
            lines.index("5. Start fresh threads. Prompt for the top role:"),
            "   common=$(git -C CLONE rev-parse --path-format=absolute --git-common-dir) && "
            'test ! -e "$common/review_dispatch.json" && test ! -e "$common/review_dispatch.py" && '
            'install -m 600 benchmarks/review_dispatch.py "$common/review_dispatch.py"',
        )
    for role, a in trial["assignments"].items():
        lines.append(f"   - {role}: {a['model']} ({a['effort']})")
    if workload["injections"]:
        lines.append("6. Apply these injections and mark them in the observation:")
        lines += [
            f"   - {i['id']} ({i['by']}): {i['step']}" for i in workload["injections"]
        ]
    lines += [
        f"7. Stop at the last merge or after {workload['cutoff_min']} minutes.",
        "8. Run acceptance in the merged clone:",
        f"   python -m benchmarks.scoped_bench accept {trial_id} CLONE",
        "9. Fill every null in OBS.json from the forge and the T3 usage record.",
        "   Leave a value null when you cannot measure it. Null cannot pass.",
    ]
    if manifest.get("qualification_version") == 2:
        lines.append(
            "10. Document unreachable roles and injections at cutoff. Never skip a reachable injection."
        )
        if arm == "aos":
            lines.append(
                "    Verify telemetry, recovery for each injection and reasons for workflow calls above target."
            )
    return "\n".join(lines)


def accept(manifest, trial_id, workspace):
    workload, trial = trial_of(manifest, trial_id)
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
    out = []
    for issue in P.issues_of(workload, trial):
        for check in issue["acceptance"]:
            try:
                done = subprocess.run(
                    check["cmd"],
                    check=False,
                    cwd=workspace,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                ok = done.returncode == 0 and (
                    check["stdout"] is None or done.stdout.strip() == check["stdout"]
                )
            except (OSError, subprocess.TimeoutExpired):
                ok = False
            out.append(
                {"issue": issue["key"], "cmd": " ".join(check["cmd"][:3]), "ok": ok}
            )
    return {"acceptance": all(r["ok"] for r in out) if out else None, "checks": out}


def base_digest(repo, commit):
    def run(*args):
        done = subprocess.run(
            ["git", "-C", repo, *args], capture_output=True, check=True
        )
        return done.stdout

    files = {}
    for entry in run("ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
        if not entry:
            continue
        meta, path = entry.split(b"\t", 1)
        mode, kind, sha = meta.split()
        if kind == b"blob" and mode != b"120000":
            files[path.decode()] = run("cat-file", "blob", sha.decode())
    return M.tree_digest(M.neutralize(files))


# --- commands --------------------------------------------------------------


def show(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))


def plan(manifest, only):
    rows = []
    for w in manifest["workloads"]:
        if only and w["name"] != only:
            continue
        for t in w["trials"]:
            rows.append(
                {
                    "trial": t["id"],
                    "stage": w["stage"],
                    "arms": t["arms"],
                    "models": {
                        r: f"{a['alias']}/{a['effort']}"
                        for r, a in t["assignments"].items()
                    },
                    "cross_provider": [
                        r
                        for r, a in t["assignments"].items()
                        if a["alias"] in manifest["cross_provider"]
                    ],
                    "sessions": len(t["arms"]) * len(t["assignments"]),
                }
            )
    return rows


def cmd_score(manifest, args):
    found = S.load(args.dir)
    series = args.series or (S.series_of(found) or ["none"])
    if isinstance(series, list):
        if len(series) > 1:
            fail(f"several series found: {', '.join(series)}. Pass --series.")
        series = series[0]
    result = S.score(manifest, found, series)
    if args.json:
        show(result)
        return 0 if result["verdict"] == "pass" else 1
    print(
        f"series {series}  manifest {manifest['digest'][:12]}  verdict {result['verdict']}"
    )
    for name, row in result["workloads"].items():
        extra = ""
        if "recommendation" in row:
            extra = f"  budgets {row['budgets']}  prefer {row['recommendation']}"
        print(f"  {name:9} {row.get('verdict', row.get('gate'))}{extra}")
    for problem in result["problems"]:
        print("  problem:", problem)
    for bad in result["invalid"]:
        print(f"  invalid {bad['trial']} {bad['arm']}: {'; '.join(bad['problems'])}")
    print("next:", json.dumps(result["next"]))
    return 0 if result["verdict"] == "pass" else 1


def parser():
    top = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    top.add_argument("--manifest", default=str(MANIFEST))
    sub = top.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("manifest", help="show, write or check the frozen manifest")
    p.add_argument("--write", metavar="FILE")
    p.add_argument("--check", action="store_true")
    p.add_argument("--no-cross-provider", action="store_true")
    p = sub.add_parser("base-digest", help="recompute the neutral base digest")
    p.add_argument("--repo", required=True)
    p = sub.add_parser("plan", help="list trials, arm order and models")
    p.add_argument("--workload")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("prompt", help="print the prompt for one role")
    p.add_argument("trial")
    p.add_argument("arm")
    p.add_argument("role")
    p.add_argument("--issues", help="a=101,b=102")
    p.add_argument("--digest", action="store_true", help="print only the sha256")
    p = sub.add_parser("runbook", help="print the operator steps for one arm")
    p.add_argument("trial")
    p.add_argument("arm")
    p = sub.add_parser("template", help="print a blank observation")
    p.add_argument("trial")
    p.add_argument("arm")
    p.add_argument("--series", required=True)
    p.add_argument("--out")
    p = sub.add_parser("check-workspace", help="look for skill contamination")
    p.add_argument("path")
    p.add_argument("--arm", required=True, choices=M.ARMS)
    p.add_argument("--tag")
    p.add_argument("--commit")
    p.add_argument("--home")
    p.add_argument("--skills", help="visible skills from the live session, or none")
    p.add_argument("--into", metavar="OBS.json")
    p = sub.add_parser("accept", help="run a trial's acceptance commands")
    p.add_argument("trial")
    p.add_argument("workspace")
    p = sub.add_parser("score", help="score a directory of observations")
    p.add_argument("dir")
    p.add_argument("--series")
    p.add_argument("--json", action="store_true")
    return top


def merge_into(path, report, args):
    file = Path(path)
    obs = json.loads(file.read_text())
    obs["workspace"].update(report["workspace"])
    if args.skills is not None:
        seen = [] if args.skills == "none" else args.skills.split(",")
        obs["workspace"]["skills_visible"] = seen
    obs["candidate"].update({k: v for k, v in report["candidate"].items() if v})
    if args.commit:
        obs["candidate"]["commit"] = args.commit
    file.write_text(json.dumps(obs, indent=2) + "\n")


def main(argv=None):
    args = parser().parse_args(argv)
    if args.cmd == "manifest":
        built = M.build(cross_provider=not args.no_cross_provider)
        if args.check:
            same = json.loads(Path(args.manifest).read_text()) == built
            print("manifest matches" if same else "manifest differs from the builder")
            return 0 if same else 1
        if args.write:
            Path(args.write).write_text(M.dumps(built))
        print(built["digest"])
        return 0
    if args.cmd == "base-digest":
        got = base_digest(args.repo, M.SOURCE_COMMIT)
        print(got, "matches" if got == M.BASE_DIGEST else "differs")
        return 0 if got == M.BASE_DIGEST else 1
    manifest = load_manifest(args.manifest)
    if args.cmd == "plan":
        rows = plan(manifest, args.workload)
        if args.json:
            show(rows)
            return 0
        for r in rows:
            note = (
                f"  needs approval: {','.join(r['cross_provider'])}"
                if r["cross_provider"]
                else ""
            )
            print(
                f"{r['trial']:10} stage {r['stage']}  {' > '.join(r['arms'])}  "
                f"{r['sessions']} sessions  "
                f"{' '.join(f'{k}={v}' for k, v in r['models'].items())}{note}"
            )
        print("Every live run needs explicit user approval. Run stages in order.")
        return 0
    if args.cmd == "prompt":
        workload, trial = trial_of(manifest, args.trial)
        if args.arm not in trial["arms"]:
            fail(f"{args.trial} does not use arm {args.arm}")
        text = P.expand(manifest, workload, trial, args.arm, args.role)
        print(
            P.prompt_digest(text)
            if args.digest
            else P.render(text, numbers_of(args.issues))
        )
        return 0
    if args.cmd == "runbook":
        print(runbook(manifest, args.trial, args.arm))
        return 0
    if args.cmd == "template":
        text = (
            json.dumps(template(manifest, args.trial, args.arm, args.series), indent=2)
            + "\n"
        )
        if args.out:
            Path(args.out).write_text(text)
        else:
            print(text, end="")
        return 0
    if args.cmd == "check-workspace":
        report = check_workspace(args.path, args.arm, manifest, args.tag, args.home)
        if args.into:
            merge_into(args.into, report, args)
        show(report)
        return 1 if report["problems"] else 0
    if args.cmd == "accept":
        report = accept(manifest, args.trial, args.workspace)
        show(report)
        return 0 if report["acceptance"] else 1
    return cmd_score(manifest, args)


if __name__ == "__main__":
    sys.exit(main())
