"""The bundled set of accepted signal types."""

import msgspec

from aos.core.types import Notification

from .board.signal import Directive
from .review import Attestation

Signal = Directive | Attestation | Notification
decode = msgspec.json.Decoder(Signal).decode
