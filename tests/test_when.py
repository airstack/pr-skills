"""Conditional parts of the documents that seat start prints."""

import json
import os
from pathlib import Path
from unittest import mock

from aos.docs import when
from aos.docs.steering import LIMIT, render
from aos.host import config
from tests.test_steering import Steering as Base

T3 = "T3CODE_THREAD_ID"
CLEAR = (*when.HARNESSES.values(), T3, "CLAUDE_CODE_AGENT_ID", "T3CODE_RELATIONSHIP_TO_PARENT")


class When(Base):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in CLEAR:
            os.environ.pop(key, None)

    def text(self, body, setup=None, spec="guide.md", references=()):
        Path("guide.md").write_text(body)
        roles = {"*": {"startup": {"inject": [spec]}, "references": list(references)}}
        return render(roles, "director", {}, setup=setup)

    def verdict(self, condition, **kwargs):
        setup = when.Setup(**kwargs)
        return setup.condition(condition), setup.problems

    def test_facts(self):
        self.assertEqual(self.verdict("harness.claude"), (None, []))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s"
        self.assertEqual(self.verdict("harness.claude"), (True, []))
        self.assertEqual(self.verdict("harness.codex or harness.opencode"), (False, []))
        os.environ["CODEX_THREAD_ID"] = "s"
        for chain, expected in (([(3, "sh", ""), (2, "codex-app-server", ""), (1, "claude", "")], "codex"), ([], "")):
            with mock.patch("aos.adapters.harness.ancestors", return_value=chain):
                self.assertEqual(when.harness(), expected)
        self.assertEqual(self.verdict("thread.t3"), (False, []))
        os.environ[T3] = "thread-1"
        self.assertEqual(self.verdict("thread.t3"), (True, []))
        self.assertEqual(self.verdict("thread.t3", delegated=True), (False, []))
        os.environ["CLAUDE_CODE_AGENT_ID"] = "a"
        self.assertEqual(self.verdict("not thread.t3"), (True, []))
        for platform, expected in (("darwin", True), ("linux", False), ("plan9", None)):
            with mock.patch.object(when.sys, "platform", platform):
                self.assertEqual(self.verdict("os.macos"), (expected, []))
        with mock.patch.object(when, "machine", return_value="laptop"):
            self.assertEqual(self.verdict("machine.laptop"), (True, []))
            self.assertEqual(self.verdict("machine.server"), (False, []))
        with mock.patch.object(when, "machine", return_value=""):
            self.assertEqual(self.verdict("not machine.server"), (None, []))

    def test_traits_and_models(self):
        runtime = {"traits": {"docker": False, "gpu": True}, "model_groups": {"top": ["opus-5", "gpt-6.3-astra"]}}
        self.assertEqual(self.verdict("trait.docker", runtime=runtime), (False, []))
        self.assertEqual(self.verdict("trait.docker or trait.gpu", runtime=runtime), (True, []))
        self.assertEqual(self.verdict("trait.none", runtime=runtime),
                         (None, ["trait.none: trait not in runtime.jsonc"]))
        # Nobody answers yet, so a model condition is unknown and not a problem.
        self.assertEqual(self.verdict("model.opus or model.@top", runtime=runtime), (None, []))
        self.assertEqual(self.verdict("model.@none", runtime=runtime)[1], ["model.@none: group not in model_groups"])
        with mock.patch.object(when, "session_model", return_value="claude-opus-5-6[1m]") as lookup:
            for name, expected in (("opus", True), ("opus-5", True), ("opus-5-5", False), ("pus", False),
                                   ("@top", True), ("claude-opus-5-6", True), ("gpt-6.3-astra", False)):
                self.assertEqual(self.verdict("model." + name, runtime=runtime), (expected, []), name)
            lookup.reset_mock()
            self.verdict("trait.gpu", runtime=runtime)
            lookup.assert_not_called()

    def test_unknown_beats_false_and_loses_to_true(self):
        runtime = {"traits": {"no": False, "yes": True}}
        self.assertEqual(self.verdict("trait.no or model.opus", runtime=runtime), (None, []))
        self.assertEqual(self.verdict("model.opus or trait.yes", runtime=runtime), (True, []))
        self.assertEqual(self.verdict("not model.opus", runtime=runtime), (None, []))

    def test_parts_of_a_document(self):
        setup = when.Setup({"traits": {"no": False, "yes": True}})
        body = ("# One\n\n<!-- aos:when trait.yes -->\nShown\n<!-- aos:end -->\n\n<!-- aos:when trait.no -->\nPrivate\n"
                "<!-- aos:end -->\n\n<!-- aos:when model.opus -->\nMaybe\n<!-- aos:end -->\n"
                "```md\n<!-- aos:when trait.no -->\n```\nEnd\n")
        out, facts = self.text(body, setup)
        self.assertEqual(out, "<!-- aos:source guide.md · parts for other setups left out -->\n"
                              "# One\n\nShown\n\n<!-- aos:when model.opus -->\nMaybe\n<!-- aos:end -->\n"
                              "```md\n<!-- aos:when trait.no -->\n```\nEnd")
        self.assertTrue(facts["entries"][0]["filtered"])
        self.assertEqual(setup.problems, [])
        # aos read never filters.
        self.assertIn("Private", json.dumps(self.cli("read", "guide.md")))
        out, _ = self.text("A\n<!-- aos:when trait.yes -->\nB\n<!-- aos:end -->\nC\n", setup)
        self.assertEqual(out, "<!-- aos:source guide.md -->\nA\nB\nC")

    def test_a_section_inside_a_part(self):
        setup = when.Setup({"traits": {"no": False}})
        body = "# One\n<!-- aos:when trait.no -->\n# Two\nPrivate\n# Three\nMore\n<!-- aos:end -->\nLast\n"
        out, facts = self.text(body, setup, "guide.md#Two")
        self.assertEqual(out, "")
        self.assertEqual(facts["entries"][0]["state"], "hidden")
        self.assertEqual(self.text(body, setup, "guide.md#Three")[0].splitlines()[1:], ["Last"])

    def test_a_section_of_an_unknown_part_keeps_its_markers(self):
        body = "<!-- aos:when model.opus -->\n# One\nRule\n# Two\nMore\n<!-- aos:end -->\n# Three\n"
        for spec, text in (("guide.md#One", "# One\nRule"), ("guide.md#Two", "# Two\nMore")):
            out, facts = self.text(body, spec=spec)
            self.assertEqual(out, f"<!-- aos:source {spec} -->\n<!-- aos:when model.opus -->\n{text}\n<!-- aos:end -->")
            self.assertNotIn("filtered", facts["entries"][0])

    def test_a_marker_alone_is_not_filtered_text(self):
        body = "# One\nText\n<!-- aos:when trait.no -->\n# Two\nPrivate\n<!-- aos:end -->\n"
        out, facts = self.text(body, when.Setup({"traits": {"no": False}}), "guide.md#One")
        self.assertEqual(out, "<!-- aos:source guide.md#One -->\n# One\nText")
        self.assertNotIn("filtered", facts["entries"][0])

    def test_bad_markers_show_everything(self):
        for body, problem in (
            ("<!-- aos:when trait.no -->\nText\n", "line 1: aos:when without aos:end"),
            ("Text\n<!-- aos:end -->\n", "line 2: unexpected aos:end"),
            ("<!-- aos:when trait.no -->\n<!-- aos:when trait.no -->\n<!-- aos:end -->\n",
             "line 2: aos:when inside the part from line 1"),
            ("<!-- aos:when trait.no and trait.no -->\nText\n<!-- aos:end -->\n",
             "line 1: cannot read `trait.no and trait.no`"),
            ("<!-- aos:when not trait.no or trait.no -->\nText\n<!-- aos:end -->\n",
             "line 1: cannot read `not trait.no or trait.no`"),
            ("<!-- aos:when trait.no -->\nNo\n<!-- aos:else -->\nYes\n<!-- aos:end -->\n", "line 3: unknown marker aos:else"),
            ("<!-- aos:when -->\nText\n<!-- aos:end -->\n", "line 1: cannot read ``"),
            ("<!-- aos:when trait.no --> Text\n<!-- aos:end -->\n", "line 1: a marker needs its own line"),
            ("<!-- aos:when trait.no -->\nA\n<!-- aos:end -->\n<!-- aos:end -->\n", "line 4: unexpected aos:end"),
        ):
            with self.subTest(body=body):
                setup = when.Setup({"traits": {"no": False}})
                out, _ = self.text(body, setup)
                self.assertEqual(out, "<!-- aos:source guide.md -->\n" + body.rstrip("\n"))
                self.assertEqual(setup.problems, ["guide.md: " + problem])

    def test_hidden_text_is_not_covered(self):
        body = "# One\nA\n<!-- aos:when trait.no -->\n# Two\nPrivate\n<!-- aos:end -->\n# Three\nC\n"
        setup = when.Setup({"traits": {"no": False}})
        _, facts = self.text(body, setup, references=["guide.md#Two", "guide.md#Three", "guide.md"])
        self.assertEqual([e["state"] for e in facts["entries"]], ["delivered", "listed", "covered", "listed"])

    def test_resume_line_is_a_line_of_the_file(self):
        body = "<!-- aos:when trait.no -->\n" + "x\n" * 50 + "<!-- aos:end -->\n" + "".join(
            f"{n:08}\n" for n in range(53, 9000))
        out, _ = self.text(body, when.Setup({"traits": {"no": False}}))
        shown, _, tail = out.partition("\nSteering truncated")
        line = int(tail.split("--resume 1:")[1].split(".")[0])
        last = [x for x in shown.splitlines() if x][-1]
        self.assertTrue(f"{line:08}".startswith(last) or line == int(last) + 1, (line, last))
        self.assertLess(len(out.encode()), LIMIT + 1024)

    def test_commands_and_doctor(self):
        from aos.host.doctor import documents

        guide = Path("guide.md")
        guide.write_text("# One\n<!-- aos:when thread.t3 -->\nThread rule\n<!-- aos:end -->\n"
                         "<!-- aos:when trait.docker -->\nDocker rule\n<!-- aos:end -->\n# Two\n")
        local = self.config / "runtime.local.jsonc"
        (self.config / "runtime.jsonc").write_text(json.dumps(
            {"traits": {"docker": True, "gpu": True}, "model_groups": {"top": ["opus"]}, "roles": self.roles}))
        self.layers["runtime"].update(config.checkout(self.cwd)["runtime"])
        out = self.cli("seat", "protocol", "implementer")["result"]["text"]
        self.assertIn("\nDocker rule", out)
        self.assertNotIn("aos:when", out)
        self.assertNotIn("Thread rule", out)
        local.write_text('{"traits": {"docker": false}}')
        self.layers["runtime"].update(config.checkout(self.cwd)["runtime"])
        self.assertEqual(self.layers["runtime"]["traits"], {"docker": False, "gpu": True})
        os.environ[T3] = "thread-1"
        out = self.cli("seat", "protocol", "implementer")["result"]["text"]
        self.assertIn("\nThread rule", out)
        self.assertNotIn("Docker rule", out)
        out = self.cli("seat", "start", "implementer", "--delegated")["result"]["text"]
        self.assertNotIn("Thread rule", out)
        # A fully hidden protocol is a choice of the repository, not a missing one.
        guide.write_text("<!-- aos:when trait.docker -->\n# One\nText\n<!-- aos:end -->\n# Two\n")
        out = self.cli("seat", "protocol", "implementer")["result"]["text"]
        self.assertNotIn("Shared rules not included", out)
        self.assertNotIn("aos:source", out)
        guide.write_text("# One\n<!-- aos:when trait.dokcer -->\nText\n<!-- aos:end -->\n# Two\n")
        layers, problems = config.checkout(self.cwd), []
        documents(self.cwd, layers["project"], {}, problems, layers["runtime"]["roles"], layers["sources"],
                  layers["runtime"])
        found = [p["message"] for p in problems if "trait" in p["message"]]
        self.assertEqual(found, ["@protocol: trait.dokcer: trait not in runtime.jsonc"])

    def test_settings(self):
        for bad in ({"traits": {"a b": True}}, {"traits": {"a": "yes"}}, {"traits": []}, {"model_groups": {"top": []}},
                    {"model_groups": {"top": "opus"}}, {"model_groups": {"top": ["--"]}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                config.validate("runtime", bad)
        config.validate("runtime", {"traits": {"docker": True}, "model_groups": {"top": ["opus"]}})


del Base
