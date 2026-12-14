# SPDX-License-Identifier: GPL-2.0-or-later
"""1.5.0.5.4: the host's line to the worlds directory (a WebSocket by hand) and the knock, against a small
stand-in directory here; and, where the Cloudflare runtime is installed (BB_WRANGLER_DIR), against the
real Worker of tools/worlds-worker."""
import base64
import hashlib
import json
import socket
import struct
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'launcher'))
import bbport_worlds as w  # noqa: E402


class StandIn:
    """Accepts host lines as the Worker does: a wrong token is refused 403, 'ping' is answered 'pong'."""

    def __init__(self, token):
        self.token = token
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(4)
        self.url = 'http://127.0.0.1:%d' % self.listener.getsockname()[1]
        self.lines, self.pings, self.requests = [], 0, []
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                sock, _a = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self.one, args=(sock,), daemon=True).start()

    def one(self, sock):
        head = b''
        while b'\r\n\r\n' not in head:
            head += sock.recv(1024)
        lines = head.decode('latin-1').split('\r\n')
        self.requests.append(lines[0])
        headers = {k.lower(): v for k, v in (line.split(': ', 1) for line in lines[1:] if ': ' in line)}
        if headers.get('x-world-token') != self.token:
            sock.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
            sock.close()
            return
        accept = base64.b64encode(hashlib.sha1(
            (headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        sock.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                      f'Sec-WebSocket-Accept: {accept}\r\n\r\n').encode())
        self.lines.append(sock)
        try:
            while True:
                first = sock.recv(2)
                if len(first) < 2:
                    return
                size = first[1] & 0x7F
                mask = sock.recv(4)
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(sock.recv(size)))
                if data == b'ping':
                    self.pings += 1
                    self.say(sock, 'pong')
        except OSError:
            pass

    @staticmethod
    def say(sock, text, opcode=1):
        data = text.encode() if isinstance(text, str) else text
        head = bytes([0x80 | opcode]) + (bytes([len(data)]) if len(data) < 126 else b'\x7e' + struct.pack('!H', len(data)))
        sock.sendall(head + data)

    def close(self):
        self.listener.close()
        for sock in self.lines:
            sock.close()


def until(what, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if what():
            return True
        time.sleep(0.02)
    return False


KNOCK = {'address': '9.9.9.9', 'port': 50123, 'key': 'cd' * 16}


class LineTests(unittest.TestCase):
    def setUp(self):
        self.directory = StandIn('1' * 32)
        self.addCleanup(self.directory.close)
        self.got, self.said = [], []

    def line(self, token='1' * 32, **options):
        line = w.HostLine(self.directory.url, 'a' * 16, token, lambda: True, self.got.append, self.said.append,
                          retry=(0.1,), **options).start()
        self.addCleanup(line.stop)
        return line

    def test_a_knock_comes_down_the_line(self):
        line = self.line()
        self.assertTrue(until(lambda: line.open and self.directory.lines))
        self.assertIn('/host?id=' + 'a' * 16, self.directory.requests[0])
        StandIn.say(self.directory.lines[0], json.dumps({'knock': KNOCK}))
        StandIn.say(self.directory.lines[0], json.dumps({'knock': dict(KNOCK, port=50124), 'more': 1}) + ' ' * 200)
        self.assertTrue(until(lambda: len(self.got) == 2))
        self.assertEqual(self.got, [KNOCK, dict(KNOCK, port=50124)])
        home = dict(KNOCK, lan='192.168.1.70', lan_port=51000)
        StandIn.say(self.directory.lines[0], json.dumps({'knock': home}))
        StandIn.say(self.directory.lines[0], json.dumps({'knock': dict(KNOCK, lan='nonsense', lan_port=51000)}))
        self.assertTrue(until(lambda: len(self.got) == 4))
        self.assertEqual(self.got[2:], [home, KNOCK])

    def test_what_is_not_a_knock_is_dropped_and_the_line_stays(self):
        line = self.line()
        self.assertTrue(until(lambda: line.open and self.directory.lines))
        for text in ('nonsense', '[]', json.dumps({'knock': dict(KNOCK, address='not.an.address')}),
                     json.dumps({'knock': dict(KNOCK, port=80)}), json.dumps({'knock': dict(KNOCK, key='zz')}),
                     json.dumps({'knock': dict(KNOCK, address='999.1.1.1')})):
            StandIn.say(self.directory.lines[0], text)
        StandIn.say(self.directory.lines[0], b'\x01\x02', opcode=9)   # a protocol ping is answered, not read
        StandIn.say(self.directory.lines[0], json.dumps({'knock': KNOCK}))
        self.assertTrue(until(lambda: self.got == [KNOCK]))
        self.assertTrue(line.open)

    def test_the_line_pings_and_comes_back_after_a_cut(self):
        line = self.line(ping=0.2)
        self.assertTrue(until(lambda: self.directory.pings >= 2))
        self.directory.lines[0].close()
        self.assertTrue(until(lambda: len(self.directory.lines) == 2 and line.open))
        StandIn.say(self.directory.lines[1], json.dumps({'knock': KNOCK}))
        self.assertTrue(until(lambda: self.got == [KNOCK]))

    def test_another_token_is_refused_and_tried_again(self):
        line = self.line(token='2' * 32)
        self.assertTrue(until(lambda: len(self.directory.requests) >= 2))
        self.assertFalse(line.open)
        self.assertTrue(any('403' in text or 'Forbidden' in text for text in self.said))

    def test_stop_ends_it(self):
        line = self.line()
        self.assertTrue(until(lambda: line.open))
        line.stop()
        self.assertFalse(line.alive())

    def test_the_servers_own_count_is_read_and_announced(self):
        """1.5.0.5.4: the co-op server's /status says how many games it holds; a hosting launcher passes it on."""
        import http.server

        answers = {'body': b'{"ok":true,"service":"shadnet-webapi","players":3}'}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Length', str(len(answers['body'])))
                self.end_headers()
                self.wfile.write(answers['body'])
            def log_message(self, *a): pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        self.assertEqual(w.server_players(port), 3)
        for body in (b'{"ok":true,"service":"shadnet-webapi"}', b'{"players":"3"}', b'{"players":-1}', b'{"players":true}',
                     b'nonsense', b'[]'):
            answers['body'] = body
            self.assertIsNone(w.server_players(port), body)
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            dead = free.getsockname()[1]
        self.assertIsNone(w.server_players(dead, timeout=0.3))
        sent = []

        class Answer:
            def read(self, _n): return b'{"ok": true, "address": "8.8.4.4"}'
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(request, timeout=0):
            sent.append(json.loads(request.data))
            return Answer()
        count = {'now': 2}
        announcer = w.Announcer('http://d', 'a' * 16, '1' * 32, 'Wraith', '1.5.0', lambda: True, opener=opener,
                                players=lambda: count['now'])
        announcer.once()
        count['now'] = None
        announcer.once()
        self.assertEqual(sent[0]['players'], 2)
        self.assertNotIn('players', sent[1])
        self.assertEqual(w.clean({'id': 'a' * 16, 'name': 'Wraith', 'address': '8.8.4.4', 'players': 4})['players'], 4)
        self.assertNotIn('players', w.clean({'id': 'a' * 16, 'name': 'Wraith', 'address': '8.8.4.4', 'players': 400}))

    def test_a_changed_count_is_announced_soon(self):
        """A hunter who came or left is on the list within seconds, not at the next minute."""
        import time as clock
        sent = []

        class Answer:
            def read(self, n=-1): return json.dumps({'ok': True, 'address': '8.8.4.4'}).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(request, timeout=0):
            if request.data:
                sent.append(json.loads(request.data))
            return Answer()
        count = {'now': 0}
        old = w.COUNT_LOOK, w.COUNT_GAP
        w.COUNT_LOOK, w.COUNT_GAP = 0.1, 0.2
        try:
            announcer = w.Announcer('http://d', 'a' * 16, '1' * 32, 'Wraith', '1.5.0', lambda: True, opener=opener,
                                    players=lambda: count['now'], every=60)
            announcer.start()
            until = clock.time() + 5
            while not sent and clock.time() < until:
                clock.sleep(0.05)
            count['now'] = 1
            until = clock.time() + 8
            while not any(one.get('players') == 1 for one in sent) and clock.time() < until:
                clock.sleep(0.1)
            announcer.stop()
        finally:
            w.COUNT_LOOK, w.COUNT_GAP = old
        self.assertEqual(sent[0].get('players'), 0)
        self.assertTrue(any(one.get('players') == 1 for one in sent))

    def test_the_servers_log_counts_the_linked_games(self):
        """An official server has no count in /status; its log has a line a linked game every 10 s."""
        import tempfile
        import time as clock
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(w.log_players(folder))
            log = Path(folder) / 'user' / 'log'
            log.mkdir(parents=True)
            now = clock.mktime(clock.strptime('2026-12-14 10:07:20', '%Y-%m-%d %H:%M:%S'))
            (log / 'shadnet.txt').write_text(
                '2026-12-14 10:05:15.594   INFO  team lobby: 7037 (Wraiith) signed in\n'
                '2026-12-14 10:06:04.825   INFO  server link: gone01 (9.9.9.9:53419) in 0 frames/0 bytes, out 0 frames/0 bytes, 10 pings\n'
                '2026-12-14 10:07:04.984   INFO  server link: p713a5fbeabd0b5 (9.9.9.9:53419) in 0 frames/0 bytes, out 0 frames/0 bytes, 10 pings\n'
                '2026-12-14 10:07:05.100   INFO  server link: other02 (8.8.8.8:4000) in 12 frames/900 bytes, out 3 frames/80 bytes, 10 pings\n'
                '2026-12-14 10:07:14.985   INFO  server link: p713a5fbeabd0b5 (9.9.9.9:53419) in 0 frames/0 bytes, out 0 frames/0 bytes, 10 pings\n'
                '2026-12-14 10:07:15.000   INFO  server link: hello again from x9 (9.9.9.9:1), build bb-build 1\n'
                'not a line\n', encoding='utf-8')
            self.assertEqual(w.log_players(folder, now), 2)
            self.assertEqual(w.log_players(folder, now + 60), 0, 'nobody for a minute')

    def test_the_tunnel_port_rides_the_announcement_and_the_list(self):
        sent = []

        class Answer:
            def __init__(self, payload): self.payload = payload
            def read(self, _n): return json.dumps(self.payload).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(request, timeout=0):
            sent.append(json.loads(request.data) if request.data else None)
            if request.full_url.endswith('/worlds'):
                return Answer({'worlds': [{'id': 'a' * 16, 'name': 'Wraith', 'address': '8.8.4.4', 'release': '1.5.0',
                                           'age': 1, 'tunnel': 40001},
                                          {'id': 'b' * 16, 'name': 'Other', 'address': '8.8.4.5', 'age': 2, 'tunnel': 'x'}]})
            if request.full_url.endswith('/knock'):
                return Answer({'ok': True, 'address': '8.8.4.4', 'port': 40001})
            return Answer({'ok': True, 'address': '8.8.4.4'})
        w.announce('http://d', 'a' * 16, '1' * 32, 'Wraith', '1.5.0', opener, tunnel=40001)
        w.announce('http://d', 'a' * 16, '1' * 32, 'Wraith', '1.5.0', opener)
        self.assertEqual(sent[0]['tunnel'], 40001)
        self.assertNotIn('tunnel', sent[1])
        self.assertEqual([entry.get('tunnel', 0) for entry in w.worlds('http://d', opener)], [40001, 0])
        self.assertEqual(w.knock('http://d', 'a' * 16, 50123, 'cd' * 16, opener), {'ok': True, 'address': '8.8.4.4', 'port': 40001})
        self.assertEqual(sent[-1], {'id': 'a' * 16, 'port': 50123, 'key': 'cd' * 16})
        announcer = w.Announcer('http://d', 'a' * 16, '1' * 32, 'Wraith', '1.5.0', lambda: True, opener=opener,
                                tunnel=lambda: 40002)
        announcer.once()
        self.assertEqual(sent[-1]['tunnel'], 40002)


if __name__ == '__main__':
    unittest.main()
