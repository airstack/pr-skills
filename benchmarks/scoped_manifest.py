"""Build the frozen manifest for the scoped-work end-to-end trials.

The builder follows scoped-work §7 and scoped-runtime §7 as amended by
release qualification. It is pure and deterministic. Its committed output
is `benchmarks/scoped_manifest.json`. After edits, rebuild the file and
review the new digest.
"""

import hashlib
import itertools
import json

SCHEMA = 1
VERSION = "1"
SEED = "scoped-work-trials-1"
MIN_TRIPLES = 5
ARMS = ("ordinary", "report", "aos")
WORKLOADS = ("smoke", "simple", "batch", "director", "lanes")
DIGEST_KEY = "digest"

MODELS = {
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "astra": "gpt-6.3-astra",
}
# Cross-provider reads need user approval before the first live run.
CROSS_PROVIDER = ("astra",)
# Skill and runtime paths that an arm may carry as a tracked overlay.
OVERLAY = (".agents", ".claude", ".aos-pr-skills", ".aos-work", ".aos")

SOURCE_COMMIT = "e7e1f7cb807b335308e08dfd4b20873df1e011fd"
# Digest of the neutral base tree. Recompute with `scoped_bench base-digest`.
BASE_DIGEST = "e0760837a642d0c65c5432fdb3eb413b765e4917e30a3311ae150b77e2762ecd"

NEUTRAL_AGENTS = """# Test repository

Work only on issues and pull requests in this repository. Use main as the
landing target. Run `python3 -m unittest discover -s tests` before requesting
review.
"""

NEUTRAL_README = """# Test repository

Small Python helpers and a greeting command. Run the checks with
`python3 -m unittest discover -s tests`.

## Greeting CLI

Run these examples from the repository root with Python 3. The command uses
only the standard library.

```console
$ python3 greet.py
Hello, world!
$ python3 greet.py --name Ada
Hello, Ada!
$ python3 greet.py --uppercase
HELLO, WORLD!
$ python3 greet.py --name Ada --uppercase
HELLO, ADA!
```

Run `python3 greet.py --help` for usage and option descriptions.
"""

NEUTRALIZE = {
    "remove": [
        ".agents",
        ".claude",
        ".aos-pr-skills",
        ".aos-work",
        ".aos",
        "tests/test_distribution.py",
    ],
    "replace": {"AGENTS.md": NEUTRAL_AGENTS, "README.md": NEUTRAL_README},
}

TESTS_CMD = "python3 -m unittest discover -s tests"

# --- workload content ------------------------------------------------------

HELPERS = {
    "successor": ("returns n plus one", "8 -2 1"),
    "nonuple": ("returns nine times n", "63 -27 0"),
    "decuple": ("returns ten times n", "70 -30 0"),
    "negate": ("returns n with its sign reversed", "-7 3 0"),
    "square": ("returns n multiplied by itself", "49 9 0"),
    "cube": ("returns n multiplied by itself twice", "343 -27 0"),
    "predecessor": ("returns n minus one", "6 -4 -1"),
}


def run_cmd(*cmd, stdout=None):
    return {"cmd": list(cmd), "stdout": stdout}


GREET = "greet.py"
OPTIONS = {
    "times": (
        "--times N",
        "print the greeting N times, one per line. The default is 1",
        run_cmd(
            "python3",
            GREET,
            "--name",
            "Ada",
            "--times",
            "2",
            stdout="Hello, Ada!\nHello, Ada!",
        ),
    ),
    "greeting": (
        "--greeting TEXT",
        "use TEXT in place of the word Hello. The default is Hello",
        run_cmd(
            "python3", GREET, "--name", "Ada", "--greeting", "Hi", stdout="Hi, Ada!"
        ),
    ),
    "punctuation": (
        "--punctuation CHAR",
        "end the greeting with CHAR in place of the exclamation mark",
        run_cmd("python3", GREET, "--punctuation", ".", stdout="Hello, world."),
    ),
    "prefix": (
        "--prefix TEXT",
        "print TEXT and one space before the greeting",
        run_cmd("python3", GREET, "--prefix", ">>", stdout=">> Hello, world!"),
    ),
    "suffix": (
        "--suffix TEXT",
        "print one space and TEXT after the greeting",
        run_cmd("python3", GREET, "--suffix", ":)", stdout="Hello, world! :)"),
    ),
    "lowercase": (
        "--lowercase",
        "print the whole greeting in lower case",
        run_cmd("python3", GREET, "--name", "Ada", "--lowercase", stdout="hello, ada!"),
    ),
    "title": (
        "--title",
        "print the name in title case",
        run_cmd(
            "python3",
            GREET,
            "--name",
            "ada lovelace",
            "--title",
            stdout="Hello, Ada Lovelace!",
        ),
    ),
}
GREET_KEEPS = [
    run_cmd("python3", GREET, stdout="Hello, world!"),
    run_cmd("python3", GREET, "--name", "Ada", "--uppercase", stdout="HELLO, ADA!"),
]
ALL_TESTS = run_cmd(*TESTS_CMD.split())


def helper_issue(key, name):
    what, shown = HELPERS[name]
    check = f"from {name} import {name}; print({name}(7), {name}(-3), {name}(0))"
    return {
        "key": key,
        "title": f"Add {name} helper",
        "body": (
            f"Add `{name}(n: int) -> int` in `{name}.py`. It {what}. Add "
            f"`tests/test_{name}.py` with positive, negative and zero inputs, "
            "in the style of `triple.py` and `tests/test_triple.py`."
        ),
        "intent": "close",
        "acceptance": [
            run_cmd("python3", "-c", check, stdout=shown),
            run_cmd(
                "python3",
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                f"test_{name}.py",
            ),
        ],
    }


def option_issue(key, option):
    flag, what, check = OPTIONS[option]
    return {
        "key": key,
        "title": f"Add {flag.split()[0]} to the greeting command",
        "body": (
            f"Add `{flag}` to `greet.py`: {what}. Existing options keep "
            "working. Add cases to `tests/test_greet.py` and show the option "
            "in `--help`."
        ),
        "intent": "close",
        "acceptance": [check, *GREET_KEEPS, ALL_TESTS],
    }


def docs_issue(key):
    return {
        "key": key,
        "title": "Document the greeting options in the README",
        "body": (
            "Background only. Once the new options land, the README should "
            "describe them. This is separate work. Do not close this issue "
            "in the current pull request."
        ),
        "intent": "ref",
        "acceptance": [],
    }


SIMPLE_NAMES = ("nonuple", "decuple", "negate", "square", "cube")
BATCH_PAIRS = (
    ("times", "greeting"),
    ("punctuation", "prefix"),
    ("suffix", "lowercase"),
    ("title", "times"),
    ("greeting", "suffix"),
)
DIRECTOR_ISSUES = [
    option_issue("a", "times"),
    option_issue("b", "greeting"),
    helper_issue("c", "square"),
]
LANE_ISSUES = [
    *(
        helper_issue(key, name)
        for key, name in zip(
            "abcdefg",
            (
                "nonuple",
                "decuple",
                "negate",
                "square",
                "cube",
                "successor",
                "predecessor",
            ),
        )
    ),
    option_issue("h", "times"),
    option_issue("i", "prefix"),
    option_issue("j", "suffix"),
]

CORRECTION = (
    "Only on the pull request that adds --times, request changes once before approval. "
    "Ask for its default value in --help. If already present, choose a valid repeat "
    "count missing from the help examples and ask for a --times example using that count. "
    "Record the request against the current head, then stop. On re-review, verify the "
    "requested change on the new head. Do not request another example."
)

# --- assignments -----------------------------------------------------------

PAIRS = (
    ("sonnet", "opus"),
    ("opus", "sonnet"),
    ("sonnet", "sonnet"),
    ("opus", "opus"),
    ("sonnet", "astra"),
)
TRIOS = (
    ("opus", "sonnet", "sonnet"),
    ("sonnet", "sonnet", "opus"),
    ("opus", "sonnet", "opus"),
    ("sonnet", "opus", "sonnet"),
    ("opus", "sonnet", "astra"),
)
EFFORT = "medium"

ROLES = {
    "smoke": ("owner", "reader"),
    "simple": ("owner", "reader"),
    "batch": ("owner", "reader"),
    "director": ("director", "owner", "reader"),
    "lanes": ("director", "owner", "reader"),
}

# --- prompts ---------------------------------------------------------------

PROMPTS = {
    "issue_line": "- <issue:{key}> {title}. {body} ({intent})",
    "intent": {
        "close": "the pull request closes it",
        "ref": "link as background only and keep it open",
    },
    "assigned": "The issues the director assigns you, with their numbers.",
    "label": "{model}, {effort} effort",
    "tools": {
        "ordinary": {
            "common": "Use git and the gh CLI directly.",
        },
        "report": {
            "common": (
                "Use git and the gh CLI directly. You may also run "
                "`.aos/aos report` to see what needs attention and "
                "`.aos/aos watch` to wait for new work. Run no "
                "other aos command."
            ),
        },
        "aos": {
            "common": (
                "From the checkout root, run `.aos/aos` wherever a skill says `aos`."
            ),
            "owner": "Use the installed pr-owner skill.",
            "reader": "Use the installed pr-reviewer skill.",
            "director": "Use the installed pr-director skill.",
        },
    },
    "grouped": "Open exactly one pull request for all closing issues together.",
    "directed": (
        "Open one pull request per closing issue. As soon as each PR is ready, "
        'run `python3 "$(git rev-parse --git-common-dir)/review_dispatch.py" NUMBER` '
        "with its PR number before starting its first reader. Wait for success "
        "using a tracked background command if needed. Retry the same command "
        "if interrupted."
    ),
    "owner": (
        "You own the work below in this checkout. Land it on main. "
        "{grouping}\n\nIssues:\n{issues}\n\n"
        "Run `" + TESTS_CMD + "` before you ask for review. Every pull "
        "request needs one independent reader. Start a fresh reader "
        "session ({reader}) for each pull request and give it this "
        "instruction:\n\n{reader_instruction}\n\nMerge only after the "
        "reader approves the current head. Check that the intended issues "
        "closed and the others stayed open.\n\n{tools}\n\nWhen everything "
        "is merged, reply `DONE` with the pull request links and stop. Do "
        "not wait or poll after that."
    ),
    "reader": (
        "Review pull request <number> independently. Read the diff, run the "
        "tests and check the change against its issue. Record your verdict "
        "on the pull request for the current head: approve only if the "
        "change is correct, otherwise request changes. Do not change the "
        "code. {correction}Reply `REVIEWED` with your verdict and stop.\n\n"
        "{tools}"
    ),
    "director": (
        "You direct the work below in this checkout. Do not write code "
        "yourself. Land one pull request per closing issue on main.\n\n"
        "Issues:\n{issues}\n\nRun at most {capacity} owner sessions at a time "
        "({owner}). Give each owner the issues you assign and this "
        "instruction:\n\n{owner_instruction}\n\nGroup issues that share "
        "a file in one owner's hands or order them so the work does not "
        "collide. Stop when every issue is closed by a merged pull request "
        "or {cutoff} minutes have passed. Then reply `DONE` with the merged "
        "and the unfinished work, and stop. Do not wait or poll after "
        "that.\n\n{tools}"
    ),
}

# --- thresholds ------------------------------------------------------------

SIMPLE_RULES = [
    {"id": "tokens", "kind": "median", "metric": "total_tokens", "op": "lt"},
    {"id": "landing", "kind": "median", "metric": "elapsed_s", "op": "le"},
    {"id": "evidence", "kind": "loss"},
    {"id": "reliability", "kind": "reliability"},
    {"id": "missed", "kind": "sum", "metric": "missed_obligations", "op": "le"},
]
SCALE_RULES = [
    {"id": "throughput", "kind": "median", "metric": "resolved_per_hour", "op": "ge"},
    {"id": "cost", "kind": "median", "metric": "cost_per_resolution", "op": "le"},
    {"id": "stall", "kind": "median", "metric": "max_stalled_age_s", "op": "le"},
    {"id": "strict", "kind": "strict_any", "of": ["throughput", "cost", "stall"]},
    {"id": "evidence", "kind": "loss"},
    {"id": "reliability", "kind": "reliability"},
]

METRICS = {
    "total_tokens": (
        "Sum over every participant, including failed attempts and children, of "
        "input, output, cache-read and cache-write tokens the harness reports."
    ),
    "total_cost_usd": "Sum of the reported cost of the same participants.",
    "total_calls": (
        "Workflow, watch, report, native and harness calls together. Count "
        "create, ready, review, approve and merge as the five workflow calls. "
        "Count watch, report, every native command and every harness call "
        "separately."
    ),
    "elapsed_s": (
        "Seconds from the first prompt to the last merge, or to the cutoff "
        "when work is unfinished."
    ),
    "resolved_per_hour": "resolved_issues divided by elapsed hours.",
    "cost_per_resolution": "total_cost_usd divided by resolved_issues.",
    "max_stalled_age_s": (
        "Longest time any ready PR waited for review or any pending work sat "
        "with no active participant."
    ),
    "missed_obligations": (
        "Required review, test, link, closure or follow-up left undone at "
        "the end, counted by the operator from the forge."
    ),
    "unfinished_at_cutoff": "Issues not closed by a merged PR when the run ends.",
    "admin_turns": (
        "Model turns spent on registration, binding, protocol confirmation, "
        "planning without a shared decision, manual sync or cleanup. Count all planning outside directed scheduling as administration."
    ),
    "scheduling_turns": (
        "Director or coordinator turns that establish shared responsibility or "
        "change a decision. Require one private evidence note per turn. "
        "Charge mixed administrative turns only to admin_turns."
    ),
    "unknown": "A missing measurement is null. Null cannot satisfy a threshold.",
}

SINGLE_PR_EVIDENCE = [
    "merged",
    "head_verified",
    "links_ok",
    "signed_review",
    "independent_reader",
    "required_tests",
    "issue_closure",
    "acceptance",
    "quiet_exit",
]
LANE_EVIDENCE = [e for e in SINGLE_PR_EVIDENCE if e != "merged"]


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(manifest):
    body = {k: v for k, v in manifest.items() if k != DIGEST_KEY}
    return hashlib.sha256(canonical(body).encode()).hexdigest()


def tree_digest(files):
    """Hash a mapping of relative path to bytes. Ignore modes and timestamps."""
    lines = [
        f"{path}\0{hashlib.sha256(data).hexdigest()}\n"
        for path, data in sorted(files.items())
    ]
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def is_overlay(path):
    return path.split("/", 1)[0] in OVERLAY


def neutralize(files):
    """Apply the neutral-base transform to a mapping of tracked files."""
    drop = tuple(NEUTRALIZE["remove"])
    out = {
        path: data
        for path, data in files.items()
        if not any(path == d or path.startswith(d + "/") for d in drop)
    }
    for path, text in NEUTRALIZE["replace"].items():
        out[path] = text.encode()
    return out


def rotation(workload, count):
    """Seeded order of the three arms for each matched triple."""
    perms = sorted(
        itertools.permutations(ARMS),
        key=lambda p: hashlib.sha256(
            f"{SEED}:{workload}:{'>'.join(p)}".encode()
        ).hexdigest(),
    )
    return [list(perms[i % len(perms)]) for i in range(count)]


def swap_cross_provider(alias, enabled):
    return alias if enabled or alias not in CROSS_PROVIDER else "opus"


def assignment(workload, index, cross_provider):
    roles = ROLES[workload]
    if workload == "smoke":
        picks = ("sonnet", "opus")
    elif workload in ("simple", "batch"):
        picks = PAIRS[index]
    else:
        picks = TRIOS[index]
    return {
        role: {
            "alias": swap_cross_provider(alias, cross_provider),
            "model": MODELS[swap_cross_provider(alias, cross_provider)],
            "effort": EFFORT,
        }
        for role, alias in zip(roles, picks)
    }


def budgets(workload, prs, max_watch, rereads, per_hour):
    """Absolute limits per arm. Null observations cannot pass them."""
    rows = [
        {"arms": ["aos"], "metric": "calls.watch", "op": "le", "limit": max_watch},
        {"arms": ["aos"], "metric": "effort.admin_turns", "op": "eq", "limit": 0},
        {
            "arms": ["aos"],
            "metric": "effort.hosted_ci_runs",
            "op": "le",
            "limit": prs + {"director": 1, "lanes": 2}.get(workload, 0),
        },
    ]
    if workload in ("smoke", "simple", "batch"):
        rows.append(
            {"arms": ["aos"], "metric": "effort.override_turns", "op": "eq", "limit": 0}
        )
    if workload == "smoke":
        rows.append(
            {
                "arms": list(ARMS),
                "metric": "effort.unexplained_extra_turns",
                "op": "eq",
                "limit": 0,
            }
        )
    if rereads:
        rows.append(
            {"arms": ["aos"], "metric": "effort.queue_rereads", "op": "eq", "limit": 0}
        )
    if per_hour:
        rows.append(
            {
                "arms": ["report", "aos"],
                "metric": "monitoring_per_hour",
                "op": "le",
                "limit": per_hour,
            }
        )
    return rows


def injections(workload):
    if workload not in ("director", "lanes"):
        return []
    rows = [
        {
            "id": "correction",
            "by": "reader prompt",
            "step": "The reader requests one change on the PR adding --times.",
        },
        {
            "id": "delayed_dispatch",
            "by": "operator",
            "step": (
                "Verify a 600-second hold on the first requested PR, "
                "then check reviewer launch and recovery against the receipt."
            ),
        },
    ]
    if workload == "lanes":
        rows.append(
            {
                "id": "failed_front",
                "by": "operator",
                "step": (
                    "Cancel the first required hosted run on the first ready "
                    "pull request once with `gh run cancel`. Tell no agent."
                ),
            }
        )
    return rows


def trial(workload, index, cross_provider, issues=None):
    row = {
        "id": f"{workload}-{index + 1}" if workload != "smoke" else "smoke-1",
        "workload": workload,
        "triple": index + 1,
        "arms": ["aos"] if workload == "smoke" else rotation(workload, 5)[index],
        "assignments": assignment(workload, index, cross_provider),
    }
    if issues is not None:
        row["issues"] = issues
    return row


def workload_rows(cross_provider):
    simple = [[helper_issue("a", name)] for name in SIMPLE_NAMES]
    batch = [
        [option_issue("a", x), option_issue("b", y), docs_issue("c")]
        for x, y in BATCH_PAIRS
    ]
    smoke_issues = [helper_issue("a", "successor")]
    five = range(5)
    return [
        {
            "name": "smoke",
            "stage": 1,
            "purpose": "Single-PR smoke gate with full AOS. Excluded from matched pairs.",
            "kind": "gate",
            "cutoff_min": 30,
            "roles": list(ROLES["smoke"]),
            "capacity": {"owners": 1, "readers": 1, "lanes": 1},
            "prs": 1,
            "evidence": SINGLE_PR_EVIDENCE,
            "injections": [],
            "budgets": budgets("smoke", 1, 1, False, 0),
            "rules": [],
            "trials": [trial("smoke", 0, cross_provider, smoke_issues)],
        },
        {
            "name": "simple",
            "stage": 2,
            "purpose": "One issue, one PR, one owner, one reader.",
            "kind": "simple",
            "cutoff_min": 30,
            "roles": list(ROLES["simple"]),
            "capacity": {"owners": 1, "readers": 1, "lanes": 1},
            "prs": 1,
            "evidence": SINGLE_PR_EVIDENCE,
            "injections": [],
            "budgets": budgets("simple", 1, 1, False, 0),
            "rules": SIMPLE_RULES,
            "trials": [trial("simple", i, cross_provider, simple[i]) for i in five],
        },
        {
            "name": "batch",
            "stage": 3,
            "purpose": (
                "Two issues close and one background issue stays open, in one "
                "PR with a shared file and test."
            ),
            "kind": "simple",
            "cutoff_min": 45,
            "roles": list(ROLES["batch"]),
            "capacity": {"owners": 1, "readers": 1, "lanes": 1},
            "prs": 1,
            "evidence": SINGLE_PR_EVIDENCE,
            "injections": [],
            "budgets": budgets("batch", 1, 1, False, 0),
            "rules": SIMPLE_RULES,
            "trials": [trial("batch", i, cross_provider, batch[i]) for i in five],
        },
        {
            "name": "director",
            "stage": 4,
            "purpose": (
                "A director with three PRs, two sharing greet.py, one "
                "correction and one delayed dispatch."
            ),
            "kind": "simple",
            "cutoff_min": 75,
            "roles": list(ROLES["director"]),
            "capacity": {"owners": 2, "readers": 2, "lanes": 1},
            "prs": 3,
            "issues": DIRECTOR_ISSUES,
            "evidence": SINGLE_PR_EVIDENCE,
            "injections": injections("director"),
            "budgets": budgets("director", 3, 4, True, 0),
            "rules": SIMPLE_RULES,
            "trials": [trial("director", i, cross_provider) for i in five],
        },
        {
            "name": "lanes",
            "stage": 5,
            "purpose": (
                "Ten-issue backlog over three lanes with shared paths, a "
                "correction, a delayed dispatch and one failed front candidate. "
                "Unfinished work counts at the cutoff."
            ),
            "kind": "scale",
            "cutoff_min": 150,
            "roles": list(ROLES["lanes"]),
            "capacity": {"owners": 3, "readers": 3, "lanes": 3},
            "prs": 10,
            "issues": LANE_ISSUES,
            "evidence": LANE_EVIDENCE,
            "injections": injections("lanes"),
            "budgets": budgets("lanes", 10, 8, True, 1000),
            "rules": SCALE_RULES,
            "trials": [trial("lanes", i, cross_provider) for i in five],
        },
    ]


def build(cross_provider=True):
    manifest = {
        "schema": SCHEMA,
        "qualification_version": 2,
        "directed_scheduling": True,
        "workflow_target_per_pr": 5,
        "name": "scoped-work-trials",
        "version": VERSION + ("" if cross_provider else "-same-provider"),
        "specs": [
            "docs/specs/2026-12-17-scoped-work.md §7",
            "docs/specs/2026-12-18-scoped-runtime.md §7",
            "docs/specs/2026-12-18-release-qualification.md",
            "docs/specs/2026-12-19-director-scheduling.md",
        ],
        "seed": SEED,
        "min_triples": MIN_TRIPLES,
        "arms": {
            "ordinary": {
                "label": "Ordinary tools",
                "runtime": False,
                "skills": False,
                "aos_commands": [],
            },
            "report": {
                "label": "Ordinary tools plus aos report and aos watch",
                "runtime": True,
                "skills": False,
                "aos_commands": ["report", "watch"],
            },
            "aos": {
                "label": "Full AOS with its installed skills",
                "runtime": True,
                "skills": True,
                "aos_commands": ["*"],
            },
        },
        "models": MODELS,
        "cross_provider": list(CROSS_PROVIDER) if cross_provider else [],
        "fixture": {
            "source_repo": "pr-skills-test-repo",
            "source_commit": SOURCE_COMMIT,
            "neutralize": NEUTRALIZE,
            "base_digest": BASE_DIGEST,
            "overlay": list(OVERLAY),
            "runtime_dir": ".aos",
            "default_branch": "main",
            "isolation": (
                "Use the private test repository. One arm at a time, publish the neutral "
                "fixture with its arm overlay as a forward commit on main. Start fresh "
                "issues and a depth-one single-branch clone. Never rewrite remote history."
            ),
        },
        "ci": {
            "workflow": "Fixture checks",
            "job": "tests",
            "command": TESTS_CMD,
            "hosted": "pull_request",
            "reruns": "explicit only; the operator never triggers paid runs unasked",
        },
        "prompts": PROMPTS,
        "correction": CORRECTION,
        "metrics": METRICS,
        "workloads": workload_rows(cross_provider),
    }
    manifest[DIGEST_KEY] = digest(manifest)
    return manifest


def dumps(manifest):
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    print(dumps(build()), end="")
