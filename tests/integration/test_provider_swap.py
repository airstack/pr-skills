"""Swap a bundled operation implementation without changing its client."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import msgspec

from aos import bundle
from aos.core.api import Caller, Refused
from aos.sdk import connect


class ProviderSwap(TestCase):
    def test_same_protocol_api_with_a_stricter_provider(self):
        default = bundle.registry()
        original = default.plugins["protocol"]
        complete, *others = original.operations

        def strict(ctx, params):
            if params.generation < 2:
                raise Refused("protocol.policy_changed")
            return complete.plan(ctx, params)

        alternative = replace(
            original,
            id="strict-protocol",
            operations=(replace(complete, plan=strict), *others),
        )
        config = msgspec.to_builtins(default.config)
        config["slots"]["protocol"] = alternative.id
        raw = msgspec.json.encode(config)
        self.addCleanup(bundle.registry.cache_clear)
        with (
            TemporaryDirectory() as tmp,
            patch.object(bundle, "bundled", (*bundle.bundled, alternative)),
        ):
            root = Path(tmp)
            (root / "plugins.json").write_bytes(raw)
            with connect(root) as op:
                self.assertNotEqual(op.registry.pin, default.pin)
                self.assertEqual(
                    op.registry.describe()["operations"],
                    default.describe()["operations"],
                )
                self.assertEqual(
                    op.call(
                        "seat.bind",
                        {
                            "seat": "d",
                            "execution": "run",
                            "role": "director",
                            "identity": "d",
                        },
                    ).exit_code,
                    0,
                )
            with connect(root, Caller("d", "run")) as actor:
                for generation, code in [
                    (1, "protocol.policy_changed"),
                    (2, "committed"),
                ]:
                    self.assertEqual(
                        actor.call(
                            "protocol.complete",
                            {"generation": generation, "digest": "b" * 40},
                        ).code,
                        code,
                    )
                self.assertEqual(
                    actor.call("protocol.current", {}).data["generation"], 2
                )
            with connect(root, config=msgspec.json.encode(default.config)) as old:
                self.assertEqual(
                    old.call("control.hold", {"token": "maintenance"}).code,
                    "writer_pin_mismatch",
                )
