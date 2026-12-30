"""Render one board snapshot. Reserve space for the complete note template."""

from datetime import UTC, datetime
from aos import VERSION

NOTES = {
    "Objective": "Quote the owner's goal.",
    "Progress": "List landed, pending and next work per lane.",
    "Decisions and rationale": "Explain decisions outside board decide.",
    "Owner instructions and exceptions": "Quote instructions newest last. List exceptions.",
    "Pending approvals": "List validation, overrides, resumes and merges.",
    "Next actions": "Give each action an address.",
}


def render_draft(services, draft, high, budget, history):
    now = datetime.fromtimestamp(draft["now"], UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    generated = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    name = draft["board"]
    path = f"{services.layers['directory']}/handoffs/board-{name}-{stamp}.md"
    import aos
    if aos.remote:
        import re
        # A memory slug has at most 64 characters.
        slug = re.sub("[^a-z0-9]+", "-", f"board-{name}".lower())[:63 - len(stamp)].strip("-")
        path = f"aos memory write {slug}-{stamp.lower()} --description 'Handoff of board:{name}' --body-file -"
    header = (f"# Director handoff · board:{name}\n\nGenerated {generated} from local snapshot {high} by AOS {VERSION or '0.10.0'}.\n"
              f"Save to: {path}\nThe generated facts are a snapshot. Before acting read live state: `aos report board:{name}`, `aos inbox`, `aos seat list`.\n\n"
              "## Generated facts")
    footer = "## Director notes (fill in)" + "".join(f"\n\n### {k}\n<!-- {v} -->" for k, v in NOTES.items())
    rows = draft["facts"]
    rows["Source health"][:0] = history
    stale = [line.split(" · ")[0] for group in rows.values() for line in group if " · STALE" in line]
    stale = list(dict.fromkeys(stale))
    facts = {k: [] for k in rows}

    def marker(n):
        return f"… {n} more · inspect: aos report board:{name}"

    def markdown():
        parts = [header]
        for k, lines in facts.items():
            parts.append("### " + k + "".join("\n- " + line for line in lines))
        return "\n\n".join([*parts, footer])

    for k, group in rows.items():
        if group:
            facts[k] = [marker(len(group))]
    space = budget - len(markdown().encode())
    truncated = []
    for k, group in rows.items():
        for i, line in enumerate(group):
            rest = len(group) - i - 1
            replacement = [line] + ([marker(rest)] if rest else [])
            cost = len("\n- ".join(replacement).encode()) - len(facts[k][-1].encode())
            if cost > space:
                truncated.append(k)
                break
            facts[k][-1:] = replacement
            space -= cost
    if services.structured:
        return dict(board=name, generated=generated, snapshot=high, save_to=path, facts=facts,
                    stale=stale, truncated=truncated, notes=list(NOTES))
    return markdown()
