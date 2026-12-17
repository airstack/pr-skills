from ._feedback import feedback

reopen = feedback(
    "reopen",
    "Invalidate a standing signoff after confirming ci-signoff is absent.",
    "o o1 tag reopen 7",
)
