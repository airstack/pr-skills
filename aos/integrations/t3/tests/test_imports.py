"""Exercise cold paths in isolated interpreters, away from discovery imports."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests import thread_state


class Imports(unittest.TestCase):
    def probe(self, code, *extra):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "t3"
            root.mkdir(mode=0o700)
            (root / "config.jsonc").write_text('{"mcp":{"enabled":true}}')
            binary = Path(temp) / "bin"
            binary.mkdir()
            thread_state.stub(binary)
            forbidden = ("aos.integrations.t3.transport.mcp", "http.client", "ssl", *extra)
            checkout = Path(__file__).resolve().parents[4]
            script = f"""import sys
sys.path.insert(0, {str(checkout)!r})
from pathlib import Path
root = Path({str(root)!r})
{code}
loaded = set({forbidden!r}).intersection(sys.modules)
assert not loaded, sorted(loaded)
"""
            subprocess.run([sys.executable, "-I", "-c", script], check=True,
                           env=dict(os.environ, PATH=str(binary), TEST_MODE="settled",
                                    TEST_CALLS=str(root/"calls"), T3CODE_THREAD_ID=""))

    def test_identity(self):
        self.probe("""
import aos.host.cli, aos.host.projects, aos.host.config
from aos.adapters.harness import Harness
Harness(None, "t3", "harness", settings={}).current_thread()
""", "aos.integrations.t3.advice", "aos.integrations.t3.settings", "aos.integrations.t3.auth", "aos.integrations.t3.health",
                   "aos.integrations.t3.transport.auto", "aos.integrations.t3.transport.t3_cli",
                   "ipaddress", "urllib.parse")

    def test_local_availability_does_not_load_transport_clients(self):
        self.probe("""
import os
from aos.integrations.t3.transport.auto import AutoTransport
auto = AutoTransport(root, "auto")
assert auto.available(wake=False)
os.environ["PATH"] = ""
assert not auto.available(wake=False)
auto.inspect = lambda: ({}, {"current": {"grant": "read"}}, None)
(root / "credential.json").touch()
assert auto.available(wake=False)
assert not auto.available(wake=True)
""", "aos.integrations.t3.transport.t3_cli", "urllib.parse", "ipaddress")

    def test_enabled_health(self):
        self.probe("""
from aos.integrations.t3.transport.auto import AutoTransport
assert AutoTransport(root, "auto").health()
""")

    def test_cli_read(self):
        self.probe("""
from aos.integrations.t3.transport.auto import AutoTransport
assert AutoTransport(root, "off").thread_status("target", 2)["threadId"] == "target"
""")
