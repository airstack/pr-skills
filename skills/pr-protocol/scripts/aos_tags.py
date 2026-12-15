"""Public action codec shared by board, briefs and shell consumers."""

import json
import re
import sys
import subprocess

import aos_binding
import aos_state
import aos_tags_v1

TAG = re.compile(r"^[ \t]*<!-- @aos action=(\S+) ([^\r\n]*?)-->", re.M)
SIG = re.compile(r"(?:\r?\n)+<!-- @aos-sig -->(?:(?!<!--)[^\r\n])*<!-- @aos-sig-end -->[ \t\r\n]*\Z")
DEFAULT = "– From {SKILL} | {MODEL} on {EFFORT} | {AGENT_SHORT}@{MACHINE}"
GENERATED = re.compile(r"s-([0-9a-f]{24})")


def short(seat_id):
    """Display form of a seat ID for the footer only. Never resolve a seat from it (#224)."""
    m = GENERATED.fullmatch(seat_id)
    return "s-" + m[1][:8] if m else seat_id


def clean(body):
    m = TAG.search(body)
    if not m:
        return body
    fields = dict(x.split("=", 1) for x in m[2].split() if "=" in x)
    if fields.get("v", "1") == "1":
        lines = body.rstrip().splitlines()
        if lines and lines[-1] == fields.get("agent"):
            return "\n".join(lines[:-1]).rstrip()
        return body
    return SIG.sub("", body)


def normalize(body, data, number=None):
    def decode(m):
        pairs = [x.split("=", 1) for x in m[2].split() if "=" in x]
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise aos_tags_v1.Malformed("duplicate action field")
        v = fields.get("v", "1")
        if v not in ("1", "2"):
            raise ValueError("unknown action version")
        if data is not None and not fields.get("agent"):
            raise aos_tags_v1.Malformed("missing action owner")
        if v == "1" and data is not None:
            for k in ("agent", "for"):
                if k in fields:
                    fields[k] = aos_tags_v1.owner(fields[k], data, number)
        if v == "2" and data is not None:
            seat = data["seats"].get(fields.get("agent"))
            if not seat or seat["skill"] != fields.get("skill"):
                raise aos_tags_v1.Malformed("unknown v2 seat or role mismatch")
            if "for" in fields and fields["for"] not in data["seats"] and fields["for"] not in data["history"]:
                raise aos_tags_v1.Malformed("unresolved recovery target")
        if v == "2" and fields.get("agent", "").startswith("hist-"):
            raise aos_tags_v1.Malformed("historical key cannot post")
        return "<!-- @aos action=" + m[1] + " " + " ".join(f"{k}={val}" for k, val in fields.items()) + " -->"

    return TAG.sub(decode, clean(body), count=1)


def comment(body, data, number=None, comment_id=None):
    try:
        return normalize(body, data, number)
    except aos_tags_v1.Malformed as exc:
        print(f"WARN|quarantined action|number={number or '-'}|comment={comment_id or '-'}|{exc}", file=sys.stderr)
        return TAG.sub("", body)


def transform(obj, data, number=None):
    if isinstance(obj, list):
        for item in obj:
            transform(item, data, number)
    elif isinstance(obj, dict):
        number = obj.get("number", number)
        for k, value in obj.items():
            if k == "body" and isinstance(value, str):
                obj[k] = comment(value, data, number, obj.get("id"))
            elif isinstance(value, (dict, list)):
                transform(value, data, number)
    return obj


def footer(seat, run, template):
    values = dict(
        AGENT_ID=seat["id"],
        AGENT_SHORT=short(seat["id"]),
        SKILL=seat["skill"],
        MODEL=run["model"],
        EFFORT=run["effort"],
        MACHINE=run["alias"],
        LANE=seat["lane"],
        HARNESS=run["harness"],
        VERSION=run["version"],
    )
    if any(k not in values for k in re.findall(r"\{([^{}]*)\}", template)):
        raise aos_state.Refused("unknown AOS_SIGNATURE field")
    value = re.sub(r"\{([^{}]*)\}", lambda m: values[m[1]] or "-", template)
    if any(token in value for token in ("{", "}", "\n", "\r", "<!--", "-->")):
        raise aos_state.Refused("invalid AOS_SIGNATURE")
    return "<!-- @aos-sig -->" + value + "<!-- @aos-sig-end -->" if value else ""


def write(tag, target, repo, number, body_file=None):
    data = aos_state.read()
    s, e = aos_binding.resolve(data, write=True)
    if data["repository"].lower() != repo.lower():
        raise aos_state.Refused("wrong repository")
    import board_core

    lane = re.search(r" lane=(\S+)", tag)
    try:
        board = board_core.guard(lane=lane[1] if lane else None)
    except board_core.Instrument as exc:
        raise ValueError(str(exc)) from exc
    if re.search(" action=(register|stand-down|lane-report|directive|director-claim) ", tag):
        if not board or str(board["number"]) != number:
            raise aos_state.Refused("wrong board target")
    if target and target not in data["seats"] and target not in data["history"]:
        raise aos_state.Refused("unknown --for owner")
    if re.search(" action=(register|lane-report) ", tag) and (not lane or lane[1] != s["lane"]):
        raise aos_state.Refused("lane must match assignment")
    if s["lane"] and not re.search(
        " action=(register|stand-down|lane-report|directive|director-claim|design-done) ", tag
    ):
        tag += " seat-lane=" + s["lane"]
    if action := re.search(r" action=(signoff|verdict) ", tag):
        import aos_review

        head = re.search(r" head=([a-f0-9]{40})\b", tag)
        if not head or not body_file:
            raise aos_state.Refused("review head and body required")
        aos_review.guard_tag(data, s, int(number), action[1], head[1], body_file)
    template = aos_state.setting("AOS_SIGNATURE", DEFAULT)
    print(tag + " v=2 -->")
    print(footer(s, e, template))


def main(argv):
    if argv[0] == "write":
        write(*argv[1:])
    elif argv[0] == "brief":
        issue = json.load(sys.stdin)
        print(f"# Issue #{issue['number']}: {issue['title']} ({issue['state']})")
        print("labels: " + " ".join(x["name"] for x in issue["labels"]))
        print("\n## Body\n\n" + (issue["body"] or ""))
        print(f"\n## Comments ({len(issue['comments'])})")
        for c in issue["comments"]:
            print("\n--- " + c["author"]["login"] + " ---\n" + clean(c["body"]))
    else:
        data = aos_state.read() if aos_state.managed() else None
        print(json.dumps(transform(json.load(sys.stdin), data, int(argv[1]) if len(argv) > 1 else None)))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except aos_state.Refused as exc:
        print(f"REFUSED|{exc}", file=sys.stderr)
        sys.exit(1)
    except (KeyError, TypeError, ValueError, OSError, TimeoutError, subprocess.SubprocessError) as exc:
        print(f"INSTRUMENT|{exc}", file=sys.stderr)
        sys.exit(2)
