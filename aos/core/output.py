"""Human CLI presentation. Keep this stdlib-only for the lightweight wait client."""

from textwrap import indent


def machine_output(route):
    """These routes feed other programs even without explicit JSON flags."""
    return route.startswith("api.") or route in {"machine.hooks", "hook.observe"}


def scalar(value):
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value) if value != "" else "none"


def lines(value):
    """Retain identifiers and multiline content without printing wire metadata."""
    if isinstance(value, dict):
        if not value:
            yield "none"
        for key, item in value.items():
            if isinstance(item, (list, dict)) and not item:
                yield f"{key}: none"
            elif isinstance(item, (list, dict)) or "\n" in str(item):
                yield f"{key}:"
                yield indent("\n".join(lines(item)), "  ")
            else:
                yield f"{key}: {scalar(item)}"
    elif isinstance(value, list):
        if not value:
            yield "none"
        for item in value:
            yield "- " + indent("\n".join(lines(item)), "  ")[2:]
    else:
        yield scalar(value)


def setup(report):
    yield "Setup ready" if report["ready"] else "Setup not ready"
    yield f"Mode: {report['mode']}   Harness: {report['harness']}   Inventory: {report['inventory']} ({report['source']})"
    yield from report.get("hook_warnings", ())
    if link := report.get("claude_skills"):
        yield f"Claude skills: {link['state']} ({link['path']} -> {link['target']})"
        if "next" in link:
            yield link["next"]
    yield "Checks: " + ", ".join(f"{k} {v}" for k, v in report["checks"].items())
    yield "Services: " + (", ".join(report["services"]) or "none")
    if "watch" in report:
        watch = report["watch"]
        if watch is None:
            yield "Watch settings unavailable. Check watch.unified and watch.timeout in JSONC."
        elif watch["enabled"]:
            yield f"Unified watch enabled. aos watch starts the service on demand. Fallback timeout {watch['timeout']}s."
        else:
            yield "Unified watch disabled. Check sources manually."
    for name, available in report["commands"].items():
        if not available:
            yield f"Missing operation: {name}"
    advice = set()
    if report["inventory"] != "current":
        advice.add("inventory age " + report["inventory"])
    if report["roles"]:
        yield f"Model routes checked: {len(report['roles'])}"
    for role in report["roles"]:
        advice.update(role["notes"])
        if role["missing"] or not role["choices"]:
            yield f"  {role['role']}: {role['choices']} available, {role['missing']} missing"
            if report["checks"].get("fleet", "ok") == "ok":
                target = report["source"]
                flag = "" if target == "t3" else f" --harness {target}"
                yield f"  Inspect: aos fleet models explain {role['role']}{flag}"
    if advice:
        yield "Advisory: " + ", ".join(sorted(advice))
    for role, code in report.get("failed_roles", {}).items():
        yield f"  {role}: {code}"
    for error in dict.fromkeys(report["errors"]):
        yield f"Problem: {error}"
    for error, name in [
        ("runtime.invalid_policy", "config.jsonc"),
        ("runtime.invalid_machine", "config.local.jsonc"),
    ]:
        if error in report["errors"]:
            directory = (
                ".aos/config"
                if report["mode"] == "installed"
                else "the offline workspace’s config directory"
            )
            yield f"Check {name} in {directory}."
    if "runtime.ambiguous_reader" in report["errors"]:
        yield "Choose --role review-reader or --role security-reader."
    if any(
        e.startswith("runtime.") or e.endswith(".route_missing")
        for e in report["errors"]
    ):
        yield "Have the owner resolve setup changes, then rerun aos setup check."
    if ext := report.get("extensions"):
        yield f"Plugins: {', '.join(ext['plugins']) or 'none'}"
        if not ext["plugins"] and not ext["active"]:
            return
        yield f"Active: {ext['active'] or 'none'}"
        yield f"Candidate: {ext['digest']}"
        if ext["digest"] != ext["active"]:
            yield f"After review: aos --operator setup activate {ext['digest']}"


def review_receipt(route, value):
    """Keep the whole history in JSON and pr reviews. Show the current decision here."""
    visible = {
        k: v
        for k, v in value.items()
        if v not in (None, [], {})
        and k
        not in {
            "policy",
            "history",
            "rounds",
            "native_approvals",
            "next",
            "diff",
            "tests",
        }
    }
    tests = value.get("tests")
    if isinstance(tests, dict) and "detail" in tests:
        visible["tests"] = tests["detail"]
    elif tests:
        visible["tests"] = tests
    if route in ("pr.approve", "pr.request-changes"):
        # Keep the decision together even after a long broker publication.
        for key in (
            "reviewed",
            "head",
            "url",
            "publication",
            "signoff",
            "signoff_url",
            "advice",
            "warning",
        ):
            if key in visible:
                visible[key] = visible.pop(key)
    if value.get("next"):
        visible["next"] = value["next"]
    if "diff" in value:
        visible["diff"] = value["diff"]
    return "\n".join(lines(visible))


def delivery_receipt(value):
    """Group related facts without hiding exceptions or changing JSON."""
    out = [f"PR #{value['pr']} · {value['title']} → {value['target']}"]
    if value.get("url"):
        out.append(value["url"])
    if value.get("merged"):
        out.append(f"Merged: {value['merged']}")
    else:
        state = "draft" if value.get("draft") else value.get("state", "open")
        out.append(("Reused " if value.get("reused") else "") + state)
    for key in ("refs", "closes"):
        if value[key]:
            out.append(
                key
                + ": "
                + ", ".join(
                    f"#{n} ({value['issue_states'].get(str(n), 'unknown')})"
                    for n in value[key]
                )
            )
    links = value["closing_links"]
    if links:
        out.append(
            "Forge closing links: "
            + ", ".join(f"{link['url']} ({link['state']})" for link in links)
        )
    for key in ("intent_known", "links_complete", "default_target"):
        if not value[key]:
            out.append(f"{key}: no")
    for key in ("openings", "approved"):
        if any(value.get(key, {}).values()):
            out.append(
                key
                + ": "
                + ", ".join(
                    f"{name}={count}" for name, count in value[key].items() if count
                )
            )
    if "signoff" in value:
        out.append(
            f"signoff: {scalar(value['signoff'])} · attribution: {value['attribution']}"
        )
    for key in (
        "active",
        "findings",
        "rechecks",
        "guidance",
        "tests",
        "test_state",
        "missing_required",
        "review_coverage",
        "concerns",
        "warnings",
        "followups",
    ):
        if value.get(key):
            out.extend(lines({key: value[key]}))
    if value["refs"] or value["closes"]:
        if value.get("merged"):
            if "unknown" not in value["issue_states"].values():
                out.append("Issue states above were read after merge.")
        elif value.get("openings"):
            out.append(
                "After signoff, run merge alone. It verifies the head and reads issue states after landing."
            )
    out.append("head: " + value["head"])
    if value.get("next"):
        out.append("next: " + value["next"])
    return "\n".join(out)


def _telemetry_line(hint):
    """Format a telemetry hint dict into a one-or-two-line display string."""
    if not isinstance(hint, dict):
        return None
    coverage = hint.get("coverage", "unavailable")
    freshness = hint.get("freshness", "unavailable")
    age = hint.get("age_seconds")
    nxt = hint.get("next")
    if freshness == "fresh":
        age_str = f"{age}s old" if isinstance(age, int) else "age unknown"
        label = f"Telemetry · {coverage} · {age_str}"
        verb = "Investigate"
    else:
        label = f"Telemetry · {freshness}"
        if isinstance(age, int):
            label += f" · {age}s old"
        verb = "Diagnose"
    if nxt and isinstance(nxt, list):
        label += f"\n{verb}  " + " ".join(str(x) for x in nxt)
    return label


def render(route, value):
    if (
        route in ("pr.create", "pr.ready", "pr.merge")
        and isinstance(value, dict)
        and "issue_states" in value
        and "head" in value
        and (route != "pr.merge" or value.get("merged"))
    ):
        return delivery_receipt(value)
    if (
        route in ("pr.approve", "pr.request-changes", "pr.review")
        and isinstance(value, dict)
        and "pr" in value
        and "url" in value
    ):
        return review_receipt(route, value)
    if route == "protocol" and isinstance(value, dict) and "pages" in value:
        startup = value.get("startup", {})
        pages = value["pages"]
        digest = value["digest"][:8]
        counts = [len(page["text"].splitlines()) for page in pages]
        rows = [
            f"{value['role']} · {value['version']} · {startup.get('action', 'protocol')}",
            f"Protocol digest: {digest}",
            f"Required reading: {len(pages)} pages, {sum(counts)} lines",
        ]
        for page, count in zip(pages, counts):
            rows.append(f"  {page['path']}  {count} lines  [{page['digest'][:8]}]")
        rows.extend(
            ["Read every page through the closing marker before proceeding.", ""]
        )
        if "binding" in startup:
            rows.append(startup["binding"])
        if report := startup.get("setup"):
            if report["ready"]:
                rows.append(f"Setup ready · {report['roles']} model routes checked")
            else:
                rows.append(
                    "Setup needs attention. Run aos setup check before dispatch."
                )
                rows.extend(report["errors"])
            watch = report.get("watch")
            if watch and watch["enabled"]:
                rows.append(
                    f"Watcher starts on demand with aos watch. Fallback after {watch['timeout']}s."
                )
            elif watch is not None:
                rows.append("Unified watch disabled. Check sources manually.")
            else:
                rows.append("Watch settings unavailable. Check local configuration.")
        if "sync" in startup:
            rows.append("Fleet sync: " + startup["sync"])
        if "retry" in startup:
            rows.append("Sync incomplete. Retry before dispatch: " + startup["retry"])
        if "fleet" in startup:
            rows.extend(lines(startup["fleet"]))
        if "warning" in value:
            rows.append(value["warning"])
        for index, page in enumerate(pages, 1):
            rows.extend(
                (
                    "",
                    f"--- {index}/{len(pages)} {page['path']} [{page['digest'][:8]}] ---",
                    "",
                    page["text"].removesuffix("\n"),
                )
            )
        rows.extend(("", f"END PROTOCOL [{digest}]"))
        return "\n".join(rows)
    if route == "setup.check" and isinstance(value, dict) and "ready" in value:
        return "\n".join(setup(value))
    if route == "setup.explain" and isinstance(value, dict) and "commands" in value:
        rows = [f"Active extensions: {value['active'] or 'none'}"]
        for name, cmd in value["commands"].items():
            mode = "write" if cmd["write"] else "read"
            if cmd["write"] and cmd["dry_run"]:
                mode += ", preview"
            rows.append(f"{name.replace('.', ' ')}  ({mode})  {cmd['provider']}")
            for hook in cmd["hooks"]:
                rows.append(f"  {hook['phase']}: {hook['provider']}")
            for key in ("children", "codes"):
                if cmd[key]:
                    rows.append(f"  {key}: {', '.join(cmd[key])}")
        return "\n".join(rows)
    if isinstance(value, dict) and {"code", "outcome"} <= value.keys():
        result = [f"{value['outcome']}  {value['code']}"]
        if "rev" in value and value["rev"] is not None:
            result.append(f"Revision: {value['rev']}")
        if value.get("replayed"):
            result.append("Replayed from receipt")
        if value.get("data") is not None:
            result.append(render(route, value["data"]))
        for field in ("retry", "next", "errors"):
            if value.get(field) and not (field == "retry" and value.get("ok")):
                result.extend(lines({field: value[field]}))
        return "\n".join(result)
    if route in ("pr.status", "pr.tests", "pr.merge") and isinstance(value, dict):
        # The human detail already names each observed provider and suite.
        value = {k: v for k, v in value.items() if k != "observed_tests"}
    if isinstance(value, dict) and "telemetry" in value:
        hint_data = value["telemetry"]
        value = {k: v for k, v in value.items() if k != "telemetry"}
        if route in ("watch", "watch.status", "watch.ack") and "pending" in value:
            value = {
                ("fleet_pending" if k == "pending" else k): v for k, v in value.items()
            }
        rest = "\n".join(lines(value))
        tel = _telemetry_line(hint_data)
        return (rest + "\n" + tel) if tel else rest
    if (
        route in ("watch", "watch.status", "watch.ack")
        and isinstance(value, dict)
        and "pending" in value
    ):
        value = {
            ("fleet_pending" if k == "pending" else k): v for k, v in value.items()
        }
    return "\n".join(lines(value))
