#!/usr/bin/env python3
"""1.5.0.5.6: through the switchboard, the addresses the server hands back (this PC's, on the server's own
ports) go to the switchboard too, so a guest signs in to the host's server and not to nothing, or to a
server of its own (dp27thelight, issue 1)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'launcher'))
import bbport_coop as c  # noqa: E402
import bbport_tunnel as t  # noqa: E402


class Overrides(unittest.TestCase):
    def test_through_the_switchboard_the_servers_own_ports_on_this_pc_go_to_it(self):
        link, (webapi, backend) = t.BOARD_PORTS
        entries = json.loads(c.host_overrides('127.0.0.1', str(backend), str(webapi)))
        self.assertEqual(entries[c.GAME_SERVER], f'http://127.0.0.1:{backend}')
        self.assertEqual(entries[f'127.0.0.1:{c.BACKEND_PORT}'], f'http://127.0.0.1:{backend}')
        self.assertEqual(entries[f'127.0.0.1:{c.WEBAPI_PORT}'], f'http://127.0.0.1:{webapi}')

    def test_a_host_by_address_without_the_switchboard_is_as_before(self):
        self.assertEqual(json.loads(c.host_overrides('192.168.1.5')), {c.GAME_SERVER: 'http://192.168.1.5:20443'})

    def test_a_tunnel_without_the_switchboard_is_as_before(self):
        # 'board' '0': the tunnel's own guest end answers on this PC's 20443 and 31315 itself.
        self.assertEqual(json.loads(c.host_overrides('127.0.0.1')), {c.GAME_SERVER: 'http://127.0.0.1:20443'})


if __name__ == '__main__':
    unittest.main()
