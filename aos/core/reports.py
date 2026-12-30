"""Read-only projections of the coordination and provider state."""

import json
import time
from . import waits, mail, views, verdicts
from .seats import missing_link
lazy from . import polling


class CompactCount(str):
    """Summary to retain when report details are truncated."""


def scope(db, address):
    kind, _, value = address.partition(":")
    if kind == "board":
        return {
            r[0]
            for r in db.execute(
                "SELECT topic FROM linked_topics WHERE board=?", (value,)
            )
        } | {address}
    if kind == "lane":
        return {
            r[0]
            for r in db.execute(
                "SELECT topic FROM linked_topics WHERE board=? AND lane=?",
                value.split("/", 1),
            )
        } | {address}
    if address.startswith("@"):
        return {
            r[0]
            for r in db.execute(
                """SELECT topic FROM assignment_scopes x JOIN assignments a ON a.id=x.assignment
           JOIN seats s ON s.id=a.claimant WHERE s.alias=?""",
                (address,),
            )
        }
    return {address}


def uncovered(db, address, owner):
    """Newest completed owner assignment in scope for each open, uncovered topic."""
    board, _, lane = address.split(":", 1)[1].partition("/")
    return dict(db.execute("""
        SELECT x.topic,a.id FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id
        JOIN topics t ON t.id=x.topic
        WHERE a.board=? AND (?='' OR a.lane=?) AND a.role=? AND a.status='done'
          AND (t.id LIKE 'pr:%' OR t.id LIKE 'issue:%') AND t.ended_at IS NULL
          AND EXISTS (SELECT 1 FROM feeds f WHERE f.topic=t.id)
          AND NOT EXISTS (SELECT 1 FROM assignment_scopes y JOIN assignments b ON b.id=y.assignment
                          WHERE y.topic=t.id AND b.role=a.role AND b.status IN ('pending','claimed'))
        ORDER BY a.updated,a.created,a.rowid""", (board, lane, lane, owner)))


def coordination(db, address, grace=120, machine=None, leads=("director", "coordinator"), *,
                 draft=False, park_owner="owner", omitted=None, owner="owner"):
    now = time.time()
    topics = scope(db, address)
    direct = address.startswith("@")
    board = address[6:] if address.startswith("board:") else None
    unowned = uncovered(db, address, owner) if omitted is not None else {}
    people = set()
    pending = set()
    assignments = []
    obligations = []
    for row in db.execute("""SELECT a.*,x.topic,s.alias FROM assignments a JOIN assignment_scopes x
      ON x.assignment=a.id LEFT JOIN seats s ON s.id=a.claimant ORDER BY a.created"""):
        if row["topic"] not in topics or (direct and row["alias"] != address):
            continue
        if address.startswith("board:") and row["board"] != address[6:]:
            continue
        if (
            address.startswith("lane:")
            and address != f"lane:{row['board']}/{row['lane']}"
        ):
            continue
        people.add(row["claimant"])
        latest = unowned.get(row["topic"]) if row["role"] == owner else None
        alert = latest is not None and row["id"] == latest
        done = row["status"] == "done" and row["alias"]
        old = row["updated"] and 0 < row["updated"] < now - 4 * 3600
        if omitted is not None and not alert and ((done and (latest or old)) or (row["status"] == "withdrawn" and old)):
            key = "assignments" if done else "withdrawn"
            omitted[key] = omitted.get(key, 0) + 1
            continue
        assignments.append(
            f"{row['id']} {row['topic']} · {row['role']} · {row['status']} {row['alias'] or ''} · {row['brief'] or ''}"
            + (" · open, no owner" if alert else "")
        )
        if draft:
            assignments[-1] = f"{row['id']} {row['topic']}" + (
                f" · {row['role']} · {row['status']} {row['alias'] or ''} · lane {row['lane'] or '-'}"
            )
    for row in db.execute(
        """SELECT o.seat,s.alias,m.topic,m.number,p.kind,p.rev,p.title,p.author,
        o.needs_response AS reply
        FROM obligations o JOIN messages m ON m.id=o.subject AND m.rev=o.rev JOIN mail p ON p.subject=o.subject AND p.rev=o.rev
        JOIN seats s ON s.id=o.seat WHERE o.closed IS NULL AND o.expires>? ORDER BY o.seq""",
        (now,),
    ):
        if row["alias"] != address if direct else row["topic"] not in topics:
            continue
        people.add(row["seat"])
        pending.add(row["seat"])
        obligations.append(
            f"{mail.label(row['number'], row['rev'], row['kind'])} · {row['alias']} · {row['author']} · {row['title']}"
            + (" · reply required" if row["reply"] else "")
        )
        if draft:
            obligations[-1] = (f"{mail.label(row['number'], row['rev'], row['kind'])} · {row['alias']} · {row['topic']}"
                               + (" · reply required" if row["reply"] else ""))
    if board is not None:
        people.update(row[0] for row in db.execute(
            """SELECT seat FROM subscriptions WHERE topic IN (SELECT value FROM json_each(?))
               UNION SELECT m.seat FROM members m JOIN seats s ON s.id=m.seat
               WHERE m.board=? AND s.role IN (?,?)""",
            (json.dumps(list(topics)), board, *leads),
        ))
        people.update(row[0] for row in db.execute(
            "SELECT parent FROM seats WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(people)),),
        ))
    hidden = views.quiet_retired(db) if omitted is not None else set()
    parking_cache = {}
    seats = []
    for row in db.execute(
        """SELECT s.*,p.alias AS supervisor,
       EXISTS(SELECT 1 FROM current_obligations o WHERE o.seat=s.id AND closed IS NULL AND expires>?) AS pending
       FROM presence s LEFT JOIN seats p ON p.id=s.parent WHERE s.alias IS NOT NULL ORDER BY s.number""",
        (now,),
    ):
        if direct and row["alias"] != address:
            continue
        if (
            not direct
            and row["id"] not in people
            and not address.startswith("lane:")
        ):
            continue
        if row["id"] in hidden:
            omitted["seats"] = omitted.get("seats", 0) + 1
            continue
        parking = waits.parked(db, row, park_owner, cache=parking_cache)
        listener = waits.describe(row, grace, machine, show_thread=not draft, parking=parking)
        if not draft:
            listener += missing_link(db, row)
        away = waits.away(row, machine)
        no_waiter = not away and not parking and not row["retired"] and not waits.refresh_failed(row) and not waits.will_resume(row) and not (row["process"] and waits.live(row))
        if draft:
            age = now - row["last_seen"] if row["last_seen"] is not None else None
            seen = "unknown" if age is None else f"{int(age)}s ago"
            if no_waiter:
                listener += " · " + ("open work, " if row["id"] in pending else "") + "no waiter"
            listener += views.control_summary(db, row["id"], board)
            seats.append(f"{row['alias']} · {row['role']} · {listener} · last seen {seen}"
                         + (f" · STALE · inspect: aos report {row['alias']}" if not away and not parking and not row["retired"] and (age is None or age > grace) else ""))
            continue
        gap = None
        if row["role"] in leads and not row["retired"] and not away:
            gap = waits.lead_gap(db, row["id"], row["execution"], leads, owner, diagnostic=True)
        if gap is not None:
            listener += f" · {gap} · needs attention"
        elif no_waiter:
            if row["last_seen"] is not None and now - row["last_seen"] >= grace:
                listener += f" · idle {int(now - row['last_seen'])}s"
            open_work = row["id"] in pending if board is not None else row["pending"]
            listener += " · " + ("open work, " if open_work else "") + "no waiter"
        seats.append(
            f"{row['alias']} · {row['role'] or 'unbound'} · {listener} · execution {row['execution']} · last seen {row['last_seen']} · parent {row['supervisor'] or '-'} · {row['gap'] or ''}"
            + (" · deaf" if row["deaf_since"] else "")
            + views.control_summary(db, row["id"], board)
        )
    return assignments, obligations, seats


def pr_author(db, action):
    """Prefer the observed login, then the account on a confirmed creation."""
    row = db.execute(
        """SELECT json_extract(details,'$.author') AS login FROM facts
           WHERE provider=? AND topic=? AND kind='state' AND deleted=0
             AND resource LIKE ? AND login IS NOT NULL
           UNION ALL
           SELECT json_extract(t.intent,'$.account') FROM workflow w
           JOIN attempts t ON t.operation=w.operation
           WHERE w.topic=? AND w.category='created' AND t.status='confirmed'
             AND json_extract(t.intent,'$.provider')=?
             AND json_extract(t.intent,'$.repo_id')=? LIMIT 1""",
        (
            action.provider,
            action.topic,
            f"{action.repo_id}/pr/%",
            action.topic,
            action.provider,
            action.repo_id,
        ),
    ).fetchone()
    return row[0] if row else None


def facts(db, address):
    return [
        (kind, json.loads(data))
        for kind, data in db.execute(
            "SELECT kind,details FROM facts WHERE topic=? AND deleted=0 AND kind!='pin' ORDER BY kind,object",
            (address,),
        )
    ]


def outbox(db, providers):
    """Unsettled deliveries and the reason each needs operator attention."""
    for row in db.execute("""SELECT o.id,o.created,o.status,o.destination,o.stop,o.quarantine,
          (SELECT count(*) FROM attempts WHERE operation=o.id) AS attempts,
          (SELECT proof FROM evidence WHERE operation=o.id ORDER BY observed DESC LIMIT 1) AS proof
          FROM outbox o WHERE (o.status!='confirmed' OR o.quarantine) AND o.stop IS NOT 'expired' AND o.stop IS NOT 'resolved' AND o.expires>unixepoch('subsec') ORDER BY o.created"""):
        provider, account, target = json.loads(row["destination"])
        if not account:
            reason = "missing account"
        elif provider not in providers.values():
            reason = "missing provider " + provider
        elif row["stop"]:
            reason = row["stop"]
        elif row["quarantine"]:
            reason = "quarantined"
        elif row["status"] == "rejected":
            reason = row["proof"]
        else:
            reason = None
        yield dict(row, target=target, reason=reason)


def health(db, address, providers):
    topics = scope(db, address)
    feeds = [
        dict(r)
        for r in db.execute(f"""SELECT f.topic,f.observed,f.coverage,f.error,f.failures,s.due,s.complete,s.cursor,
      json_extract(f.spec,'$.host') AS host,coalesce({polling.IDLE},0) AS idle,
      {polling.REST} AS rest FROM feeds f JOIN sources s ON s.id=f.id ORDER BY f.topic""")
        if r["topic"] in topics
    ]
    board = address[6:] if address.startswith("board:") else None
    foreground = [
        r[0]
        for r in db.execute(
            """SELECT DISTINCT operation FROM attempts a WHERE status IN ('uncertain','started')
               AND NOT EXISTS(SELECT 1 FROM outbox o WHERE o.id=a.operation)
               AND (? IS NULL OR EXISTS(SELECT 1 FROM actions x WHERE x.id=a.operation AND x.board=?))""",
            (board, board),
        )
    ]
    return feeds, list(outbox(db, providers)), foreground


def review_lines(db, topic, head, coverage, accounts, required=1, independent=True, *, structured=False):
    lines = [f"Reviews at head {head} · feed {coverage}"]
    if coverage != "complete":
        lines.append("GitHub reviews may be missing")
    expected = {}
    roles = {}
    for row in db.execute(
        """SELECT DISTINCT a.*,s.alias FROM assignments a
           JOIN assignment_scopes x ON x.assignment=a.id LEFT JOIN seats s ON s.id=a.claimant
           WHERE x.topic=? OR x.topic IN (SELECT issue FROM issue_links WHERE pr=?)
           ORDER BY a.created""", (topic, topic)
    ):
        role = row["role"]
        if row["claimant"]:
            roles[row["claimant"]] = role
        if role in ("reviewer", "security-reviewer") and row["status"] in ("pending", "claimed"):
            owner = f" by {row['alias']}" if row["alias"] else ""
            expected[role] = f" · assignment {row['id']} {row['status']}{owner}"
    history = db.execute(
        """SELECT sha FROM (
             SELECT head AS sha,at FROM workflow WHERE topic=? AND category='review'
             UNION ALL SELECT json_extract(details,'$.head'),unixepoch(updated,'subsec') FROM facts
             WHERE topic=? AND kind='review' AND deleted=0
           ) WHERE sha IS NOT NULL AND sha!=? GROUP BY sha ORDER BY max(at) DESC""",
        (topic, topic, head)
    )
    approved = set()
    seen_roles = set()
    requests = {(r.key, r.head): r for r in verdicts.requests(db, topic)}
    for sha in [head, *(r[0] for r in history)]:
        evidence = {}
        reviews, _ = verdicts.current(db, topic, sha, evidence=evidence)
        # Structured reports retain the original role-based output.
        # A comment sign-off counts as a review. Its warning is only about the native approval.
        if sha == head and required and (structured or any(
            not warning.startswith("Comment sign-off")
            for warning in review_warnings(db, topic, reviews, required, independent)
        )):
            expected.setdefault("reviewer", "")
        # History keeps one line per role. A plain comment must not hide a verdict.
        for actor, (name, state, url) in sorted(evidence.items(), key=lambda row: row[1][1] == "commented"):
            if actor.startswith("remote:"):
                matches = sorted(k for k, v in accounts.items() if v.casefold() == name.casefold())
                role = "remote"
                if matches:
                    role = matches[0] if len(matches) == 1 else "account shared by " + ", ".join(matches)
            else:
                if actor not in roles:
                    seat = db.execute("SELECT role FROM seats WHERE id=?", (actor,)).fetchone()
                    roles[actor] = seat[0] if seat else "unknown"
                role = roles[actor]
            if sha != head and role in seen_roles:
                continue
            seen_roles.add(role)
            suffix = ""
            request = requests.get((actor.removeprefix("remote:seat:"), sha))
            if sha == head and request and not request.open and state == "changes_requested":
                suffix = " · " + request.outcome
            elif sha != head:
                if request and (state == "changes_requested" or state == "dismissed" and request.url == url):
                    state, suffix = "changes_requested", f" at {sha} · {request.outcome}"
                else:
                    suffix = f" at {sha} · historical"
            if not suffix and state in ("approved", "approved-comment"):
                approved.add(role)
            lines.append(f"{role} · {name or actor} · {state}{suffix}" + (f" · {url}" if url else ""))
    for role, detail in expected.items():
        if role not in approved:
            lines.append(f"{role} · missing{detail}")
    return lines


def test_lines(db, topic, head, coverage, compared, annotate=None):
    rows = facts(db, topic)
    state = next((v for k, v in rows if k == "state" and v.get("head") == head), {})
    base = f"base {state.get('target') or 'unknown'} {state.get('base_sha') or 'unknown'}"
    if state.get("base_sha") and compared:
        base += f" (live tip, {max(0, int(time.time() - compared))}s ago)"
    if state.get("behind_by") is not None:
        base += f" · behind {state['behind_by']}"
    lines = [f"Tests at head {head} · {base} · feed {coverage}"]
    details = {}
    _, checks = verdicts.current(db, topic, head, details=details)
    labels = annotate(rows, head, checks, details) if annotate else {}
    for name, result in checks.items():
        data = details[name]
        run_base = "base at run " + data["base"] if data.get("base") else "base unknown"
        parts = [data.get("type", "check"), name, result, labels.get(name), run_base, data.get("url")]
        if data.get("publisher"):
            parts.append("published by " + data["publisher"])
        lines.append(" · ".join(filter(None, parts)))
    if coverage != "complete":
        lines.append(f"Checks may be missing · feed {coverage}")
    elif checks:
        passed = sum(result in verdicts.PASSING for result in checks.values())
        lines.append(f"Checks · {passed}/{len(checks)} passing")
    return lines


def issue_sets(db, topic, head):
    linked = {r[0] for r in db.execute("SELECT issue FROM issue_links WHERE pr=?", (topic,))}
    row = db.execute(
        """SELECT details,seen FROM facts WHERE topic=? AND kind='state' AND deleted=0
           AND json_extract(details,'$.head')=? ORDER BY seen DESC LIMIT 1""", (topic, head)
    ).fetchone()
    facts = json.loads(row[0]) if row else {}
    age = max(0, int(time.time() - row[1])) if row else None
    return linked, facts, age


def external_issue(issue, repos):
    if "#" in issue:
        repo, number = issue[6:].split("#")
        if repo not in repos:
            return f"repository not on a board · check: gh issue view {number} --repo {repo}"


def issue_lines(db, topic, head, repos, *, preflight=False, target=""):
    linked, facts, age = issue_sets(db, topic, head)
    closing = facts.get("closing")
    complete = facts.get("closing_complete")
    default = facts.get("default_branch")
    target = target or facts.get("target")
    lines = []
    check = ""
    if "#" in topic:
        repo, number = topic[3:].split("#")
        check = f" · check: gh pr view {number} --repo {repo} --json closingIssuesReferences"
    if closing is None:
        lines.append("Closing references unknown" + check)
    else:
        coverage = "complete" if complete else "partial"
        header = f"closing references {coverage} · age {age}s"
        if default and target == default:
            header += f" · target {target} is the default branch"
        lines.append(header + (check if preflight or not complete else ""))
        if default and target and target != default:
            lines.append(f"Target {target} is not the default branch {default} · GitHub closes nothing on merge")
    closing = set(closing or ())
    for issue in sorted(linked | closing):
        if issue in closing and issue in linked:
            label = "linked · closing"
        elif issue in closing:
            label = "closing · not linked"
            if target == default:
                label += " · GitHub closes it on merge"
        else:
            label = "linked · " + ("not closing · stays open after merge" if complete else "closure unknown")
        external = external_issue(issue, repos)
        if external:
            label += " · " + external
        if not preflight or external or issue not in linked or issue not in closing:
            lines.append(f"{issue} · {label}")
    return lines if preflight else ["Issues · " + lines[0], *lines[1:]]


def repeated(db, row):
    """A new operation must confirm the same recorded request, including its parameters."""
    return db.execute("""
        SELECT 1 FROM actions a INDEXED BY foreground_subject JOIN attempts t ON t.operation=a.id
        WHERE a.provider=? AND a.resource=? AND a.action=? AND a.created>?
          AND a.board=? AND a.subject=? AND a.head IS ? AND a.target IS ?
          AND t.status='confirmed' AND t.quarantine=0 AND a.mismatched_target IS NULL
          AND CASE WHEN json_valid(t.intent) AND json_valid(?) THEN
              json_remove(t.intent,'$.operation','$.params.github_date')=
              json_remove(?,'$.operation','$.params.github_date') END LIMIT 1""",
        (row["provider"], row["resource"], row["action"], row["created"], row["board"],
         row["subject"], row["head"], row["target"], row["intent"], row["intent"])).fetchone()


def workflow(db, address, review=(), repos=(), accounts=(), annotate=None, *, compact=False, structured=False):
    from . import board

    topics = scope(db, address)
    boards = {
        row[0]
        for row in db.execute(
            "SELECT board FROM linked_topics WHERE topic=?", (address,)
        )
    }
    if address.startswith(("board:", "lane:")):
        boards.add(address.split(":")[1].split("/")[0])
    lines = []
    limit = "" if compact else "LIMIT 100"
    for row in db.execute(
        f"""SELECT d.*,m.title,s.alias FROM active_directives d
       JOIN mail m ON m.subject=d.subject AND m.rev=d.rev JOIN seats s ON s.id=d.author
       WHERE d.board IN (SELECT value FROM json_each(?))
         AND (? OR d.scope IN (SELECT value FROM json_each(?)) OR d.scope='board:'||d.board
              OR (d.kind='hold' AND d.scope IN (SELECT issue FROM issue_links WHERE pr=?)))
       ORDER BY d.number DESC {limit}""",
        (
            json.dumps(list(boards)),
            address.startswith("board:"),
            json.dumps(list(topics)),
            address,
        ),
    ):
        suffix = (
            " (linked)"
            if address.startswith("pr:") and row["scope"].startswith("issue:")
            else ""
        )
        lines.append(
            f"d{row['number']}@{row['rev']} · {row['scope']}{suffix} · {row['title']} · {row['alias']}"
        )
    board_name = address[6:] if address.startswith("board:") else None
    for row in db.execute("SELECT board FROM merge_locks"):
        if board_name is not None and row[0] != board_name:
            continue
        lock = board.reservation(db, row[0])
        if lock and (address.startswith("board:") or lock["subject"] in topics):
            lines.append(
                f"merge lock · board:{row[0]} · {lock['alias']} · {lock['subject']} · generation {lock['generation']} · {lock['operation']} · {lock['status'] or 'reserved'}"
            )
    writes = """FROM actions a JOIN attempts t ON t.operation=a.id
                WHERE (a.board=? OR (? IS NULL AND a.subject IN (SELECT value FROM json_each(?))))"""
    params = (board_name, board_name, json.dumps(list(topics)))
    hidden = 0
    order = "a.created DESC"
    if compact:
        # Apply no history limit to exceptions. A run of successes can bury an old failure.
        settled = """t.quarantine=0 AND a.mismatched_target IS NULL AND (
            t.status='confirmed' OR (t.status='rejected' AND EXISTS (
                SELECT 1 FROM topics WHERE id=a.subject AND ended_at IS NOT NULL
                AND (id LIKE 'pr:%' OR id LIKE 'issue:%'))))"""
        total, hidden = db.execute(
            f"SELECT count(*), count(*) FILTER (WHERE {settled}) {writes}", params
        ).fetchone()
        writes += f" AND ({settled}) IS NOT TRUE"
        order = "(t.status='rejected' AND t.quarantine=0 AND a.mismatched_target IS NULL), " + order
    for r in db.execute(
        f"""SELECT a.*,t.status,t.quarantine,t.intent,
           (SELECT proof FROM evidence WHERE operation=a.id ORDER BY observed DESC LIMIT 1) proof
           {writes} ORDER BY {order} {limit}""", params,
    ):
        if (compact and r["status"] == "rejected" and r["quarantine"] == 0
                and r["mismatched_target"] is None and repeated(db, r)):
            hidden += 1
            continue
        if r["mismatched_target"]:
            lines.append(
                f"Target mismatch · expected {r['target']} · observed {r['mismatched_target']}"
            )
        lines.append(
            f"{r['action']} · {r['id']} · board:{r['board']} · {r['subject']} · {r['status']} · {r['head']} · expected target {r['target']} · {r['proof'] or ''}"
            + (" · quarantined" if compact and r["quarantine"] else "")
            + (" · override" if r["bypass"] else "")
        )
    if hidden:
        note = " (latest 100 writes)" if total > 100 else ""
        lines.append(CompactCount(f"{hidden} settled write{'s' if hidden != 1 else ''} · aos report {address} --verbose{note}"))
    for pr, issue in db.execute(
        "SELECT pr,issue FROM issue_links WHERE pr=? OR issue=?", (address, address)
    ):
        lines.append(f"Link · {pr} · {issue}")
    if address.startswith(("pr:", "issue:")):
        current = db.execute(
            "SELECT head FROM topics WHERE id=?", (address,)
        ).fetchone()
        rows = db.execute(
            """SELECT w.*,s.alias FROM workflow w LEFT JOIN seats s ON w.actor=s.id
               WHERE topic=? ORDER BY at DESC LIMIT 100""",
            (address,),
        ).fetchall()
        head = (current and current[0]) or next(
            (r["head"] for r in rows if r["head"]), None
        )
        requests = {r.ref: r for r in verdicts.requests(db, address)}
        for row in rows:
            old = row["head"] and row["head"] != head
            request = requests.get(row["event"])
            outcome = request.outcome if request and (old or not request.open) else "historical" if old else ""
            detail = row["detail"]
            if row["category"] in ("review", "check"):
                data = json.loads(detail)
                detail = " · ".join(
                    x
                    for x in (
                        data["verdict"],
                        data["context"],
                        data["proof"],
                        data["url"],
                    )
                    if x
                )
            lines.append(
                f"{row['kind']} · {detail} · {row['head']} · {row['alias'] or row['actor']}"
                + (" · " + outcome if outcome else "")
            )
        if address.startswith("pr:"):
            lines.append(
                "Head · "
                + (head or "unknown")
                + " · target retargeting remains possible after preflight"
            )
            if head:
                feed = db.execute(
                    "SELECT coverage,cursor FROM feeds WHERE topic=?", (address,)
                ).fetchone()
                coverage = feed[0] if feed and feed[0] in ("complete", "scanning") else "partial"
                cursor = json.loads(feed[1]) if feed and feed[1] else {}
                compared = cursor.get("freshness", {}).get("at") if isinstance(cursor, dict) else None
                lines.extend(review_lines(db, address, head, coverage, dict(accounts), *review, structured=structured))
                lines.extend(test_lines(db, address, head, coverage, compared, annotate))
            lines.extend(missing(db, address, head, *review))
            lines.extend(issue_lines(db, address, head, repos))
    return lines or ["No recorded workflow changes"]


def requests_first(warnings):
    """An open change request is the first thing a merger must see."""
    warnings.sort(key=lambda line: not line.startswith("Changes requested"))


def review_warnings(db, topic, reviews, required, independent):
    warnings = []
    approved = {actor for actor, (_, state) in reviews.items() if state == "approved"}
    # Ending a claim stops notices without erasing who owned the reviewed work.
    owners = verdicts.owners(db, topic, include_completed=True)
    count = len(approved)
    if required and not approved:
        signoffs = [
            f"Comment sign-off by {name} · no native approval"
            for name, state in reviews.values()
            if state == "approved-comment"
        ]
        warnings.extend(signoffs or ["Missing review evidence"])
    if required > 1 and count < required:
        warnings.append(f"Review evidence {count}/{required} reviewers")
    if independent and (
        not owners
        or not any(
            actor not in owners and not actor.startswith("remote:")
            for actor, (_, state) in reviews.items()
            if state in ("approved", "approved-comment")
        )
    ):
        warnings.append("Missing independent review evidence")
    return warnings


def missing(db, topic, head, required=1, independent=True, *, require_ready=True, test_hint=None):
    if not head:
        return ["Head unknown · evidence not checked"]
    reviews, checks = verdicts.current(db, topic, head)
    # The current head only changes the wording. It never decides whether a request is open.
    requests = [request for request in verdicts.requests(db, topic) if request.open]
    warnings = [f"Changes requested by {request.name} at head" for request in requests if request.head == head]
    warnings.extend(
        f"Changes requested by {request.name} at {(request.head or 'unknown')[:7]} · {request.outcome}"
        for request in requests if request.head != head
    )
    warnings.extend(
        f"Failed check {name} at head"
        for name, state in checks.items()
        if state in verdicts.FAILED
    )
    for kind, data in facts(db, topic):
        if kind != "state" or data.get("head") != head or not data.get("behind_by"):
            continue
        target = data["target"]
        if data.get("strict") is not True:
            policy = (
                "up-to-date branches not required"
                if data.get("strict") is False
                else "up-to-date requirement unknown"
            )
            warnings.append(
                f"Head behind base {target} by {data['behind_by']} · {policy} · recheck the integrated tree"
            )
        lower = db.execute(
            """SELECT topic FROM facts WHERE kind='state' AND deleted=0 AND topic!=?
               AND topic LIKE 'pr:%'
               AND json_extract(details,'$.branch')=? AND json_extract(details,'$.head')=?
               AND json_extract(details,'$.state')='open'
               AND json_extract(details,'$.head_repo')=? LIMIT 1""",
            (topic, target, data.get("base_sha"), data.get("base_repo")),
        ).fetchone()
        if lower:
            warnings.append(
                f"Stack ancestry break · {topic} does not contain {lower[0]} ({target})"
            )
    warnings.extend(review_warnings(db, topic, reviews, required, independent))
    if not checks:
        if require_ready:
            warnings.append("Missing test evidence")
        elif test_hint:
            warnings.append(test_hint)
    if require_ready and not db.execute(
        "SELECT 1 FROM workflow WHERE topic=? AND head=? AND category='ready'",
        (topic, head),
    ).fetchone():
        warnings.append("Readiness not recorded")
    return warnings


def handoff(db, req, now, machine, park_owner="owner"):
    """Project public identifiers and state only. Exclude free-form payloads."""
    from . import board

    address = req.address
    name = address[6:]
    assignments, obligations, seats = coordination(db, address, req.grace, machine, req.leads, draft=True, park_owner=park_owner)
    controls, blockers, operations, gaps, health_lines = [], [], [], [], []
    for r in db.execute("""SELECT d.*,s.alias FROM active_directives d JOIN seats s ON s.id=d.author
                            WHERE d.board=? ORDER BY d.number DESC""", (name,)):
        line = f"d{r['number']}@{r['rev']} · {r['kind']} · {r['scope']} · {r['code']} · by {r['alias']}"
        controls.append(line)
        if r["kind"] in ("hold", "defer"):
            blockers.append(line)
    if lock := board.reservation(db, name):
        blockers.append(f"Merge lock · {lock['subject']} · {lock['alias']} · {lock['operation']}")
    for r in db.execute("""SELECT a.*,t.status FROM actions a JOIN attempts t ON t.operation=a.id
                            WHERE a.board=? AND t.status IN ('started','uncertain') ORDER BY a.created""", (name,)):
        operations.append(f"{r['action']} · {r['id']} · {r['subject']} · {r['status']} · head {r['head']}"
                          f" · inspect: aos {r['action']} --inspect {r['id']}")
    prs = db.execute("""SELECT id,head FROM topics WHERE id LIKE 'pr:%' AND ended_at IS NULL
                        AND id IN (SELECT topic FROM linked_topics WHERE board=?) ORDER BY id""", (name,)).fetchall()
    for topic, head in prs[:20]:
        warnings = missing(db, topic, head, *req.review)
        if warnings:
            # Review names, branch names and provider check labels may identify accounts.
            safe = [next((prefix for prefix in ("Changes requested", "Comment sign-off", "Failed check",
                    "Head behind base", "Stack ancestry break") if w.startswith(prefix)), w) for w in warnings]
            gaps.append(f"{topic} · head {head or 'unknown'} · " + " · ".join(safe))
    if len(prs) > 20:
        gaps.append(f"{len(prs)-20} more PRs · inspect: aos report pr:<n>")
    until = polling.limited(polling.root_of(db))
    if until:
        health_lines.append(polling.notice(until))
    for r in db.execute(f"""SELECT f.topic,f.coverage,f.observed,s.complete,coalesce({polling.IDLE},0) AS idle
                            FROM feeds f JOIN sources s ON s.id=f.id
                            WHERE f.topic=? OR f.topic IN (SELECT topic FROM linked_topics WHERE board=?)
                            ORDER BY f.topic""", (address, name)):
        stale = not r["idle"] and (
            not r["complete"] or not r["observed"] or now - r["observed"] > req.freshness)
        health_lines.append(f"{r['topic']} · coverage {r['coverage']}"
                            + (f" · STALE · inspect: aos report {r['topic']}" if stale else ""))
    return dict(board=name, now=now, facts={
        "Controls": controls, "Lanes": list(req.lanes), "Assignments and owners": assignments,
        "Open questions and obligations": obligations, "Seats and waits": seats,
        "Blockers and holds": blockers, "Uncertain operations": operations,
        "Evidence gaps": gaps, "Source health": health_lines,
    })
