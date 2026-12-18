"""The bundled set of accepted signal types.

Build the union on first use. Scoped commands import plugin packages without
loading the managed board and review signals.
"""


def __getattr__(name):
    # AttributeError lets Python continue resolving ordinary submodule imports.
    if name not in ("Signal", "decode", "Directive", "Attestation"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import msgspec

    from aos.core.types import Notification

    from .board.signal import Directive
    from .review import Attestation

    signal = Directive | Attestation | Notification
    globals().update(
        Signal=signal,
        decode=msgspec.json.Decoder(signal).decode,
        Directive=Directive,
        Attestation=Attestation,
    )
    return globals()[name]
