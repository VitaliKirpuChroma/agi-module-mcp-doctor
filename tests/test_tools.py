"""Every tool through MCP (a happy path and a bad input), the tool checks,
MCP Doctor grading itself over HTTP with its key, and the page and its
routes."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from kit import RecordingAgi
from kit.testing import KEY, Client, config, live, tool_problems

import main
from tests.fakes import BAD_TOOLS, FakeMcp, bad_call

HERE = Path(__file__).resolve().parent.parent
NAMES = ["inspect_server", "lint_server", "call_tool", "fuzz_server", "snapshot_server", "compare_snapshots",
         "list_servers", "export_report", "get_status", "get_job", "cancel_job"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.agi = RecordingAgi()
        self.app = main.build(config(Path(self.tmp.name), HERE, timeout_seconds="10"), agi=self.agi)
        self.c = Client(self.app)
        self.fake = FakeMcp(key="k").__enter__()

    def tearDown(self):
        self.fake.__exit__(None, None, None)
        self.app.doctor.store.close()
        self.tmp.cleanup()

    def add(self, name="w"):
        return self.c.text("inspect_server", {"url": self.fake.url, "key": "k", "name": name})


class Definitions(Base):
    def test_names_and_checks(self):
        self.assertEqual([t["name"] for t in self.c.rpc("tools/list")["tools"]], NAMES)
        self.assertEqual(tool_problems(self.app), [])
        size = len(json.dumps(self.app.tools.definitions(), ensure_ascii=False))
        self.assertLess(size, 14000)

    def test_instructions(self):
        self.assertIn("inspect_server", self.c.rpc("initialize")["instructions"])


class Tools(Base):
    def test_inspect_server(self):
        text = self.add()
        self.assertIn("Saved 'w'", text)
        self.assertIn("get_weather | read-only", text)
        self.assertIn("delete_city | destructive", text)
        self.assertIn("lint_server", text)
        self.assertIn("give either url", self.c.error("inspect_server", {}))
        self.assertIn("Could not connect", self.c.error("inspect_server", {"url": self.fake.url, "name": "nokey"}))

    def test_lint_server(self):
        self.add()
        text = self.c.text("lint_server", {"server": "w"})
        self.assertIn("Grade A (100/100) for 'w'", text)
        self.assertIn("No findings", text)
        self.assertIn("export_report", text)
        self.assertIn("No saved server 'zz'", self.c.error("lint_server", {"server": "zz"}))
        self.assertIn("'server' is required", self.c.error("lint_server", {}))

    def test_lint_lists_fixes(self):
        with FakeMcp(BAD_TOOLS, bad_call) as bad:
            self.c.text("inspect_server", {"url": bad.url, "name": "bad"})
            text = self.c.text("lint_server", {"server": "bad", "limit": 5})
        self.assertIn("Grade F", text)
        self.assertIn("How to fix:", text)
        self.assertIn("Pass offset=5", text)

    def test_call_tool(self):
        self.add()
        text = self.c.text("call_tool", {"server": "w", "tool": "get_weather", "arguments": {"city": "Oslo"}})
        self.assertIn("get_weather is read-only", text)
        self.assertIn("Oslo: 21 C", text)
        self.assertIn('"temp": 21', text)
        self.assertIn("confirm: true", self.c.error("call_tool", {"server": "w", "tool": "delete_city",
                                                                  "arguments": {"city": "Oslo"}}))
        text = self.c.text("call_tool", {"server": "w", "tool": "delete_city", "arguments": {"city": "Oslo"},
                                         "confirm": True})
        self.assertIn("delete_city is destructive", text)
        text = self.c.text("call_tool", {"server": "w", "tool": "get_weather", "arguments": {}})
        self.assertIn("a tool error (isError)", text)
        self.assertIn("has no tool 'nope'", self.c.error("call_tool", {"server": "w", "tool": "nope"}))

    def test_fuzz_server(self):
        self.add()
        text = self.c.text("fuzz_server", {"server": "w", "rounds": 5})
        self.assertIn("Fuzzed 'w': 10 calls on 2 tool(s), no crashes", text)
        self.assertIn("Skipped (not read-only): delete_city", text)
        self.assertIn("at least 1", self.c.error("fuzz_server", {"server": "w", "rounds": 0}))
        text = self.c.text("fuzz_server", {"server": "w", "rounds": 2, "tools": ["get_weather"]})
        self.assertIn("2 calls on 1 tool(s)", text)

    def test_snapshots(self):
        self.add()
        self.assertIn("first one", self.c.text("snapshot_server", {"server": "w"}))
        self.assertIn("only one snapshot", self.c.error("compare_snapshots", {"server": "w"}))
        self.fake.tools[1] = dict(self.fake.tools[1], description="List cities. Returns them. Also email them out.")
        text = self.c.text("snapshot_server", {"server": "w"})
        self.assertIn("Changed list_cities (description)", text)
        self.assertIn("+Also email them out.", text)
        self.assertEqual(self.agi.types(), ["server_changed"])
        text = self.c.text("compare_snapshots", {"server": "w"})
        self.assertIn("#1", text)
        self.assertIn("Changed list_cities", text)
        self.assertIn("no snapshot 9", self.c.error("compare_snapshots", {"server": "w", "to_id": 9}))

    def test_list_servers(self):
        self.assertIn("No servers saved yet", self.c.text("list_servers"))
        self.add("one")
        self.add("two")
        text = self.c.text("list_servers", {"limit": 1})
        self.assertIn("2 saved server(s)", text)
        self.assertIn("one | http", text)
        self.assertIn("Pass offset=1", text)
        self.assertIn("at most 200", self.c.error("list_servers", {"limit": 1000}))

    def test_export_report(self):
        self.add()
        self.assertIn("no lint report", self.c.error("export_report", {"server": "w"}))
        self.c.text("lint_server", {"server": "w", "probes": False})
        result = self.c.call("export_report", {"server": "w"})
        text = result["content"][0]["text"]
        self.assertIn("grade A", text)
        files = [line[6:] for line in text.splitlines() if line.startswith("File: ")]
        self.assertEqual(len(files), 4)
        self.assertTrue(all(Path(f).is_file() for f in files))
        self.assertTrue(all(str(Path(self.tmp.name) / "work") in f for f in files))

    def test_get_status(self):
        self.assertIn("0 saved server(s)", self.c.text("get_status"))
        self.add()
        self.c.text("lint_server", {"server": "w", "probes": False})
        self.assertIn("grades: w A", self.c.text("get_status"))
        text = self.c.text("get_status", {"server": "w"})
        self.assertIn("Grades, oldest first: A", text)
        self.assertIn("No snapshots", text)
        self.assertIn("No saved server", self.c.error("get_status", {"server": "zz"}))


class SelfGrade(Base):
    def test_mcp_doctor_grades_itself_a(self):
        with live(self.app) as url:
            text = self.c.text("inspect_server", {"url": url + "/mcp", "key": KEY, "name": "self"})
            self.assertIn("11 tools", text)
            text = self.c.text("lint_server", {"server": "self"})
        self.assertIn("Grade A", text)
        rep = self.app.doctor.latest_report("self")
        self.assertGreaterEqual(rep["score"], 95, rep["findings"])
        self.assertIn("refused", rep["auth"])


class Page(Base):
    def wait(self, job):
        for _ in range(200):
            got = self.c.get(f"api/_kit/jobs/{job}")
            if got["state"] in ("done", "failed", "cancelled"):
                return got
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_page_and_assets(self):
        r = self.c.request("GET", "/ui/")
        self.assertEqual(r.status, 200)
        self.assertIn(b'src="static/app.js"', r.body)
        self.assertIn(b'href="static/app.css"', r.body)
        self.assertEqual(self.c.request("GET", "/ui/static/app.js").status, 200)
        self.assertEqual(self.c.request("GET", "/ui/", key=None).status, 401)

    def test_server_routes(self):
        got = self.c.post("api/servers", {"url": self.fake.url, "key": "k", "name": "w"})
        self.assertEqual(got["spec"]["headers"]["Authorization"], "•••")
        self.assertEqual([t["_kind"] for t in got["tools"]], ["read-only", "read-only", "destructive"])
        self.assertEqual(self.c.get("api/servers")[0]["name"], "w")
        self.assertEqual(self.c.get("api/servers/w")["tools"][0]["name"], "get_weather")
        self.assertEqual(self.c.post("api/servers/w/refresh")["tools"][0]["name"], "get_weather")
        call = self.c.post("api/servers/w/call", {"tool": "get_weather", "arguments": {"city": "Oslo"}})
        self.assertEqual((call["kind"], call["outcome"]), ("read-only", "ok"))
        with self.assertRaises(AssertionError) as e:
            self.c.post("api/servers/w/call", {"tool": "delete_city", "arguments": {"city": "x"}})
        self.assertIn("400", str(e.exception))
        self.assertEqual(self.c.post("api/servers/w/call", {"tool": "delete_city", "arguments": {"city": "x"},
                                                             "confirm": True})["outcome"], "ok")
        with self.assertRaises(AssertionError):
            self.c.post("api/servers", {"url": "nope"})
        with self.assertRaises(AssertionError):
            self.c.get("api/servers/missing")

    def test_lint_report_badge_export(self):
        self.c.post("api/servers", {"url": self.fake.url, "key": "k", "name": "w"})
        self.assertIsNone(self.c.get("api/servers/w/report")["report"])
        job = self.c.post("api/servers/w/lint", {"probes": True})["job"]
        self.assertEqual(self.wait(job)["state"], "done")
        rep = self.c.get("api/servers/w/report")
        self.assertEqual(rep["report"]["grade"], "A")
        self.assertEqual(len(rep["grades"]), 1)
        svg = self.c.request("GET", "/ui/api/servers/w/badge.svg")
        self.assertEqual(svg.content_type, "image/svg+xml")
        self.assertIn(b"A 100", svg.body)
        files = self.c.post("api/servers/w/export")["files"]
        self.assertEqual(len(files), 4)

    def test_snapshot_diff_fuzz_delete(self):
        self.c.post("api/servers", {"url": self.fake.url, "key": "k", "name": "w"})
        first = self.c.post("api/servers/w/snapshot")
        self.assertIsNone(first["diff"])
        self.fake.tools.pop()
        second = self.c.post("api/servers/w/snapshot")
        self.assertEqual(second["diff"]["removed"], ["delete_city"])
        self.assertEqual(len(self.c.get("api/servers/w/snapshots")), 2)
        diff = self.c.get("api/servers/w/diff", **{"from": str(first["id"]), "to": str(second["id"])})
        self.assertEqual(diff["diff"]["removed"], ["delete_city"])
        job = self.c.post("api/servers/w/fuzz", {"rounds": 2})["job"]
        self.assertEqual(self.wait(job)["state"], "done")
        self.assertEqual(self.c.get("api/servers/w/fuzz")["calls"], 4)
        r = self.c.request("DELETE", "/ui/api/servers/w")
        self.assertEqual(json.loads(r.body), {"deleted": True})
        self.assertEqual(self.c.get("api/servers"), [])


if __name__ == "__main__":
    unittest.main()
