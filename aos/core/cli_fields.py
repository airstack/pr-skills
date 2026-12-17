"""Thin front ends. All authorization, validation and writes stay in the authority."""

import click

from aos.core.context import deliver

NUMBER = click.IntRange(1, 2**63 - 1)


def call(workspace, operation, *, intent_round=None, **params):
    with workspace.authority() as authority:
        deliver(authority.call(operation, params, round=intent_round))


def command(operation, summary, example, *fields, prepare=None, allow_extra_args=False):
    """Register explicitly listed Click fields and submit exactly one typed request."""
    _, verb = operation.split(".")

    def invoke(workspace, **params):
        if prepare is not None:
            prepare(params)
        call(workspace, operation, **params)

    callback = click.pass_obj(invoke)
    for field in reversed(fields):
        callback = field(callback)
    return click.command(
        verb,
        context_settings={"allow_extra_args": True} if allow_extra_args else None,
        help=f"{summary}\n\n\\b\nExample\n  aos {example}",
    )(callback)


def number(name, help, **kwargs):
    return click.option("--" + name, type=NUMBER, help=help, **kwargs)


def required(name, help, **kwargs):
    return click.option("--" + name, required=True, help=help, **kwargs)


def scope(*, seat=False):
    fields = [
        number("pr", "Pull request number."),
        number("issue", "Issue number."),
        click.option("--lane", help="Lane identifier."),
    ]
    if seat:
        fields.append(click.option("--seat", help="Logical seat ID."))
    return fields


def routing(*, mandatory=False):
    return [
        click.option(
            "--route",
            required=mandatory,
            help="Verified receiver address. Required in an enrolled checkout.",
        ),
        click.option(
            "--routing-verified",
            is_flag=True,
            required=mandatory,
            help="Confirm the destination was checked in the harness.",
        ),
    ]


def target(fn):
    fn = click.option(
        "--head", required=True, help="Expected 40-character pull request head."
    )(fn)
    return click.argument("pr", type=NUMBER)(fn)


def observed(fn):
    fn = click.option("--repo", required=True, help="GitHub OWNER/REPOSITORY.")(fn)
    fn = click.option(
        "--issue",
        "issues",
        multiple=True,
        type=NUMBER,
        help="Repeat for every issue in the assignment.",
    )(fn)
    return target(fn)
