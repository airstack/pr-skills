"""Read without starting a managed host."""

import argparse
import re
import shlex

import aos
from aos.arguments import argument_parser
from .reader import MAX_SPECS, TRAILER, read, render, rows
from .roots import Roots

HELP = """
aos read SELECTOR... [--toc] [-C N] [--resume INDEX:LINE] [--max-chars N]
aos read --dirs | --aliases | --references [--role ROLE | --seat @alias]

PATH            whole file, from the checkout root
PATH:N-M PATH:N-  line range
PATH#heading    Markdown section. Quote headings with spaces.
PATH:/regex/    matching lines with -C context (default 3)
PREFIX:PATH     file in a doc directory: aos:, pr:, docs: and repo prefixes
workspace:PATH  current seat workspace when memory is enabled
PREFIX: PREFIX:dir/  list a directory
@name           repo alias from docAliases. Never a seat.
--references    optional documents of one role

Repo documents that AOS, roles and skills need: aos docs list

aos read --dirs
aos read aos:
aos read pr:review/
aos read aos:setup.md 'pr:landing.md#when-it-stops' docs:testing.md
aos read --toc docs:testing.md
aos read @testing @worktrees
Output stops at --max-chars (default 25000). Run the printed --resume command
until the output has no continuation.
""".strip()


def page(roots, specs, context, cap, toc, resume, structured):
    """Keep the original batch so resume can reconstruct overlaps and sections."""
    budget = cap
    while True:
        data, failed, facts = read(roots, specs, context, budget, toc, resume)
        mark = data.get("truncated")
        if not mark:
            break
        args = ["aos", "read", "--resume", mark["resume"]]
        if structured:
            args.append("--json")
        if toc:
            args.append("--toc")
        if context != 3:
            args.extend(["-C", str(context)])
        if cap != 25000:
            args.extend(["--max-chars", str(cap)])
        if any(spec.startswith("-") for spec in specs):
            args.append("--")
        mark["command"] = shlex.join(args + specs)
        remaining = specs[mark["index"] - 1:]
        if data["blocks"][-1]["index"] == mark["index"]:
            remaining[0] += " (rest)"
        mark["remaining"] = remaining
        # Charge notices only on cut pages. Tiny limits may barely fit a row
        # and the machine cursor, even before the command itself.
        excess = len(render(data, cap)) - cap
        if excess <= 0:
            break
        first = data["blocks"][0]
        minimum = TRAILER + sum(len(row) + 1 for row in rows(first)[:2])
        if first["type"] == "excerpt":
            # fit() budgets the header with the requested end before fitting rows.
            minimum += len(str(first["total"])) - len(str(first["end"]))
        if budget <= minimum:
            break
        budget = max(minimum, budget - excess)
    return data, failed, facts


def command(words, structured, *, linked=False):
    if "--help" in words:
        return HELP, 0, "OK"
    parser = argument_parser(prog="aos read", exit_on_error=False, allow_abbrev=False, add_help=False)
    parser.add_argument("--references", action="store_true")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--role")
    target.add_argument("--seat")
    for name in ("dirs", "aliases", "toc"):
        parser.add_argument("--" + name, action="store_true")
    parser.add_argument("--resume")
    parser.add_argument("-C", type=int)
    parser.add_argument("--max-chars", type=int)
    parser.add_argument("selectors", nargs="*")
    try:
        opts = parser.parse_intermixed_args(words)
        if linked and any(s.startswith("workspace:") for s in opts.selectors):
            raise ValueError("Use aos memory read on a spoke")
        if linked and opts.references and not opts.role:
            raise ValueError("Use aos read --references --role ROLE on a spoke")
        discovery = opts.dirs or opts.aliases or opts.references
        if opts.references and (opts.dirs or opts.aliases) or (opts.role or opts.seat) and not opts.references:
            raise ValueError("Use --references [--role ROLE | --seat @alias]")
        cap = 25000 if opts.max_chars is None else opts.max_chars
        context = 3 if opts.C is None else opts.C
        resume = None
        if discovery:
            if opts.selectors or opts.toc or any(x is not None for x in (opts.C, opts.max_chars, opts.resume)):
                raise ValueError("--dirs, --aliases and --references take no selectors or other options")
        elif not 1 <= len(opts.selectors) <= MAX_SPECS:
            raise ValueError("Use 1 to 64 selectors")
        if not 200 <= cap <= 250000 or not 0 <= context <= 1000:
            raise ValueError("Use --max-chars 200 to 250000 and -C 0 to 1000")
        if opts.resume is not None:
            match = re.fullmatch(r"([1-9]\d{0,2}):([1-9]\d{0,9})", opts.resume)
            if not match or int(match[1]) > len(opts.selectors):
                raise ValueError("Use --resume INDEX:LINE starting at 1 within this batch")
            resume = tuple(map(int, match.groups()))
    except (argparse.ArgumentError, ValueError) as exc:
        from aos.core import Failure
        raise Failure("USAGE", message=str(exc), next="aos read --help") from exc

    if opts.references:
        from .steering import library
        return library(opts, structured)
    roots = Roots.current()
    if linked and any(s.startswith("@") and roots.aliases.get(s[1:], "").startswith("workspace:")
                      for s in opts.selectors):
        from aos.core import Failure
        raise Failure("USAGE", message="Use aos memory read on a spoke")
    if discovery:
        blocks, facts = [], []
        if opts.dirs:
            blocks.append(dict(type="dirs", dirs=roots.directories()))
        if opts.aliases:
            blocks.append(dict(type="aliases", project=str(roots.project),
                               aliases=[dict(name=k, target=v) for k, v in roots.aliases.items()]))
        for i, block in enumerate(blocks, 1):
            facts.append(dict(i=i, sel=block["type"], form="path"))
        if roots.error:
            blocks.append(dict(type="error", index=len(blocks) + 1, code="config",
                               detail=roots.error, next="aos config"))
        data, failed = dict(blocks=blocks), bool(roots.error)
    else:
        data, failed, facts = page(roots, opts.selectors, context, cap, opts.toc, resume, structured)
    text = render(data, cap)
    if any("workspace" in f for f in facts):
        from aos.memory.commands import record
        record(facts)
    if aos.trace:
        aos.trace.read = dict(selectors=len(opts.selectors), toc=opts.toc, resume=bool(resume),
                              context=context, max_chars=cap, chars=len(text))
        aos.trace.reads = facts
    return data if structured else text, int(failed), "READ_ERRORS" if failed else "OK"
