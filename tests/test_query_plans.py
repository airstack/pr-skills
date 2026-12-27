"""Queries inside a write must find their rows directly. A write has 10 ms of processor time."""

import ast
from pathlib import Path
import re

from aos.core import sync
from tests.base import Case

AOS = Path(__file__).resolve().parents[1] / "aos"


def statements():
    for path in sorted(AOS.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if re.match(r"\s*(SELECT|UPDATE|DELETE|INSERT|WITH)\b", node.value):
                    yield f"{path.relative_to(AOS)}:{node.lineno}", node.value


class QueryPlans(Case):
    def plan(self, query):
        args = {name: 1 for name in re.findall(r":(\w+)", query)} or (1,) * query.count("?")
        return [row["detail"] for row in self.db.execute("EXPLAIN QUERY PLAN " + query, args)]

    def test_one_confirmed_attempt_uses_its_operation(self):
        """The status index holds every confirmed attempt, and SQLite prefers it."""
        slow = "SELECT event FROM attempts WHERE operation=? AND status='confirmed'"
        self.assertIn("active (status=?)", self.plan(slow)[0])
        checked = 0
        for place, query in statements():
            if not re.search(r"FROM attempts\s+WHERE operation=\?", query):
                continue
            checked += 1
            with self.subTest(place=place):
                self.assertTrue(any("(operation=?" in line for line in self.plan(query)), self.plan(query))
        self.assertGreater(checked, 3)

    def test_confirmation(self):
        self.db.execute(
            """INSERT INTO attempts(operation,number,status,boot,event) VALUES
               ('a',1,'uncertain','b','first'),('a',2,'confirmed','b','second'),('b',1,'rejected','b','other')"""
        )
        self.assertEqual(sync.confirmation(self.db, "a"), "second")
        self.assertIsNone(sync.confirmation(self.db, "b"))
        self.assertIsNone(sync.confirmation(self.db, "c"))

    def test_an_answer_wakes_seats_through_the_question(self):
        [query] = [q for place, q in statements()
                   if place.startswith("core/board.py") and "SELECT seat FROM obligations" in q]
        plan = self.plan(query)
        self.assertTrue(any(re.search(r"obligations USING .*\(subject=\? AND rev=\?", line) for line in plan), plan)
