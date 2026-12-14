"""1.5.0.5.3: the worlds directory (tools/worlds_directory.py) and the launcher's side (bbport_worlds)."""
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'tools'))
import bbport_worlds as worlds  # noqa: E402
import worlds_directory as directory  # noqa: E402



def tearDownModule():
    # urlopen keeps a process-wide opener once used; tests/test_coop_launcher.py checks it is untouched.
    urllib.request._opener = None


ID_A, ID_B = 'a' * 16, 'b' * 16
TOKEN_A, TOKEN_B = '1' * 32, '2' * 32


class Rules(unittest.TestCase):
    def setUp(self):
        self.time = 1000.0
        self.list = directory.Directory(now=lambda: self.time)

    def put(self, address='8.8.4.4', world_id=ID_A, token=TOKEN_A, name='Wraith', release='1.5.0'):
        return self.list.announce(address, {'id': world_id, 'token': token, 'name': name, 'release': release})

    def test_listed_with_the_callers_address(self):
        self.assertEqual(self.put(), {'ok': True, 'address': '8.8.4.4', 'expires': directory.EXPIRES})
        self.assertEqual(self.list.listing()['worlds'],
                         [{'id': ID_A, 'name': 'Wraith', 'address': '8.8.4.4', 'release': '1.5.0', 'age': 0}])

    def test_an_address_in_the_body_is_ignored(self):
        self.list.announce('8.8.4.4', {'id': ID_A, 'token': TOKEN_A, 'name': 'Wraith', 'address': '1.2.3.4'})
        self.assertEqual(self.list.listing()['worlds'][0]['address'], '8.8.4.4')

    def test_only_public_addresses(self):
        for address in ('192.168.1.5', '10.0.0.1', '100.112.83.115', '127.0.0.1', '26.1.2.3', 'nonsense', '::1'):
            answer = self.put(address=address)
            if address == '26.1.2.3':   # Radmin's range is public address space: listable as far as a directory knows
                continue
            self.assertFalse(answer['ok'], address)
        self.assertEqual([w['address'] for w in self.list.listing()['worlds']], ['26.1.2.3'])

    def test_bad_names_ids_and_tokens(self):
        for name in ('ab', 'x' * 17, 'bad name', '<script>', '', None, 5):
            self.assertFalse(self.put(name=name)['ok'], name)
        self.assertFalse(self.put(world_id='XYZ')['ok'])
        self.assertFalse(self.put(token='short')['ok'])
        self.assertFalse(self.put(release='1.5.0 <b>')['ok'])
        self.assertEqual(self.list.listing()['worlds'], [])

    def test_it_expires_and_renews(self):
        self.put()
        self.time += directory.EXPIRES - 1
        self.assertEqual(len(self.list.listing()['worlds']), 1)
        self.put()
        self.time += directory.EXPIRES - 1
        self.assertEqual(self.list.listing()['worlds'][0]['age'], directory.EXPIRES - 1)
        self.time += 2
        self.assertEqual(self.list.listing()['worlds'], [])

    def test_only_the_token_renews_or_withdraws(self):
        self.put()
        self.assertFalse(self.put(token=TOKEN_B, name='Thief')['ok'])
        self.assertEqual(self.list.listing()['worlds'][0]['name'], 'Wraith')
        self.assertEqual(self.list.withdraw({'id': ID_A, 'token': TOKEN_B}), {'ok': False})
        self.assertEqual(self.list.withdraw({'id': ID_A, 'token': TOKEN_A}), {'ok': True})
        self.assertEqual(self.list.listing()['worlds'], [])

    def test_caps(self):
        for n in range(directory.PER_ADDRESS):
            self.assertTrue(self.put(world_id=f'{n:016x}')['ok'])
        self.assertFalse(self.put(world_id='f' * 16)['ok'])
        self.assertTrue(self.put(address='8.8.8.8', world_id='f' * 16)['ok'])

    def test_the_token_is_not_kept_or_listed(self):
        self.put()
        self.assertNotIn(TOKEN_A, repr(self.list.worlds))
        self.assertNotIn('token', self.list.listing()['worlds'][0])


class OverHttp(unittest.TestCase):
    """The launcher's calls against the real server. X-Forwarded-For stands for the internet address."""

    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), directory.handler(directory.Directory(), True))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.caller = '8.8.4.4'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def opener(self, request, timeout):
        request.add_header('X-Forwarded-For', self.caller)
        return urllib.request.urlopen(request, timeout=timeout)

    def test_announce_list_withdraw(self):
        answer = worlds.announce(self.url, ID_A, TOKEN_A, 'Wraith', '1.5.0', self.opener)
        self.assertEqual((answer['ok'], answer['address']), (True, '8.8.4.4'))
        self.assertEqual(worlds.worlds(self.url, self.opener),
                         [{'id': ID_A, 'name': 'Wraith', 'address': '8.8.4.4', 'release': '1.5.0', 'age': 0}])
        self.assertTrue(worlds.withdraw(self.url, ID_A, TOKEN_A, self.opener))
        self.assertEqual(worlds.worlds(self.url, self.opener), [])

    def test_a_home_address_is_refused_and_said(self):
        self.caller = '192.168.1.20'
        said = []
        state = worlds.Announcer(self.url, ID_A, TOKEN_A, 'Wraith', '1.5.0', lambda: True,
                                 lambda *what: said.append(what), opener=self.opener).once()
        self.assertEqual(state, 'refused')
        self.assertIn('public', said[0][1])

    def test_the_announcer_lists_and_withdraws(self):
        said, go = [], threading.Event()
        announcer = worlds.Announcer(self.url, ID_A, TOKEN_A, 'Wraith', '1.5.0', lambda: not go.is_set(),
                                     lambda *what: said.append(what), every=0.05, opener=self.opener).start()
        for _ in range(100):
            if worlds.worlds(self.url, self.opener) and said:   # listed, and the announcer has said so
                break
            threading.Event().wait(0.02)
        self.assertEqual(said, [('listed', '8.8.4.4')])      # said once, however often it renews
        self.assertEqual(announcer.address, '8.8.4.4')
        announcer.stop()
        self.assertEqual(worlds.worlds(self.url, self.opener), [])

    def test_no_directory(self):
        with self.assertRaises(OSError):
            worlds.worlds('http://127.0.0.1:9', self.opener)
        self.assertFalse(worlds.withdraw('http://127.0.0.1:9', ID_A, TOKEN_A))
        self.assertEqual(worlds.Announcer('http://127.0.0.1:9', ID_A, TOKEN_A, 'W_x', '1.5.0', lambda: True).once(),
                         'unreachable')

    def test_a_big_body_is_refused(self):
        request = urllib.request.Request(self.url + '/announce', data=b'{"id":"' + b'a' * 5000 + b'"}', method='POST')
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(request, timeout=5)


class OnlyIPv4(unittest.TestCase):
    """The directory lists the address a call came from, and the game speaks IPv4 only."""

    def test_the_default_calls_leave_from_an_ipv4_address(self):
        seen = []

        class Handler(directory.handler(directory.Directory())):
            def do_GET(self):
                seen.append(self.client_address[0])
                super().do_GET()

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.assertEqual(worlds.worlds(f'http://localhost:{server.server_address[1]}'), [])
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen, ['127.0.0.1'])

    def test_an_ipv6_only_directory_is_not_reached(self):
        import socket

        class V6Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        try:
            server = V6Server(('::1', 0), directory.handler(directory.Directory()))
        except OSError:
            self.skipTest('no IPv6 loopback here')
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f'http://[::1]:{server.server_address[1]}'
            with urllib.request.urlopen(url + '/worlds', timeout=5) as answer:   # it is there over IPv6
                self.assertEqual(answer.status, 200)
            with self.assertRaises(OSError):
                worlds.open_v4(urllib.request.Request(url + '/worlds'), timeout=5)
        finally:
            server.shutdown()
            server.server_close()


class Launcher(unittest.TestCase):
    def test_the_launcher_imports_what_it_calls(self):
        # 1.5.0.5.3's first package called bbport_worlds without importing it: py_compile does not see that.
        import ast
        source = (ROOT / 'launcher' / 'bbport_launcher_win.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                    for alias in node.names}
        used = {node.value.id for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id.startswith('bbport_')}
        self.assertEqual(used - imported, set())

    def test_directory_url(self):
        for good in ('https://worlds.example.com', 'https://x.workers.dev/', 'http://127.0.0.1:8787'):
            self.assertEqual(worlds.directory_url({'directory': good}), good.rstrip('/'))
        for bad in ('none', 'NONE', 'ftp://x', 'https://x/?a=b', 'javascript:alert(1)', 'https://user:pw@x'):
            self.assertEqual(worlds.directory_url({'directory': bad}), '', bad)
        for unset in ('', None, '  '):
            self.assertEqual(worlds.directory_url({'directory': unset}), worlds.DEFAULT_DIRECTORY)
        self.assertEqual(worlds.directory_url({}), 'https://yt-worlds.yharnam-together.workers.dev')

    def test_clean_drops_what_is_not_a_world(self):
        good = {'id': ID_A, 'name': 'Wraith', 'address': '8.8.4.4', 'release': '1.5.0', 'age': 3}
        self.assertEqual(worlds.clean(good), good)
        for change in ({'name': 'a b'}, {'name': '<b>x</b>'}, {'address': 'evil.example.com'}, {'address': '999.1.1.1'},
                       {'id': 'zz'}, {'age': 'old'}, {'age': True}, {'release': 'x' * 40}, {'name': 7}):
            self.assertIsNone(worlds.clean({**good, **change}), change)
        self.assertIsNone(worlds.clean('world'))
        self.assertEqual(worlds.clean({**good, 'age': -5})['age'], 0)

    def test_the_default_name_is_not_the_users(self):
        self.assertEqual(worlds.default_name(), 'Hunter')
        self.assertEqual(worlds.world_name({'world_name': ''}), 'Hunter')
        self.assertEqual(worlds.world_name({'world_name': 'bad name!'}), 'Hunter')
        self.assertEqual(worlds.world_name({'world_name': 'Wraith'}), 'Wraith')

    def test_wants_listing(self):
        on = {'list_world': '1', 'directory': 'https://x.example'}
        self.assertTrue(worlds.wants_listing(on, True))
        self.assertFalse(worlds.wants_listing(on, False))
        self.assertFalse(worlds.wants_listing({**on, 'list_world': '0'}, True))
        self.assertFalse(worlds.wants_listing({**on, 'directory': 'none'}, True))
        self.assertTrue(worlds.wants_listing({'list_world': '1'}, True))   # the community's directory
        self.assertFalse(worlds.wants_listing({}, True))                   # listing is off by default

    def test_identity(self):
        world_id, token = worlds.new_identity()
        self.assertRegex(world_id, r'^[0-9a-f]{16}$')
        self.assertRegex(token, r'^[0-9a-f]{32}$')
        self.assertNotEqual(worlds.new_identity(), (world_id, token))

    def test_reachable(self):
        listener = ThreadingHTTPServer(('127.0.0.1', 0), directory.handler(directory.Directory()))
        port = listener.server_address[1]
        try:
            self.assertTrue(worlds.reachable('127.0.0.1', port))
        finally:
            listener.server_close()
        self.assertFalse(worlds.reachable('127.0.0.1', port, timeout=0.5))


if __name__ == '__main__':
    unittest.main()
