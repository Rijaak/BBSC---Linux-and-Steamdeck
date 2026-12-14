# SPDX-License-Identifier: GPL-2.0-or-later
"""The board keeper (launcher/bbport_board.py): the in-game worlds screen's other end. A real
switchboard on free ports, stand-ins for the server, the directory and the launcher's modules, and the
three files as the game would write and read them."""
import json
import socket
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'launcher'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bbport_board as b  # noqa: E402
import bbport_tunnel as t  # noqa: E402
from test_tunnel import Rig, free_port  # noqa: E402


class Coop:
    """bbport_coop as the keeper uses it."""
    def __init__(self):
        self.running, self.started, self.host = False, [], False
    def hosts_here(self, settings): return self.host
    def hosting_address(self): return '192.168.1.70'
    def servers_running(self): return self.running
    def start_servers(self, install, host):
        self.started.append(host)
        self.running = True
        return ['Started the co-op server.']
    def resolve_host(self, host): return '' if host == 'nowhere.example' else '127.0.0.1'
    def release_version_of(self, install): return '1.5.0'
    def player_id_for(self, settings, host): return (f'Hunter@{host}', 's' * 16)
    def link_key_for(self, settings, host): return 'ab' * 32 if host == '8.8.4.4' else ''


class Worlds:
    """bbport_worlds as the keeper uses it: two listed worlds, one reachable straight, one by tunnel."""
    def __init__(self):
        self.reach, self.knocks, self.count, self.fail, self.logged = {'8.8.4.4': True}, [], None, False, None
        self.list = [{'id': 'a' * 16, 'name': 'Direct', 'address': '8.8.4.4', 'release': '1.5.0', 'age': 1, 'players': 2},
                     {'id': 'b' * 16, 'name': 'Tunnel', 'address': '8.8.4.5', 'release': '1.5.0', 'age': 2, 'tunnel': 40001},
                     {'id': 'c' * 16, 'name': 'Closed', 'address': '8.8.4.6', 'release': '1.4.0', 'age': 3},
                     {'id': 'd' * 16, 'name': 'Mine', 'address': '8.8.4.7', 'release': '1.5.0', 'age': 0}]
    def directory_url(self, settings): return settings.get('directory', 'http://d')
    def worlds(self, url):
        if self.fail:
            raise OSError('down')
        return [dict(world) for world in self.list]
    def reachable(self, address, port): return self.reach.get(address, False)
    def server_players(self): return self.count
    def log_players(self, install): return self.logged
    def world_name(self, settings): return settings.get('world_name') or 'Hunter'
    def wants_listing(self, settings, hosts): return settings.get('list_world') == '1'
    def knock(self, url, world, port, key, lan=None):
        self.knocks.append(world)
        return {'ok': True, 'address': '8.8.4.5', 'port': 40001}


class Tunnel:
    """bbport_tunnel as the keeper uses it: the real switchboard, a join that hands back a real Peer."""
    WEBAPI_PORT = t.WEBAPI_PORT
    Switchboard = t.Switchboard
    def __init__(self, case):
        self.case, self.listings, self.joined, self.why = case, [], [], ''
        self.peer = None
    @staticmethod
    def wants_tunnel(settings): return t.wants_tunnel(settings)
    def join(self, knock, said, serve=True):
        self.case.assertFalse(serve, "the switchboard has the game's ports")
        if self.why:
            return None, None, self.why
        answer = knock(50123, 'cd' * 16, None)
        self.case.assertTrue(answer['ok'])

        class End:
            closed = False
            def close(self): self.closed = True
        end = End()
        self.joined.append(end)
        return end, self.peer, ''
    def host_listing(self, settings, worlds, release, still, said, save, tunnel_said, players=None):
        class Announcer:
            def alive(self): return still()
        self.listings.append({'still': still, 'players': players})
        return Announcer(), None


class KeeperTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.install = Path(folder.name)
        self.user = self.install / 'user'
        self.rig = Rig(self)        # the server's stand-ins: where 'address' routes lead in these tests
        self.coop, self.worlds, self.tunnel = Coop(), Worlds(), Tunnel(self)
        self.settings = {'server_type': 'local', 'host_ip': '8.8.4.4', 'world_id': 'd' * 16}
        self.saved = []
        ports = (free_port(socket.SOCK_DGRAM), (free_port(), free_port()))
        self.board = t.Switchboard(ports=ports)
        # every address route leads to the stand-ins
        choose = self.board.choose
        self.routes = []
        self.board.choose = lambda route: (self.routes.append(route), choose(
            route if not route or route[0] == 'tunnel' else ('address', '127.0.0.1', self.rig.ports)))[1]
        self.game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.game.settimeout(3)
        self.addCleanup(self.game.close)
        self.seq = 0

    def keeper(self):
        keeper = b.Keeper(self.install, self.settings, self.coop, self.worlds, self.tunnel,
                          save=lambda changed: self.saved.append(dict(changed)), board=self.board)
        self.addCleanup(keeper.close)
        return keeper

    def ask(self, what, **more):
        """As the game does: writes an ask and waits for the state to answer it."""
        self.seq += 1
        b.put(self.user / b.ASK, {'seq': self.seq, 'ask': what, **more})
        deadline = time.time() + 8
        while time.time() < deadline:
            state = b.take(self.user / b.STATE)
            if state and state.get('seq') == self.seq and not state.get('busy'):
                return state
            time.sleep(0.05)
        self.fail(f'no answer to {what}')

    def reaches_the_server(self):
        self.game.sendto(b'hello', ('127.0.0.1', self.board.link_port))
        return self.game.recvfrom(100)[0] == b'echo:hello'

    def test_play_starts_with_the_world_the_settings_name(self):
        keeper = self.keeper()
        self.assertEqual(keeper.start(), '')
        state = b.take(self.user / b.STATE)
        self.assertEqual(state['world'], {'kind': 'address', 'id': '', 'name': '8.8.4.4'})
        self.assertEqual((state['account'], state['key']), ('Hunter@8.8.4.4', 'ab' * 32))
        self.assertFalse(state['hosting'])
        self.assertTrue(self.reaches_the_server())

    def test_a_host_gets_its_server_started_and_listed_when_it_chose_that(self):
        self.coop.host = True
        self.settings.update(host_ip='192.168.1.70', list_world='1', world_name='Wraith')
        keeper = self.keeper()
        self.assertEqual(keeper.start(), '')
        self.assertEqual(self.coop.started, ['192.168.1.70'])
        state = b.take(self.user / b.STATE)
        self.assertEqual(state['world'], {'kind': 'own', 'id': '', 'name': 'Wraith'})
        self.assertTrue(state['hosting'] and state['listed'])
        self.assertEqual(self.routes[-1], ('address', '127.0.0.1'))
        self.assertEqual(len(self.tunnel.listings), 1)
        # the count for the list: the server's own, else what the game said
        self.assertIsNone(self.tunnel.listings[0]['players']())
        self.ask('refresh', players=3)
        self.assertEqual(self.tunnel.listings[0]['players'](), 3)
        self.worlds.count = 2
        self.assertEqual(self.tunnel.listings[0]['players'](), 2)
        # an official server (no count of its own) with its host not in the game: the server's log
        self.worlds.count, self.worlds.logged = None, 4
        self.assertEqual(self.tunnel.listings[0]['players'](), 3, 'the game said 3: that first')
        keeper.game_players = None
        self.assertEqual(self.tunnel.listings[0]['players'](), 4)
        self.assertTrue(self.reaches_the_server())

    def test_the_list_is_written_for_the_screen(self):
        self.keeper().start()
        self.ask('refresh')
        listed = b.take(self.user / b.WORLDS)
        self.assertEqual(listed['error'], '')
        self.assertEqual([(w['name'], w['reach'], w['players'], w['same_release']) for w in listed['worlds']],
                         [('Direct', 'direct', 2, True), ('Tunnel', 'tunnel', -1, True), ('Closed', 'no', -1, False)])
        self.assertNotIn('address', json.dumps(listed), "the game's file names no addresses")
        self.worlds.fail = True
        self.ask('refresh')
        self.assertIn('cannot be reached', b.take(self.user / b.WORLDS)['error'])

    def test_joining_a_world_this_pc_reaches(self):
        self.settings['host_ip'] = '10.0.0.9'
        self.keeper().start()
        state = self.ask('join', id='a' * 16)
        self.assertEqual(state['world'], {'kind': 'world', 'id': 'a' * 16, 'name': 'Direct'})
        self.assertEqual((state['status'], state['key']), ('', 'ab' * 32))
        self.assertEqual(self.routes[-1], ('address', '8.8.4.4'))
        self.assertTrue(self.reaches_the_server())

    def test_joining_through_a_tunnel_and_leaving_it_for_another_world(self):
        guest = t.Endpoint('guest', bind=('127.0.0.1', 0))
        self.rig.ends.append(guest)
        token = t.new_token()
        self.rig.host.expect(token, [('127.0.0.1', guest.port)])
        self.tunnel.peer = guest.connect(token, [('127.0.0.1', self.rig.host.port)], wait=5)
        self.keeper().start()
        choose = self.board.choose
        self.board.choose = lambda route: choose((route[0], route[1], self.rig.ports) if route and route[0] == 'tunnel' else route)
        state = self.ask('join', id='b' * 16)
        self.assertEqual(state['world']['name'], 'Tunnel')
        self.assertEqual(self.worlds.knocks, ['b' * 16])
        self.assertTrue(self.reaches_the_server(), 'through the tunnel')
        self.assertFalse(self.tunnel.joined[0].closed)
        self.ask('join', id='a' * 16)
        self.assertTrue(self.tunnel.joined[0].closed, 'the tunnel ends when another world is chosen')
        self.assertTrue(self.reaches_the_server())

    def test_what_cannot_be_joined_says_why_and_the_world_stays(self):
        self.keeper().start()
        before = b.take(self.user / b.STATE)['world']
        state = self.ask('join', id='c' * 16)
        self.assertIn("can't be reached", state['status'])
        self.assertEqual(state['world'], before)
        state = self.ask('join', id='e' * 16)
        self.assertEqual(state['status'], 'That world is not listed any more.')
        self.tunnel.why = t.JOIN_FAILED['strict']
        state = self.ask('join', id='b' * 16)
        self.assertIn('strict NAT', state['status'])
        self.assertEqual(state['world'], before)
        self.assertTrue(self.reaches_the_server(), 'still with the world before')

    def test_hosting_and_listing_from_the_screen(self):
        self.keeper().start()
        state = self.ask('host')
        self.assertTrue(state['hosting'])
        self.assertEqual(self.coop.started, ['192.168.1.70'])
        self.assertEqual(self.tunnel.listings, [])
        state = self.ask('list', on=True)
        self.assertTrue(state['listed'])
        self.assertEqual(self.saved[-1]['list_world'], '1')
        self.assertEqual(len(self.tunnel.listings), 1)
        self.assertTrue(self.tunnel.listings[0]['still']())
        state = self.ask('list', on=False)
        self.assertFalse(state['listed'])
        self.assertFalse(self.tunnel.listings[0]['still'](), 'the listing ends by itself')
        self.ask('join', id='a' * 16)
        self.ask('list', on=True)
        self.assertEqual(len(self.tunnel.listings), 1, "a guest's world is not this PC's to list")

    def test_a_server_name_nobody_knows(self):
        self.settings['host_ip'] = 'nowhere.example'
        self.assertIn("Can't find", self.keeper().start())

    def test_closing_takes_the_files_away(self):
        keeper = self.keeper()
        keeper.start()
        self.ask('refresh')
        keeper.close()
        self.assertEqual([name for name in b.FILES if (self.user / name).exists()], [])

    def test_the_plain_files_the_game_reads_and_writes(self):
        """The overlay has no JSON reader: key=value lines and tab-separated worlds."""
        self.keeper().start()
        (self.user / b.ASK_TXT).write_text('seq=1\nask=refresh\nplayers=2\n', encoding='utf-8')
        self.assertTrue(self.wait(lambda: (b.take(self.user / b.STATE) or {}).get('seq') == 1))
        worlds = (self.user / b.WORLDS_TXT).read_text(encoding='utf-8').splitlines()
        self.assertEqual(worlds[0], 'error=')
        self.assertEqual(worlds[1].split('\t'), ['a' * 16, 'Direct', 'direct', '2', '1', '1.5.0'])
        self.assertEqual(worlds[3].split('\t'), ['c' * 16, 'Closed', 'no', '-1', '0', '1.4.0'])
        (self.user / b.ASK_TXT).write_text(f"seq=2\nask=join\nid={'a' * 16}\n", encoding='utf-8')
        self.assertTrue(self.wait(lambda: (b.take(self.user / b.STATE) or {}).get('seq') == 2))
        state = dict(line.split('=', 1) for line in (self.user / b.STATE_TXT).read_text(encoding='utf-8').splitlines())
        self.assertEqual((state['kind'], state['id'], state['name'], state['busy'], state['hosting'], state['key']),
                         ('world', 'a' * 16, 'Direct', '0', '0', 'ab' * 32))
        self.assertEqual(state['account'], 'Hunter@8.8.4.4')
        (self.user / b.ASK_TXT).write_text('seq=3\nask=list\non=1\n', encoding='utf-8')
        self.assertTrue(self.wait(lambda: (b.take(self.user / b.STATE) or {}).get('seq') == 3))
        self.assertEqual(self.saved[-1]['list_world'], '1')
        for broken in ('seq=x\nask=refresh\n', 'ask=refresh\n', ''):
            (self.user / b.ASK_TXT).write_text(broken, encoding='utf-8')
            time.sleep(0.4)
        self.assertEqual(b.take(self.user / b.STATE)['seq'], 3)

    def wait(self, what, seconds=8.0):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if what():
                return True
            time.sleep(0.05)
        return False

    def test_a_broken_ask_is_passed_over(self):
        self.keeper().start()
        (self.user / b.ASK).write_text('{"seq": ', encoding='utf-8')
        time.sleep(0.6)
        (self.user / b.ASK).write_text('[1, 2]', encoding='utf-8')
        time.sleep(0.6)
        self.seq = 5
        self.assertEqual(self.ask('refresh')['seq'], 6)


class PlayTests(unittest.TestCase):
    """play_settings: what PLAY calls."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.install = Path(folder.name)
        self.addCleanup(b.close)
        self.coop, self.worlds = Coop(), Worlds()
        self.ports = (free_port(socket.SOCK_DGRAM), (free_port(), free_port()))
        case = self

        class Tunnel:
            WEBAPI_PORT = t.WEBAPI_PORT
            wants_tunnel = staticmethod(t.wants_tunnel)
            fell_back = []
            @staticmethod
            def Switchboard(said=None):
                return t.Switchboard(ports=case.ports)
            @classmethod
            def guest_settings(cls, played, worlds, said=None):
                cls.fell_back.append(played)
                return played
        self.tunnel = Tunnel

    def play(self, live, **more):
        return b.play_settings(self.install, live, dict(live), self.coop, self.worlds, self.tunnel, **more)

    def test_the_game_is_pointed_at_the_switchboard(self):
        live = {'server_type': 'local', 'host_ip': '8.8.4.4'}
        played = self.play(live)
        self.assertEqual(played['host_ip'], '8.8.4.4', "the real host stays: ids and keys are kept by it")
        self.assertEqual((played['via_tunnel'], played['link_port'], played['webapi_port'], played['backend_port']),
                         ('127.0.0.1', str(self.ports[0]), str(self.ports[1][0]), str(self.ports[1][1])))
        self.assertEqual(b.take(self.install / 'user' / b.STATE)['world']['kind'], 'address')
        self.assertEqual(self.tunnel.fell_back, [])
        b.close()
        self.assertFalse((self.install / 'user' / b.STATE).exists())

    def test_the_environment_and_the_override_follow(self):
        import bbport_coop as c
        live = dict(c.DEFAULTS, server_type='local', host_ip='8.8.4.4', account='Hunter01', password='s' * 16)
        played = self.play(live)
        with unittest.mock.patch.object(c, 'needs_prepare', return_value=False), \
                unittest.mock.patch.object(c, 'copy_events'), \
                unittest.mock.patch.object(c, 'edition_addcont', return_value=''):
            settings, root, _note = c.launch_settings(self.install, played)
            env = c.game_environment({}, settings, self.install, root)
        self.assertEqual(env['BB_SHADNET_SERVER'], f'127.0.0.1:{self.ports[0]}')
        self.assertEqual(env['BB_SHADNET_WEBAPI'], f'http://127.0.0.1:{self.ports[1][0]}')
        self.assertIn(f'http://127.0.0.1:{self.ports[1][1]}', (self.install / 'user' / 'host_overrides.custom.json').read_text())
        self.assertEqual(settings['server'], '8.8.4.4')

    def test_the_old_way_on_the_public_server_when_turned_off_and_when_the_ports_are_taken(self):
        for live in ({'server_type': 'global', 'host_ip': 'https://x'}, {'server_type': 'local', 'host_ip': '8.8.4.4', 'board': '0'}):
            self.assertEqual(self.play(live), live)
        taken = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        taken.bind(('127.0.0.1', self.ports[0]))
        self.addCleanup(taken.close)
        live = {'server_type': 'local', 'host_ip': '8.8.4.4'}
        self.assertEqual(self.play(live), live)
        self.assertEqual(len(self.tunnel.fell_back), 3)

    def test_what_the_game_learns_belongs_to_the_world_it_is_with(self):
        self.assertEqual(b.server('8.8.4.4'), '8.8.4.4', 'no keeper: the host PLAY named')
        self.play({'server_type': 'local', 'host_ip': '8.8.4.4'})
        self.assertEqual(b.server('8.8.4.4'), '8.8.4.4')
        keeper = b._now['keeper']
        keeper.join({'id': 'a' * 16, 'name': 'Other', 'address': '8.8.4.9'})
        self.assertEqual(keeper.server, '8.8.4.4', 'a world that cannot be reached changes nothing')
        self.worlds.reach['8.8.4.9'] = True
        keeper.join({'id': 'a' * 16, 'name': 'Other', 'address': '8.8.4.9'})
        self.assertEqual(b.server('8.8.4.4'), '8.8.4.9', 'after a switch: the new world\'s host')

    def test_the_count_for_the_listing(self):
        self.play({'server_type': 'local', 'host_ip': '8.8.4.4'})
        self.worlds.count = 4
        self.assertEqual(b.players(), 4)


if __name__ == '__main__':
    unittest.main()
