import contextlib
import copy
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks import scoped_bench as B
from benchmarks import scoped_manifest as M
from benchmarks import scoped_prompts as P
from benchmarks import scoped_score as S

MANIFEST = B.load_manifest()
SERIES = "s1"
TAG = "v0.9.0-rc.12"


def workload(name):
    return next(w for w in MANIFEST["workloads"] if w["name"] == name)


def observe(trial_id, arm, tokens=1000, elapsed=600, **over):
    """Build a complete, passing observation from the blank template."""
    obs = B.template(MANIFEST, trial_id, arm, SERIES)
    w, trial = B.trial_of(MANIFEST, trial_id)
    obs["workspace"].update(base_digest=M.BASE_DIGEST, problems=[])
    if arm != "aos":
        obs["workspace"]["skills_visible"] = []
    if MANIFEST["arms"][arm]["runtime"]:
        obs["candidate"] = {
            "tag": TAG,
            "commit": "c0ffee",
            "runtime_sha256": "r1",
            "policy": "p1",
        }
    for part in obs["participants"]:
        part.update(tokens=tokens / len(obs["participants"]), cost_usd=tokens * 1e-5)
        part["cost_usd"] /= len(obs["participants"])
        part["turns"] = 5
    prs = w["prs"]
    calls = {
        "aos": {
            "workflow": 5 * prs,
            "watch": 1,
            "report": 0,
            "native": 10,
            "harness": 3,
        },
        "report": {"workflow": 0, "watch": 1, "report": 1, "native": 10, "harness": 3},
        "ordinary": {
            "workflow": 0,
            "watch": 0,
            "report": 0,
            "native": 10,
            "harness": 3,
        },
    }[arm]
    obs["calls"] = calls
    obs["elapsed_s"] = elapsed
    closes = [i for i in P.issues_of(w, trial) if i["intent"] == "close"]
    obs["counts"] = {
        "resolved_issues": len(closes),
        "unfinished_at_cutoff": 0,
        "merged_prs": prs,
    }
    obs["evidence"] = dict.fromkeys(w["evidence"], True)
    obs["effort"] = dict.fromkeys(B.OBS_EFFORT, 0)
    obs["effort"]["hosted_ci_runs"] = prs
    obs["missed_obligations"] = 0
    obs["max_stalled_age_s"] = 60
    obs["monitoring_requests"] = 100
    obs["injections"] = dict.fromkeys(obs["injections"], True)
    if arm == "aos":
        if prs > 1:
            for entry in obs["workflow_prs"]:
                entry["calls"] = 5
        obs["telemetry_verified"] = True
        obs["recovered"] = dict.fromkeys(obs["injections"], True)
    if "dispatch" in obs:
        obs["dispatch"].update(
            pr=1,
            ready_ms=1000,
            started_ms=1000,
            released_ms=601000,
            held_ms=600000,
            reader_ms=601000,
            verified=True,
        )
    if "scheduling_turns" in obs:
        obs.update(scheduling_turns=0, scheduling_evidence=[])
    obs.update(over)
    return obs


def series(name, shape):
    """Observations for every triple and arm. shape maps an arm to kwargs."""
    out = []
    for t in workload(name)["trials"]:
        for arm in t["arms"]:
            out.append(observe(t["id"], arm, **shape.get(arm, {})))
    return out


def score(found):
    for i, obs in enumerate(found):
        obs["_file"] = f"obs{i}.json"
    return S.score(MANIFEST, found, SERIES)


def simple_shape(**aos):
    return {
        "ordinary": {"tokens": 1000, "elapsed": 600},
        "report": {"tokens": 900, "elapsed": 600},
        "aos": {"tokens": 700, "elapsed": 600} | aos,
    }


class Manifest(unittest.TestCase):
    def test_committed_file_is_the_builder_output(self):
        committed = json.loads(B.MANIFEST.read_text())
        self.assertEqual(committed, M.build())
        self.assertEqual(committed["digest"], M.digest(committed))
        self.assertEqual(M.build(), M.build())

    def test_edited_manifest_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            edited = json.loads(B.MANIFEST.read_text())
            edited["seed"] = "other"
            path = Path(tmp, "m.json")
            path.write_text(json.dumps(edited))
            with self.assertRaises(SystemExit):
                B.load_manifest(path)

    def test_every_matched_workload_has_five_triples_of_all_arms(self):
        self.assertEqual(MANIFEST["min_triples"], 5)
        for w in MANIFEST["workloads"]:
            if w["kind"] == "gate":
                self.assertEqual([t["arms"] for t in w["trials"]], [["aos"]])
                continue
            self.assertEqual(len(w["trials"]), 5)
            for t in w["trials"]:
                self.assertEqual(sorted(t["arms"]), sorted(M.ARMS))
                self.assertEqual(sorted(t["assignments"]), sorted(w["roles"]))

    def test_rotation_is_seeded_and_uses_every_order_once_per_cycle(self):
        self.assertEqual(M.rotation("simple", 6), M.rotation("simple", 6))
        self.assertEqual(len({tuple(r) for r in M.rotation("simple", 6)}), 6)
        self.assertNotEqual(M.rotation("simple", 5), M.rotation("batch", 5))

    def test_models_are_mostly_opus_and_sonnet_with_selected_astra_reads(self):
        picks = [
            a["alias"]
            for w in MANIFEST["workloads"]
            for t in w["trials"]
            for a in t["assignments"].values()
        ]
        self.assertGreater(
            picks.count("opus") + picks.count("sonnet"), 20 * picks.count("astra") // 2
        )
        astra = [
            (w["name"], r)
            for w in MANIFEST["workloads"]
            for t in w["trials"]
            for r, a in t["assignments"].items()
            if a["alias"] == "astra"
        ]
        self.assertEqual({r for _, r in astra}, {"reader"})
        same = M.build(cross_provider=False)
        self.assertNotIn("astra", json.dumps(same["workloads"]))
        self.assertNotEqual(same["digest"], MANIFEST["digest"])

    def test_neutral_base_carries_no_skill_text(self):
        for text in M.NEUTRALIZE["replace"].values():
            self.assertIsNone(B.TERMS.search(text))
        files = {
            ".agents/skills/x/SKILL.md": b"x",
            ".claude/skills": b"x",
            "tests/test_distribution.py": b"x",
            "AGENTS.md": b"old",
            "greet.py": b"g",
        }
        self.assertEqual(
            sorted(M.neutralize(files)), ["AGENTS.md", "README.md", "greet.py"]
        )

    def test_prompts_and_thresholds_live_in_the_digest(self):
        for key in ("prompts", "workloads", "fixture"):
            changed = copy.deepcopy(MANIFEST)
            changed[key] = {"x": 1}
            self.assertNotEqual(M.digest(changed), MANIFEST["digest"])
        for w in MANIFEST["workloads"]:
            self.assertEqual(w["kind"] == "gate", not w["rules"])


class Prompts(unittest.TestCase):
    def test_arms_differ_only_in_the_tool_text(self):
        w, t = B.trial_of(MANIFEST, "simple-1")
        texts = {a: P.expand(MANIFEST, w, t, a, "owner") for a in M.ARMS}
        self.assertNotIn("aos", texts["ordinary"].lower())
        self.assertNotIn("skill", texts["ordinary"].lower())
        self.assertIn("aos report", texts["report"])
        self.assertIn("Run no other aos command", texts["report"])
        self.assertNotIn("installed pr-", texts["report"])
        self.assertIn("installed pr-owner skill", texts["aos"])
        self.assertNotIn("aos pr create", texts["aos"])
        for arm in M.ARMS:
            self.assertIn("Run `python3 -m unittest discover -s tests`", texts[arm])

    def test_issue_numbers_stay_out_of_the_digest(self):
        w, t = B.trial_of(MANIFEST, "batch-2")
        text = P.expand(MANIFEST, w, t, "aos", "owner")
        self.assertIn("<issue:a>", text)
        shown = P.render(text, {"a": "11", "b": "12"})
        self.assertIn("#11", shown)
        self.assertIn("<issue:c>", shown)
        self.assertEqual(P.prompt_digest(text), P.prompt_digest(text))

    def test_director_prompt_embeds_the_correction_only_where_planned(self):
        w, t = B.trial_of(MANIFEST, "director-1")
        text = P.expand(MANIFEST, w, t, "ordinary", "director")
        self.assertIn(MANIFEST["correction"], text)
        w, t = B.trial_of(MANIFEST, "simple-1")
        self.assertNotIn(
            MANIFEST["correction"], P.expand(MANIFEST, w, t, "aos", "owner")
        )

    def test_correction_has_a_fallback_for_already_complete_help(self):
        for name in ("director", "lanes", "simple", "batch"):
            w, t = B.trial_of(MANIFEST, name + "-1")
            for arm in M.ARMS:
                text = P.expand(MANIFEST, w, t, arm, "reader")
                if name in ("director", "lanes"):
                    self.assertIn("request changes once before approval", text)
                    self.assertIn("missing from the help examples", text)
                    self.assertIn("requested change on the new head", text)
                else:
                    self.assertNotIn("help examples", text)
        old = copy.deepcopy(MANIFEST)
        old["correction"] = "historical correction"
        w, t = B.trial_of(old, "director-1")
        self.assertIn("historical correction", P.expand(old, w, t, "aos", "reader"))

    def test_batch_marks_one_issue_as_background(self):
        w, t = B.trial_of(MANIFEST, "batch-1")
        intents = [i["intent"] for i in P.issues_of(w, t)]
        self.assertEqual(intents, ["close", "close", "ref"])

    def test_runbook_lists_steps_and_injections(self):
        text = B.runbook(MANIFEST, "lanes-1", "aos")
        for needle in ("failed_front", "delayed_dispatch", "check-workspace", "accept"):
            self.assertIn(needle, text)
        with self.assertRaises(SystemExit):
            B.runbook(MANIFEST, "smoke-1", "ordinary")

    def test_template_is_all_unknown_and_prefilled_with_the_prompt_digest(self):
        obs = B.template(MANIFEST, "simple-1", "ordinary", SERIES)
        w, t = B.trial_of(MANIFEST, "simple-1")
        want = P.prompt_digest(P.expand(MANIFEST, w, t, "ordinary", "owner"))
        self.assertEqual(obs["participants"][0]["prompt_sha256"], want)
        self.assertIsNone(obs["elapsed_s"])
        self.assertTrue(all(v is None for v in obs["evidence"].values()))
        self.assertEqual(obs["calls"]["workflow"], 0)
        self.assertEqual(S.validate(obs, MANIFEST, w, t) != [], True)


NEUTRAL = {
    "AGENTS.md": M.NEUTRAL_AGENTS.encode(),
    "README.md": M.NEUTRAL_README.encode(),
    "greet.py": b"print('hi')\n",
}


def git(root, *args):
    # Fixture commits skip the host's global hooks. They never leave the temp dir.
    subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-C",
            str(root),
            *args,
        ],
        check=True,
        capture_output=True,
    )


class Workspace(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("AOS_DIR", None)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.manifest = copy.deepcopy(MANIFEST)
        self.manifest["fixture"]["base_digest"] = M.tree_digest(NEUTRAL)
        self.root = self.tmp / "work" / "clone"
        self.root.mkdir(parents=True)
        for name, data in NEUTRAL.items():
            (self.root / name).write_bytes(data)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "base")

    def check(self, arm="ordinary", tag=None):
        return B.check_workspace(
            self.root, arm, self.manifest, tag=tag, home=self.home
        )["problems"]

    def runtime(self, lock="tag v0.9.0-rc.12\n"):
        base = self.root / ".aos"
        (base / "config").mkdir(parents=True)
        (base / "aos").write_text("#!/bin/sh\n")
        (base / "runtime.sha256").write_text("abc\n")
        (base / "config/pr-skills.lock").write_text(lock)
        (base / "config/config.jsonc").write_text("{}")
        (self.root / ".git/info/exclude").write_text(".aos\n.aos-pr-skills\n.agents\n")

    def trust(self, content="{}", directory=".aos"):
        if content is not None:
            path = self.root / directory / "config/config.jsonc"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
            git(self.root, "add", "-f", str(path))
            git(self.root, "commit", "-q", "--amend", "--no-edit")
        git(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(
            self.root,
            "symbolic-ref",
            "refs/remotes/origin/HEAD",
            "refs/remotes/origin/main",
        )

    def test_runtime_arms_require_trusted_policy(self):
        self.runtime()
        git(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        for arm in ("aos", "report"):
            self.assertIn(
                "git remote set-head origin --auto", " ".join(self.check(arm))
            )
        for content in (
            None,
            "{",
            '{"schema":42}',
            '{"review":{"requireSignoff":"bad"}}',
        ):
            with self.subTest(content=content):
                self.trust(content)
                self.assertIn("missing or invalid", " ".join(self.check("report")))
        self.trust("// trusted policy\n{}")
        self.assertEqual(self.check("report"), [])

    def test_trusted_custom_layout(self):
        from aos.plugins.scoped.policy import trusted_warning

        (self.root / ".aos.env").write_text("AOS_DIR=tools/aos")
        git(self.root, "add", ".aos.env")
        self.trust(directory="tools/aos")
        self.assertIsNone(trusted_warning(self.root, "tools/aos"))
        self.assertIn("path differs", trusted_warning(self.root, ".aos"))

    def test_clean_control_has_no_problems(self):
        self.assertEqual(self.check(), [])

    def test_control_refuses_any_overlay_path(self):
        self.runtime()
        self.assertTrue(any(".aos must not exist" in p for p in self.check()))

    def test_manifest_pins_the_runtime_layout(self):
        self.runtime()
        self.assertIn(".aos/aos", P.tools(self.manifest, "report", "owner"))
        current = self.root / ".aos"
        legacy = self.root / ".aos-pr-skills"
        current.rename(legacy)
        self.assertTrue(
            any(".aos-pr-skills must not exist" in p for p in self.check("report"))
        )
        del self.manifest["fixture"]["runtime_dir"]
        self.assertEqual(self.check("report", TAG), [])
        current.mkdir()
        self.assertTrue(any(".aos must not exist" in p for p in self.check("report")))

    def test_link_to_external_runtime_is_refused(self):
        self.runtime()
        runtime = self.root / ".aos"
        runtime.rename(self.tmp / "external")
        runtime.symlink_to(self.tmp / "external")
        self.assertTrue(any("symlink" in p for p in self.check("report")))

    def test_overrides_and_parent_runtime_are_contamination(self):
        self.runtime()
        for directory in ("", "elsewhere"):
            with patch.dict(os.environ, AOS_DIR=directory):
                self.assertTrue(any("AOS_DIR" in p for p in self.check("report")))
        (self.home / ".aos").mkdir()
        (self.root / ".aos.env").write_text("AOS_DIR=elsewhere")
        found = "\n".join(self.check("report"))
        self.assertIn(".aos runtime", found)
        self.assertIn(".aos.env", found)

    def test_changed_base_text_is_found_by_digest(self):
        (self.root / "AGENTS.md").write_text("Use the installed pr-owner skill.\n")
        git(self.root, "commit", "-qam", "edit")
        self.assertTrue(any("base tree" in p for p in self.check()))

    def test_dirty_checkout_history_and_extra_refs_are_found(self):
        (self.root / "extra.txt").write_text("x")
        self.assertTrue(any("dirty" in p for p in self.check()))
        (self.root / "extra.txt").unlink()
        git(self.root, "branch", "t3/other")
        self.assertTrue(any("refs other than main" in p for p in self.check()))

    def test_parent_and_user_level_skills_count_as_contamination(self):
        parent = self.root.parent
        (parent / ".agents/skills/pr-owner").mkdir(parents=True)
        (parent / "AGENTS.md").write_text("Run .aos-pr-skills/aos report\n")
        (self.home / ".claude/skills/aos-helper").mkdir(parents=True)
        found = "\n".join(self.check())
        self.assertIn("ancestor", found)
        self.assertIn("pr-owner", found)
        self.assertIn("mentions pr-skills or aos", found)
        self.assertIn("aos-helper", found)

    def test_report_arm_allows_runtime_but_never_skills(self):
        self.runtime()
        self.trust()
        self.assertEqual(self.check("report", tag=TAG), [])
        (self.root / ".agents").mkdir()
        self.assertTrue(
            any(".agents must not exist" in p for p in self.check("report", TAG))
        )

    def test_local_rehearsal_and_wrong_tag_are_refused(self):
        self.runtime(
            "# Local rehearsal only. This is not a published release.\ntag v0.9.0-rc.905\n"
        )
        found = "\n".join(self.check("report", TAG))
        self.assertIn("local rehearsal", found)
        self.assertIn("rc.905", found)

    def test_aos_arm_needs_its_role_skills(self):
        self.runtime()
        self.trust()
        self.assertTrue(any("pr-owner is missing" in p for p in self.check("aos", TAG)))
        for skill in B.REQUIRED_SKILLS:
            folder = self.root / ".agents/skills" / skill
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text("x")
        self.assertEqual(self.check("aos", TAG), [])

    def test_report_records_candidate_and_merges_into_an_observation(self):
        self.runtime()
        self.trust()
        report = B.check_workspace(self.root, "report", self.manifest, TAG, self.home)
        self.assertEqual(report["candidate"]["tag"], TAG)
        self.assertEqual(report["candidate"]["runtime_sha256"], "abc")
        self.assertTrue(report["candidate"]["policy"])
        obs = B.template(MANIFEST, "simple-1", "report", SERIES)
        path = self.tmp / "obs.json"
        path.write_text(json.dumps(obs))
        args = B.parser().parse_args(
            [
                "check-workspace",
                str(self.root),
                "--arm",
                "report",
                "--skills",
                "none",
                "--commit",
                "abc123",
                "--into",
                str(path),
            ]
        )
        B.merge_into(path, report, args)
        merged = json.loads(path.read_text())
        self.assertEqual(merged["workspace"]["skills_visible"], [])
        self.assertEqual(merged["candidate"]["commit"], "abc123")
        self.assertEqual(merged["workspace"]["base_digest"], M.tree_digest(NEUTRAL))


class Accept(unittest.TestCase):
    def test_acceptance_runs_the_issue_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "successor.py").write_text("def successor(n):\n    return n + 1\n")
            (root / "tests/test_successor.py").write_text(
                "import unittest\nfrom successor import successor\n\n\n"
                "class T(unittest.TestCase):\n    def test(self):\n"
                "        self.assertEqual(successor(1), 2)\n"
            )
            self.assertTrue(B.accept(MANIFEST, "smoke-1", root)["acceptance"])
            (root / "successor.py").write_text("def successor(n):\n    return n\n")
            self.assertFalse(B.accept(MANIFEST, "smoke-1", root)["acceptance"])


class Scoring(unittest.TestCase):
    def test_scheduling_evidence_is_private_and_required_in_all_directed_arms(self):
        for name in ("director", "lanes"):
            found = series(name, {})
            for obs in found[:3]:
                obs.update(
                    scheduling_turns=1, scheduling_evidence=["private board decision"]
                )
                result = score(found)
                self.assertNotIn("private board decision", json.dumps(result))
                row = result["workloads"][name]
                self.assertEqual(row["verdict"], "pass")
                self.assertTrue(
                    any(
                        c.get("scheduling_turns") == 1 and c["arm"] == obs["arm"]
                        for c in row["checks"]
                    )
                )
                for field in ("scheduling_turns", "scheduling_evidence"):
                    saved = obs.pop(field)
                    self.assertEqual(
                        score(found)["workloads"][name]["verdict"], "unknown"
                    )
                    obs[field] = saved
            target = next(o for o in found if o["arm"] == "aos")
            target["effort"]["admin_turns"] = 1
            self.assertEqual(score(found)["verdict"], "fail")

    def test_directed_turn_counts_must_be_reconcilable(self):
        for name in ("director", "lanes"):
            found = series(name, {})
            for obs in found[:3]:
                person = obs["participants"][-1]
                for bad in (-1, True, 1.5, "2"):
                    person["turns"] = bad
                    self.assertTrue(score(found)["invalid"])
                person.pop("turns")
                self.assertEqual(score(found)["workloads"][name]["verdict"], "unknown")
                person["turns"] = 5

    def test_scheduling_rejects_inconsistent_records(self):
        for count, notes in (
            (True, ["x"]),
            (-1, []),
            (1.5, ["x"]),
            (1, []),
            (1, [" "]),
            (1, "x"),
            (2, ["x", " x "]),
            (15, list(map(str, range(15)))),
        ):
            obs = observe(
                "director-1", "aos", scheduling_turns=count, scheduling_evidence=notes
            )
            obs["effort"]["admin_turns"] = 1
            self.assertTrue(score([obs])["invalid"], (count, notes))

    def test_planning_still_fails_ordinary_work_and_frozen_director(self):
        obs = observe("simple-1", "aos")
        self.assertNotIn("scheduling_turns", obs)
        obs["effort"]["admin_turns"] = 1
        self.assertEqual(score([obs])["verdict"], "fail")
        old = copy.deepcopy(MANIFEST)
        del old["directed_scheduling"]
        old["digest"] = M.digest(old)
        obs = observe("director-1", "aos", manifest=old["digest"])
        del obs["scheduling_turns"], obs["scheduling_evidence"]
        obs["effort"]["admin_turns"] = 1
        result = S.score(old, [obs], SERIES)
        self.assertEqual(result["verdict"], "fail")
        self.assertNotIn("scheduling_turns", json.dumps(result))

    def test_qualification_is_absolute_for_all_arms(self):
        found = [observe("smoke-1", "aos")]
        for name in ("simple", "batch", "director", "lanes"):
            found.extend(series(name, simple_shape(tokens=1200, elapsed=900)))
        self.assertEqual(len(found), 61)
        result = score(found)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["next"]["action"], "done")
        self.assertEqual(
            result["workloads"]["simple"]["pairs"]["aos-ordinary"]["verdict"], "fail"
        )
        target = next(
            o for o in found if o["arm"] == "aos" and o["workload"] == "lanes"
        )
        for key, field in [
            (target, "telemetry_verified"),
            (target["recovered"], "failed_front"),
            (target["evidence"], "signed_review"),
        ]:
            key[field] = None
            self.assertEqual(score(found)["next"]["action"], "fill")
            key[field] = False
            self.assertEqual(score(found)["next"]["action"], "stop")
            key[field] = True
        target["counts"]["unfinished_at_cutoff"] = 1
        self.assertEqual(score(found)["verdict"], "fail")

    def test_gate_is_directed_only_and_historical_owner_still_expands(self):
        w, t = B.trial_of(MANIFEST, "batch-1")
        for arm in M.ARMS:
            prompt = P.expand(MANIFEST, w, t, arm, "owner")
            self.assertNotIn("review_dispatch", prompt)
            self.assertNotIn("director assigned", prompt)
            self.assertIn("exactly one pull request", prompt)
        old = copy.deepcopy(MANIFEST)
        del old["prompts"]["grouped"]
        del old["prompts"]["directed"]
        old["prompts"]["owner"] = "legacy {issues}"
        self.assertTrue(P.expand(old, w, t, "ordinary", "owner").startswith("legacy "))
        w, t = B.trial_of(MANIFEST, "director-1")
        for arm in M.ARMS:
            self.assertEqual(
                P.expand(MANIFEST, w, t, arm, "director").count("review_dispatch.py"), 1
            )
            self.assertNotIn("review_dispatch", P.expand(MANIFEST, w, t, arm, "reader"))

    def test_dispatch_receipt_and_bypass(self):
        for arm in M.ARMS:
            target = observe("director-1", arm)
            w, t = B.trial_of(MANIFEST, "director-1")
            self.assertFalse(S.validate(target, MANIFEST, w, t))
            del target["dispatch"]["held_ms"]
            self.assertIn(
                "missing dispatch evidence", S.validate(target, MANIFEST, w, t)
            )
            for invalid in (
                {"held_ms": 599999},
                {"reader_ms": 600999},
                {"verified": False},
                {"ready_ms": 1001},
            ):
                target = observe("director-1", arm)
                target["dispatch"].update(invalid)
                self.assertFalse(S.validate(target, MANIFEST, w, t))
                self.assertFalse(S.trial_ok(target, w))
                if arm == "aos":
                    self.assertEqual(score([target])["verdict"], "fail")
        target = observe("director-1", "aos")
        target["recovered"]["delayed_dispatch"] = False
        self.assertEqual(score([target])["verdict"], "fail")

    def test_confirmed_no_reader_after_dispatch_at_cutoff(self):
        w, t = B.trial_of(MANIFEST, "director-1")
        for arm in M.ARMS:
            obs = observe("director-1", arm, elapsed=4500)
            obs["dispatch"]["reader_ms"] = None
            obs["counts"]["unfinished_at_cutoff"] = 1
            obs["evidence"]["merged"] = False
            if arm == "aos":
                obs["recovered"]["delayed_dispatch"] = False
            self.assertIn("missing dispatch evidence", S.validate(obs, MANIFEST, w, t))
            obs["dispatch"]["no_launch_evidence"] = (
                "thread and forge show no reviewer for PR 1"
            )
            self.assertFalse(S.validate(obs, MANIFEST, w, t))
            self.assertFalse(S.trial_ok(obs, w))
            if arm == "aos":
                self.assertEqual(score([obs])["verdict"], "fail")
            obs["elapsed_s"] -= 1
            self.assertIn("missing dispatch evidence", S.validate(obs, MANIFEST, w, t))

    def test_failed_control_and_skipped_injection(self):
        found = (
            [observe("smoke-1", "aos")]
            + series("simple", {})
            + series("batch", {})
            + series("director", {})
        )
        target = next(
            o for o in found if o["arm"] == "ordinary" and o["workload"] == "director"
        )
        target.update(
            elapsed_s=4500,
            participants=target["participants"][:1],
            unreachable_roles={"reader": "session 1", "owner": "session 1"},
            unreachable_injections={"delayed_dispatch": "no PR", "correction": "no PR"},
        )
        target["counts"].update(unfinished_at_cutoff=3, merged_prs=0, resolved_issues=0)
        target["evidence"]["merged"] = False
        target["injections"] = dict.fromkeys(target["injections"], False)
        self.assertEqual(score(found)["next"]["trial"], "lanes-1")
        del target["unreachable_injections"]["delayed_dispatch"]
        self.assertEqual(score(found)["next"]["action"], "review")
        target["unreachable_injections"]["delayed_dispatch"] = "no PR"
        target["arm"] = "aos"
        target["candidate"] = found[0]["candidate"]
        w, t = B.trial_of(MANIFEST, "director-1")
        target["participants"][0]["prompt_sha256"] = P.prompt_digest(
            P.expand(MANIFEST, w, t, "aos", "director")
        )
        self.assertEqual(score([target])["next"]["action"], "stop")

    def test_historical_limit_and_expanded_prompts(self):
        old = copy.deepcopy(MANIFEST)
        del old["qualification_version"]
        old["workloads"][0]["budgets"].append(
            {"arms": ["aos"], "metric": "calls.workflow", "op": "eq", "limit": 5}
        )
        old["digest"] = M.digest(old)
        obs = observe(
            "smoke-1", "aos", manifest=old["digest"], extra_reason="missing_fact"
        )
        obs["calls"]["workflow"] = 6
        self.assertEqual(S.score(old, [obs], SERIES)["next"]["action"], "stop")
        for name, limit in [("director", 4), ("lanes", 12)]:
            w, t = B.trial_of(MANIFEST, name + "-1")
            for arm in M.ARMS:
                prompt = P.expand(MANIFEST, w, t, arm, "director")
                self.assertIn("one pull request per closing issue", prompt)
                self.assertEqual(
                    prompt.count("Only on the pull request that adds --times"), 1
                )
            hosted = next(
                r for r in w["budgets"] if r["metric"] == "effort.hosted_ci_runs"
            )
            self.assertEqual(hosted["limit"], limit)

    def test_no_offsetting_excess_calls_or_discarding_valid_failures(self):
        found = series("director", {})
        obs = next(o for o in found if o["arm"] == "aos")
        obs["workflow_prs"][0]["calls"] = 6
        obs["workflow_prs"][1]["calls"] = 4
        self.assertEqual(score(found)["next"]["action"], "fill")
        obs["workflow_prs"][0]["reason"] = "redundant_read"
        self.assertEqual(score(found)["workloads"]["director"]["verdict"], "pass")
        obs["calls"]["workflow"] = 18
        self.assertEqual(score(found)["next"]["action"], "fill")
        obs["calls"]["workflow"] = 15
        redo = copy.deepcopy(obs)
        obs["telemetry_verified"] = False
        for reason in (" ", "ignore this failure"):
            obs["void_reason"] = reason
            self.assertEqual(score([*found, redo])["next"]["action"], "review")

    def test_nothing_observed_is_incomplete_and_never_passes(self):
        result = score([])
        self.assertEqual(result["verdict"], "incomplete")
        self.assertEqual(result["next"]["trial"], "smoke-1")

    def test_complete_better_series_passes_and_recommends_aos(self):
        found = series("simple", simple_shape())
        found.append(observe("smoke-1", "aos"))
        result = score(found)["workloads"]
        self.assertEqual(result["smoke"]["gate"], "go")
        self.assertEqual(result["simple"]["verdict"], "pass")
        self.assertEqual(result["simple"]["recommendation"], "aos")
        self.assertEqual(score(found)["next"]["trial"], "batch-1")

    def test_each_threshold_can_fail(self):
        base = simple_shape()
        cases = {
            "tokens": {"aos": {"tokens": 1000}},
            "landing": {"aos": {"elapsed": 700}},
            "evidence": {
                "aos": {
                    "evidence": dict.fromkeys(workload("simple")["evidence"], True)
                    | {"signed_review": False}
                }
            },
            "missed": {"aos": {"missed_obligations": 1}},
        }
        for rule, change in cases.items():
            shape = {**base, "aos": {**base["aos"], **change["aos"]}}
            row = score(series("simple", shape))["workloads"]["simple"]
            by_id = {r["id"]: r for r in row["pairs"]["aos-ordinary"]["rules"]}
            self.assertEqual(by_id[rule]["result"], "fail", rule)
            self.assertEqual(
                row["verdict"],
                "pass" if rule in ("tokens", "landing") else "fail",
                rule,
            )

    def test_unknown_threshold_metric_cannot_pass(self):
        found = series("simple", simple_shape())
        victim = next(o for o in found if o["arm"] == "aos")
        victim["participants"][0]["tokens"] = None
        row = score(found)["workloads"]["simple"]
        by_id = {r["id"]: r for r in row["pairs"]["aos-ordinary"]["rules"]}
        self.assertEqual(by_id["tokens"]["result"], "unknown")
        self.assertIsNotNone(by_id["tokens"]["indicative"])
        self.assertEqual(row["verdict"], "pass")

    def test_missing_triple_is_unknown_not_a_pass(self):
        found = [o for o in series("simple", simple_shape()) if o["triple"] != 5]
        row = score(found)["workloads"]["simple"]
        self.assertEqual(row["verdict"], "unknown")
        self.assertEqual(row["pairs"]["aos-ordinary"]["rules"][0]["n"], 4)

    def test_report_only_is_preferred_when_aos_adds_nothing(self):
        shape = simple_shape()
        shape["aos"] = {"tokens": 900, "elapsed": 600}
        shape["report"] = {"tokens": 700, "elapsed": 600}
        row = score(series("simple", shape))["workloads"]["simple"]
        self.assertEqual(row["verdict"], "pass")
        self.assertEqual(row["recommendation"], "report-only")

    def test_ordinary_is_preferred_when_nothing_beats_it(self):
        shape = {a: {"tokens": 1000, "elapsed": 600} for a in M.ARMS}
        row = score(series("simple", shape))["workloads"]["simple"]
        self.assertEqual(row["recommendation"], "ordinary")
        self.assertEqual(row["verdict"], "pass")

    def test_budgets_apply_per_arm_and_unknown_cannot_pass(self):
        found = series("simple", simple_shape())
        aos = next(o for o in found if o["arm"] == "aos")
        aos["effort"]["admin_turns"] = 1
        row = score(found)["workloads"]["simple"]
        self.assertEqual(row["budgets"], "fail")
        self.assertEqual(row["verdict"], "fail")
        aos["effort"]["admin_turns"] = None
        row = score(found)["workloads"]["simple"]
        self.assertEqual(row["budgets"], "unknown")

    def test_smoke_requires_extra_call_reason_and_stops_on_unexplained_turns(self):
        self.assertEqual(
            score([observe("smoke-1", "aos")])["workloads"]["smoke"]["gate"], "go"
        )
        missing = observe("smoke-1", "aos")
        missing["participants"][-1]["tokens"] = None
        self.assertEqual(score([missing])["workloads"]["smoke"]["gate"], "incomplete")
        missing["participants"][-1]["tokens"] = 0
        self.assertEqual(score([missing])["workloads"]["smoke"]["gate"], "stop")
        extra = observe("smoke-1", "aos")
        extra["calls"]["workflow"] = 6
        self.assertEqual(score([extra])["next"]["action"], "fill")
        extra["workflow_prs"][0]["reason"] = "other"
        self.assertEqual(score([extra])["next"]["action"], "fill")
        extra["workflow_prs"][0]["reason"] = "redundant_read"
        smoke = score([extra])["workloads"]["smoke"]
        self.assertEqual(smoke["gate"], "go")
        self.assertEqual(smoke["checks"][-1]["reason"], "redundant_read")
        turns = observe("smoke-1", "aos")
        turns["effort"]["unexplained_extra_turns"] = 1
        self.assertEqual(score([turns])["workloads"]["smoke"]["gate"], "stop")
        unknown = observe("smoke-1", "aos")
        unknown["evidence"]["merged"] = None
        self.assertEqual(score([unknown])["workloads"]["smoke"]["gate"], "incomplete")

    def test_failed_workload_stops_the_next_stage(self):
        shape = simple_shape(missed_obligations=1)
        found = series("simple", shape) + [observe("smoke-1", "aos")]
        step = score(found)["next"]
        self.assertEqual((step["action"], step["workload"]), ("stop", "simple"))

    def test_invalid_observations_are_listed_and_do_not_count(self):
        found = series("simple", simple_shape())
        by = {(o["triple"], o["arm"]): o for o in found}
        by[(1, "ordinary")]["workspace"]["skills_visible"] = ["pr-owner"]
        by[(2, "aos")]["participants"][0]["prompt_sha256"] = "0" * 64
        by[(3, "report")]["workspace"]["problems"] = ["dirty"]
        by[(4, "aos")]["participants"][0]["model"] = "gpt-x"
        by[(5, "aos")]["candidate"]["tag"] = "v0.9.0-rc.905-local"
        by[(5, "ordinary")]["effort"]["aos_violations"] = None
        result = score(found)
        reasons = "\n".join(p for row in result["invalid"] for p in row["problems"])
        for needle in (
            "a pr skill",
            "prompt digest",
            "workspace check",
            "model differs",
            "released tag",
            "aos or skill use",
        ):
            self.assertIn(needle, reasons)
        self.assertEqual(result["workloads"]["simple"]["verdict"], "unknown")

    def test_voided_attempt_is_history_and_unvoided_duplicate_is_invalid(self):
        found = series("simple", simple_shape())
        first = next(o for o in found if o["arm"] == "report" and o["triple"] == 1)
        redo = copy.deepcopy(first)
        redo["attempt"] = 2
        first["workspace"]["problems"] = ["provider unavailable at setup"]
        first["void_reason"] = "provider outage before any work"
        result = score([*found, redo])
        self.assertEqual(len(result["history"]), 1)
        self.assertEqual(result["invalid"], [])
        first["void_reason"] = None
        result = score([*found, redo])
        self.assertIn("several attempts", result["invalid"][0]["problems"][0])

    def test_candidate_must_stay_the_same_across_the_series(self):
        found = series("simple", simple_shape())
        found.append(observe("smoke-1", "aos"))
        next(o for o in found if o["arm"] == "aos")["candidate"]["tag"] = "v0.9.0-rc.13"
        result = score(found)
        self.assertEqual(result["verdict"], "fail")
        self.assertTrue(result["problems"])

    def test_scale_workload_needs_a_strict_gain_and_counts_unfinished_work(self):
        def lanes(aos, ordinary, report):
            shape = {"aos": aos, "ordinary": ordinary, "report": report}
            found = []
            for t in workload("lanes")["trials"]:
                for arm in t["arms"]:
                    kw = dict(shape[arm])
                    done = kw.pop("done")
                    obs = observe(t["id"], arm, elapsed=3600, **kw)
                    obs["counts"].update(
                        resolved_issues=done, unfinished_at_cutoff=10 - done
                    )
                    obs["evidence"]["quiet_exit"] = True
                    found.append(obs)
            return score(found)["workloads"]["lanes"]

        better = lanes(
            {"done": 10, "tokens": 1000},
            {"done": 8, "tokens": 1000},
            {"done": 9, "tokens": 1000},
        )
        ids = {r["id"]: r for r in better["pairs"]["aos-ordinary"]["rules"]}
        self.assertEqual(ids["throughput"]["result"], "pass")
        self.assertEqual(ids["cost"]["result"], "pass")
        self.assertEqual(ids["strict"]["result"], "pass")
        self.assertEqual(better["verdict"], "pass")
        same = lanes(*[{"done": 8, "tokens": 1000}] * 3)
        ids = {r["id"]: r for r in same["pairs"]["aos-ordinary"]["rules"]}
        self.assertEqual(ids["strict"]["result"], "fail")
        worse = lanes(
            {"done": 6, "tokens": 1000},
            {"done": 8, "tokens": 1000},
            {"done": 8, "tokens": 1000},
        )
        self.assertEqual(worse["verdict"], "fail")

    def test_zero_resolutions_cost_infinity_not_unknown(self):
        obs = observe("lanes-1", "aos")
        obs["counts"]["resolved_issues"] = 0
        self.assertEqual(S.metric(obs, "cost_per_resolution"), float("inf"))
        obs["participants"][0]["cost_usd"] = None
        self.assertIsNone(S.metric(obs, "cost_per_resolution"))

    def test_load_reads_files_and_the_cli_prints_a_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i, obs in enumerate(series("simple", simple_shape())):
                Path(tmp, f"o{i}.json").write_text(json.dumps(obs))
            Path(tmp, "notes.json").write_text("{}")
            Path(tmp, "bad.json").write_text("[")
            self.assertEqual(len(S.load(tmp)), 15)
            args = B.parser().parse_args(["score", tmp, "--json"])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(B.cmd_score(MANIFEST, args), 1)
            self.assertEqual(json.loads(out.getvalue())["series"], SERIES)

    def test_numbers_reject_booleans_negatives_and_nan(self):
        for bad in (True, -1, float("nan"), "5", None):
            self.assertIsNone(S.num(bad))
        self.assertEqual(S.num(0), 0)


if __name__ == "__main__":
    unittest.main()
