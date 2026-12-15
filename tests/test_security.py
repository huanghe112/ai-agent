"""Offline tests; no LLM calls, subprocess operations, Docker or cluster needed."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, Mock

from agent.core import Agent
from agent.redact import redact
from agent.tool import Tool
from tools.fs import allowed_root, read_text_file, write_text_file
from tools.shell import run_shell

class SecurityTests(unittest.TestCase):
    def test_redact_environment_and_structured_values(self):
        with patch.dict(os.environ, {"HARBOR_PASSWORD": "sensitive-demo-value"}):
            self.assertEqual(redact("log sensitive-demo-value"), "log [REDACTED]")
        self.assertEqual(redact({"password": "any"}), {"password": "[REDACTED]"})

    def test_shell_rejects_non_inspection(self):
        with patch("tools.shell.subprocess.run") as execute:
            for cmd in ("docker rm anything", "python -c print(1)", "git status; pwd", "kubectl delete pod demo", "cat .env"):
                self.assertIn("[Error]", run_shell(cmd))
            execute.assert_not_called()

    def test_shell_uses_no_interpreter(self):
        with patch("tools.shell.subprocess.run", return_value=NS(stdout="ok",stderr="",returncode=0)) as execute:
            self.assertIn("[exit_code] 0", run_shell("docker ps"))
            self.assertFalse(execute.call_args.kwargs["shell"])

    def test_filesystem_scope_and_reset(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            root.mkdir()
            (root / ".env").write_text("not a real secret")
            (Path(d) / "outside").write_text("outside")
            with allowed_root(root):
                self.assertIn("[OK]", write_text_file("Dockerfile", "FROM scratch"))
                self.assertEqual(read_text_file("Dockerfile"), "FROM scratch")
                self.assertIn("[Error]", read_text_file(".env"))
                self.assertIn("[Error]", read_text_file("../outside"))
                with allowed_root(Path(d)):
                    self.assertEqual(read_text_file("outside"), "outside")
                self.assertIn("[Error]", read_text_file("../outside"))
            self.assertIn("[Error]", read_text_file("Dockerfile"))

    def test_agent_rejects_unadvertised_tool(self):
        unauthorized = Mock()
        forbidden = Tool("forbidden", "", {}, unauthorized)
        allowed = Tool("allowed", "", {}, lambda: "ok")
        tool_call = NS(id="a", function=NS(name="forbidden", arguments="{}"))
        first = NS(choices=[NS(message=NS(content=None, tool_calls=[tool_call]))])
        last = NS(choices=[NS(message=NS(content="completed", tool_calls=[]))])
        llm = Mock()
        llm.chat.side_effect = [first, last]
        with tempfile.TemporaryDirectory() as d, patch("agent.tool._REGISTRY", {"forbidden": forbidden}):
            a = Agent(llm=llm, tools=[allowed], runs_dir=d, quiet_console=True)
            self.assertEqual(a.run("demo"), "completed")
            unauthorized.assert_not_called()
            messages = llm.chat.call_args.args[0]
            self.assertIn("not authorized", next(m["content"] for m in messages if m["role"] == "tool"))

    def test_agent_error_emits_done(self):
        llm = Mock()
        llm.chat.side_effect = RuntimeError("offline")
        events = []
        with tempfile.TemporaryDirectory() as d:
            Agent(llm=llm, tools=[], runs_dir=d, on_event=events.append, quiet_console=True).run("demo")
        self.assertEqual(events[-1]["type"], "done")

    def test_web_origin_and_token(self):
        with patch.dict(os.environ, {"DEMO_ACCESS_TOKEN": "offline-test-token"}):
            from server.app import _authorized_payload, _ACCESS_TOKEN
        class Socket:
            def __init__(self, origin, token):
                self.headers = {"origin": origin, "host":"localhost:8765"}
                self.client = NS(host="127.0.0.1")
                self.token = token
                self.closed = None
            async def accept(self): pass
            async def receive_json(self): return {"token":self.token,"task":"demo"}
            async def close(self, code=1000): self.closed = code
        for origin, token in (("https://evil.invalid", _ACCESS_TOKEN), ("http://localhost:8765", "bad")):
            s = Socket(origin, token)
            self.assertIsNone(asyncio.run(_authorized_payload(s)))
            self.assertEqual(s.closed, 1008)
        s = Socket("http://localhost:8765", _ACCESS_TOKEN)
        self.assertEqual(asyncio.run(_authorized_payload(s)), {"task":"demo"})

if __name__ == "__main__":
    unittest.main()
