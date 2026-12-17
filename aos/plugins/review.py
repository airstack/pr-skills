"""Review evidence identity and PR routing."""

from typing import Literal

import msgspec

from aos.core.types import Digest, Head, Number


class Attestation(
    msgspec.Struct, tag="review.attested", frozen=True, forbid_unknown_fields=True
):
    pr: Number
    head: Head
    plan: Digest
    reviewer: Digest
    verdict: Literal["LGTM", "NON-BLOCKING", "BLOCKS"]

    def key(self):
        return f"review/{self.pr}/{self.head}/{self.plan}/{self.reviewer}"

    def scope(self):
        return f"pr/{self.pr}"
