"""1.5.0.5.2: host codes and the host's server starting with the game (bbport_coop)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'launcher'))
import bbport_coop as coop  # noqa: E402


class HostCodes(unittest.TestCase):
    def test_round_trip(self):
        for address in ('100.112.83.115', '192.168.1.20', '26.1.2.3', '8.8.4.4', '255.255.255.254'):
            code = coop.host_code(address)
            self.assertRegex(code, r'^YT-[A-Z2-7]{4}-[A-Z2-7]{4}$')
            self.assertEqual(coop.host_from_code(code), address)
            self.assertEqual(coop.host_from_code(' ' + code.lower().replace('-', ' ') + ' '), address)
            self.assertEqual(coop.host_from_code(code.replace('-', '')), address)

    def test_no_code_for_what_friends_cannot_reach(self):
        for address in ('127.0.0.1', '', 'play.example.com', '1.2.3'):
            self.assertEqual(coop.host_code(address), '')

    def test_a_mistyped_code_is_refused(self):
        code = coop.host_code('100.112.83.115')
        for at in range(3, len(code)):
            if code[at] == '-':
                continue
            for other in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567':
                if other != code[at]:
                    wrong = code[:at] + other + code[at + 1:]
                    self.assertNotEqual(coop.host_from_code(wrong), '100.112.83.115', wrong)
        self.assertEqual(coop.host_from_code('100.112.83.115'), '')
        self.assertEqual(coop.host_from_code('YT-ABCD'), '')

    def test_hosting_address_prefers_a_vpn(self):
        self.assertEqual(coop.hosting_address(['127.0.0.1', '192.168.1.5', '100.76.1.2']), '100.76.1.2')
        self.assertEqual(coop.hosting_address(['127.0.0.1', '192.168.1.5']), '192.168.1.5')
        self.assertEqual(coop.hosting_address(['127.0.0.1']), '')


class AutoHost(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.install = Path(self.folder.name)
        (self.install / 'server').mkdir()
        (self.install / 'server' / coop.SERVER_EXE).write_bytes(b'')
        self.started = []
        self.own = coop.is_this_pc
        coop.is_this_pc = lambda value: value == '192.168.1.5'

    def tearDown(self):
        coop.is_this_pc = self.own
        self.folder.cleanup()

    def run_it(self, running=False, **changes):
        settings = {**coop.DEFAULTS, 'host_ip': '192.168.1.5', **changes}
        return coop.auto_host(self.install, settings, running=lambda: running,
                              start=lambda install, host: self.started.append(host) or ['Started the co-op server.'])

    def test_the_host_starts_its_server(self):
        self.assertEqual(self.run_it(), ['Started the co-op server.'])
        self.assertEqual(self.started, ['192.168.1.5'])

    def test_a_guest_starts_none(self):
        self.assertEqual(self.run_it(host_ip='192.168.1.9'), [])
        self.assertEqual(self.run_it(server_type='global'), [])
        self.assertEqual(self.started, [])

    def test_switched_off(self):
        self.assertEqual(self.run_it(auto_host='0'), [])
        self.assertEqual(self.started, [])

    def test_no_server_in_the_install(self):
        (self.install / 'server' / coop.SERVER_EXE).unlink()
        own = coop.server_folder
        coop.server_folder = lambda install: Path(install) / 'server'
        try:
            self.assertEqual(self.run_it(), ['This install has no co-op server to start.'])
        finally:
            coop.server_folder = own
        self.assertEqual(self.started, [])


if __name__ == '__main__':
    unittest.main()
