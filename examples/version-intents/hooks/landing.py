"""Offer repository guidance only after observing an exact merge receipt."""

from aos.sdk import after_hook


@after_hook(write=False)
def after(ctx, result):
    if result.code == "merged_pending_reconciliation" and not ctx.dry_run:
        ctx.instruct(
            f"Check version intents with aos release version pending --commit {result.data.merge_sha}"
        )
