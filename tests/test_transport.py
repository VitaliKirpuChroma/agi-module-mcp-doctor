"""SSE parsing, the HTTP and stdio transports, the client's session,
pagination and headers, and the server spec."""

import sys
import time
import unittest

from app import sse
from app.client import (RpcError, ServerSpec, normal_url, open_client, split_command)
from app.transport import HttpTransport, McpTimeout, ProtocolError, StdioTransport, TransportError
from tests.fakes import GOOD_TOOLS, FakeMcp, stdio_command


class SseTest(unittest.TestCase):
    def test_multi_line_data_comments_and_ids(self):
        got = sse.parse(": hello\n\nevent: message\nid: 7\ndata: {\"a\":\ndata: 1}\n\ndata: x\n\n")
        self.assertEqual([(e.event, e.data, e.id) for e in got], [("message", "{\"a\":\n1}", "7"), ("message", "x", "7")])

    def test_crlf_cr_and_no_space(self):
        got = sse.parse("data:one\r\n\r\nevent: ping\rdata: two\r\r")
        self.assertEqual([(e.event, e.data) for e in got], [("message", "one"), ("ping", "two")])

    def test_lines_split_across_chunks(self):
        chunks = [b"da", b"ta: {\"x\"", b":1}\r", b"\n\r\ndata: y", b"es\n\n"]
        got = list(sse.events(sse.split_lines(chunks)))
        self.assertEqual([e.data for e in got], ["{\"x\":1}", "yes"])

    def test_last_event_without_blank_line_and_unicode(self):
        got = sse.parse("data: héllo ✓")
        self.assertEqual(got[0].data, "héllo ✓")

    def test_field_without_colon_and_empty_data(self):
        got = sse.parse("data\n\nretry: 10\ndata: z\n\n")
        self.assertEqual([e.data for e in got], ["", "z"])


class HttpTest(unittest.TestCase):
    def test_json_mode_with_pagination(self):
        with FakeMcp(page_size=1) as fake:
            with open_client(ServerSpec("f", "http", url=fake.url)) as c:
                self.assertEqual(c.server_info["name"], "fake")
                self.assertEqual([t["name"] for t in c.list_tools()], [t["name"] for t in GOOD_TOOLS])
            lists = [r for r in fake.requests if r["method"] == "tools/list"]
            self.assertEqual([r.get("params") for r in lists], [{}, {"cursor": "1"}, {"cursor": "2"}])

    def test_initialize_handshake_and_protocol_header(self):
        with FakeMcp() as fake:
            with open_client(ServerSpec("f", "http", url=fake.url)) as c:
                c.list_tools()
            self.assertEqual(fake.requests[0]["method"], "initialize")
            self.assertEqual(fake.requests[0]["params"]["clientInfo"]["name"], "mcp-doctor")
            self.assertEqual(fake.headers[1].get("content-type"), "application/json")
            self.assertIn("text/event-stream", fake.headers[0]["accept"])
            self.assertEqual(fake.headers[2].get("mcp-protocol-version"), "2025-06-18")
            self.assertNotIn("mcp-protocol-version", fake.headers[0])

    def test_sse_answers_notifications_and_server_ping(self):
        with FakeMcp(mode="sse") as fake:
            with open_client(ServerSpec("f", "http", url=fake.url)) as c:
                tools = c.list_tools()
                res = c.call_tool("get_weather", {"city": "Oslo"})
                self.assertEqual(len(tools), 3)
                self.assertEqual(res["structuredContent"]["temp"], 21)
                self.assertTrue(any(n.get("method") == "notifications/message" for n in c.transport.notifications))
            self.assertTrue(fake.replies)
            self.assertEqual(fake.replies[0], {"jsonrpc": "2.0", "id": "srv-1", "result": {}})

    def test_session_id_is_kept_sent_and_closed(self):
        with FakeMcp(sessions=True) as fake:
            c = open_client(ServerSpec("f", "http", url=fake.url))
            self.assertEqual(c.transport.session_id, "sess-7f3a")
            c.list_tools()
            c.close()
            self.assertNotIn("mcp-session-id", fake.headers[0])
            self.assertTrue(all(h.get("mcp-session-id") == "sess-7f3a" for h in fake.headers[1:]))
            self.assertEqual(fake.deleted, ["sess-7f3a"])

    def test_without_session_the_server_refuses(self):
        with FakeMcp(sessions=True) as fake:
            t = HttpTransport(fake.url)
            with self.assertRaises(TransportError) as e:
                t.request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, 5)
            self.assertEqual(e.exception.status, 400)

    def test_custom_headers_and_key(self):
        with FakeMcp(key="s3cret") as fake:
            spec = ServerSpec("f", "http", url=fake.url, headers={"Authorization": "Bearer s3cret", "X-Team": "a"})
            with open_client(spec) as c:
                c.list_tools()
            self.assertEqual(fake.headers[-1]["x-team"], "a")
            with self.assertRaises(TransportError) as e:
                open_client(spec.without_secrets())
            self.assertEqual(e.exception.status, 401)

    def test_rpc_error_and_unreachable(self):
        with FakeMcp() as fake:
            with open_client(ServerSpec("f", "http", url=fake.url)) as c:
                with self.assertRaises(RpcError) as e:
                    c.call_tool("nope", {})
                self.assertEqual(e.exception.code, -32602)
                with self.assertRaises(RpcError):
                    c.request("bogus/method")
            url = fake.url
        with self.assertRaises((TransportError, McpTimeout)):
            open_client(ServerSpec("f", "http", url=url), timeout=3)

    def test_answer_without_matching_id_is_a_protocol_error(self):
        with FakeMcp() as fake:
            t = HttpTransport(fake.url)
            fake.answer = lambda msg: {"jsonrpc": "2.0", "id": 999, "result": {}}
            with self.assertRaises(ProtocolError):
                t.request({"jsonrpc": "2.0", "id": 1, "method": "ping"}, 5)


class StdioTest(unittest.TestCase):
    def test_good_server_with_pages_and_stderr(self):
        spec = ServerSpec("s", "stdio", command=split_command(stdio_command("good")))
        with open_client(spec) as c:
            self.assertEqual([t["name"] for t in c.list_tools()], ["echo_text", "explode", "sleep_forever"])
            res = c.call_tool("echo_text", {"text": "hi"})
            self.assertEqual(res["content"][0]["text"], "hi")
            time.sleep(0.2)
            self.assertIn("fake stdio server starting in good mode", list(c.transport.stderr))
        self.assertIsNotNone(c.transport.proc.poll())

    def test_noisy_stdout_is_noted(self):
        spec = ServerSpec("s", "stdio", command=split_command(stdio_command("noisy")))
        with open_client(spec) as c:
            c.list_tools()
            self.assertTrue(c.transport.noise)
            self.assertTrue(any("not JSON-RPC" in n for n in c.transport.notes))

    def test_crash_is_a_transport_error_with_stderr(self):
        spec = ServerSpec("s", "stdio", command=split_command(stdio_command("crash")))
        with open_client(spec) as c:
            with self.assertRaises(TransportError) as e:
                c.call_tool("explode", {})
            self.assertIn("exit code 3", str(e.exception))

    def test_hang_times_out_and_kills(self):
        spec = ServerSpec("s", "stdio", command=split_command(stdio_command("hang")))
        c = open_client(spec, timeout=5)
        started = time.monotonic()
        with self.assertRaises(McpTimeout):
            c.call_tool("sleep_forever", {}, timeout=0.8)
        self.assertLess(time.monotonic() - started, 8)
        self.assertIsNotNone(c.transport.proc.poll())
        c.close()

    def test_missing_program(self):
        with self.assertRaises(TransportError):
            StdioTransport(["surely-not-a-program-xyz"])


class SpecTest(unittest.TestCase):
    def test_split_command_keeps_quoted_paths(self):
        argv = split_command(f'"{sys.executable}" "C:/A Folder/x.py" --flag')
        self.assertEqual(argv, [sys.executable, "C:/A Folder/x.py", "--flag"])

    def test_normal_url(self):
        self.assertEqual(normal_url("http://127.0.0.1:9000"), "http://127.0.0.1:9000/mcp")
        self.assertEqual(normal_url("http://h/x/"), "http://h/x/")
        with self.assertRaises(ValueError):
            normal_url("ftp://h")

    def test_public_hides_secrets(self):
        spec = ServerSpec("a", "http", url="http://h/mcp", headers={"Authorization": "Bearer x", "X-Api-Key": "k",
                                                                     "Accept-Language": "en"})
        self.assertEqual(sorted(spec.secret_headers()), ["Authorization", "X-Api-Key"])
        pub = spec.public()
        self.assertEqual(pub["headers"]["Authorization"], "•••")
        self.assertEqual(pub["headers"]["Accept-Language"], "en")
        self.assertEqual(ServerSpec.from_dict(spec.to_dict()), spec)


if __name__ == "__main__":
    unittest.main()
