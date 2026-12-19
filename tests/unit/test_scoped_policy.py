import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from aos.core.api import Refused
from aos.forge.facts import Pull, Repository
from aos.forge.transport import Collection
from aos.plugins.scoped import policy, policy_hooks

REPO = Repository("github.com", "R_1", "o/r", "main")


def git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


class Checkout:
    def __init__(self, review=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.invalid")
        git(self.root, "config", "user.name", "t")
        git(self.root, "config", "commit.gpgsign", "false")
        files = {"auth/login.py": "a = 1\n", "app/main.py": "x = 1\n", "README": "r\n"}
        files[".aos/config/config.jsonc"] = "{}"
        if review is not None:
            files[".aos/config/config.jsonc"] = json.dumps({"review": review})
        self.main = self.commit(files, "base")
        git(self.root, "update-ref", "refs/remotes/origin/HEAD", self.main)

    def commit(self, files, message):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", message)
        return git(self.root, "rev-parse", "HEAD")

    def close(self):
        self.tmp.cleanup()


class FakeForge:
    def __init__(self, root, paths=None):
        self.client = SimpleNamespace(root=root)
        self.repository = REPO
        self._paths = paths

    def paths(self, pr):
        return self._paths

    def merge(self, *args):
        raise AssertionError("policy must not write")


def pull(head, base, labels=(), target="main", number=7):
    return Pull(
        REPO,
        number,
        "u",
        "t",
        "",
        "open",
        "a",
        "now",
        tuple(labels),
        "PR_1",
        "b",
        "R_1",
        head,
        target,
        base,
        False,
        None,
        None,
        1,
    )


def entry(provider, fn):
    return SimpleNamespace(provider=provider, phase="after", load=lambda: fn)


def readonly(fn):
    fn.aos_write = False
    return fn


def selection(**routes):
    return SimpleNamespace(
        digest="d" * 64,
        hooks={
            {"requirements": policy_hooks.REQUIREMENTS, "carry": policy_hooks.CARRY}[
                k
            ]: v
            for k, v in routes.items()
        },
    )


class Base(unittest.TestCase):
    review = None

    def setUp(self):
        self.repo = Checkout(self.review)
        self.addCleanup(self.repo.close)
        self.chosen = None
        hook = patch.object(policy_hooks, "selection", lambda: self.chosen)
        hook.start()
        self.addCleanup(hook.stop)

    def branch(self, files, start=None):
        git(self.repo.root, "checkout", "-q", "-B", "work", start or self.repo.main)
        head = self.repo.commit(files, "work")
        git(self.repo.root, "checkout", "-q", "main")
        return head

    def api(self, paths=None):
        return FakeForge(self.repo.root, paths)


class DefaultRequirements(Base):
    def test_ordinary_change_needs_one_regular_review(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        result = policy.describe(self.api(), pull(head, self.repo.main))
        self.assertEqual(result["requirements"], {"regular": 1})
        self.assertEqual(result["final"], {})
        self.assertFalse(result["uncertain"])
        self.assertEqual(result["details"]["paths"]["source"], "git")

    def test_security_label_adds_final_high_effort_cold_read(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        api = self.api()
        pr = pull(head, self.repo.main, labels=["security"])
        self.assertEqual(policy.requirements(api, pr), {"regular": 1, "security": 1})
        final = policy.describe(api, pr)["final"]["security"]
        self.assertEqual(
            final, {"effort": "high", "phase": "cold", "scope": "full", "final": True}
        )
        why = [
            d
            for d in policy.describe(api, pr)["decisions"]
            if d["requirement"] == "security"
        ]
        self.assertEqual(why[0]["reason"], "security label")

    def test_missing_trusted_policy_is_uncertain_but_usable(self):
        git(self.repo.root, "update-ref", "-d", "refs/remotes/origin/HEAD")
        head = self.branch({"app/main.py": "x = 2\n"})
        result = policy.describe(self.api(), pull(head, self.repo.main))
        self.assertEqual(result["requirements"], {"regular": 1})
        self.assertTrue(result["uncertain"])
        self.assertIn("Trusted policy unavailable", result["warnings"][0])
        self.assertFalse(result["requireSignoff"])
        self.assertIn("requireSignoff", str(result["warnings"]))

    def test_forge_fallback_reports_partial_paths(self):
        api = self.api(Collection(("app/x.py",), False))
        pr = pull("a" * 40, "b" * 40)
        result = policy.describe(api, pr)
        self.assertTrue(result["uncertain"])
        self.assertEqual(result["details"]["paths"]["source"], "forge")
        self.assertIn("Changed paths incomplete", " ".join(result["warnings"]))


class ConfiguredRequirements(Base):
    review: ClassVar = {
        "require": {"regular": 1},
        "rules": [
            {
                "paths": ["auth/**"],
                "require": {"regular": 1, "security": 1},
                "reason": "auth paths",
                "guide": "docs/auth.md",
            },
            {"labels": ["gateway"], "targets": ["main"], "require": {"regular": 2}},
        ],
        "final": {"security": {"effort": "max", "phase": "cold", "scope": "full"}},
        "boundaries": {"security": ["auth/**", "rpc/**"]},
    }

    def test_rename_source_side_matches_path_rule(self):
        git(self.repo.root, "checkout", "-q", "-B", "work", self.repo.main)
        git(self.repo.root, "mv", "auth/login.py", "app/login.py")
        git(self.repo.root, "commit", "-q", "-m", "move")
        head = git(self.repo.root, "rev-parse", "HEAD")
        git(self.repo.root, "checkout", "-q", "main")
        result = policy.describe(self.api(), pull(head, self.repo.main))
        self.assertEqual(result["requirements"], {"regular": 1, "security": 1})
        decision = result["decisions"][-1]
        self.assertEqual(decision["guide"], "docs/auth.md")
        self.assertIn("auth/login.py", decision["reason"])
        self.assertEqual(result["final"]["security"]["effort"], "max")
        self.assertEqual(result["decisions"][0]["source"], "config")

    def test_rules_take_the_highest_count_and_need_every_matcher(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        api = self.api()
        self.assertEqual(
            policy.requirements(api, pull(head, self.repo.main, labels=["gateway"])),
            {"regular": 2},
        )
        other = pull(head, self.repo.main, labels=["gateway"], target="dev")
        self.assertEqual(policy.requirements(api, other), {"regular": 1})

    def test_invalid_policy_falls_back_with_warning(self):
        for bad in (
            {"rules": [{"require": {"x": 1}}]},
            {"surprise": 1},
            {"requireSignoff": 1},
            {"requireSignoff": "false"},
            {"requireSignoff": None},
            {"require": {"regular": "1"}},
        ):
            with self.subTest(bad=bad), self.assertRaises(policy.PolicyError):
                policy.settings({"review": bad})


class Hooks(Base):
    def test_requirements_hook_adds_with_provenance(self):
        @readonly
        def add(ctx, proposal):
            assert ctx.facts["paths"] == ("app/rpc.py",)
            return {
                "require": {**proposal["require"], "gateway": 1},
                "reason": "RPC contract changed",
            }

        self.chosen = selection(requirements=(entry("acme/rpc", add),))
        head = self.branch({"app/rpc.py": "y = 1\n"})
        result = policy.describe(self.api(), pull(head, self.repo.main))
        self.assertEqual(result["requirements"], {"regular": 1, "gateway": 1})
        self.assertEqual(result["decisions"][-1]["source"], "plugin acme/rpc")
        self.assertEqual(
            result["details"]["plugins"], [{"provider": "acme/rpc", "result": "ok"}]
        )
        self.assertEqual(result["details"]["extensions"], "d" * 64)

    def test_forge_view_is_read_only(self):
        @readonly
        def write(ctx, proposal):
            ctx.forge.merge(None)

        self.chosen = selection(requirements=(entry("acme/bad", write),))
        head = self.branch({"app/main.py": "x = 2\n"})
        result = policy.describe(self.api(), pull(head, self.repo.main))
        self.assertEqual(result["requirements"], {"regular": 1})
        self.assertTrue(result["uncertain"])
        self.assertIn("acme/bad failed", result["warnings"][0])

    def test_timeout_kills_hook_and_keeps_builtin(self):
        @readonly
        def slow(ctx, proposal):
            time.sleep(30)

        self.chosen = selection(requirements=(entry("acme/slow", slow),))
        head = self.branch({"app/main.py": "x = 2\n"})
        with patch.dict(policy.DEFAULT, hook_timeout=0.3):
            started = time.monotonic()
            result = policy.describe(self.api(), pull(head, self.repo.main))
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(result["requirements"], {"regular": 1})
        self.assertIn("acme/slow timeout", result["warnings"][0])

    def test_invalid_answers_and_write_hooks_are_rejected(self):
        def writer(ctx, proposal):
            return None

        for fn, code in (
            (readonly(lambda ctx, p: {"require": {"regular": "lots"}}), "invalid"),
            (readonly(lambda ctx, p: {"bogus": 1}), "invalid"),
            (writer, "failed"),
        ):
            with self.subTest(code=code):
                self.chosen = selection(requirements=(entry("acme/x", fn),))
                head = self.branch({"app/main.py": "x = 2\n"})
                result = policy.describe(self.api(), pull(head, self.repo.main))
                self.assertEqual(result["details"]["plugins"][0]["result"], code)
                self.assertEqual(result["requirements"], {"regular": 1})

    def test_carry_hook_overrides_default_and_disagreement_is_thorough(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        later = self.branch({"app/main.py": "x = 3\n"}, start=head)
        self.chosen = selection(
            carry=(
                entry(
                    "acme/a",
                    readonly(
                        lambda ctx, p: {"action": "carry", "reason": "format only"}
                    ),
                ),
                entry(
                    "acme/b",
                    readonly(
                        lambda ctx, p: {
                            "action": "full",
                            "reason": "new method",
                            "scope": "rpc",
                        }
                    ),
                ),
            )
        )
        api = self.api()
        pr = pull(later, self.repo.main)
        decision = policy.carry_decision(api, pr, head, "security", self.repo.main)
        self.assertEqual(decision["builtin"], "delta")
        self.assertEqual(
            (decision["action"], decision["source"], decision["scope"]),
            ("full", "plugin acme/b", "rpc"),
        )
        self.assertIn("disagree", decision["warnings"][0])
        self.assertFalse(policy.carry(api, pr, head, "security", self.repo.main))

    def test_carry_hook_can_preserve_review(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        later = self.branch({"app/main.py": "x  =  2\n"}, start=head)
        self.chosen = selection(
            carry=(
                entry(
                    "acme/a",
                    readonly(
                        lambda ctx, p: {"action": "carry", "reason": "format only"}
                    ),
                ),
            )
        )
        self.assertTrue(
            policy.carry(
                self.api(),
                pull(later, self.repo.main),
                head,
                "security",
                self.repo.main,
            )
        )

    def test_failed_carry_hook_keeps_builtin(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        self.chosen = selection(
            carry=(entry("acme/a", readonly(lambda ctx, p: 1 / 0)),)
        )
        decision = policy.carry_decision(
            self.api(), pull(head, self.repo.main), head, "regular", self.repo.main
        )
        self.assertTrue(decision["carry"])
        self.assertIn("acme/a failed", decision["warnings"][0])


class Carry(Base):
    def test_same_revision(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        self.assertTrue(
            policy.carry(
                self.api(), pull(head, self.repo.main), head, "regular", self.repo.main
            )
        )

    def test_author_change_needs_delta(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        later = self.branch({"app/main.py": "x = 3\n"}, start=head)
        decision = policy.carry_decision(
            self.api(), pull(later, self.repo.main), head, "regular", self.repo.main
        )
        self.assertEqual(decision["action"], "delta")
        self.assertIn("author change", decision["reason"])

    def test_unrelated_target_movement_carries_same_patch(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        moved = self.repo.commit({"README": "changed\n"}, "docs")
        rebased = self.branch({"app/main.py": "x = 2\n"}, start=moved)
        api = self.api()
        pr = pull(rebased, moved)
        decision = policy.carry_decision(api, pr, head, "regular", self.repo.main)
        self.assertTrue(decision["carry"], decision)
        self.assertIn("inferred boundary", decision["reason"])
        self.assertEqual(policy.describe(api, pr)["details"]["carry"], [decision])

    def test_base_inside_boundary_needs_delta_but_keeps_cold(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        moved = self.repo.commit({"app/other.py": "z = 1\n"}, "neighbour")
        api = self.api()
        pr = pull(head, moved)
        regular = policy.carry_decision(api, pr, head, "regular", self.repo.main)
        self.assertEqual(regular["action"], "delta")
        self.assertIn("app/other.py", regular["reason"])
        security = policy.carry_decision(api, pr, head, "security", self.repo.main)
        self.assertTrue(security["carry"])
        self.assertIn("cold approval retained", security["reason"])

    def test_conflict_resolution_needs_delta(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        moved = self.repo.commit({"app/main.py": "x = 9\n"}, "conflict")
        resolved = self.branch({"app/main.py": "x = 10\n"}, start=moved)
        decision = policy.carry_decision(
            self.api(), pull(resolved, moved), head, "regular", self.repo.main
        )
        self.assertEqual(decision["action"], "delta")
        self.assertIn("conflict", decision["reason"])

    def test_missing_evidence_is_unknown_not_a_pass(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        api = self.api()
        for previous, base in (
            (head, None),
            ("f" * 40, self.repo.main),
            ("bad", self.repo.main),
        ):
            with self.subTest(previous=previous, base=base):
                decision = policy.carry_decision(
                    api, pull(head, self.repo.main), previous, "regular", base
                )
                self.assertEqual(decision["action"], "unknown")
                self.assertFalse(decision["carry"])


class ColdSensitive(Base):
    review: ClassVar = {"cold_sensitive": ["security"], "boundaries": {"*": ["**"]}}

    def test_declared_whole_tree_boundary_reopens_cold(self):
        head = self.branch({"app/main.py": "x = 2\n"})
        moved = self.repo.commit({"README": "changed\n"}, "docs")
        decision = policy.carry_decision(
            self.api(), pull(head, moved), head, "security", self.repo.main
        )
        self.assertEqual(decision["action"], "delta")
        self.assertIn("declared boundary", decision["reason"])


class Boundaries(unittest.TestCase):
    def test_glob(self):
        self.assertEqual(
            policy.matches(["auth/**"], ["auth/a/b.py", "authx/a", "auth"]),
            ["auth/a/b.py"],
        )
        self.assertEqual(
            policy.matches(["**/*.proto"], ["a.proto", "x/y/z.proto", "x/y.py"]),
            ["a.proto", "x/y/z.proto"],
        )
        self.assertEqual(
            policy.matches(["*.md"], ["README.md", "docs/a.md"]), ["README.md"]
        )

    def test_inferred_boundary_uses_packages_and_root_inputs(self):
        patterns, how = policy.boundary(
            "regular", policy.settings({}), ["app/x/y.py", "pyproject.toml"]
        )
        self.assertEqual((patterns, how), (["app/**", "pyproject.toml"], "inferred"))

    def test_hook_targets_refuse_direct_invocation(self):
        self.assertEqual(
            [t.aos_path for t in policy_hooks.TARGETS],
            ["policy.requirements", "policy.carry"],
        )
        self.assertTrue(all(t.hidden and not t.aos_write for t in policy_hooks.TARGETS))
        with self.assertRaises(Refused):
            policy_hooks.TARGETS[0].aos_validate(None, {})


if __name__ == "__main__":
    os.environ.setdefault("GIT_CONFIG_NOSYSTEM", "1")
    unittest.main()
