from ._feedback import feedback, finding_ids

finding_ack = feedback(
    "finding-ack",
    "Acknowledge verified findings posted by a different identity.",
    "i i1 tag finding-ack 7 --finding 123",
    finding_ids(True),
)
