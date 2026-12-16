#!/usr/bin/env python3
"""Installed as .aos-pr-skills/aos. Only resolve commands relative to this checkout."""

import os
import sys

# Each entry is command, target relative to pr-protocol/scripts (or skills), usage.
COMMANDS = {
    "activity": ("aos-activity.py", "inspect, start or report fleet activity"),
    "board": ("board.py", "show, sweep, watch or update the board"),
    "claim-issue": ("aos-claim-issue.py", "claim an issue"),
    "decisions": ("aos_decisions.py", "request or record a ruling"),
    "effects": ("aos_effects.py", "reconcile external actions"),
    "events": ("aos_events.py", "record shadow telemetry"),
    "fleet": ("aos-fleet.py", "check, pause, resume, hold or release"),
    "issues": ("aos-issues.py", "list issue work"),
    "message": ("aos-message.py", "send, read or acknowledge messages"),
    "models": ("aos-models.py", "pick, explain or lint model policy"),
    "project": ("aos-project.py", "read project status"),
    "protocol": ("aos-read-protocol.py", "<skill> [options]  load role and runbook"),
    "prune": ("aos-prune.py", "prune inactive worktrees"),
    "read-files": ("pr-protocol/tools/read-files.py", "batch file reads"),
    "report": ("pr-report/scripts/pr-report.py", "write a PR report"),
    "reports": ("aos-reports.py", "manage fleet reports"),
    "review": ("aos_review.py", "plan and attest reviews"),
    "runtime": ("aos_runtime.py", "inspect the active runtime"),
    "scheduler": ("aos_scheduler.py", "admit, reserve or dispatch work"),
    "seats": ("aos_seats.py", "manage seat bindings"),
    "setup": ("aos-setup.py", "check machine setup"),
    "status": ("aos-status.sh", "check PR status"),
    "tag": ("aos-tag.sh", "<number> <action> --body-file FILE  post a tagged comment"),
    "telemetry": ("aos_telemetry.py", "register or inspect telemetry"),
    "thread": ("t3-thread.py", "manage T3 threads"),
    "workspace": ("aos-workspace.sh", "<number>|fleet  locate private state"),
    "issue brief": ("issue-brief.sh", "prepare an issue brief"),
    "merge land": ("pr-merge-land.sh", "<pr> [options]  verify and land"),
    "pr brief": ("pr-brief.sh", "prepare a PR brief"),
    "pr closing": ("check-closing-intent.sh", "check closing links"),
    "pr collisions": ("collision-matrix.sh", "compare changed files"),
    "pr known-red": ("known-red.py", "inspect known failures"),
    "pr resolution": ("resolution-verify.sh", "verify conflict resolution"),
    "pr review-package": ("review-package.sh", "prepare a review package"),
    "pr stack": ("stack-check.sh", "check a PR stack"),
    "pr sweep": ("pr-sweep.sh", "inspect PRs"),
    "pr watch": ("pr-thread-watch.sh", "watch PR threads"),
    "skills migrate": ("aos-skills-migrate.py", "prepare or verify a migration"),
    "skills update": ("aos-skills-update.py", "plan, run or check a tagged install"),
    "skills test": ("test-skills.sh", "run consumer tests"),
    "worktree create": ("create-worktree.sh", "create a worktree"),
    "worktree dirty": ("primary-dirty.sh", "inspect primary changes"),
    "worktree link": ("worktree-link.sh", "link a worktree"),
    "worktree prepare": ("prepare-worktree.sh", "prepare a checkout"),
    "worktree size": ("worktree-size.sh", "measure a checkout"),
}
for name in (
    "analyze_aos_calls",
    "analyze_bash_tools",
    "analyze_echo_calls",
    "analyze_fleet",
    "analyze_sed_calls",
    "analyze_transcripts",
    "analyze_wallclock",
    "compact_payback",
    "cost_whatif",
    "doc_reads",
    "test-broker-usage",
):
    COMMANDS["session " + name.replace("_", "-")] = (
        f"pr-session-analyze/scripts/{name}.py",
        "session analysis",
    )

# Preserve the shebang (including uv) everywhere except explicitly non-executable files.
INTERPRETERS = {"aos_events.py": sys.executable, "aos_telemetry.py": sys.executable, "test-skills.sh": "bash"}
HELP = ("--help", "-h")


SHADOW_HELP = (
    "AOS_CLI_SHADOW=/private/dir sends optional local diagnostics to cli.sock. No capture files written by aos."
)


def observe(route, args, result=None):
    if not os.environ.get("AOS_CLI_SHADOW"):
        return
    scripts = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".agents/skills/pr-protocol/scripts"
    )
    try:
        if not os.path.isfile(os.path.join(scripts, "aos_shadow.py")):
            return
        sys.path.insert(0, scripts)
        try:
            import aos_shadow

            call = aos_shadow.start(route, args, launcher=True)
            if result is not None:
                aos_shadow.finish(call, result)
            return aos_shadow, call
        finally:
            sys.path.pop(0)
    except Exception:
        return


def main(args):
    help_only = args[:1] == ["help"]
    if help_only:
        args = args[1:]
    words = []
    choices = COMMANDS
    while (key := " ".join(words)) not in COMMANDS:
        if not args or args[0] in HELP:
            if words and not args and not help_only:
                return usage_error()
            observe("help", [], 0)
            print(SHADOW_HELP)
            for cmd in sorted(choices):
                print(f"{cmd:<28} {choices[cmd][1]}")
            return 0
        words.append(args.pop(0))
        prefix = " ".join(words)
        choices = {k: v for k, v in choices.items() if k == prefix or k.startswith(prefix + " ")}
        if not choices:
            return usage_error()
    name, purpose = COMMANDS[key]
    rel = name if "/" in name else "pr-protocol/scripts/" + name
    target = ".agents/skills/" + rel
    if help_only or (args and args[0] in HELP):
        if help_only and args:
            return usage_error()
        observe("help", [], 0)
        print(SHADOW_HELP)
        print(f"aos {key}  {purpose}\nSee {target} for usage.")
        return 0
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, target)
    argv = ([INTERPRETERS[name]] if name in INTERPRETERS else []) + [path, *args]
    trace = observe(key, args)
    try:
        if os.path.isfile(path):
            os.execvp(argv[0], argv)
    except OSError as exc:
        print(f"aos: {exc}", file=sys.stderr)
    if trace:
        channel, call = trace
        channel.finish(call, 2)
    print(
        f"aos: cannot launch {target}. Check the installation with .agents/skills/pr-protocol/scripts/aos-skills-update.py check",
        file=sys.stderr,
    )
    return 2


def usage_error():
    observe("unknown", [], 2)
    print("aos: unknown or incomplete command. Run .aos-pr-skills/aos help", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
