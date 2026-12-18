"""Offer repository guidance only after observing an exact merge commit."""

import re

from aos.sdk import after_hook


@after_hook(write=False)
def after(ctx, result):
    if ctx.dry_run or not result.ok:
        return
    commit = result.data.get("merged")
    if commit and re.fullmatch("[0-9a-f]{40}", commit):
        ctx.instruct(
            f"Check version intents with aos release version pending --commit {commit}"
        )
