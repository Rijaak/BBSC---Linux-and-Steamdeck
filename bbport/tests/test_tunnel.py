# SPDX-License-Identifier: GPL-2.0-or-later
"""The tunnel (launcher/bbport_tunnel.py) on one machine: a guest endpoint and a host endpoint over
loopback, stand-ins for the server's three ports behind the host, with packets lost on the way."""
import hashlib
import os
import random
import socket
import struct
import sys
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'launcher'))
import bbport_tunnel as t  # noqa: E402


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Rig:
    """The server's stand-ins (a UDP echo that says who sent, a TCP echo, a TCP 'answer and close'), a
    host endpoint in front of them and guest endpoints that serve the same ports on other numbers."""

    def __init__(self, case):
        self.case = case
        self.link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.link.bind(('127.0.0.1', 0))
        self.echo = socket.socket(); self.echo.bind(('127.0.0.1', 0)); self.echo.listen(8)
        self.once = socket.socket(); self.once.bind(('127.0.0.1', 0)); self.once.listen(8)
        self.ports = (self.link.getsockname()[1], (self.echo.getsockname()[1], self.once.getsockname()[1]))
        self.link_senders = set()
        self.running = True
        for work in (self.link_loop, lambda: self.tcp_loop(self.echo, self.echo_one),
                     lambda: self.tcp_loop(self.once, self.once_one)):
            threading.Thread(target=work, daemon=True).start()
        self.host = t.Endpoint('host', bind=('127.0.0.1', 0), ports=self.ports)
        self.ends = [self.host]
        case.addCleanup(self.close)

    def link_loop(self):
        self.link.settimeout(0.3)
        while self.running:
            try:
                data, sender = self.link.recvfrom(65535)
            except OSError:
                continue
            self.link_senders.add(sender)
            self.link.sendto(b'echo:' + data, sender)

    def tcp_loop(self, listener, one):
        listener.settimeout(0.3)
        while self.running:
            try:
                sock, _a = listener.accept()
            except OSError:
                continue
            threading.Thread(target=one, args=(sock,), daemon=True).start()

    @staticmethod
    def echo_one(sock):
        with sock:
            while True:
                data = sock.recv(65536)
                if not data:
                    return
                sock.sendall(data)

    @staticmethod
    def once_one(sock):
        with sock:
            request = sock.recv(65536)
            sock.sendall(b'HTTP/1.0 200 OK\r\n\r\nyou said ' + request)

    def guest(self):
        """A joined guest endpoint whose local ports stand in for the game's three."""
        guest = t.Endpoint('guest', bind=('127.0.0.1', 0), asks=self.ports[1],
                           ports=(free_port(socket.SOCK_DGRAM), (free_port(), free_port())))
        self.ends.append(guest)
        token = t.new_token()
        self.host.expect(token, [('127.0.0.1', guest.port)])
        peer = guest.connect(token, [('127.0.0.1', self.host.port)], wait=5)
        self.case.assertIsNotNone(peer, 'the punch over loopback')
        guest.serve(peer)
        return guest, peer

    def close(self):
        self.running = False
        for end in self.ends:
            end.close()
        for sock in (self.link, self.echo, self.once):
            sock.close()


def lossy(rate, seed):
    rng = random.Random(seed)
    return lambda packet: packet[0] in (t.SEG, t.ACK) and rng.random() < rate


class StunTests(unittest.TestCase):
    def answer(self, transaction, address, port, xor=True):
        raw = socket.inet_aton(address)
        if xor:
            port ^= t.STUN_COOKIE >> 16
            raw = bytes(a ^ b for a, b in zip(raw, struct.pack('!I', t.STUN_COOKIE)))
        value = struct.pack('!BBH4s', 0, 1, port, raw)
        body = struct.pack('!HH', 0x0020 if xor else 0x0001, len(value)) + value
        return struct.pack('!HHI', 0x0101, len(body), t.STUN_COOKIE) + transaction + body

    def test_an_answer_is_read_both_ways(self):
        request, transaction = t.stun_request()
        self.assertEqual(len(request), 20)
        self.assertEqual(t.stun_answer(self.answer(transaction, '203.0.113.7', 40001), transaction), ('203.0.113.7', 40001))
        self.assertEqual(t.stun_answer(self.answer(transaction, '203.0.113.7', 40001, xor=False)), ('203.0.113.7', 40001))
        self.assertIsNone(t.stun_answer(self.answer(os.urandom(12), '203.0.113.7', 40001), transaction))
        self.assertIsNone(t.stun_answer(b'\x81' + bytes(30)))
        self.assertTrue(t.is_stun(self.answer(transaction, '203.0.113.7', 1)))
        self.assertFalse(t.is_stun(bytes([t.DGRAM]) + bytes(40)))

    def test_the_router_kind(self):
        self.assertEqual(t.nat_kind([('203.0.113.7', 40001), ('203.0.113.7', 40001)]), 'open')
        self.assertEqual(t.nat_kind([('203.0.113.7', 40001), ('203.0.113.7', 40777)]), 'strict')
        self.assertEqual(t.nat_kind([('203.0.113.7', 40001), None]), 'unknown')
        self.assertEqual(t.nat_kind([]), 'unknown')

    def test_the_socket_asks_and_hears_its_address(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(('127.0.0.1', 0))
        self.addCleanup(server.close)

        def serve():
            server.settimeout(3)
            try:
                data, sender = server.recvfrom(2048)
                server.sendto(self.answer(data[8:20], '198.51.100.9', sender[1]), sender)
            except OSError:
                pass
        threading.Thread(target=serve, daemon=True).start()
        end = t.Endpoint('host', bind=('127.0.0.1', 0))
        self.addCleanup(end.close)
        dead = free_port(socket.SOCK_DGRAM)
        answers = end.public_address([('127.0.0.1', server.getsockname()[1]), ('127.0.0.1', dead)], timeout=1.0)
        self.assertEqual(answers, [('198.51.100.9', end.port), None])


class TunnelTests(unittest.TestCase):
    def test_the_first_punches_are_soft_and_the_later_ones_travel(self):
        """A punch that reaches the other router before that router's own side sent anything can spoil the
        port there: for PUNCH_SOFT_S the punches carry a small TTL, and only HELLOs do."""
        end = t.Endpoint('guest', bind=('127.0.0.1', 0))
        self.addCleanup(end.close)
        sent = []
        end.send = lambda packet, address, ttl=0: sent.append((packet[0], ttl, time.monotonic()))
        old = (t.PUNCH_SOFT_S, t.PUNCH_EVERY_S)
        t.PUNCH_SOFT_S, t.PUNCH_EVERY_S = 0.3, 0.05
        self.addCleanup(lambda: setattr(t, 'PUNCH_SOFT_S', old[0]) or setattr(t, 'PUNCH_EVERY_S', old[1]))
        started = time.monotonic()
        self.assertIsNone(end.connect(t.new_token(), [('127.0.0.1', free_port(socket.SOCK_DGRAM))], wait=0.8))
        hellos = [(ttl, at - started) for kind, ttl, at in sent if kind == t.HELLO]
        self.assertTrue(len(hellos) >= 6)
        self.assertTrue(all(ttl == t.PUNCH_TTL for ttl, at in hellos if at < 0.25))
        self.assertTrue(all(ttl == 0 for ttl, at in hellos if at > 0.4))
        self.assertTrue(any(ttl == 0 for ttl, _at in hellos))

    def test_a_soft_packet_leaves_the_sockets_ttl_as_it_was(self):
        end = t.Endpoint('guest', bind=('127.0.0.1', 0))
        self.addCleanup(end.close)
        end.send(b'\x86abcd', ('127.0.0.1', free_port(socket.SOCK_DGRAM)), 3)
        self.assertEqual(end.sock.getsockopt(socket.IPPROTO_IP, socket.IP_TTL), end.ttl)
        self.assertGreater(end.ttl, 3)

    def test_a_wrong_token_never_joins(self):
        rig = Rig(self)
        guest = t.Endpoint('guest', bind=('127.0.0.1', 0))
        rig.ends.append(guest)
        rig.host.expect(t.new_token(), [('127.0.0.1', guest.port)])
        self.assertIsNone(guest.connect(t.new_token(), [('127.0.0.1', rig.host.port)], wait=0.8))

    def test_the_links_datagrams_go_both_ways_and_each_guest_is_its_own_sender(self):
        rig = Rig(self)
        games = []
        for _n in range(2):
            guest, _peer = rig.guest()
            game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            game.settimeout(3)
            self.addCleanup(game.close)
            games.append((game, guest))
        for index, (game, guest) in enumerate(games):
            for size in (1, 200, 1350):
                data = bytes([index]) * size
                game.sendto(data, ('127.0.0.1', guest.link_port))
                self.assertEqual(game.recvfrom(65535)[0], b'echo:' + data)
        self.assertEqual(len(rig.link_senders), 2, 'the server tells the guests apart by where they come from')

    def test_a_large_link_datagram_crosses_in_pieces_and_arrives_whole(self):
        """1.5.0.5.6: the game's large packets (sent alone, up to 16 KB) no longer leave as one UDP packet
        for the internet to cut up: no packet of the tunnel is larger than a piece and its head."""
        rig = Rig(self)
        guest, peer = rig.guest()
        self.assertTrue(peer.parts_ok, 'the host said it knows pieces')
        self.assertTrue(all(one.parts_ok for one in rig.host.peers.values()), 'and so did the guest')
        sizes = []
        rig.host.drop = guest.drop = lambda packet: sizes.append(len(packet)) and False
        game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        game.settimeout(3)
        self.addCleanup(game.close)
        for size in (1100, 1101, 5000, 16000):
            data = os.urandom(size)
            game.sendto(data, ('127.0.0.1', guest.link_port))
            self.assertEqual(game.recvfrom(65535)[0], b'echo:' + data)
        self.assertTrue(sizes)
        self.assertLessEqual(max(sizes), t.PIECE + 9)

    def test_an_older_build_is_sent_whole_datagrams(self):
        rig = Rig(self)
        guest, peer = rig.guest()
        peer.parts_ok = False
        for one in rig.host.peers.values():
            one.parts_ok = False
        game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        game.settimeout(3)
        self.addCleanup(game.close)
        data = os.urandom(5000)
        game.sendto(data, ('127.0.0.1', guest.link_port))
        self.assertEqual(game.recvfrom(65535)[0], b'echo:' + data)

    def test_a_large_datagram_with_a_piece_lost_is_dropped_not_mixed_up(self):
        peer = t.Peer(t.Endpoint('guest'), os.urandom(16))
        first, second = os.urandom(3000), os.urandom(3000)
        cut = lambda data, number: [struct.pack('!HBB', number, at, 3) + data[at * 1100:(at + 1) * 1100] for at in range(3)]
        a, b = cut(first, 7), cut(second, 8)
        self.assertIsNone(peer.part_in(a[0]))
        self.assertIsNone(peer.part_in(a[2]))            # a[1] is lost
        self.assertIsNone(peer.part_in(b[1]))
        self.assertIsNone(peer.part_in(b[0]))
        self.assertEqual(peer.part_in(b[2]), second)
        self.assertIsNone(peer.part_in(b'\x00'))
        self.assertIsNone(peer.part_in(struct.pack('!HBB', 9, 5, 3) + b'x'))   # a piece past the count
        for number in range(100, 100 + t.PARTS_KEPT + 10):               # never more kept than the limit
            peer.part_in(struct.pack('!HBB', number, 0, 2) + b'x')
        self.assertLessEqual(len(peer.parts), t.PARTS_KEPT)

    def test_a_connection_is_carried_whole_with_packets_lost(self):
        rig = Rig(self)
        guest, _peer = rig.guest()
        rig.host.drop, guest.drop = lossy(0.15, 1), lossy(0.15, 2)
        data = os.urandom(600_000)
        game = socket.create_connection(('127.0.0.1', guest.tcp_ports[0]), timeout=30)
        self.addCleanup(game.close)
        got = bytearray()

        def read():
            while len(got) < len(data):
                chunk = game.recv(65536)
                if not chunk:
                    break
                got.extend(chunk)
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        game.sendall(data)
        reader.join(60)
        self.assertEqual(hashlib.sha256(bytes(got)).hexdigest(), hashlib.sha256(data).hexdigest())

    def test_a_request_is_answered_and_closed_and_the_stream_goes(self):
        rig = Rig(self)
        guest, peer = rig.guest()
        for n in range(5):
            with socket.create_connection(('127.0.0.1', guest.tcp_ports[1]), timeout=10) as game:
                game.sendall(b'GET /%d' % n)
                answer = b''
                while True:
                    chunk = game.recv(4096)
                    if not chunk:
                        break
                    answer += chunk
            self.assertEqual(answer, b'HTTP/1.0 200 OK\r\n\r\nyou said GET /%d' % n)
        deadline = time.time() + 5
        while (peer.streams or any(p.streams for p in rig.host.peers.values())) and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(peer.streams, {})
        self.assertTrue(all(not p.streams for p in rig.host.peers.values()))

    def test_only_the_servers_ports_are_reached(self):
        rig = Rig(self)
        guest, peer = rig.guest()
        other = socket.socket(); other.bind(('127.0.0.1', 0)); other.listen(1); other.settimeout(1)
        self.addCleanup(other.close)
        a, b = socket.socketpair()
        self.addCleanup(a.close); self.addCleanup(b.close)
        peer.open_stream(b, other.getsockname()[1])
        with self.assertRaises(OSError):
            other.accept()
        a.settimeout(5)
        self.assertEqual(a.recv(10), b'', "the game's connection ends")

    def test_a_server_that_is_not_there_closes_the_games_connection(self):
        rig = Rig(self)
        rig.echo.close()
        guest, _peer = rig.guest()
        with socket.create_connection(('127.0.0.1', guest.tcp_ports[0]), timeout=10) as game:
            game.sendall(b'hello')
            self.assertEqual(game.recv(100), b'')

    def test_leaving_is_heard(self):
        rig = Rig(self)
        guest, peer = rig.guest()
        host_peer = next(iter(rig.host.peers.values()))
        guest.close()
        deadline = time.time() + 3
        while host_peer.alive and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(host_peer.alive)
        self.assertEqual(rig.host.peers, {})


class StunStandIn:
    """A STUN server on loopback that says what it sees."""

    def __init__(self, lie=0):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1', 0))
        self.address = ('127.0.0.1', self.sock.getsockname()[1])
        self.lie = lie
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                data, sender = self.sock.recvfrom(2048)
            except OSError:
                return
            port = (sender[1] + self.lie) ^ (t.STUN_COOKIE >> 16)
            raw = bytes(a ^ b for a, b in zip(socket.inet_aton(sender[0]), struct.pack('!I', t.STUN_COOKIE)))
            value = struct.pack('!BBH4s', 0, 1, port, raw)
            body = struct.pack('!HH', 0x0020, len(value)) + value
            self.sock.sendto(struct.pack('!HHI', 0x0101, len(body), t.STUN_COOKIE) + data[8:20] + body, sender)


class SessionTests(unittest.TestCase):
    """Host and join as the launcher runs them: STUN stand-ins, and a 'directory' that hands the knock
    straight to the host."""

    def setUp(self):
        self.stun = [StunStandIn(), StunStandIn()]
        for stun in self.stun:
            self.addCleanup(stun.sock.close)
        self.servers = [stun.address for stun in self.stun]
        self.rig = Rig(self)
        self.said = []
        self.host = t.Host(self.said.append, self.servers)
        self.host.endpoint.link_port, self.host.endpoint.tcp_ports = self.rig.ports
        self.addCleanup(self.host.close)

    def knock(self, port, key, lan=None):
        self.lan = lan
        self.host.knocked({'address': '127.0.0.1', 'port': port, 'key': key})
        return {'ok': True, 'address': '127.0.0.1', 'port': self.host.port()}

    def test_the_host_learns_its_port_and_a_guest_joins_through_a_knock(self):
        self.assertEqual(self.host.kind, 'open')
        self.assertEqual(self.host.port(), self.host.endpoint.port)
        ports = (free_port(socket.SOCK_DGRAM), (free_port(), free_port()))
        endpoint, peer, why = t.join(self.knock, self.said.append, self.servers, ports=ports)
        self.assertEqual(why, '')
        self.addCleanup(endpoint.close)
        endpoint.asks = self.rig.ports[1]
        self.assertEqual(self.host.guests(), 1)
        game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        game.settimeout(3)
        self.addCleanup(game.close)
        game.sendto(b'hello', ('127.0.0.1', ports[0]))
        self.assertEqual(game.recvfrom(100)[0], b'echo:hello')

    def test_a_guest_behind_the_same_router_is_met_over_the_home_network(self):
        """The directory names the host's internet address, which a router often does not send back in
        (no hairpin): the host punches towards the guest's home address too, and that is the path."""
        dead = free_port(socket.SOCK_DGRAM)
        ports = (free_port(socket.SOCK_DGRAM), (free_port(), free_port()))

        def knock(port, key, lan=None):
            self.host.knocked({'address': '127.0.0.1', 'port': dead, 'key': key, 'lan': '127.0.0.1', 'lan_port': port})
            return {'ok': True, 'address': '127.0.0.1', 'port': dead}     # the hairpin leads nowhere
        endpoint, peer, why = t.join(knock, servers=self.servers, ports=ports)
        self.assertEqual(why, '')
        self.addCleanup(endpoint.close)
        self.assertEqual(peer.address, ('127.0.0.1', self.host.endpoint.port))
        self.assertEqual(self.host.guests(), 1)

    def test_this_pcs_home_address(self):
        with unittest.mock.patch.object(t.socket, 'socket') as made:
            made.return_value.__enter__.return_value.getsockname.return_value = ('192.168.1.70', 5)
            self.assertEqual(t.home_address(51000), ('192.168.1.70', 51000))
            made.return_value.__enter__.return_value.getsockname.return_value = ('203.0.113.7', 5)
            self.assertIsNone(t.home_address(51000))

    def test_a_strict_router_is_told_before_anyone_waits(self):
        self.stun[1].lie = 7
        endpoint, _peer, why = t.join(self.knock, servers=self.servers,
                                      ports=(free_port(socket.SOCK_DGRAM), (free_port(), free_port())))
        self.assertIsNone(endpoint)
        self.assertEqual(why, t.JOIN_FAILED['strict'])
        strict = t.Host(servers=self.servers)
        self.addCleanup(strict.close)
        self.assertEqual((strict.kind, strict.port()), ('strict', 0))

    def test_a_refused_knock_and_a_host_that_never_answers(self):
        ports = (free_port(socket.SOCK_DGRAM), (free_port(), free_port()))
        _e, _p, why = t.join(lambda port, key, lan: {'ok': False, 'error': 'this host has no tunnel'}, servers=self.servers, ports=ports)
        self.assertEqual(why, 'this host has no tunnel')
        dead = free_port(socket.SOCK_DGRAM)
        old, t.PUNCH_FOR_S = t.PUNCH_FOR_S, 0.6
        self.addCleanup(setattr, t, 'PUNCH_FOR_S', old)
        connect = t.Endpoint.connect
        t.Endpoint.connect = lambda self, token, candidates, wait=0.6: connect(self, token, candidates, wait)
        self.addCleanup(setattr, t.Endpoint, 'connect', connect)
        _e, _p, why = t.join(lambda port, key, lan: {'ok': True, 'address': '127.0.0.1', 'port': dead}, servers=self.servers, ports=ports)
        self.assertEqual(why, t.JOIN_FAILED['no_path'])

    def test_no_stun_answer(self):
        _e, _p, why = t.join(self.knock, servers=[('127.0.0.1', free_port(socket.SOCK_DGRAM))],
                             ports=(free_port(socket.SOCK_DGRAM), (free_port(), free_port())))
        self.assertEqual(why, t.JOIN_FAILED['unknown'])


class LauncherGlueTests(unittest.TestCase):
    """guest_settings and host_listing: what PLAY and the listing call."""

    class Worlds:
        def __init__(self, reach=False):
            self.reach, self.knocks, self.listed = reach, [], []
        def reachable(self, address, port):
            return self.reach
        def directory_url(self, settings):
            return settings.get('directory', 'http://d')
        def knock(self, url, world, port, key, lan=None):
            self.lan = lan
            self.knocks.append((url, world, port, key))
            return {'ok': True, 'address': '8.8.4.4', 'port': 40001}

    SETTINGS = {'server_type': 'local', 'host_ip': '8.8.4.4', 'via_world': 'a' * 16, 'via_address': '8.8.4.4'}

    def setUp(self):
        self.addCleanup(t.close_guest)

    def test_no_tunnel_when_none_is_asked_or_the_host_answers(self):
        worlds = self.Worlds()
        for settings in (dict(self.SETTINGS, via_world=''), dict(self.SETTINGS, host_ip='8.8.4.5'),
                         dict(self.SETTINGS, server_type='global')):
            self.assertIs(t.guest_settings(settings, worlds, joins=self.fail), settings)
        self.assertIs(t.guest_settings(self.SETTINGS, self.Worlds(reach=True), joins=self.fail), self.SETTINGS)

    def test_a_tunnel_is_opened_and_the_game_is_pointed_at_this_pc(self):
        worlds, made = self.Worlds(), []

        class End:
            closed = False
            def close(self): self.closed = True

        def joins(knock, said):
            made.append(End())
            self.assertEqual(knock(50123, 'cd' * 16, ('192.168.1.70', 51000))['port'], 40001)
            return made[-1], object(), ''
        played = t.guest_settings(self.SETTINGS, worlds, joins=joins)
        self.assertEqual(played, dict(self.SETTINGS, via_tunnel='127.0.0.1'))
        self.assertEqual(worlds.knocks, [('http://d', 'a' * 16, 50123, 'cd' * 16)])
        t.guest_settings(self.SETTINGS, worlds, joins=joins)
        self.assertTrue(made[0].closed, 'another PLAY ends the tunnel before')
        t.close_guest()
        self.assertTrue(made[1].closed)

    def test_no_tunnel_says_why(self):
        with self.assertRaises(RuntimeError) as failed:
            t.guest_settings(self.SETTINGS, self.Worlds(), joins=lambda knock, said: (None, None, t.JOIN_FAILED['strict']))
        self.assertIn('strict NAT', str(failed.exception))
        with self.assertRaises(RuntimeError) as failed:
            t.guest_settings(self.SETTINGS, self.Worlds(), joins=lambda knock, said: (None, None, '[Errno 98] Address already in use'))
        self.assertEqual(str(failed.exception), t.PORTS_TAKEN)

    def test_the_game_goes_to_this_pcs_end_and_keeps_the_hosts_id_and_key(self):
        import tempfile
        import bbport_coop as c
        with tempfile.TemporaryDirectory() as folder:
            settings = dict(c.DEFAULTS, **self.SETTINGS, via_tunnel='127.0.0.1', game='x', prepared='p',
                            account='Hunter01', password='s' * 16)
            with unittest.mock.patch.object(c, 'needs_prepare', return_value=False), \
                    unittest.mock.patch.object(c, 'copy_events'), \
                    unittest.mock.patch.object(c, 'resolve_host', side_effect=AssertionError('not asked')):
                played, _root, _note = c.launch_settings(folder, settings)
            self.assertEqual((played['host_ip'], played['server']), ('127.0.0.1', '8.8.4.4'))
            self.assertIn('http://127.0.0.1:20443', (Path(folder) / 'user' / 'host_overrides.custom.json').read_text())

    def test_a_listed_host_opens_its_tunnel_and_line_and_ends_them(self):
        stun = [StunStandIn(), StunStandIn()]
        for one in stun:
            self.addCleanup(one.sock.close)
        old, t.STUN_SERVERS = t.STUN_SERVERS, tuple(one.address for one in stun)
        self.addCleanup(setattr, t, 'STUN_SERVERS', old)
        on = {'still': True}
        made = {}

        class Announcer:
            def __init__(self): self.once_calls = 0
            def alive(self): return on['still']
            def once(self): self.once_calls += 1

        class Line:
            def __init__(self, url, world, token, still, knocked, said=None): made.update(line=self, args=(url, world, token), knocked=knocked); self.stopped = False
            def start(self): return self
            def stop(self): self.stopped = True

        class Worlds:
            HostLine = Line
            @staticmethod
            def directory_url(settings): return 'http://d'
            @staticmethod
            def list_world(settings, release, still, said, save, tunnel=None):
                settings.update(world_id='a' * 16, world_token='1' * 32)
                made['tunnel'] = tunnel
                return Announcer()
        settings = {'tunnel': '1'}
        announcer, host = t.host_listing(settings, Worlds, '1.5.0', lambda: on['still'])
        self.assertEqual(made['tunnel'](), host.endpoint.port)
        self.assertEqual(made['args'], ('http://d', 'a' * 16, '1' * 32))
        self.assertEqual(made['knocked'], host.knocked)
        on['still'] = False
        deadline = time.time() + 4
        while not made['line'].stopped and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(made['line'].stopped)
        self.assertFalse(host.endpoint.running)
        _announcer, none = t.host_listing({'tunnel': '0'}, Worlds, '1.5.0', lambda: False)
        self.assertIsNone(none)
        self.assertIsNone(made['tunnel'])


class SwitchboardTests(unittest.TestCase):
    """The game talks to one address for good; the switchboard sends it on to the world chosen."""

    def board(self):
        ports = (free_port(socket.SOCK_DGRAM), (free_port(), free_port()))
        board = t.Switchboard(ports=ports)
        self.addCleanup(board.close)
        game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        game.settimeout(3)
        self.addCleanup(game.close)
        return board, ports, game

    @staticmethod
    def ask(port, text):
        with socket.create_connection(('127.0.0.1', port), timeout=10) as game:
            answer = b''
            try:
                game.sendall(text)
                while True:
                    chunk = game.recv(4096)
                    if not chunk:
                        return answer
                    answer += chunk
            except OSError:
                return answer

    def test_nowhere_chosen_nothing_goes_anywhere(self):
        board, ports, game = self.board()
        game.sendto(b'hello', ('127.0.0.1', ports[0]))
        game.settimeout(0.4)
        with self.assertRaises(OSError):
            game.recvfrom(100)
        self.assertEqual(self.ask(ports[1][1], b'GET /'), b'')
        self.assertEqual(board.chosen(), '')

    def test_a_server_at_an_address(self):
        rig = Rig(self)
        board, ports, game = self.board()
        board.choose(('address', '127.0.0.1', rig.ports))
        self.assertEqual(board.chosen(), '127.0.0.1')
        game.sendto(b'hello', ('127.0.0.1', ports[0]))
        self.assertEqual(game.recvfrom(100)[0], b'echo:hello')
        self.assertEqual(self.ask(ports[1][1], b'GET /a'), b'HTTP/1.0 200 OK\r\n\r\nyou said GET /a')
        data = os.urandom(200_000)
        with socket.create_connection(('127.0.0.1', ports[1][0]), timeout=10) as echo:
            threading.Thread(target=echo.sendall, args=(data,), daemon=True).start()
            got = b''
            while len(got) < len(data):
                got += echo.recv(65536)
        self.assertEqual(got, data)

    def test_a_tunnel_and_then_another_world(self):
        """Through a tunnel to one host, then to a server at an address: the same game socket, the same
        ports; the connection open to the first world ends when the second is chosen."""
        first, second = Rig(self), Rig(self)
        board, ports, game = self.board()
        guest = t.Endpoint('guest', bind=('127.0.0.1', 0))
        first.ends.append(guest)
        token = t.new_token()
        first.host.expect(token, [('127.0.0.1', guest.port)])
        peer = guest.connect(token, [('127.0.0.1', first.host.port)], wait=5)
        self.assertIsNotNone(peer)
        board.choose(('tunnel', peer, first.ports))
        self.assertEqual(board.chosen(), 'tunnel')
        game.sendto(b'one', ('127.0.0.1', ports[0]))
        self.assertEqual(game.recvfrom(100)[0], b'echo:one')
        self.assertEqual(self.ask(ports[1][1], b'GET /t'), b'HTTP/1.0 200 OK\r\n\r\nyou said GET /t')
        held = socket.create_connection(('127.0.0.1', ports[1][0]), timeout=5)
        self.addCleanup(held.close)
        held.sendall(b'ping')
        self.assertEqual(held.recv(10), b'ping')
        board.choose(('address', '127.0.0.1', second.ports))
        held.settimeout(5)
        try:
            self.assertEqual(held.recv(10), b'', 'the connection to the first world ended')
        except ConnectionError:
            pass
        game.sendto(b'two', ('127.0.0.1', ports[0]))
        self.assertEqual(game.recvfrom(100)[0], b'echo:two')
        self.assertEqual(len(second.link_senders), 1)
        self.assertEqual(self.ask(ports[1][1], b'GET /s'), b'HTTP/1.0 200 OK\r\n\r\nyou said GET /s')
        self.assertTrue(peer.alive, "the tunnel itself is not the switchboard's to end")
        self.assertIsNone(peer.link)
        # and back through the tunnel
        board.choose(('tunnel', peer, first.ports))
        game.sendto(b'three', ('127.0.0.1', ports[0]))
        self.assertEqual(game.recvfrom(100)[0], b'echo:three')

    def test_a_server_that_is_not_up_yet_answers_once_it_is(self):
        board, ports, game = self.board()
        late = free_port(socket.SOCK_DGRAM)
        board.choose(('address', '127.0.0.1', (late, (free_port(), free_port()))))
        game.sendto(b'early', ('127.0.0.1', ports[0]))
        time.sleep(0.3)
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(('127.0.0.1', late))
        server.settimeout(3)
        self.addCleanup(server.close)
        game.sendto(b'again', ('127.0.0.1', ports[0]))
        data, sender = server.recvfrom(100)
        self.assertEqual(data, b'again')
        server.sendto(b'welcome', sender)
        self.assertEqual(game.recvfrom(100)[0], b'welcome')

if __name__ == '__main__':
    unittest.main()
