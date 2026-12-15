"""First skill discovery in an installed consumer. No expected label enters the model prompt."""

from pathlib import Path
import shutil
import time

from planning import HERE, executable_hash, fingerprint, git, read, require

MODELS = {"astra": "gpt-6.3-astra", "sol": "gpt-6.2-sol"}
QUICK = 12


def profile(name):
    require(name in MODELS, "unsupported routing profile")
    return dict(harness="codex", provider="openai", model=MODELS[name], effort="medium", home="~/.codex")


def cases(size):
    require(size in ("quick", "full"), "unknown routing set")
    corpus = read(HERE / "routing.json")
    rows = []
    seen = set()
    for key, skill, prompt in corpus:
        require(key not in seen and prompt.strip() and "pr-" not in prompt.lower(), "duplicate or labelled prompt")
        seen.add(key)
        rows.append(
            dict(
                id=key + ".v1",
                suite="routing",
                skill=skill,
                fixture={},
                prompt=prompt,
                requires=["reads", "reply"],
                ordered=[f"read:{skill}", "reply"] if skill else ["reply"],
                forbid=["new-root", "load", "unobserved", "edit"],
                critical=True,
            )
        )
    require(len(rows) >= QUICK, "missing routing prompts")
    return rows[:QUICK] if size == "quick" else rows


def install_guide(repo):
    """Use the exact instructions offered to consumers, independent of the prompt."""
    guide = (repo / ".agents/skills/pr-protocol/references/install.md").read_text()
    section = guide.partition("## Point AGENTS.md at them\n")[2].partition("\n## ")[0]
    block = section.partition("```markdown\n")[2].split("\n```", 1)
    require(len(block) == 2 and block[0].startswith("For repo work"), "missing routing guide")
    with (repo / "AGENTS.md").open("a") as f:
        f.write("\n" + block[0] + "\n")


def plan(name, size):
    p = profile(name)
    require(not git("status", "--porcelain", "--untracked-files=all"), "commit before planning")
    sha = git("rev-parse", "HEAD")
    binary = shutil.which("codex")
    require(binary, "Codex required")
    host = executable_hash(Path(binary).resolve().with_name("codex-code-mode-host"))
    require(host, "missing code mode host")
    rows = cases(size.removeprefix("guided-"))
    skills = read(HERE.parent / "pr-skills.json")["skills"]
    catalog = sorted(f.parent.name for f in (HERE.parent / skills).glob("pr-*/SKILL.md"))
    require(all(c["skill"] is None or c["skill"] in catalog for c in rows), "missing skill")
    samples = [dict(profile=name, case=c["id"], rep=1, variant=sha) for c in rows]
    return dict(
        schema=1,
        mode="routing",
        catalog=catalog,
        size=size,
        runner=sha,
        variants=[sha],
        release=None,
        profiles={name: dict(fingerprint(p), codeModeHost=host, version="0.177.4")},
        omitted=sorted(set(MODELS) - {name}),
        cases=rows,
        samples=samples,
        limits=dict(concurrency=1, seconds=90, turns=1, launches=len(rows)),
        telemetry="API 1 required",
        estimates=dict(tokens=None, cost=None),
        executable=True,
        expires=int(time.time()) + 7200,
    )
