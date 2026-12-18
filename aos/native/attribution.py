"""One public field selection for plain trailers and scoped v2 tags."""

import os
import re

MODEL = ("runtime", "harness", "model", "effort")


def _public(value):
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", value) else ""


def fields(config, actor):
    skill = _public(actor.get("skill", ""))
    agent = _public(actor.get("agent", ""))
    if not skill or not agent:
        return {}
    result = {"skill": skill, "agent": agent}
    if re.fullmatch("[1-9][0-9]{0,8}", actor.get("round", "")):
        result["round"] = actor["round"]
    settings = config.get("signatures", {}) if config is not None else None
    if not isinstance(settings, dict):
        return result
    selected = settings.get("tagFields", list(MODEL))
    if not isinstance(selected, list) or any(
        key not in (*MODEL, "machine") for key in selected
    ):
        return result
    if any(key in selected for key in MODEL):
        result["model"] = ":".join(
            _public(actor.get(key, "")) if key in selected else "" for key in MODEL
        )
    if (
        "model" in selected
        and actor.get("modelSource") == "thread"
        and _public(actor.get("model", ""))
    ):
        result["modelSource"] = "thread"
    if "machine" in selected and (machine := _public(actor.get("machine", ""))):
        result["machine"] = machine
    return result


def tag_fields(config, actor):
    return " ".join(f"{k}={v}" for k, v in fields(config, actor).items())


def trailers(config, actor):
    return [f"AOS-{k.title()}: {v}" for k, v in fields(config, actor).items()]


def prepare(root, args, config):
    """Only ordinary, new inline messages. No parsing opaque files or stdin."""
    from .accounts import directories

    if args[:1] != ["commit"] or not os.getenv("AOS_PUBLIC_AGENT"):
        return args
    if any(os.getenv(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")):
        return args
    git, _ = directories(root)
    if any(
        os.path.exists(os.path.join(git, marker))
        for marker in (
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "MERGE_HEAD",
            "rebase-merge",
            "rebase-apply",
            "sequencer",
        )
    ):
        return args
    message = False
    pos = 1
    while pos < len(args):
        flag = args[pos]
        if flag == "--":
            break
        if flag in ("-m", "--message", "-am"):
            pos += 1
            if pos >= len(args) or not args[pos].strip() or "aos-" in args[pos].lower():
                return args
            message = True
        elif flag not in (
            "-a",
            "--all",
            "-s",
            "--signoff",
            "-S",
            "--gpg-sign",
            "--allow-empty",
            "-q",
            "--quiet",
        ):
            return args
        pos += 1
    if not message:
        return args
    actor = {
        k: os.getenv("AOS_PUBLIC_" + k.upper(), "")
        for k in (*MODEL, "machine", "agent", "round")
    }
    actor["skill"] = os.getenv("AOS_SKILL", "")
    if config is not None and actor["skill"]:
        from .t3 import public_actor

        actor = public_actor(actor)
    extra = ["--trailer=" + value for value in trailers(config, actor)]
    return args[:pos] + extra + args[pos:]
