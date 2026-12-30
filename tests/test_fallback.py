"""T3 as a second carrier in both directions, and what keeps older releases away from machines. All with fakes."""

from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from aos.core import Failure, claims, fallback, machines, mail, uid, waits
from aos.host import config, duties, installation, reach, setup
from aos.host.projects import save
from aos.integrations.t3 import fallback as carrier
from aos.integrations.t3.transport import T3Error, ThreadNotFound
from aos.net import manage, pack, read
from aos.net.hub import Hub
from aos.net.ledger import Ledger, key
from aos.net.link import Link, drop
from aos.sdk import Instance, SendUncertain
from tests.test_coordination import CoordinationCase
from tests.test_machines import BOOT, PROCESS, SPOKE, silent
from tests.test_serve_state import call

IDLE = dict(status="completed", settled=True, archived=False, pendingRequestCount=0)


class T3:
    """A signed-in MCP client. `state` or `error` is its next answer."""

    def __init__(self, case):
        self.state, self.failure, self.error, self.sent, self.reads = IDLE, None, None, [], []
        self.before = lambda: None
        case.enterContext(patch.object(carrier.AutoTransport, "select", lambda *_: self))

    def close(self):
        pass

    def thread_status(self, thread, timeout, environment):
        self.reads.append((environment, thread))
        if self.failure:
            raise self.failure
        return self.state

    def thread_send(self, thread, text, timeout, environment):
        self.before()
        self.sent.append((environment, thread, text))
        if self.error:
            raise self.error


class HubToSpoke(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, T3CODE_THREAD_ID=""))
        self.enterContext(patch.object(reach, "deliver", return_value=[]))
        self.store = self.host.store
        self.folder = machines.directory(self.store.root.parents[1])
        now = time.time()
        self.db.execute("UPDATE maintenance SET swept=?,backed=?", (now, now))
        self.people["a"] = Instance(self.layers["machine_id"], claims.identity(), "a", "near", thread_provider="t3")
        self.people["c"] = Instance(SPOKE, PROCESS, "c", "far", thread_provider="t3@devops3", remote=True)
        machines.write_server(self.folder)
        self.contact(0)
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")
        self.run_as("c", "seat", "start", "owner", "--return-to", self.alias("a"))
        self.t3 = T3(self)

    def contact(self, seconds, **fields):
        machines.write(self.folder, SPOKE, **dict(name="devops3", generation=1, boot=BOOT, projects=["p7"],
                                                  environment="env-spoke", contact=silent(seconds)) | fields)
        self.store.machine_id = str(self.store.machine_id)

    def turn(self):
        fallback.run(self.store, "devops1", carrier, self.store.root, "auto")

    def markers(self):
        return dict(self.db.execute("SELECT key,holder FROM leases WHERE kind='t3-copy'").fetchall())

    def test_one_copy_of_direct_mail(self):
        self.contact(20)
        label = self.posting("a", "send", self.alias("c"), "Stop the run")
        self.assertFalse(fallback.due(self.store))
        self.contact(31)
        self.assertTrue(fallback.due(self.store))
        # The intent is on disk before T3 gets the text.
        self.t3.before = lambda: self.assertEqual(list(self.markers().values()), ["sending"])
        self.turn()
        self.assertFalse(fallback.due(self.store))
        self.turn()
        (environment, thread, text), = self.t3.sent
        self.assertEqual((environment, thread), ("env-spoke", "far"))
        self.assertEqual(self.t3.reads, [("env-spoke", "far")])
        self.assertEqual(text, (
            f"AOS message {label} from {self.alias('a')}, not from the user. AOS on devops1 cannot reach devops3, "
            f"so T3 carries this copy.\nYour inbox shows {label} after the connection returns. Do the work once. "
            f"Reply with: aos inbox reply {label}\n\nStop the run"))
        self.assertEqual(list(self.markers().values()), ["sent"])
        self.assertNotIn("T3", self.run_as("a", "inbox"))
        # The mail itself stays open for the inbox.
        self.contact(0)
        self.assertIn("Stop the run", self.run_as("c", "inbox"))

    def test_only_new_mail_to_one_seat_on_the_lost_machine(self):
        self.posting("a", "send", self.alias("c"), "Before the last contact")
        # Mail from before the last contact came by the normal way.
        self.db.execute("UPDATE mail SET created=created-100")
        self.contact(31)
        self.posting("a", "send", "board:main", "Board")
        self.layers["project"]["boards"]["main"]["lanes"] = {"api": {}}
        self.posting("a", "send", "lane:api", f"Lane {self.alias('c')}")
        self.posting("a", "send", self.alias("b"), f"Hub seat, {self.alias('c')}")
        self.store.write(lambda tx: mail.notice(tx, self.token("c").seat, "System", urgent=True))
        self.assertTrue(self.row("SELECT count(*) FROM obligations WHERE seat=?", self.token("c").seat)[0] >= 3)
        self.assertFalse(fallback.due(self.store))
        self.turn()
        self.assertEqual((self.t3.sent, self.t3.reads), ([], []))

    def test_no_send_and_one_result_for_the_sender(self):
        self.contact(31)
        for state, failure, reason in (
            (IDLE | dict(pendingRequestCount=1), None, "the thread waits for input"),
            (IDLE | dict(archived=True), None, "the thread is archived"),
            (IDLE, ThreadNotFound("thread not found"), "the thread is unknown"),
            (IDLE, T3Error("no working T3 link to the other machine"), "no working T3 link to the other machine"),
        ):
            with self.subTest(reason=reason):
                self.t3.state, self.t3.failure = state, failure
                label = self.posting("a", "ask", self.alias("c"), "Question")
                reads = len(self.t3.reads)
                self.turn()
                self.turn()
                self.assertEqual(len(self.t3.reads), reads + 1)
                self.assertFalse(fallback.due(self.store))
                page = self.run_as("a", "inbox")
                self.assertEqual(page.count(f"{label} to {self.alias('c')} · not delivered · T3: {reason}"), 1)
        self.assertEqual(self.t3.sent, [])

    def test_refused_and_uncertain_sends_are_never_repeated(self):
        self.contact(31)
        for error, state, said in ((T3Error("T3 MCP access denied"), "not delivered", "not delivered · T3: T3 MCP access"),
                                   (SendUncertain("lost"), "uncertain", "T3 may have carried a copy"),
                                   (RuntimeError("bug"), "uncertain", "T3 may have carried a copy")):
            with self.subTest(error=error):
                self.t3.error = error
                label = self.posting("a", "send", self.alias("c"), "Work")
                before = len(self.t3.sent)
                self.turn()
                self.turn()
                self.assertEqual(len(self.t3.sent), before + 1)
                self.assertIn(state, self.markers().values())
                line = next(x for x in self.run_as("a", "inbox").splitlines() if f"{label} to " in x)
                self.assertIn(said, line)
                self.assertEqual("not delivered" in line, state == "not delivered")

    def test_worker_that_died_after_the_intent(self):
        self.contact(31)
        label = self.posting("a", "send", self.alias("c"), "Work")
        self.t3.before = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.turn()
        self.assertEqual(list(self.markers().values()), ["sending"])
        self.assertTrue(fallback.due(self.store))
        self.turn()
        self.assertEqual(list(self.markers().values()), ["uncertain"])
        self.assertIn(f"{label} to {self.alias('c')} · T3 may have carried a copy", self.run_as("a", "inbox"))
        self.t3.before.assert_called_once()

    def test_no_send_if_the_machine_or_the_message_changed_after_the_read(self):
        self.contact(31)
        self.posting("a", "send", self.alias("c"), "Work")

        def back(*args):
            self.contact(0)
            return IDLE

        with patch.object(self.t3, "thread_status", back):
            self.turn()
        self.assertEqual((self.t3.sent, self.markers()), ([], {}))

    def test_mail_that_the_recipient_has_seen(self):
        self.contact(31)

        def see(*args):
            self.db.execute("UPDATE obligations SET shown_at=1 WHERE seat=?", (self.token("c").seat,))
            return IDLE

        self.posting("a", "send", self.alias("c"), "Seen before the choice")
        see()
        self.assertFalse(fallback.due(self.store))
        self.posting("a", "send", self.alias("c"), "Seen during the read")
        with patch.object(self.t3, "thread_status", see):
            self.turn()
        self.assertEqual((self.t3.sent, self.markers()), ([], {}))
        for error in (T3Error("refused"), SendUncertain("lost")):
            self.posting("a", "send", self.alias("c"), "Seen during the send")
            self.t3.before, self.t3.error = see, error
            self.turn()
        self.assertEqual(len(self.t3.sent), 2)
        page = self.run_as("a", "inbox")
        self.assertNotIn("not delivered", page)
        self.assertNotIn("T3 may have", page)

    def test_a_damaged_message_does_not_hold_up_the_others(self):
        self.contact(31)
        damaged = self.posting("a", "send", self.alias("c"), "Damaged")
        name, = self.row("SELECT f.name FROM files f JOIN messages m ON m.id=f.subject WHERE m.number=?", int(damaged[1:]))
        (self.store.root/name).write_bytes(b"other bytes")
        self.posting("a", "send", self.alias("c"), "Whole")
        self.turn()
        self.assertFalse(fallback.due(self.store))
        self.assertIn("Whole", self.t3.sent[0][2])
        self.assertIn(f"{damaged} to {self.alias('c')} · not delivered · T3: its body cannot be read", self.run_as("a", "inbox"))
        # The same for an answer that breaks the reader.
        self.t3.failure = RuntimeError("bug")
        self.posting("a", "send", self.alias("c"), "Third")
        self.turn()
        self.assertFalse(fallback.due(self.store))
        self.assertIn("T3 gave an answer that AOS cannot read", self.run_as("a", "inbox"))

    def test_open_question_ids_stop_a_send(self):
        self.contact(31)
        self.posting("a", "send", self.alias("c"), "Work")
        self.t3.state = IDLE | dict(pendingQuestionRequestIds=["open"])
        self.turn()
        self.assertEqual(self.t3.sent, [])
        self.assertIn("the thread waits for input", self.run_as("a", "inbox"))

    def test_one_presence_check_for_each_scan(self):
        turn = duties.Duties(self.host)
        with (patch.object(duties.Duties, "launch"), patch.object(duties.sync, "ensure"),
              patch.object(duties.Duties, "threads_due", return_value=False),
              patch.object(duties.retention, "due", return_value=False)):
            for present in (True, False):
                with patch.object(claims, "serving", return_value=present) as serving:
                    turn.turn(scan=False)
                    serving.assert_not_called()
                    turn.turn()
                    # Seats on another machine add checks of their own, so count on a hub that has none.
                    if not present:
                        serving.assert_called_once()

    def test_unknown_environment_and_missing_client(self):
        self.contact(31, environment=None)
        self.posting("a", "send", self.alias("c"), "First")
        self.turn()
        self.assertIn("the T3 environment of the other machine is unknown", self.run_as("a", "inbox"))
        self.contact(31)
        self.posting("a", "send", self.alias("c"), "Second")
        with patch.object(carrier.AutoTransport, "select", return_value=None):
            self.turn()
        self.assertIn("T3 MCP is not available here", self.run_as("a", "inbox"))
        self.assertEqual(self.t3.reads, [])

    def test_a_wait_starts_the_worker_only_when_mail_is_due(self):
        started = []
        turn = duties.Duties(self.host)
        with (patch.object(duties.Duties, "launch", lambda _, key, *a, **k: started.append(key)),
              patch.object(duties.sync, "ensure"), patch.object(duties.Duties, "threads_due", return_value=False)):
            self.contact(31)
            turn.turn()
            self.assertNotIn("fallback", started)
            self.posting("a", "send", self.alias("c"), "Work")
            turn.turn()
            self.assertIn("fallback", started)
        with patch.object(fallback, "run") as run:
            duties.work(self.store, dict(key="fallback", alias="devops1", runtime={}, lease=1), "p7")
        self.assertEqual(run.call_args.args[1], "devops1")

    def test_text_limit(self):
        text = carrier.text("head", "title", "x" * 5000)
        self.assertEqual(len(text), carrier.LIMIT)
        self.assertTrue(text.startswith("head\n\ntitle\n\nx") and text.endswith(carrier.CUT))

    def test_void_notice_and_threads_for_the_link(self):
        waits.duties(self.store, 120)
        # The director is a lead. The owner on the hub is neither a lead nor a parent of a remote seat.
        self.assertEqual(machines.read_threads(self.folder, "p7"),
                         {self.alias("a"): ["near", self.token("a").execution]})
        void = dict(project="p7", label="devops3-q7", to=self.alias("a"), at=time.time())
        self.contact(0, voids=[void, void | dict(project="other", label="devops3-q8")])
        for _ in range(2):
            waits.duties(self.store, 120)
        page = self.run_as("a", "inbox")
        self.assertEqual(page.count("devops3-q7 is void"), 1)
        self.assertNotIn("devops3-q8", page)
        # An unreadable record keeps the markers. Only a report that ended frees its marker.
        path = self.folder/"machines"/f"{SPOKE}.json"
        saved = path.read_text()
        path.write_text("{")
        self.store.machine_id = str(self.store.machine_id)
        waits.duties(self.store, 120)
        self.assertEqual(self.row("SELECT count(*) FROM leases WHERE kind='t3-void'")[0], 1)
        path.write_text(saved)
        self.contact(0, voids=[])
        waits.duties(self.store, 120)
        self.assertEqual(self.row("SELECT count(*) FROM leases WHERE kind='t3-void'")[0], 0)

    def test_one_notice_about_a_pin(self):
        machines.write_pins(self.folder, {"p7": "the pin 0.10.35"})
        for _ in range(2):
            waits.duties(self.store, 120)
        page = self.run_as("a", "inbox")
        self.assertEqual(page.count("this project uses the pin 0.10.35"), 1)
        machines.write_pins(self.folder, {})
        waits.duties(self.store, 120)
        self.assertNotIn("0.10.35", self.run_as("a", "inbox"))


class SpokeToHub(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home/"link"/"0.10"
        self.root.mkdir(parents=True)
        save(self.root/"link.json", dict(id=SPOKE, name="devops3", hub="devops1", projects=["p7"],
                                         url="http://127.0.0.1:1"))
        save(self.root/"token", SPOKE + "." + "0"*64)
        save(self.root/"hub.json", dict(environment="env-hub", threads=dict(p7={"@director-1": ["near", 4]}),
                                        generation=3))
        now = time.time()
        save(self.root/"contact.json", dict(mono=time.monotonic()-31, boot=claims.BOOT, wall=now-31, time=now-31,
                                            generation=3))
        self.t3 = T3(self)
        self.link = Link(self.root)
        self.queue = self.link.queue
        self.agent = call()
        self.queue.remember(self.agent, dict(context=dict(uuid="u", seat="s1", epoch=1, seq=2, alias="@owner-12")))

    def put(self, to="@director-1", body="", direct=True, path="inbox send", title="Done"):
        item = self.agent | dict(id=uid(), path=path, words=[*path.split(), to, title], queueable=True, body=pack(body.encode()))
        if direct:
            item["direct"] = dict(to=to, title=title)
        return self.queue.begin(item, self.link.info)[0]

    def item(self):
        return self.queue.items()[0]

    def carry(self):
        self.link.start_fallback()
        self.link.carrier.join(5)
        self.assertFalse(self.link.carrier.is_alive())

    def test_one_provisional_copy(self):
        self.put(body="Details")
        self.t3.before = lambda: self.assertEqual(self.item()["copy"]["state"], "sending")
        self.carry()
        self.carry()
        (environment, thread, text), = self.t3.sent
        self.assertEqual((environment, thread), ("env-hub", "near"))
        self.assertEqual(text, (
            "AOS message devops3-q1 from @owner-12, not from the user. This copy is provisional: AOS on devops1 has not "
            "accepted it yet.\nIf accepted, it appears in your inbox. Do the work once. "
            "Reply with: aos inbox send @owner-12\n\nDone\n\nDetails"))
        self.assertEqual(self.item()["copy"], dict(state="sent", to="@director-1", thread="near", execution=4, reason=""))
        self.assertEqual(self.queue.notices(self.agent), [])
        # The sender of the queue read the item before T3 did. Its write keeps the mark.
        old = {k: v for k, v in self.item().items() if k != "copy"}
        self.queue.store(old | dict(sent=True))
        self.assertEqual(self.item()["copy"]["state"], "sent")

    def test_no_copy_before_the_limit_or_for_other_mail(self):
        self.link.info["mono"] += 5
        self.put()
        self.link.start_fallback()
        self.assertFalse(hasattr(self.link, "carrier"))
        self.queue.path(self.item()).unlink()
        self.link.info["mono"] -= 5
        # A board, a lane, a reply, an assignment, and a seat that is neither a lead nor a parent.
        for to, path in (("board:main", "inbox send"), ("lane:main/api", "inbox ask"), ("m12", "inbox reply"),
                         ("a1", "board complete")):
            self.put(to, direct=False, path=path)
        self.put("@owner-3")
        self.carry()
        self.assertEqual((self.t3.reads, self.t3.sent), ([], []))
        self.assertFalse(any("copy" in item for item in self.queue.items()))

    def test_open_question_and_missing_link(self):
        for sent, said in ((False, "not delivered"), (True, "not confirmed")):
            for state, failure, reason in (
                    (IDLE | dict(waitingForInput=True), None, "the thread waits for input"),
                    (IDLE, T3Error("no working T3 link to the other machine"), "no working T3 link to the other machine")):
                with self.subTest(sent=sent, reason=reason):
                    self.t3.state, self.t3.failure = state, failure
                    item = self.put(title=uid())
                    self.queue.store(item | dict(sent=sent))
                    reads = len(self.t3.reads)
                    self.carry()
                    self.carry()
                    self.assertEqual(len(self.t3.reads), reads+1)
                    line, = self.queue.notices(self.agent)
                    self.assertTrue(line.startswith(f"{item['queue']} · {said} · T3: {reason}"), line)
                    self.assertEqual(self.queue.notices(self.agent), [])
                    # Without a copy, there is nothing to declare void.
                    self.queue.finish(self.item(), dict(state="refused"), report=True)
                    self.assertFalse((self.root/"voids.json").exists())
                    self.queue.notices(self.agent)
        self.assertEqual(self.t3.sent, [])

    def test_uncertain_send_and_restart(self):
        self.put()
        self.t3.error = SendUncertain("lost")
        self.carry()
        self.link = Link(self.root)
        self.carry()
        self.assertEqual(len(self.t3.sent), 1)
        line, = self.queue.notices(self.agent)
        self.assertIn("T3 may have carried a copy", line)
        self.assertNotIn("not delivered", line)
        # A link that ended during its attempt does not know what T3 did.
        self.put(title="Second")
        second = self.queue.items()[1]
        self.assertTrue(self.queue.copy(second, state="sending", to="@director-1"))
        self.assertFalse(self.queue.copy(second, state="sending", to="@director-1"))
        self.carry()
        self.assertEqual(self.queue.items()[1]["copy"]["state"], "uncertain")
        self.assertEqual(len(self.t3.sent), 1)

    def test_void_after_refusal_or_drop(self):
        for end in ("refused", "failed", "dropped", "delivered", "lost"):
            with self.subTest(end=end):
                item = self.put(title=end)
                self.carry()
                result = dict(refused=dict(state="refused"), failed=dict(state="done", exit=4),
                              delivered=dict(state="done", exit=0), lost=dict(state="lost")).get(end)
                if result:
                    self.queue.finish(item, result, report=True)
                else:
                    drop(self.root, item["queue"])
                expected = [] if end in ("delivered", "lost") else [
                    dict(project="p7", label=item["queue"], to="@director-1")]
                found = read(self.root/"voids.json", [])
                self.assertEqual(found, expected)
                self.queue.voided(found)
                self.assertFalse(read(self.root/"voids.json", []))

    def test_copy_with_answer_and_resolved_drop(self):
        from aos.net.queue import queued

        item = self.put()
        self.carry()
        self.assertNotIn("Not delivered", queued(self.link.record, self.link.info, self.item())["message"])
        self.queue.answered(item, dict(state="done", exit=4))
        self.carry()
        self.queue.received(item["id"])
        self.assertEqual(len(self.t3.sent), 1)
        first = read(self.root/"voids.json")
        self.assertEqual([v["label"] for v in first], [item["queue"]])
        self.queue.voided(first)

        item = self.put()
        self.queue.store(item | dict(sent=True))
        self.carry()
        with patch("aos.net.link.query", return_value=(200, dict(state="refused"))):
            save(self.root/"contact.json", self.link.info | dict(generation=2))
            drop(self.root, item["queue"])
        self.assertEqual([v["label"] for v in read(self.root/"voids.json")], [item["queue"]])

    def test_copy_does_not_change_repeated_post(self):
        item = self.put()
        remote = self.link.remote = Mock(generation=2)
        remote.request.return_value = 200, dict(state="done", exit=0)
        def cut(path, payload, sending, **kwargs):
            sending()
            raise ConnectionError

        remote.request.side_effect = cut
        with self.assertRaises(ConnectionError):
            self.link.transmit(item, True)
        first = remote.request.call_args.args[1]
        remote.request.side_effect = None
        self.carry()
        self.link.flush()
        self.assertEqual(remote.request.call_args.args[1], first)
        self.assertFalse(self.queue.items())
        self.assertFalse(read(self.root/"voids.json"))

    def test_heartbeat_reports_voids_and_saves_the_threads(self):
        void = dict(project="p7", label="devops3-q9", to="@director-1")
        save(self.root/"voids.json", [void])
        with self.assertRaises(Failure), patch.object(manage, "directory", return_value=self.root):
            manage.command(["link", "disable"], False)
        remote = self.link.remote = Mock(generation=3)
        remote.request.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            self.link.heartbeat()
        self.assertEqual(read(self.root/"voids.json"), [void])
        threads = dict(p7={"@director-2": ["new", 9]})
        remote.request.side_effect = None
        remote.request.return_value = 200, dict(time=time.time(), environment="env-2", threads=threads)
        self.link.heartbeat()
        self.assertEqual(remote.request.call_args.args[1]["voids"], [void])
        self.assertEqual(read(self.root/"voids.json"), [])
        self.assertEqual(read(self.root/"hub.json"), dict(environment="env-2", threads=threads, generation=3))
        status = manage.status("link", self.root)
        self.assertEqual(status["voids"], [])
        save(self.root/"voids.json", [void])
        self.assertEqual(manage.status("link", self.root)["voids"], ["devops3-q9"])

    def test_no_copy_to_a_route_that_changed_or_is_old(self):
        self.put()
        saved = read(self.root/"hub.json")

        def moved(*args):
            save(self.root/"hub.json", saved | dict(threads=dict(p7={"@director-1": ["next", 5]})))
            return IDLE

        with patch.object(self.t3, "thread_status", moved):
            self.carry()
        self.assertEqual(self.t3.sent, [])
        self.assertNotIn("copy", self.item())
        # The link said hello again, but no heartbeat gave it a route since then.
        self.link.info["generation"] = 4
        self.carry()
        self.assertEqual(self.t3.sent, [])
        self.link.info["generation"] = 3
        self.carry()
        self.assertEqual([thread for _, thread, _ in self.t3.sent], ["next"])


class Versions(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.enterContext(chdir(self.cwd))
        self.home = config.home()
        self.root = machines.directory(self.home)
        self.root.mkdir(parents=True)
        installation.write(self.cwd/".aos/aos", installation.shim("0.10", self.cwd, "0.10.36"), 0o755)
        # Never the units of the person who runs the tests.
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(self.home/"xdg")))

    def old_process(self, version, database):
        marker = self.home/"cli"/version/".aos-release"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; files = [open(p) for p in sys.argv[1:3]]; print(flush=True); sys.stdin.read()",
             marker, database, "-m", "aos.entry", "inbox", "--wait", "secret"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.communicate)
        child.stdout.readline()
        return child

    def add(self, *words, dry=False):
        return manage.command(["serve", "add", "devops3", *words], dry)[0]

    def test_add_names_an_older_live_process(self):
        old = self.old_process("0.10.35", self.host.store.path)
        self.old_process("0.10.36", self.host.store.path)
        other = self.cwd.parent/"other.sqlite"
        other.touch()
        self.old_process("0.10.34", other)
        for dry in (True, False):
            with self.assertRaises(Failure) as caught:
                self.add(dry=dry)
            message = caught.exception.details["message"]
            self.assertIn(f"PID {old.pid} · AOS 0.10.35 · aos.entry inbox --wait", message)
            for text in ("0.10.36", "0.10.34", "secret"):
                self.assertNotIn(text, message)
        self.assertEqual(machines.records(self.root), {})
        old.stdin.close()
        old.wait(5)
        self.assertIn("token", self.add())

    def test_add_refuses_a_fork_and_an_exact_pin(self):
        launcher = self.cwd/".aos/aos"
        launcher.write_text("version=0.10.36-fork.abc\n")
        with self.assertRaisesRegex(ValueError, "launcher of 0.10.36-fork.abc"):
            self.add()
        # The settings name the series, but this launcher runs one old release.
        installation.write(launcher, installation.shim("0.10.35", self.cwd), 0o755)
        for dry in (True, False):
            with self.assertRaisesRegex(ValueError, "launcher of 0.10.35"):
                self.add(dry=dry)
        self.assertEqual(manage.pinned(self.cwd, running=True), "the launcher of 0.10.35")
        launcher.write_text("another tool")
        with self.assertRaisesRegex(ValueError, "an unknown launcher"):
            self.add()
        launcher.unlink()
        with self.assertRaisesRegex(ValueError, "no launcher"):
            self.add()
        self.assertIsNone(manage.pinned(self.cwd, running=True))
        path = self.cwd/".aos/config/project.jsonc"
        path.write_text(json.dumps(config.load(path) | dict(aos="0.10.35")))
        self.assertEqual(manage.pinned(self.cwd), "the pin 0.10.35")

    def test_update_to_an_older_release(self):
        # A server without machines changes nothing.
        installation.check_series("0.10", "0.10.35")
        machine = self.add()["id"]
        installation.check_series("0.10", "0.10.36")
        with self.assertRaisesRegex(ValueError, "devops3.*aos serve remove devops3"):
            installation.check_series("0.10", "0.10.35")
        path = self.cwd/".aos/config/project.jsonc"
        for pin in ("0.10", "0.10.36"):
            path.write_text(json.dumps(config.load(path) | dict(aos=pin)))
            for dry in (True, False):
                with self.subTest(pin=pin, dry=dry), self.assertRaisesRegex(ValueError, "0.10.35 does not know seats"):
                    setup.manage(["update", "v0.10.35"], dry)
        installation.check_machines("0.10.35", "other")
        record = self.root/"machines"/f"{machine}.json"
        saved = record.read_text()
        record.write_text("{")
        with self.assertRaises(ValueError):
            installation.check_series("0.10", "0.10.35")
        record.write_text(saved)
        manage.command(["serve", "remove", "devops3"], False)
        installation.check_series("0.10", "0.10.35")

    def test_update_to_an_older_release_with_an_enabled_service(self):
        path = self.cwd/".aos/config/project.jsonc"
        path.write_text(json.dumps(config.load(path) | dict(aos="0.10")))
        for service in ("serve", "link"):
            unit = installation.service_file(service, "0.10")
            unit.parent.mkdir(parents=True, exist_ok=True)
            unit.write_text(manage.unit(service, self.home/"another"))
            self.assertTrue(unit.is_relative_to(self.home))
            for dry in (True, False):
                with self.subTest(service=service, dry=dry), self.assertRaisesRegex(
                        ValueError, f"Run aos {service} disable first"):
                    setup.manage(["update", "v0.10.35"], dry)
            installation.check_series("0.10", "0.10.36")
            with patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.home/"trial")):
                installation.check_series("0.10", "0.10.35")
            with patch.object(manage.subprocess, "run", return_value=Mock(returncode=0)):
                manage.install(service, self.root, False)
            installation.check_series("0.10", "0.10.35")

    def test_remove_lists_active_seats_and_keeps_the_machine(self):
        machine = self.add()["id"]
        self.people["c"] = Instance(machine, PROCESS, "c", remote=True)
        self.run_as("c", "seat", "start", "owner")
        self.run_as("a", "seat", "start", "director")
        alias = self.alias("c")
        with self.assertRaises(Failure) as caught:
            manage.command(["serve", "remove", "devops3"], False)
        self.assertIn(f"active seats: {alias} (p7)", caught.exception.details["message"])
        self.assertEqual(machines.read(self.root, machine)["projects"], ["p7"])
        self.assertEqual(read(self.root/"removing.json"), {})
        self.assertTrue((self.root/machine).exists())
        self.run_as("a", "seat", "retire", alias)
        manage.command(["serve", "remove", "devops3"], False)
        self.assertEqual(machines.read(self.root, machine)["projects"], [])
        self.assertFalse((self.root/machine).exists())

    def test_remove_revokes_only_what_it_checked_and_refuses_another_command(self):
        machine = self.add()["id"]
        check = manage.active

        def between(*args):
            for words in (["add", "devops3"], ["remove", "devops3"], ["remove", machine]):
                with self.assertRaisesRegex(Failure, "CONFLICT"):
                    manage.command(["serve", *words], False)
            # The first command still closes the machine for calls.
            self.assertIn(machine, read(self.root/"removing.json"))
            manage.command(["serve", "add", "another"], False)
            # Even a change that passed the lock survives.
            machines.write(self.root, machine, projects=["later", "p7"])
            return check(*args)

        with patch.object(manage, "active", between):
            manage.command(["serve", "remove", "devops3"], False)
        self.assertEqual(machines.read(self.root, machine)["projects"], ["later"])
        self.assertTrue((self.root/machine).exists())
        # A command that ended leaves no lock behind.
        self.assertEqual(self.add()["id"], machine)

    def test_remove_stops_calls_and_waits_for_writes(self):
        machine = self.add()["id"]
        hub, ledger = Hub(self.root), Ledger(self.root)
        now = time.time()
        item = call(created=now, deadline=now+30)
        ident = key(machine, item["id"])
        limits = dict(commands=8, waits=32)
        ledger.reserve(machine, item, "write", limits)
        seen = []

        def step(_):
            seen.append(hub.refusal(dict(id=machine), "p7"))
            self.assertIsNone(hub.refusal(dict(id=machine), "p7", ident))
            if len(seen) == 1:
                self.assertIsNotNone(ledger.claim(ident))
            if len(seen) == 2:
                ledger.finish(ident, dict(exit=0, out="", err=""))

        with patch.object(manage.time, "sleep", step):
            manage.command(["serve", "remove", "devops3"], False)
        self.assertEqual(len(seen), 2)
        self.assertIn("removing this machine", seen[0])
        # A write that does not end leaves everything as it was.
        machine = self.add()["id"]
        item = item | dict(id=uid())
        ledger.reserve(machine, item, "write", limits)
        with patch.object(manage, "DRAIN_SECONDS", 0), self.assertRaisesRegex(Failure, "STATE_BUSY"):
            manage.command(["serve", "remove", "devops3"], False)
        self.assertEqual(machines.read(self.root, machine)["projects"], ["p7"])
        self.assertIsNone(hub.refusal(dict(id=machine), "p7"))
        # The mark of a command that died does not count.
        save(self.root/"removing.json", {machine: dict(projects=["p7"], process="old/pid:[1]/1/1")})
        self.assertIsNone(hub.refusal(dict(id=machine), "p7"))

    def test_server_finds_a_pin_and_refuses_calls_until_it_is_gone(self):
        machine = self.add()["id"]
        hub = Hub(self.root)
        path = self.cwd/".aos/config/project.jsonc"
        saved = path.read_text()
        path.write_text(json.dumps(config.load(path) | dict(aos="0.10.35")))
        with patch.object(carrier, "environment", return_value="env-hub") as environment:
            for _ in range(2):
                hub.look({"p7"})
            environment.assert_called_once()
            self.assertEqual(hub.environment, "env-hub")
            self.assertEqual(manage.command(["serve", "status"], False)[0]["refused"], {"p7": "the pin 0.10.35"})
            self.assertIn("the pin 0.10.35", hub.refusal(dict(id=machine), "p7"))
            hub.look(set())
            self.assertIsNone(hub.refusal(dict(id=machine), "p7"))
            hub.look({"p7"})
            path.write_text(saved)
            hub.look({"p7"})
        self.assertIsNone(hub.refusal(dict(id=machine), "p7"))

    def test_server_keeps_only_valid_voids(self):
        from aos.net.hub import voids

        good = dict(project="p7", label="devops3-q7", to="@director-1")
        machine = dict(name="devops3", projects=["p7"], voids=[good | dict(label="devops3-q1", at=1)])
        found = voids(machine, [good, good | dict(project="x"), good | dict(label="other-q7"), good | dict(to="all")])
        self.assertEqual([v["label"] for v in found], ["devops3-q7"])
        machine["voids"] = found
        self.assertEqual(voids(machine, [good]), found)


if __name__ == "__main__":
    unittest.main()
