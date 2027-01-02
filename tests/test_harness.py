"""Thread provider selection and the provider-independent wake contract."""
import ast
from importlib import import_module
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

from aos import integrations
from aos.adapters.harness import Harness
from aos.host import catalog
from aos.sdk import SendUncertain, WakeNotReserved, WakeUncertain


class Catalog(unittest.TestCase):
    def test_registration_data(self):
        for name in integrations.REGISTRATIONS:
            entry = import_module(name)
            tree = ast.parse(Path(entry.__file__).read_text())
            self.assertFalse(any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree)))
            with self.assertRaisesRegex(ValueError, "Duplicate registration"):
                catalog.registrations((entry, entry))

    def test_duplicate_harness(self):
        class Conflict:
            THREADS = {"t3": "unused:factory"}

        with self.assertRaisesRegex(ValueError, "THREADS.*t3"):
            catalog.registrations((*map(import_module, integrations.REGISTRATIONS), Conflict))

    def test_local_harness_without_integrations(self):
        probe = """
import sys
from aos import integrations
integrations.REGISTRATIONS = ()
from aos.host.catalog import Providers
for name in ("local", "claude", "codex", "fake"):
    providers = Providers(None, {} if name == "local" else {"harness": name})
    adapter = providers[name]
    assert adapter.current_thread() == ""
    assert adapter.health() == []
    assert not adapter.threads.is_child()
assert "aos.integrations.t3" not in sys.modules
"""
        subprocess.run([sys.executable, "-c", probe], check=True)

    def test_local_detection_and_explicit_choice(self):
        with patch.dict(os.environ, T3CODE_THREAD_ID=""):
            self.assertEqual(Harness(None, "local", "harness").current_thread(), "")
            self.assertEqual(Harness(None, "t3", "harness").thread_provider, "t3")
        with patch.dict(os.environ, T3CODE_THREAD_ID="caller", CLAUDE_CODE_SESSION_ID="claude-native",
                        CODEX_THREAD_ID="codex-native"):
            for name in ("local", "claude", "codex"):
                adapter = Harness(None, name, "harness")
                self.assertEqual(adapter.thread_provider, "t3")
                self.assertEqual(adapter.current_thread(), "caller")
                if name != "local":
                    instance = adapter.identify("dev")
                    self.assertEqual(instance.native, name + "-native")
                    self.assertEqual(instance.thread_route, ("t3", "caller"))

    def test_ambiguous_detection_needs_explicit_selection(self):
        self.enterContext(patch.dict(catalog.THREADS, other="unused:factory"))
        with patch.dict(catalog.DETECT, other="OTHER_THREAD"), patch.dict(
            os.environ, T3CODE_THREAD_ID="caller", OTHER_THREAD="another"
        ):
            with self.assertRaisesRegex(ValueError, "adapters.harness"):
                Harness(None, "local", "harness")
            self.assertEqual(Harness(None, "t3", "harness").current_thread(), "caller")

    def test_harness_cannot_replace_another_selected_slot(self):
        with patch.dict(catalog.CATALOG["harness"], github=Mock()):
            with self.assertRaisesRegex(ValueError, "two slots"):
                catalog.Providers(None, {"forge": "github", "harness": "github"})

    def test_codex_registration_takes_priority_without_loading_t3_provider(self):
        # Start a fresh catalog, independent of unittest discovery imports.
        probe = """
import os
import sys
from aos import integrations

THREADS = {"codex": "__main__:factory"}
PRIVATE_ENV = ("EXAMPLE_THREAD", "EXAMPLE_PARENT")

class Example:
    pass

def factory(settings, transport):
    assert settings["runtime"]["example"] == "selected"
    assert transport is None
    return Example()

integrations.REGISTRATIONS += ("__main__",)
os.environ["T3CODE_THREAD_ID"] = "caller"
from aos.host.catalog import Providers
from aos.adapters.harness import worker_environment

providers = Providers(None, {"harness": "codex"}, {"runtime": {"example": "selected"}})
assert isinstance(providers["codex"].threads, Example)
private = {*PRIVATE_ENV, "T3CODE_THREAD_ID", "T3CODE_RELATIONSHIP_TO_PARENT"}
os.environ.update(dict.fromkeys(private, "caller"))
os.environ["KEEP"] = "public"
worker = worker_environment()
assert private.isdisjoint(worker)
assert private.issubset(os.environ)
assert worker["KEEP"] == "public"
assert "aos.integrations.t3.threads" not in sys.modules
"""
        subprocess.run([sys.executable, "-c", probe], check=True)


class Wake(unittest.TestCase):
    def setUp(self):
        self.provider = Mock(spec=["observe", "send", "label"])
        self.provider.label = "Example"
        with patch.object(catalog, "thread_provider", return_value=("example", self.provider)):
            self.harness = Harness(None, "example", "harness")
        self.before = dict(availability="dormant", latest_run="old")
        self.after = dict(availability="working", latest_run="new")
        self.provider.observe.side_effect = [self.before, self.after]
        self.deadline = time.monotonic() + 10

    def wake(self, gate=lambda **_: True, seconds=1):
        return self.harness.wake("target", "owner", 3, self.deadline, seconds, gate)

    def test_pinned_route_and_dispatch_order(self):
        route = self.provider
        self.harness.threads = Mock(label="Example")
        self.harness.threads.for_wake.return_value = route
        route.gate = Mock(return_value=True)
        self.assertEqual(self.wake(route.gate), (self.after, "woke owner (Example thread target)"))
        self.harness.threads.for_wake.assert_called_once_with(self.deadline)
        self.assertEqual([call[0] for call in route.mock_calls], ["observe", "gate", "send", "observe"])
        self.assertEqual(route.observe.call_args_list[0].args, ("target", 4))
        self.assertLessEqual(route.observe.call_args.args[1], 1)
        route.gate.assert_called_once_with(run="old")
        route.send.assert_called_once_with("target", "AOS: owner has 3 pending inbox items. Run `aos inbox`.",
                                           5, alias="owner")

    def test_slow_commit_of_the_reservation_keeps_the_full_time_to_verify(self):
        clock, late = time.monotonic, [0]

        def gate(**_):
            late[0] = 6  # Four of ten seconds are left, and five are necessary.
            return True
        with patch("aos.adapters.harness.time.monotonic", lambda: clock() + late[0]):
            self.assertEqual(self.wake(gate, seconds=5)[0], self.after)
        self.assertGreater(self.provider.send.call_args.args[2], 4.9)
        self.assertGreater(self.provider.observe.call_args.args[1], 4.8)

    def test_no_dispatch_without_dormancy_reservation_and_budget(self):
        gate = Mock(return_value=False)
        busy = dict(availability="working")
        self.provider.observe.side_effect = [busy, self.before, self.before]
        self.assertEqual(self.wake(gate), (busy, None))
        gate.assert_not_called()
        with self.assertRaises(WakeNotReserved):
            self.wake(gate)
        with patch("aos.adapters.harness.time.monotonic", side_effect=[self.deadline - 2, self.deadline]):
            with self.assertRaises(TimeoutError):
                self.wake()
        self.provider.send.assert_not_called()

    def test_refused_send_skips_verification(self):
        self.provider.send.side_effect = ValueError("refused")
        with self.assertRaisesRegex(ValueError, "refused"):
            self.wake()
        self.provider.observe.assert_called_once()

    def test_uncertain_send_verifies_once_a_new_run_appears(self):
        self.provider.send.side_effect = SendUncertain()
        unchanged = dict(self.before, settled=False, active_run="active")
        self.provider.observe.side_effect = [self.before, unchanged, self.after]
        with patch("aos.adapters.harness.time.sleep"):
            self.assertEqual(self.wake()[0], self.after)
        self.provider.send.assert_called_once()

    def test_unverified_dispatch_keeps_hold(self):
        for result in (TimeoutError(), ValueError(), RuntimeError(),
                       dict(availability="working"), dict(self.after, latest_run=None),
                       dict(self.after, availability="archived"), dict(self.after, availability="missing")):
            with self.subTest(result=result):
                self.provider.observe.side_effect = [self.before, result]
                with self.assertRaises(WakeUncertain):
                    self.wake()

    def test_missing_baseline_cannot_establish_a_new_run(self):
        for before in (dict(availability="dormant"), dict(self.before, latest_run=None)):
            self.provider.observe.side_effect = [before, self.after]
            with self.assertRaises(WakeUncertain):
                self.wake()

    def test_timeout_from_send_or_expired_verification_is_uncertain(self):
        self.provider.send.side_effect = [TimeoutError(), SendUncertain()]
        self.provider.observe.side_effect = [self.before, self.before]
        with self.assertRaises(WakeUncertain):
            self.wake()
        with self.assertRaises(WakeUncertain):
            self.wake(seconds=0)
        self.assertEqual(self.provider.send.call_count, 2)
