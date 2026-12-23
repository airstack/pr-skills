import json
import os
from dataclasses import replace
from unittest.mock import Mock, patch

from aos.adapters.harness import Harness
from aos.core import dispatch
from aos.host import reach
from aos.host.duties import Duties
from aos.integrations.t3.threads import Threads
from aos.observe import log, reader
from tests.test_logging import LoggingCase


class Dispatch(LoggingCase):
    def setUp(self):
        super().setUp()
        self.runtime = self.layers["runtime"]
        self.runtime["telemetry"] = dict(enabled=True, tag="trial")
        self.runtime["roles"]["owner"] = dict(model="m-b", effort="high", models=["m-b", "m-a"])
        self.identity = replace(self.people["a"], native="00000000-0000-4000-8000-000000000001")
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID=self.identity.native,
                                     CLAUDE_CODE_SESSION_ID="", CLAUDE_CODE_AGENT_ID=""))
        self.identify = self.enterContext(patch.object(Harness, "identify", return_value=self.identity))
        self.launch = self.enterContext(patch.object(Duties, "launch"))
        self.enterContext(patch("aos.core.store.now", return_value=1.0))

    def facts(self):
        return json.loads(self.row("SELECT dispatch FROM executions ORDER BY id DESC")[0])

    def test_snapshot(self):
        self.runtime["roles"]["owner"]["options"] = {"x": [1], "context": "large", "enabled": True,
                                                     "credential": "private", "path": "/private"}
        self.layers["sources"]["runtime.roles.owner.model"] = "/private/runtime.local.jsonc"
        call = self.cli("seat", "start", "owner")["call"]
        facts = self.facts()
        self.assertNotIn("private", json.dumps(facts))
        self.assertEqual(facts["configured"]["sources"]["model"], "runtime.local")
        self.assertEqual(facts["configured"]["options"]["x"], "…")
        self.assertEqual(log.read(self.root, True)[0]["dispatch"], facts)
        event = reader.page(self.root, call=call)["events"][0]
        self.assertEqual(event["data"]["dispatch"], facts)
        self.runtime["roles"]["owner"]["model"] = "m-c"
        self.cli("seat", "list")
        row = log.read(self.root, True)[0]
        self.assertEqual((row["model"], row["model_from"]), ("m-b", "config"))
        self.assertNotIn("requested", facts)
        self.identify.return_value = replace(self.people["b"], native="00000000-0000-4000-8000-000000000002")
        os.environ["CODEX_THREAD_ID"] = self.identify.return_value.native
        call = self.cli("seat", "takeover", row["seat"])["call"]
        self.assertEqual(self.facts()["configured"]["model"], "m-c")
        self.assertEqual(reader.page(self.root, call=call)["events"][0]["data"]["dispatch"], self.facts())

    def test_off_and_list_only(self):
        self.runtime["telemetry"]["enabled"] = False
        self.runtime["roles"]["owner"] = {"models": ["m-b", "m-a"]}
        self.cli("seat", "start", "owner")
        self.assertIn("configured", self.facts())
        self.assertNotIn("dispatch", log.read(self.root, True)[0])
        self.runtime["telemetry"]["enabled"] = True
        self.cli("seat", "list")
        row = log.read(self.root, True)[0]
        self.assertNotIn("model", row)
        self.assertEqual(row["models"], ["m-b", "m-a"])

    def test_delegated(self):
        self.cli("seat", "start", "owner")
        self.runtime["roles"]["implementer"] = dict(model="child-model")
        os.environ["CLAUDE_CODE_AGENT_ID"] = "agent"
        self.identify.return_value = replace(self.identity, child=True, agent="agent")
        self.cli("seat", "start", "implementer", "--delegated")
        self.cli("inbox")
        inbox, child, parent = log.read(self.root, True)
        self.assertNotIn("model", inbox)
        self.assertNotIn("model", child)
        self.assertEqual(child["dispatch"]["parent"], parent["seat"])
        self.assertEqual(child["dispatch"]["configured"]["model"], "child-model")
        self.assertTrue(child["dispatch"]["delegated"])
        self.assertNotIn("requested", child["dispatch"])

    def test_refresh(self):
        self.identify.return_value = replace(self.identity, thread="private-marker", thread_provider="t3")
        self.cli("seat", "start", "owner")
        self.launch.assert_any_call("threads", force=True)
        self.assertNotIn("requested", self.facts())
        source = Mock()
        adapter = source.for_provider.return_value
        adapter.hint.return_value = "fixture"
        adapter.summaries.return_value = {}
        def sample(model):
            adapter.observe.return_value = Threads.evidence(dict(
                threadId="private-marker", title="private-marker", branch="private-marker", status="running",
                settled=False, archived=False, pendingRequestCount=0, model=model, providerInstanceId="codex"))
            reach.refresh(self.host.store, source, 120, force=True)
        sample("m-a")
        facts = self.facts()
        self.assertEqual(facts["match"], {"model": "alternative", "index": 1})
        self.assertEqual(facts["requested"]["from"], "t3")
        self.assertIsNone(facts["requested"]["effort"])
        self.assertNotIn("private-marker", json.dumps(facts))
        self.cli("seat", "list")
        row = log.read(self.root, True)[0]
        self.assertEqual((row["model"], row["model_from"], row["effort_from"]), ("m-a", "mixed", "config"))
        self.db.execute("UPDATE seats SET last_seen=1")
        sample("m-c")
        self.assertEqual(self.facts()["requested"]["latest"]["model"], "m-c")
        self.assertEqual(self.facts()["requested"]["model"], "m-a")
        self.host.writer.close()
        events = reader.page(self.root, type="seat.request_observed")["events"]
        self.assertEqual(len(events), 1)

    def test_value_and_match(self):
        for bad in ("free text", "x" * 129, "/private"):
            self.assertEqual(dispatch.value(bad), "invalid")
        self.assertEqual(dispatch.value("provider/model:fast[1m]"), "provider/model:fast[1m]")
        for name, expected in (("m-b", "configured"), ("m-a", "alternative"), ("m-c", "outside")):
            match = dispatch.match(self.runtime["roles"]["owner"], dict(model=name, effort="low"))
            self.assertEqual(match["model"], expected)
            self.assertEqual(match["effort"], "different")

    def test_bad_option_and_bad_snapshot(self):
        with patch("aos.core.seats.configured", side_effect=ValueError):
            self.cli("seat", "start", "owner")
        self.assertIsNone(self.row("SELECT dispatch FROM executions")[0])
        self.assertNotIn("model", log.read(self.root, True)[0])

    def test_export_boundary(self):
        facts = dispatch.public_snapshot(dict(
            role="owner", configured=dict(model="provider/model", effort="secret text",
                                        options={"context": "large", "key": "/private"}),
            requested={"from": "t3", "model": "m-a", "provider": "fixture", "title": "private",
                       "latest": {"model": "m-b", "branch": "private"}}, threadId="private"))
        self.assertNotIn("private", json.dumps(facts))
        self.assertEqual(facts["configured"]["effort"], "invalid")
        self.assertEqual(facts["requested"]["latest"]["model"], "m-b")

    def test_observation_before_the_role_keeps_its_settings(self):
        self.identify.return_value = replace(self.identity, thread="fixture", thread_provider="t3")
        self.cli("inbox", "follow", "pr:1", "--until", "merged")
        row = dict(self.row("SELECT id AS seat,execution FROM seats"), thread="fixture")
        launch = dict(model="m-a", providerInstanceId="fixture")
        self.host.store.write(lambda tx: dispatch.observe(tx, row, launch, 1))
        self.assertIsNone(self.row("SELECT dispatch FROM executions WHERE id=?", row["execution"])[0])
        self.cli("seat", "start", "owner")
        self.host.store.write(lambda tx: dispatch.observe(tx, row, launch, 2))
        facts = self.facts()
        self.assertEqual(facts["role"], "owner")
        self.assertIn("configured", facts)
        self.assertNotEqual(facts["match"]["model"], "unconfigured")

    def test_resumed_and_child_observation(self):
        self.identify.return_value = replace(self.identity, thread="fixture", thread_provider="t3")
        self.cli("seat", "start", "owner")
        self.db.execute("UPDATE seats SET auto_memberships='[]', retired=1")
        self.cli("inbox")
        row = dict(self.row("SELECT id AS seat,execution FROM seats"), thread="fixture")
        self.assertIsNone(self.row("SELECT dispatch FROM executions WHERE id=?", row["execution"])[0])
        launch = dict(model="m-c", providerInstanceId="fixture")
        for stamp in (1, 2):
            self.host.store.write(lambda tx: dispatch.observe(tx, row, launch, stamp))
        self.assertNotIn("configured", self.facts())
        self.assertEqual(self.facts()["requested"]["observed_at"], 1)
        self.assertNotIn("latest", self.facts()["requested"])
        self.db.execute("UPDATE executions SET instance=? WHERE id=?",
                        (replace(self.identify.return_value, agent="native-child").key, row["execution"]))
        self.host.store.write(lambda tx: dispatch.observe(tx, row, launch | {"model": "forbidden"}, 3))
        self.assertNotIn("latest", self.facts()["requested"])

    def test_t3_delegate_and_parent(self):
        parent = replace(self.identity, thread="parent", thread_provider="t3")
        self.identify.return_value = parent
        self.cli("seat", "start", "owner")
        alias = log.read(self.root, True)[0]["seat"]
        child = replace(self.people["b"], native="00000000-0000-4000-8000-000000000002",
                        child=True, thread="child", thread_provider="t3")
        self.identify.return_value = child
        os.environ["CODEX_THREAD_ID"] = child.native
        self.runtime["roles"]["implementer"] = dict(model="m-a")
        self.cli("seat", "start", "implementer", "--return-to", alias)
        source = Mock()
        adapter = source.for_provider.return_value
        adapter.hint.return_value = "fixture"
        adapter.observe.side_effect = lambda thread, timeout: dict(
            status="running", availability="working",
            launch=dict(model={"parent": "m-b", "child": "m-a"}[thread], providerInstanceId="fixture"))
        reach.refresh(self.host.store, source, 120, force=True)
        facts = [json.loads(row[0]) for row in self.db.execute("SELECT dispatch FROM executions ORDER BY id")]
        self.assertEqual([f["requested"]["model"] for f in facts], ["m-b", "m-a"])
        self.assertEqual(facts[1]["parent"], alias)
        self.assertEqual(facts[1]["match"]["model"], "configured")
