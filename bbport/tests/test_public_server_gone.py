#!/usr/bin/env python3
"""1.5.0.5.5: settings left on the public server, which is gone, are moved to Local once."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'launcher'))
import bbport_coop as c  # noqa: E402


class Gone(unittest.TestCase):
    def test_settings_on_the_public_server_go_local_on_this_pc(self):
        settings = dict(c.DEFAULTS, server_type='global', host_ip='')
        self.assertTrue(c.leave_public_server(settings, ['192.168.1.20']))
        self.assertEqual(settings['server_type'], 'local')
        self.assertEqual(settings['host_ip'], '192.168.1.20')
        self.assertEqual(settings['moved_from_public'], '1')
        self.assertFalse(c.leave_public_server(settings, ['192.168.1.20']))   # once

    def test_a_friends_address_from_before_is_kept(self):
        settings = dict(c.DEFAULTS, server_type='global', host_ip='203.0.113.9')
        self.assertTrue(c.leave_public_server(settings, ['192.168.1.20']))
        self.assertEqual(settings['host_ip'], '203.0.113.9')

    def test_without_a_network_the_setup_asks_for_the_host(self):
        settings = dict(c.DEFAULTS, server_type='global', host_ip='not an address', game='x')
        self.assertTrue(c.leave_public_server(settings, []))
        self.assertEqual(settings['host_ip'], '')
        self.assertEqual(c.missing(settings), ['host_ip'])

    def test_local_settings_and_a_server_of_ones_own_are_left_alone(self):
        local = dict(c.DEFAULTS, server_type='local', host_ip='203.0.113.9')
        self.assertFalse(c.leave_public_server(local))
        self.assertEqual(local['moved_from_public'], '')
        own = dict(c.DEFAULTS, server_type='global', global_server='https://test.example.org')
        self.assertFalse(c.leave_public_server(own))
        self.assertEqual(own['server_type'], 'global')

    def test_loading_moves_them_and_saves_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = c.settings_path(folder)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'server_type': 'global', 'global_name': 'Hunter', 'game': 'x'}), encoding='utf-8')
            loaded = c.load_settings(folder)
            self.assertEqual(loaded['server_type'], 'local')
            self.assertEqual(loaded['moved_from_public'], '1')
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(saved['server_type'], 'local')
            self.assertEqual(saved['moved_from_public'], '1')


if __name__ == '__main__':
    unittest.main()
