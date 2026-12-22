"""Compare before each write. Inspection uses only the read side of the forge."""

from aos.sdk import Outcome
from . import test_evidence as evidence


def publish(forge, action, inspect=False):
    repo, head = action["repo"], action["head"]
    number = action["topic"].split("#")[-1].removeprefix("pr:")
    login = action["account"].casefold()
    params = action["params"]
    records = params["records"]
    writes = sent = 0
    verifying = inspect

    def comment():
        own = None
        for item in forge.comments():
            if item["user"]["login"].casefold() != login:
                continue
            body = item["body"]
            if not body.startswith(evidence.HEADER):
                continue
            try:
                parsed = evidence.parse(body, repo, number)
            except (ValueError, OverflowError):
                raise ValueError("cannot safely edit " + item["html_url"])
            if own is None:
                own = item, parsed
        return own or (None, [])

    def statuses():
        newest = {}
        for item in forge.statuses():
            if item["creator"]["login"].casefold() == login:
                newest.setdefault(item["context"], item)
        return newest

    def expected(url):
        latest = {r["suite"]: r for r in reversed(records)}
        for check in params["checks"]:
            context = check["context"]
            r = latest[context.removeprefix("test-broker/")]
            yield dict(context=context, state=check["state"],
                       description=evidence.description(r), target_url=url)

    def matches(actual, wanted):
        return all(actual.get(k) == v for k, v in wanted.items())

    try:
        forge.identity()
        if not inspect:
            observed = forge.head()
            if observed != head:
                return Outcome("rejected", "head moved to " + observed)
        item, stored = comment()
        if not inspect:
            merged = evidence.merge(stored, records, head)
            # Never send a status that contradicts the resulting history, or
            # write an intent that the bounded comment cannot confirm.
            winners = {r["suite"]: r for r in reversed(merged)}
            for r in records:
                if r not in merged:
                    raise ValueError(f"{r['suite']} run {r['run']} falls outside the newest three")
            for suite, local in {r["suite"]: r for r in reversed(records)}.items():
                if winners[suite] != local:
                    raise ValueError(f"{suite} has a newer run {winners[suite]['run']} at {head}")
            body = evidence.render(merged, repo, number)
            if not item or item["body"] != body:
                writes += 1
                item = forge.save(item, body)
            current = statuses()
            for wanted in expected(item["html_url"]):
                if not matches(current.get(wanted["context"], {}), wanted):
                    writes += 1
                    forge.post(wanted)
                    sent += 1
            verifying = True
            item, stored = comment()
        url = item["html_url"] if item else ""
        current = statuses()
        found = sum(r in stored for r in records)
        matching = sum(matches(current.get(w["context"], {}), w) for w in expected(url))
        needed = len(params["checks"])
        if found == len(records) and matching == needed:
            proof = f"evidence {url} · statuses {sent}/{needed}"
            if not inspect and not writes:
                proof += " · unchanged"
            return Outcome("confirmed", proof, url=url)
        if not inspect:
            return Outcome("uncertain", "publication not confirmed")
        partial = found or matching
        proof = (f"partial: missing {len(records)-found} records, {needed-matching} statuses"
                 if partial else "no publication")
        return Outcome("absent", proof, True)
    except Refused as exc:
        return Outcome("uncertain" if inspect else "rejected", str(exc))
    except (ValueError, OSError, KeyError, TypeError, OverflowError) as exc:
        return Outcome("uncertain" if verifying or writes else "rejected",
                       str(exc) if isinstance(exc, (ValueError, Unavailable)) else "publication unavailable")


class Refused(Exception):
    pass


class Unavailable(OSError):
    pass
