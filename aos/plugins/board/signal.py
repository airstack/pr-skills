"""Board order identity and lane routing."""

import msgspec

from aos.core.types import Digest, Number


class Directive(
    msgspec.Struct, tag="board.directive", frozen=True, forbid_unknown_fields=True
):
    board: Number
    comment: Number
    lane: Digest

    def key(self):
        return f"board/{self.board}/{self.comment}"

    def scope(self):
        return f"lane/{self.lane}"
