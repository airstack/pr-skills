"""Render whole files within a byte budget, including the Git fallback."""

lazy import shlex
from aos.core.store import Failure


def render(action, pr, pages):
    number = action.topic.split("#")[-1].split(":")[-1]
    base, head = pr["base"], pr["head"]["sha"]
    ref, sha = base["ref"], base["sha"]
    total = pr["changed_files"]
    budget = action.params["read_budget"]
    header = (f"{action.topic} diff · base {ref} {sha} · head {head} · "
              f"{total} files · +{pr['additions']} −{pr['deletions']}")
    git = (f"Full diff with Git:\n  git fetch origin refs/pull/{number}/head {shlex.quote(ref)}"
           f"\n  git diff {sha}...{head}")
    files = []
    size = len(header.encode()) + 1
    omitted = 0
    reason = first = ""
    limited = False
    failed = False
    for rows, error in pages:
        if error:
            failed = True
            reason = error
            break
        for row in rows:
            name = row["filename"]
            patch = row.get("patch")
            missing = patch is None
            if missing:
                patch = (f"[patch omitted by GitHub · {row['status']} · "
                         f"+{row['additions']} −{row['deletions']}]")
            rename = f"\nrenamed from {row['previous_filename']}" if row.get("previous_filename") else ""
            text = f"{name}{rename}\n{patch}\n"
            length = len(text.encode())
            if size + length > budget:
                first = name
                limited = True
                break
            files.append((name, text, length, missing))
            size += length
            omitted += missing
        if limited or len(rows) < 100 or len(files) == total:
            break
    if not reason and len(files) >= 3000 and total > len(files):
        reason = "GitHub lists at most 3000 files"

    # Account for the exact footer, including the first unshown path.
    while True:
        shown = len(files)
        partial = failed or (shown != total and not reason and not limited)
        count = f"1-{shown}" if (shown != total or failed) and shown else str(shown)
        footer = "Coverage · " + ("partial · " if partial else "")
        footer += f"files {count} of {total} · {omitted} patches omitted"
        if reason:
            footer += " · " + reason
        if limited:
            footer += f" · stopped at read budget {budget} bytes"
        if shown < total:
            footer += f"\nNot shown · {total - shown} files" + (f", from {first}" if first else "")
        footer += "\n" + git
        if size + len(footer.encode()) <= budget:
            return header + "\n" + "".join(f[1] for f in files) + footer
        if not files:
            raise Failure("BUDGET", bound=budget)
        first, _, length, missing = files.pop()
        size -= length
        omitted -= missing
        limited = True
