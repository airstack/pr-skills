"""Expand the frozen prompt templates for one trial, arm and role.

Issue numbers do not exist until the operator creates the issues. A prompt
keeps `<issue:a>` markers while it is hashed, so every arm of a trial shares
one digest per role. `render` fills the numbers at launch time.
"""

import hashlib
import re

MARK = re.compile(r"<issue:([a-z])>")


def find(manifest, workload, triple):
    for w in manifest["workloads"]:
        if w["name"] == workload:
            for t in w["trials"]:
                if t["triple"] == triple:
                    return w, t
    raise KeyError(f"no trial {workload}-{triple}")


def issues_of(workload, trial):
    return trial.get("issues") or workload["issues"]


def quote(text):
    return "\n".join("> " + line if line else ">" for line in text.splitlines())


def label(manifest, assign):
    return manifest["prompts"]["label"].format(**assign)


def tools(manifest, arm, role):
    block = manifest["prompts"]["tools"][arm]
    return " ".join(x for x in (block["common"], block.get(role)) if x)


def issue_lines(manifest, issues):
    spec = manifest["prompts"]
    return "\n".join(
        spec["issue_line"].format(
            key=i["key"],
            title=i["title"],
            body=i["body"],
            intent=spec["intent"][i["intent"]],
        )
        for i in issues
    )


def correction(manifest, workload):
    return manifest["correction"] + " " if workload["injections"] else ""


def expand(manifest, workload, trial, arm, role):
    """Return the prompt for a role with issue markers still in place."""
    prompts = manifest["prompts"]
    assign = trial["assignments"]
    reader = prompts["reader"].format(
        correction=correction(manifest, workload),
        tools=tools(manifest, arm, "reader"),
    )
    if role == "reader":
        return reader
    if role in ("owner", "director") and role not in workload["roles"]:
        raise KeyError(f"{workload['name']} has no {role} prompt")
    directed = "director" in workload["roles"]
    owner_issues = (
        prompts["assigned"]
        if directed
        else issue_lines(manifest, issues_of(workload, trial))
    )
    owner = prompts["owner"].format(
        grouping=prompts.get("directed" if directed else "grouped"),
        issues=owner_issues,
        reader=label(manifest, assign["reader"]),
        reader_instruction=quote(reader),
        tools=tools(manifest, arm, "owner"),
    )
    if role == "owner":
        return owner
    if role != "director":
        raise KeyError(role)
    return prompts["director"].format(
        issues=issue_lines(manifest, issues_of(workload, trial)),
        capacity=workload["capacity"]["owners"],
        owner=label(manifest, assign["owner"]),
        owner_instruction=quote(owner),
        cutoff=workload["cutoff_min"],
        tools=tools(manifest, arm, "director"),
    )


def top_role(workload):
    return "director" if "director" in workload["roles"] else "owner"


def prompt_digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def render(text, numbers):
    """Replace `<issue:a>` markers with `#N` from a key-to-number mapping."""
    return MARK.sub(
        lambda m: f"#{numbers[m.group(1)]}" if m.group(1) in numbers else m.group(0),
        text,
    )
