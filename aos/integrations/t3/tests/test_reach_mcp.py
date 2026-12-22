"""Run the shared reach contract against the loopback MCP server."""
from unittest.mock import patch

from tests import test_reach
from aos.host import config
from ..commands import command
from ..transport import mcp
from .server import Server


class ReachMCP(test_reach.Reach):
    def setUp(self):
        super().setUp()
        server = Server(self)
        command(["mcp", "enable", "--url", server.url], config.home(), self.layers, dry_run=False)
        self.transport_requests = server.requests
        self.private_values = server.tokens
        # A duty run in-process constructs its own provider and connection.
        load = mcp.load_client

        def track_client(root, metadata, previous):
            client = load(root, metadata, previous)
            if client is not previous:
                self.addCleanup(client.close)
            return client

        self.enterContext(patch.object(mcp, "load_client", track_client))
        self.assertIsNotNone(self.adapter.threads.transport.select())

    def test_cli_cooldown_does_not_block_mcp(self):
        from aos.core import claims
        self.start(hold=True)
        self.db.execute("UPDATE threads SET project='other'")
        self.host.store.write(lambda tx: claims.acquire(tx, "list:t3", "other", "test", 600))
        self.sample()
        self.assertEqual(self.calls(), [["list", "other"]])

    def refresh_error(self, verb):
        return "refresh failed (T3 MCP protocol error)"
