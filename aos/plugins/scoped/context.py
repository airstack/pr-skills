"""Resolve optional identity hints and share one forge client per invocation."""

import os
import re
import subprocess
from urllib.parse import urlsplit

import click

from aos.forge import Client, GitHub

from .runtime import checkout, preview


def current_account():
    return click.get_current_context().find_root().params.get("account") == "current"


def actor():
    public = {}
    for key in (
        "skill",
        "agent",
        "model",
        "effort",
        "harness",
        "runtime",
        "machine",
        "round",
    ):
        value = os.getenv(
            "AOS_SKILL" if key == "skill" else "AOS_PUBLIC_" + key.upper(), ""
        )
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", value):
            public[key] = value
    return public


def origin(root):
    result = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    value = result.stdout.strip()
    if value.startswith("git@"):
        value = "ssh://" + value.replace(":", "/", 1)
    remote = urlsplit(value)
    if remote.scheme not in ("https", "ssh") or not remote.hostname:
        raise click.ClickException("No supported origin. Supply --repo OWNER/REPO.")
    return remote.hostname, remote.path.strip("/").removesuffix(".git")


def forge():
    ctx = click.get_current_context().find_root()
    if "forge" not in ctx.meta:
        repo = ctx.params.get("repo")
        host, name = (
            (os.getenv("GH_HOST", "github.com"), repo) if repo else origin(checkout())
        )
        client = Client(
            checkout(), host, name, dry_run=preview(), current=current_account()
        )
        ctx.meta["forge"] = GitHub(client)
    return ctx.meta["forge"]
