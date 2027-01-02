"""One command that sends the same mail to several seats: one direct message each."""

from contextlib import ExitStack, closing, suppress
from dataclasses import dataclass, replace
import json
import re
import shlex

import aos
from aos.core import content, plans
from aos.core.store import Failure, Store, uid

GROUP = 8  # Messages per write. A write has 10 ms of processor time.


@dataclass(frozen=True)
class Many:
    """The prepared command. `posts` holds (seat, alias, plan)."""

    posts: tuple
    retired: tuple  # Aliases that were retired before the first write.
    verb: str
    title: str
    options: tuple
    verbose: bool = False

    def again(self, aliases):
        """A command for the shell that reaches only these seats."""
        dash = ("--",) if self.title.startswith("-") else ()
        return shlex.join(("aos", "inbox", self.verb, *self.options, *dash, *aliases, self.title))


@dataclass
class Outcome:
    rows: list  # dict(seat, message, wake) in the order of the addresses
    retired: list
    unsent: list
    failure: Failure | None = None


def subjects(count):
    """Message IDs with different file locks. Two of one group on the same lock would block each other."""
    found = {}
    while len(found) < count:
        key = uid()
        found.setdefault(content.stripe_for(key + ".r1"), key)
    # The same order in every process prevents a deadlock.
    return [found[stripe] for stripe in sorted(found)]


def save(store, write, posts):
    rows, skipped, last = [], [], []
    keys = subjects(len(posts))
    with store.command(), ExitStack() as stack:
        staged = []
        for key, (seat, alias, plan) in zip(keys, posts):
            files = stack.enter_context(content.publish(store, key, 0, plan.publication.body))
            staged.append((seat, alias, replace(plan, publication=replace(plan.publication, subject=key, files=files))))

        def group(tx, call):
            # A repeated write starts again.
            rows.clear()
            skipped.clear()
            last[:] = [tx]
            for seat, alias, plan in staged:
                if tx.db.execute("SELECT retired FROM seats WHERE id=?", (seat,)).fetchone()[0] is not None:
                    skipped.append(alias)
                    continue
                receipt = plans.apply(tx, plan, None, call)
                rows.append(dict(seat=alias, message=receipt["label"], wake=""))

        try:
            write(group)
        except Failure as error:
            if not error.details.get("unknown"):
                raise
            # The commit has no answer. Look for the messages in the file.
            with closing(Store(store.root, store.project)) as check:
                if not check.db.execute("SELECT 1 FROM messages WHERE id IN (SELECT value FROM json_each(?))",
                                        (json.dumps(keys),)).fetchone():
                    raise
            # The store did not see this commit, so it did not pass on the wakes.
            store.wake_targets.update(last[0].wake_targets)
            store.told.update(last[0].told)
        for _, alias, plan in staged:
            if alias in skipped:
                # No message refers to this text. The lock of its file is still ours.
                for file in plan.publication.files:
                    # The messages are saved. The sweep removes what stays here.
                    with suppress(OSError):
                        (store.root / file.name).unlink()
    return rows, skipped


def send(store, many, write):
    out = Outcome([], list(many.retired), [])
    for start in range(0, len(many.posts), GROUP):
        try:
            rows, skipped = save(store, write, many.posts[start:start + GROUP])
        except (Failure, OSError) as error:
            out.failure = error if isinstance(error, Failure) else Failure("STORAGE", message=str(error))
            out.unsent = [alias for _, alias, _ in many.posts[start:]]
            break
        out.rows += rows
        out.retired += skipped
    if out.failure and not out.rows:
        raise out.failure
    if not out.rows:
        raise nothing(f"all {len(out.retired)} seats are retired")
    return out


def nothing(reason):
    return Failure("USAGE", message="nothing sent · " + reason, next="aos seat list")


ALIAS = re.compile(r"(?:woke )?(@[\w-]+-\d+)(?![\w-])")
BUDGET = "not woken · wake budget"


def wakes(out, texts, quiet):
    """Give each row its wake result. Return the other lines, such as alerts to a supervisor."""
    rows = {row["seat"]: row for row in out.rows}
    for kind, names in quiet.items():
        for alias in names:
            if alias in rows:
                rows[alias]["wake"] = kind
    extra = []
    for text in texts:
        match = ALIAS.match(text)
        if not match or match[1] not in rows:
            extra.append(text)
        elif text.startswith("woke "):
            rows[match[1]]["wake"] = "woke"
        else:
            rows[match[1]]["wake"] = text.partition(" · ")[2]
    return extra


def later(out):
    """Seats that got no wake, for lack of time or because the database was busy."""
    return [row["seat"] for row in out.rows if row["wake"].startswith((BUDGET, "wake state unavailable"))]


def continued(out, aliases, started):
    for row in out.rows:
        if row["seat"] in aliases:
            row["wake"] = "wake later" if started else BUDGET


def numbers(labels):
    """m901, m902, m903, m907 -> m901-m903, m907"""
    runs = []
    for number in sorted(int(label[1:]) for label in labels):
        if runs and runs[-1][1] == number - 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(f"m{a}" if a == b else f"m{a}-m{b}" for a, b in runs)


def receipt(many, out, extra=()):
    """Count good results. Name every other seat."""
    saved = numbers(row["message"] for row in out.rows)
    total = len(out.rows) + len(out.unsent)
    lines = [f"{len(out.rows)} of {total} saved · {saved}" if out.failure else f"{len(out.rows)} saved · local DM · {saved}"]
    good = ("listening", "busy", "woke")
    other = {}
    if many.verbose:
        lines += [f"{row['seat']} · {row['message']} · {row['wake'] or 'saved'}" for row in out.rows]
    else:
        counts = [f"{kind} {n}" for kind in good if (n := sum(row["wake"] == kind for row in out.rows))]
        if counts:
            lines.append(" · ".join(counts))
        for row in out.rows:
            if row["wake"] and row["wake"] not in (*good, "wake later"):
                other.setdefault(row["wake"], []).append(row["seat"])
        lines += [f"{', '.join(names)} · {reason}" for reason, names in other.items()]
    if waiting := [row["seat"] for row in out.rows if row["wake"] == "wake later"]:
        lines.append(f"wake later {', '.join(waiting)} · AOS continues in the background")
    if out.retired:
        lines.append(f"skipped {', '.join(out.retired)} · retired")
    lines += extra
    if out.unsent:
        lines.append("not sent " + ", ".join(out.unsent))
        if "--body-file=-" in many.options:
            lines.append("The command below reads the text from stdin. Give the same text again.")
    return "\n".join(lines)


def result(many, out, extra, structured):
    data = dict(saved=out.rows, skipped=out.retired, unsent=out.unsent, notes=list(extra))
    if out.failure:
        if aos.remote:
            aos.remote.partial = True
        raise Failure(out.failure.code, message=receipt(many, out, extra), next=many.again(out.unsent),
                      **(data if structured else {}))
    return data if structured else receipt(many, out, extra)
