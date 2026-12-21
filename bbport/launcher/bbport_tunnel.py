# SPDX-License-Identifier: GPL-2.0-or-later
"""The tunnel (1.5.0.5.4): a guest reaches a host whose router opens no ports.

A guest's game talks to the host's PC only, on three ports: the link (UDP 31314), the WebAPI (TCP 31315)
and the game's services (TCP 20443). Here both launchers open ONE UDP socket each, learn how it looks from
the internet (STUN), tell each other through the worlds directory, and send to each other at the same
moment: each router sees an answer to what it sent and lets it in (UDP hole punching). The guest's
launcher then listens on its own PC for the game's three ports and carries them over that one path; the
host's launcher hands them to the server on 127.0.0.1. Neither the game nor the server changes.

What travels (one byte says what, then the connection's number, four bytes):
  HELLO / HELLO_ACK   the punch: the 16-byte token both sides got through the directory
  DGRAM               one datagram of the link, as it is (the link encrypts itself)
  SEG                 a piece of one TCP connection: stream, number, kind (OPEN port / DATA / FIN), bytes
  ACK                 stream, the next piece expected
  ALIVE / BYE         every few seconds, and at the end
  PART                (1.5.0.5.6) a piece of a link datagram too large for one packet: its number, the
                      piece, how many pieces. The game sends its large packets alone, up to 16 KB; as one
                      UDP packet the internet cuts them up and many home routers drop the pieces (three
                      hunters, 2026-12-20: missing armor, half-joined worlds, and "not as much of a problem
                      through Tailscale", which cuts and joins packets itself). Only to a peer whose hello
                      said it knows PART: an older build is sent whole datagrams as before.
Types start at 0x81: a STUN answer starts with 0x01 and can never be taken for one of ours.

It cannot work through a router that gives every destination another outside port (symmetric NAT: many
phone hotspots, some carrier-grade NAT): nat_kind says so before anyone waits for a punch.

Standard library only.
"""
import os
import select
import socket
import struct
import threading
import time

LINK_PORT, WEBAPI_PORT, BACKEND_PORT = 31314, 31315, 20443
TCP_PORTS = (WEBAPI_PORT, BACKEND_PORT)
STUN_SERVERS = (('stun.cloudflare.com', 3478), ('stun.l.google.com', 19302), ('stun1.l.google.com', 19302))
STUN_COOKIE = 0x2112A442

HELLO, HELLO_ACK, DGRAM, SEG, ACK, ALIVE, BYE, PART = 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88
KNOWS_PARTS = 0x01      # after the token in a hello: what this build understands (older builds send nothing)
PART_S = 2.0            # a large datagram's pieces not all here after this long: forgotten
PARTS_KEPT = 64         # unfinished large datagrams kept per peer
OPEN, DATA, FIN = 1, 2, 3
TOKEN_BYTES = 16
PIECE = 1100            # bytes of a TCP connection per packet: under every usual path's size with our 12 in front
WINDOW = 64             # pieces sent and not yet acked, per stream
RESEND_S = 0.25
RESEND_MOST_S = 2.0
ALIVE_EVERY_S = 5.0
QUIET_S = 30.0          # nothing heard for this long: the peer is gone
PUNCH_EVERY_S = 0.2
# The first punches die on the way (a small TTL): they open this side's own router and never reach the
# other's. Some routers remember a packet they refused, and then give the answer another outside port
# than the one STUN saw (found 2026-12-13 on a home gateway: whichever side's punch arrived first spoiled
# the other's, so it worked only when the host happened to send first). After PUNCH_SOFT_S both routers
# are open and the punches travel the whole way.
PUNCH_SOFT_S = 1.5
PUNCH_TTL = 3
PUNCH_FOR_S = 12.0
REFRESH_S = 20.0        # the host asks STUN again this often: it keeps the router's opening and notices a change


def roomy(sock):
    """A bigger receive buffer: a burst of the game's packets is not dropped while Python is busy."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
    except OSError:
        pass
    return sock


def new_token():
    return os.urandom(TOKEN_BYTES)


def connection_of(token):
    """The four bytes every packet of a connection carries: the token's first."""
    return token[:4]


# --- STUN (RFC 5389): what this socket looks like from the internet ---------------------------------
def stun_request():
    transaction = os.urandom(12)
    return struct.pack('!HHI', 0x0001, 0, STUN_COOKIE) + transaction, transaction


def stun_answer(data, transaction=None):
    """(address, port) a STUN success says, None for anything else. With a transaction, only its answer."""
    if len(data) < 20:
        return None
    kind, length, cookie = struct.unpack('!HHI', data[:8])
    if kind != 0x0101 or cookie != STUN_COOKIE or (transaction is not None and data[8:20] != transaction):
        return None
    body, at, plain = data[20:20 + length], 0, None
    while at + 4 <= len(body):
        attribute, size = struct.unpack('!HH', body[at:at + 4])
        value = body[at + 4:at + 4 + size]
        if attribute in (0x0020, 0x0001) and len(value) >= 8 and value[1] == 0x01:
            port, raw = struct.unpack('!H4s', value[2:8])
            if attribute == 0x0020:  # XOR-MAPPED-ADDRESS
                port ^= STUN_COOKIE >> 16
                raw = bytes(a ^ b for a, b in zip(raw, struct.pack('!I', STUN_COOKIE)))
                return socket.inet_ntoa(raw), port
            plain = (socket.inet_ntoa(raw), port)
        at += 4 + size + (-size % 4)
    return plain


def is_stun(data):
    return len(data) >= 20 and data[0] < 0x80 and data[4:8] == struct.pack('!I', STUN_COOKIE)


def nat_kind(answers):
    """What the answers of two or more STUN servers say about the router: 'open' (the same outside address
    and port for every destination: a punch can work), 'strict' (another port per destination: it cannot),
    'unknown' (fewer than two answered)."""
    answers = [a for a in answers if a]
    if len(answers) < 2:
        return 'unknown'
    return 'open' if len(set(answers)) == 1 else 'strict'


# --- one TCP connection, carried in numbered pieces ---------------------------------------------------
class Stream:
    """One direction pair of a TCP connection over the tunnel. `out` is what this side sent and the other
    has not acked; `held` is what arrived ahead of its turn."""

    def __init__(self, peer, number, sock):
        self.peer, self.number, self.sock = peer, number, sock
        self.next_out = 0           # the next piece's number
        self.out = {}               # number -> [packet, last sent, times sent]
        self.next_in = 0
        self.held = {}
        self.room = threading.Condition()
        self.closed = False         # this side's local socket is over
        self.fin_in = False
        self.fin_out = False

    # -- this side's bytes going out --
    def send_piece(self, kind, payload=b''):
        with self.room:
            while len(self.out) >= WINDOW and not self.closed and self.peer.alive and self.peer.endpoint.running:
                self.room.wait(0.5)
            if (self.closed and kind == DATA) or not self.peer.alive:
                return False
            number = self.next_out
            self.next_out += 1
            packet = self.peer.head(SEG) + struct.pack('!HIB', self.number, number, kind) + payload
            self.out[number] = [packet, time.monotonic(), 1]
        self.peer.send(packet)
        return True

    def acked(self, upto):
        with self.room:
            for number in [n for n in self.out if n < upto]:
                del self.out[number]
            self.room.notify_all()

    def resend(self, now):
        with self.room:
            due = sorted(n for n, (_p, at, times) in self.out.items()
                         if now - at >= min(RESEND_S * (2 ** (times - 1)), RESEND_MOST_S))[:8]
            packets = []
            for number in due:
                entry = self.out[number]
                entry[1], entry[2] = now, entry[2] + 1
                packets.append(entry[0])
        for packet in packets:
            self.peer.send(packet)

    def pump(self):
        """This side's local socket -> pieces, until it ends (its own thread)."""
        try:
            while True:
                data = self.sock.recv(PIECE)
                if not data or not self.send_piece(DATA, data):
                    break
        except OSError:
            pass
        if not self.fin_out:
            self.fin_out = True
            self.send_piece(FIN)
        self.done()

    # -- the other side's bytes coming in --
    def arrived(self, number, kind, payload):
        if number >= self.next_in and len(self.held) < 4 * WINDOW:
            self.held.setdefault(number, (kind, payload))
        while self.next_in in self.held:
            kind, payload = self.held.pop(self.next_in)
            self.next_in += 1
            if kind == DATA and not self.closed:
                try:
                    self.sock.sendall(payload)
                except OSError:
                    self.close_local()
            elif kind == FIN:
                self.fin_in = True
                try:
                    self.sock.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
        self.peer.send(self.peer.head(ACK) + struct.pack('!HI', self.number, self.next_in))
        self.done()

    def close_local(self):
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass
        with self.room:
            self.room.notify_all()

    def done(self):
        """Both directions are over and acked: the stream goes."""
        if self.fin_in and self.fin_out and not self.out:
            self.close_local()
            self.peer.streams.pop(self.number, None)


class Peer:
    """The other end of one punched path, with what it carries."""

    def __init__(self, endpoint, token, address=None):
        self.endpoint, self.token, self.address = endpoint, token, address
        self.connection = connection_of(token)
        self.alive = True
        self.joined = threading.Event()     # a HELLO or its ack arrived: the path is open
        self.heard = time.monotonic()
        self.said = 0.0
        self.streams = {}
        self.next_stream = 1 if endpoint.role == 'guest' else 2  # each side numbers its own, odd and even
        self.link = None                    # host: the UDP socket this guest's link datagrams leave from
        self.link_from = None               # guest: the game's own address, to answer it
        self.parts_ok = False               # its hello said it knows PART
        self.part_number = 0
        self.parts = {}                     # number -> [first heard, pieces by index, how many]
        self.parts_lock = threading.Lock()

    def head(self, kind):
        return bytes([kind]) + self.connection

    def send(self, packet):
        if self.address and self.alive:
            self.said = time.monotonic()
            self.endpoint.send(packet, self.address)

    def send_link(self, data):
        """One datagram of the link: whole when it fits one packet or the peer is an older build, else in
        pieces. An empty one is nothing of the link's (a socket being closed reads as one): not carried."""
        if not data:
            return
        if len(data) <= PIECE or not self.parts_ok:
            self.send(self.head(DGRAM) + data)
            return
        self.part_number = (self.part_number + 1) & 0xFFFF
        pieces = [data[at:at + PIECE] for at in range(0, len(data), PIECE)]
        for index, piece in enumerate(pieces):
            self.send(self.head(PART) + struct.pack('!HBB', self.part_number, index, len(pieces)) + piece)

    def part_in(self, body):
        """A piece of a large link datagram: the whole datagram once every piece is here, else None."""
        if len(body) < 4:
            return None
        number, index, count = struct.unpack('!HBB', body[:4])
        if not count or index >= count:
            return None
        now = time.monotonic()
        with self.parts_lock:
            for old in [key for key, kept in self.parts.items() if now - kept[0] > PART_S]:
                del self.parts[old]
            kept = self.parts.get(number)
            if kept is None or kept[2] != count:
                if len(self.parts) >= PARTS_KEPT:
                    del self.parts[min(self.parts, key=lambda key: self.parts[key][0])]
                kept = self.parts[number] = [now, {}, count]
            kept[1][index] = body[4:]
            if len(kept[1]) < count:
                return None
            del self.parts[number]
        return b''.join(kept[1][at] for at in range(count))

    def open_stream(self, sock, port=None):
        number = self.next_stream
        self.next_stream += 2
        stream = self.streams[number] = Stream(self, number, sock)
        if port is not None:
            stream.send_piece(OPEN, struct.pack('!H', port))
        threading.Thread(target=stream.pump, daemon=True).start()
        return stream

    def close(self, say=True):
        if not self.alive:
            return
        if say and self.address:
            self.endpoint.send(self.head(BYE), self.address)
        self.alive = False
        for stream in list(self.streams.values()):
            stream.close_local()
        self.streams.clear()
        if self.link is not None:
            try:
                self.link.close()
            except OSError:
                pass
        self.endpoint.peers.pop(self.connection, None)


class Endpoint:
    """One side's UDP socket and everything on it. role 'host': guests knock (expect), and what they send
    goes to the server at `server` (127.0.0.1). role 'guest': connect to a host, then serve() the game's
    three ports on this PC."""

    def __init__(self, role, server='127.0.0.1', bind=('0.0.0.0', 0), ports=(LINK_PORT, TCP_PORTS), said=None,
                 asks=None):
        self.role, self.server = role, server
        self.link_port, self.tcp_ports = ports
        self.asks = tuple(asks or self.tcp_ports)   # guest: the host's port each of its TCP ports stands for
        self.said = said or (lambda text: None)
        self.sock = roomy(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        self.sock.bind(bind)
        self.port = self.sock.getsockname()[1]
        self.peers = {}                 # connection -> Peer
        self.stun_waits = {}            # transaction -> [Event, answer]
        self.listeners = []
        self.running = True
        self.drop = None                # tests: a function(packet) -> True to lose it on the way out
        self.lock = threading.Lock()
        self.wire = threading.Lock()    # one packet at a time: a soft punch changes the socket's TTL for its own send
        try:
            self.ttl = self.sock.getsockopt(socket.IPPROTO_IP, socket.IP_TTL) or 64
        except OSError:
            self.ttl = 64
        threading.Thread(target=self.receive, daemon=True).start()
        threading.Thread(target=self.tick, daemon=True).start()

    # -- the wire --
    def send(self, packet, address, ttl=0):
        if self.drop is not None and self.drop(packet):
            return
        try:
            with self.wire:
                if ttl:
                    self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
                try:
                    self.sock.sendto(packet, address)
                finally:
                    if ttl:
                        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, self.ttl)
        except OSError:
            pass

    def public_address(self, servers=STUN_SERVERS, timeout=1.5):
        """What every STUN server that answered says this socket looks like: [(address, port) or None]."""
        waits = []
        for server in servers:
            request, transaction = stun_request()
            wait = self.stun_waits[transaction] = [threading.Event(), None]
            waits.append((transaction, wait))
            try:
                self.sock.sendto(request, (socket.gethostbyname(server[0]), server[1]))
            except OSError:
                wait[0].set()
        deadline = time.monotonic() + timeout
        answers = []
        for transaction, wait in waits:
            wait[0].wait(max(0.0, deadline - time.monotonic()))
            answers.append(wait[1])
            self.stun_waits.pop(transaction, None)
        return answers

    def receive(self):
        while self.running:
            try:
                ready, _w, _x = select.select([self.sock], [], [], 0.5)
                if not ready:
                    continue
                data, sender = self.sock.recvfrom(65535)
            except (OSError, ValueError):
                if not self.running:
                    return
                continue
            try:
                self.handle(data, sender)
            except Exception:  # noqa: BLE001 - one broken packet never ends the tunnel
                pass

    def handle(self, data, sender):
        if is_stun(data):
            wait = self.stun_waits.get(data[8:20])
            if wait is not None:
                wait[1] = stun_answer(data)
                wait[0].set()
            return
        if len(data) < 5 or data[0] < HELLO:
            return
        kind, peer = data[0], self.peers.get(data[1:5])
        if peer is None or not peer.alive:
            return
        body = data[5:]
        if kind in (HELLO, HELLO_ACK):
            if body[:TOKEN_BYTES] != peer.token:
                return
            peer.address = sender     # the address the router really gave it: what the directory said may be stale
            peer.heard = time.monotonic()
            if len(body) > TOKEN_BYTES and body[TOKEN_BYTES] & KNOWS_PARTS:
                peer.parts_ok = True
            if kind == HELLO:
                self.send(peer.head(HELLO_ACK) + peer.token + bytes([KNOWS_PARTS]), sender)
            if not peer.joined.is_set():
                peer.joined.set()
                self.said(f'tunnel: joined with {sender[0]}')
            return
        if not peer.joined.is_set() or sender != peer.address:
            return
        peer.heard = time.monotonic()
        if kind == DGRAM:
            self.link_in(peer, body)
        elif kind == PART:
            whole = peer.part_in(body)
            if whole is not None:
                self.link_in(peer, whole)
        elif kind == SEG and len(body) >= 7:
            number, piece, what = struct.unpack('!HIB', body[:7])
            self.piece_in(peer, number, piece, what, body[7:])
        elif kind == ACK and len(body) >= 6:
            number, upto = struct.unpack('!HI', body[:6])
            stream = peer.streams.get(number)
            if stream is not None:
                stream.acked(upto)
                stream.done()
        elif kind == BYE:
            self.said('tunnel: the other side left')
            peer.close(say=False)

    def piece_in(self, peer, number, piece, what, payload):
        stream = peer.streams.get(number)
        if stream is None:
            if what != OPEN or piece != 0 or self.role != 'host' or len(payload) < 2:
                # a piece of a stream that is over: ack it so the sender stops
                self.send(peer.head(ACK) + struct.pack('!HI', number, piece + 1), peer.address)
                return
            port = struct.unpack('!H', payload[:2])[0]
            sock = None
            if port in self.tcp_ports:
                try:
                    sock = socket.create_connection((self.server, port), timeout=5)
                    sock.settimeout(None)
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    sock = None
            if sock is None:
                # Not one of the server's ports, or the server is not up: the game's connection ends.
                stream = peer.streams[number] = Stream(peer, number, socket.socket())
                stream.next_in, stream.closed, stream.fin_in, stream.fin_out = 1, True, True, True
                self.send(peer.head(ACK) + struct.pack('!HI', number, 1), peer.address)
                threading.Thread(target=stream.send_piece, args=(FIN,), daemon=True).start()
                return
            stream = peer.streams[number] = Stream(peer, number, sock)
            threading.Thread(target=stream.pump, daemon=True).start()
        stream.arrived(piece, what, payload)

    # -- the link's datagrams --
    def link_in(self, peer, body):
        if not body:
            return
        if self.role == 'host':
            if peer.link is None:
                peer.link = roomy(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                peer.link.connect((self.server, self.link_port))
                threading.Thread(target=self.link_back, args=(peer,), daemon=True).start()
            try:
                peer.link.send(body)
            except OSError:
                pass
        elif peer.link is not None and peer.link_from:
            try:
                peer.link.sendto(body, peer.link_from)
            except OSError:
                pass

    def link_back(self, peer):
        """Host: what the server sends this guest goes back through the tunnel."""
        while peer.alive and self.running:
            try:
                ready, _w, _x = select.select([peer.link], [], [], 0.5)
                if ready:
                    peer.send_link(peer.link.recv(65535))
            except (OSError, ValueError):
                if not peer.alive:
                    return
                time.sleep(0.05)  # the server is not up yet (ICMP refused): the game sends again

    # -- the punch --
    def expect(self, token, candidates=()):
        """Host: a guest with this token is coming from one of these addresses. Returns its Peer at once;
        peer.joined says when the path is open."""
        peer = self.peers[connection_of(token)] = Peer(self, token)
        threading.Thread(target=self.punch, args=(peer, list(candidates)), daemon=True).start()
        return peer

    def connect(self, token, candidates, wait=PUNCH_FOR_S):
        """Guest: punches towards the host's addresses. Returns the Peer once joined, None when not."""
        peer = self.peers[connection_of(token)] = Peer(self, token)
        threading.Thread(target=self.punch, args=(peer, list(candidates)), daemon=True).start()
        if peer.joined.wait(wait):
            return peer
        peer.close(say=False)
        return None

    def punch(self, peer, candidates, lasts=PUNCH_FOR_S):
        started = time.monotonic()
        deadline = started + lasts
        hello = peer.head(HELLO) + peer.token + bytes([KNOWS_PARTS])
        while self.running and peer.alive and not peer.joined.is_set() and time.monotonic() < deadline:
            soft = PUNCH_TTL if time.monotonic() - started < PUNCH_SOFT_S else 0
            for address in candidates:
                self.send(hello, tuple(address), soft)
            peer.joined.wait(PUNCH_EVERY_S)
        if not peer.joined.is_set() and self.role == 'host':
            peer.close(say=False)

    # -- guest: the game's three ports on this PC --
    def serve(self, peer, address='127.0.0.1'):
        """Listens on this PC for the game: the link's UDP port and the two TCP ports. Raises OSError when
        a port is taken (a server runs on this PC)."""
        link = roomy(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        link.bind((address, self.link_port))
        peer.link = link
        self.listeners.append(link)
        threading.Thread(target=self.link_out, args=(peer,), daemon=True).start()
        for port, asked in zip(self.tcp_ports, self.asks):
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((address, port))
            listener.listen(16)
            self.listeners.append(listener)
            threading.Thread(target=self.accept, args=(peer, listener, asked), daemon=True).start()

    def link_out(self, peer):
        while peer.alive and self.running:
            try:
                ready, _w, _x = select.select([peer.link], [], [], 0.5)
                if ready:
                    data, peer.link_from = peer.link.recvfrom(65535)
                    peer.send_link(data)
            except (OSError, ValueError):
                if not peer.alive or not self.running:
                    return

    def accept(self, peer, listener, port):
        while peer.alive and self.running:
            try:
                ready, _w, _x = select.select([listener], [], [], 0.5)
                if ready:
                    sock, _from = listener.accept()
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    peer.open_stream(sock, port)
            except (OSError, ValueError):
                return

    # -- time --
    def tick(self):
        while self.running:
            time.sleep(0.05)
            now = time.monotonic()
            for peer in list(self.peers.values()):
                if not peer.joined.is_set():
                    continue
                if now - peer.heard > QUIET_S:
                    self.said('tunnel: the other side went quiet')
                    peer.close(say=False)
                    continue
                if now - peer.said > ALIVE_EVERY_S:
                    peer.send(peer.head(ALIVE))
                for stream in list(peer.streams.values()):
                    stream.resend(now)

    def close(self):
        for peer in list(self.peers.values()):
            peer.close()
        self.running = False
        for listener in self.listeners:
            try:
                listener.close()
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass


# --- a host's and a guest's whole session (the directory's part is bbport_worlds) --------------------
class Host:
    """A hosting PC's tunnel while its world is listed: the socket, its outside port (asked again every
    REFRESH_S seconds, which also keeps the router's opening), and a punch towards every guest that
    knocks. `said(text)` hears what happens."""

    def __init__(self, said=None, servers=None, server='127.0.0.1'):
        self.said = said or (lambda text: None)
        self.servers = servers or STUN_SERVERS
        self.endpoint = Endpoint('host', server=server, said=self.said)
        self.public = None          # (address, port) as the internet sees the socket
        self.kind = 'unknown'
        self.changed = None         # called when the outside port changes (the announcement must follow)
        self._stop = threading.Event()
        self.look()
        threading.Thread(target=self._refresh, daemon=True).start()

    def look(self):
        answers = self.endpoint.public_address(self.servers)
        kind = nat_kind(answers)
        found = next((answer for answer in answers if answer), None)
        if found and (found != self.public or kind != self.kind):
            self.public, self.kind = found, kind
            self.said(f'tunnel: this PC looks like port {found[1]} from the internet ({kind})')
            if self.changed:
                self.changed()
        return self.public

    def port(self):
        """What the announcement says: the outside port, 0 while unknown or when a punch cannot work."""
        return self.public[1] if self.public and self.kind != 'strict' else 0

    def knocked(self, knock):
        """A guest's knock from the directory's line: punch towards it."""
        self.said(f"tunnel: a guest knocks from {knock['address']}")
        candidates = [(knock['address'], knock['port'])]
        if knock.get('lan'):   # behind the same router as this PC: over the home network
            candidates.append((knock['lan'], knock['lan_port']))
        self.endpoint.expect(bytes.fromhex(knock['key']), candidates)

    def guests(self):
        return sum(1 for peer in self.endpoint.peers.values() if peer.joined.is_set() and peer.alive)

    def _refresh(self):
        while not self._stop.wait(REFRESH_S):
            self.look()

    def close(self):
        self._stop.set()
        self.endpoint.close()


JOIN_FAILED = {
    'unknown': 'This PC could not learn its internet address (no STUN server answered).',
    'strict': "This PC's router gives every destination another port (a strict NAT, as many phone hotspots "
              'have): a tunnel cannot be opened from here. A VPN works.',
    'no_path': "The host and this PC could not reach each other through their routers. A VPN works.",
}


def home_address(port):
    """(this PC's address on its home network, port), None when it has none: what a host behind the same
    router punches towards."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(('192.0.2.1', 9))     # nothing is sent: it only asks which adapter leads out
            address = probe.getsockname()[0]
    except OSError:
        return None
    first, second = (int(part) for part in address.split('.')[:2])
    home = first == 10 or (first == 172 and 16 <= second <= 31) or (first == 192 and second == 168)
    return (address, port) if home else None


def join(knock, said=None, servers=None, address='127.0.0.1', ports=(LINK_PORT, TCP_PORTS), serve=True):
    """A guest's tunnel to a listed host. `knock(port, key, lan)` asks the directory (bbport_worlds.knock with
    the world filled in) and returns its answer. Returns (endpoint, peer, '') once the game's three ports
    are served on this PC, or (None, None, why)."""
    said = said or (lambda text: None)
    endpoint = Endpoint('guest', said=said, ports=ports, asks=TCP_PORTS)
    try:
        answers = endpoint.public_address(servers or STUN_SERVERS)
        kind = nat_kind(answers)
        found = next((answer for answer in answers if answer), None)
        if not found:
            raise ValueError(JOIN_FAILED['unknown'])
        if kind == 'strict':
            raise ValueError(JOIN_FAILED['strict'])
        token = new_token()
        answer = knock(found[1], token.hex(), home_address(endpoint.port))
        if not answer.get('ok'):
            raise ValueError(str(answer.get('error') or 'the directory refused the knock')[:200])
        said(f"tunnel: knocked; punching towards {answer['address']}")
        peer = endpoint.connect(token, [(answer['address'], answer['port'])])
        if peer is None:
            raise ValueError(JOIN_FAILED['no_path'])
        if serve:   # not for the switchboard: it has the game's ports itself
            endpoint.serve(peer, address)
        return endpoint, peer, ''
    except (OSError, ValueError) as error:
        endpoint.close()
        return None, None, str(error)


# --- what the launcher calls ---------------------------------------------------------------------------
PORTS_TAKEN = ('The tunnel needs the co-op ports on this PC, and something uses them: stop the co-op server '
               'on this PC (Co-op setup > Stop server), then press PLAY again.')
NO_TUNNEL = "Could not open a tunnel to this host's world. {}"
_guest = {'endpoint': None}


def close_guest():
    """This process's guest tunnel ends (the game closed, or another PLAY starts)."""
    endpoint, _guest['endpoint'] = _guest['endpoint'], None
    if endpoint is not None:
        endpoint.close()


def wants_tunnel(settings):
    """Whether these co-op settings join a listed world the worlds window chose: its address is still the
    host typed in, and the server is not the public one."""
    return bool(settings.get('via_world')) and settings.get('server_type') != 'global' \
        and settings.get('host_ip') == settings.get('via_address')


def guest_settings(settings, worlds, said=None, reachable=None, joins=None):
    """PLAY, off the window's thread: the settings the game starts with. A world joined from the list whose
    host does not answer directly is reached through its tunnel: 'via_tunnel' then names this PC's end.
    Raises RuntimeError with words for the player when no tunnel opens."""
    close_guest()
    if not wants_tunnel(settings):
        return settings
    if (reachable or worlds.reachable)(settings['host_ip'], WEBAPI_PORT):
        return settings     # the host's router lets this PC in: no tunnel is needed
    url = worlds.directory_url(settings)
    if not url:
        raise RuntimeError(NO_TUNNEL.format('No worlds list is set up.'))

    def knock(port, key, lan=None):
        return worlds.knock(url, settings['via_world'], port, key, lan=lan)
    endpoint, _peer, why = (joins or join)(knock, said)
    if endpoint is None:
        raise RuntimeError(PORTS_TAKEN if 'ddress already in use' in why or '10048' in why
                           else NO_TUNNEL.format(why))
    _guest['endpoint'] = endpoint
    return dict(settings, via_tunnel='127.0.0.1')


def host_listing(settings, worlds, release, still, said=None, save=None, tunnel_said=None, players=None):
    """A hosting PC: lists its world (worlds.list_world) and, unless 'tunnel' is '0', opens its tunnel and
    its line to the directory so guests can knock. Everything ends by itself once `still()` is false.
    Returns (the Announcer, the Host or None)."""
    host = None
    if settings.get('tunnel', '1') != '0':
        try:
            host = Host(tunnel_said)
        except OSError:
            host = None
    more = {'players': players} if players else {}   # how many hunters: the board keeper's count
    announcer = worlds.list_world(settings, release, still, said, save, tunnel=host.port if host else None, **more)
    if host is None:
        return announcer, None
    host.changed = announcer.once
    line = worlds.HostLine(worlds.directory_url(settings), settings['world_id'], settings['world_token'],
                           still, host.knocked, tunnel_said).start()

    def watch():
        while still() and announcer.alive():
            time.sleep(1.0)
        line.stop()
        host.close()
    threading.Thread(target=watch, daemon=True).start()
    return announcer, host


# --- the switchboard (1.5.0.5.4): the game always talks to this PC, the launcher sends it on ---------
# The in-game worlds screen picks a world while the game runs. The game cannot be given another
# server's address then, so it is given one address for good: this PC's switchboard, three ports of
# its own (BOARD_PORTS). The switchboard sends the game's traffic on to the world chosen: a server
# at an address (this PC's own, a VPN's, a host whose router lets us in) or a tunnel's Peer. Choosing
# another world drops what is open; to the game its server went away and came back, which it already
# lives through (the link says hello again).
BOARD_PORTS = (41314, (41315, 41443))     # the link's UDP port, then the WebAPI's and the services' TCP ports
BOARD_QUIET_S = 0.5


class Switchboard:
    def __init__(self, address='127.0.0.1', ports=BOARD_PORTS, said=None):
        self.address, (self.link_port, self.tcp_ports) = address, ports
        self.said = said or (lambda text: None)
        self.lock = threading.Lock()
        self.route = None           # ('address', host[, (link port, (tcp ports))]) | ('tunnel', Peer) | None
        self.generation = 0         # goes up at every choice: what was opened before is over
        self.game = None            # where the game's link datagrams come from
        self.relay = None           # route 'address': the UDP socket towards the server
        self.open = []              # the TCP sockets of this route, both ends
        self.running = True
        self.link = roomy(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        self.link.bind((address, self.link_port))
        self.listeners = []
        for index, port in enumerate(self.tcp_ports):
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((address, port))
            listener.listen(16)
            self.listeners.append(listener)
            threading.Thread(target=self._accept, args=(listener, index), daemon=True).start()
        threading.Thread(target=self._from_game, daemon=True).start()

    # -- choosing --
    def choose(self, route):
        """Sends the game on to `route` from now: ('address', '100.64.1.2'), ('tunnel', peer) or None.
        What was open towards the route before is closed."""
        with self.lock:
            self.generation += 1
            old_relay, self.relay = self.relay, None
            old_open, self.open = self.open, []
            old = self.route
            self.route = route
            if route and route[0] == 'tunnel':
                peer = route[1]
                peer.link, peer.link_from = self.link, self.game   # the tunnel answers the game through us
            elif route and route[0] == 'address':
                self.relay = roomy(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                self.relay.connect((route[1], self._ports(route)[0]))
                threading.Thread(target=self._to_game, args=(self.relay, self.generation), daemon=True).start()
        if old and old[0] == 'tunnel' and (not route or route[1] is not old[1]):
            old[1].link = None      # ours, not the tunnel's to close
        for sock in old_open + ([old_relay] if old_relay else []):
            try:
                sock.shutdown(socket.SHUT_RDWR)   # wakes a thread waiting on it; close alone does not
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self.said('switchboard: ' + ('nowhere' if not route else 'a tunnel' if route[0] == 'tunnel' else route[1]))

    @staticmethod
    def _ports(route):
        """The server's ports behind a route: the usual ones unless the route names its own (tests)."""
        return route[2] if len(route) > 2 else (LINK_PORT, TCP_PORTS)

    def chosen(self):
        route = self.route
        return '' if not route else 'tunnel' if route[0] == 'tunnel' else route[1]

    # -- the link --
    def _from_game(self):
        while self.running:
            try:
                ready, _w, _x = select.select([self.link], [], [], BOARD_QUIET_S)
                if not ready:
                    continue
                data, sender = self.link.recvfrom(65535)
            except (OSError, ValueError):
                if not self.running:
                    return
                continue
            route, relay = self.route, self.relay
            self.game = sender
            if not route:
                continue
            if route[0] == 'tunnel':
                peer = route[1]
                peer.link_from = sender
                if peer.alive:
                    peer.send_link(data)
            elif relay is not None:
                try:
                    relay.send(data)
                except OSError:
                    pass    # the server is not up (yet): the game says hello again

    def _to_game(self, relay, generation):
        while self.running and generation == self.generation:
            try:
                ready, _w, _x = select.select([relay], [], [], BOARD_QUIET_S)
                if ready:
                    data = relay.recv(65535)
                    # A relay being closed for the next world reads as an empty datagram: not the game's.
                    if data and self.game and generation == self.generation:
                        self.link.sendto(data, self.game)
            except (OSError, ValueError):
                if generation != self.generation or not self.running:
                    return
                time.sleep(0.05)

    # -- the two TCP ports --
    def _accept(self, listener, index):
        while self.running:
            try:
                ready, _w, _x = select.select([listener], [], [], BOARD_QUIET_S)
                if not ready:
                    continue
                sock, _from = listener.accept()
            except (OSError, ValueError):
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self.lock:
                route, generation = self.route, self.generation
                if route:
                    self.open.append(sock)
            if not route:
                sock.close()
            elif route[0] == 'tunnel':
                if route[1].alive:
                    route[1].open_stream(sock, self._ports(route)[1][index])
                else:
                    sock.close()
            else:
                threading.Thread(target=self._carry, args=(sock, route[1], self._ports(route)[1][index], generation),
                                 daemon=True).start()

    def _carry(self, sock, host, port, generation):
        """One of the game's TCP connections to a server at an address, both ways until either ends."""
        try:
            far = socket.create_connection((host, port), timeout=5)
            far.settimeout(None)
            far.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            sock.close()
            return
        with self.lock:
            if generation != self.generation:
                far.close()
                sock.close()
                return
            self.open.append(far)

        def pump(source, sink):
            try:
                while True:
                    data = source.recv(65536)
                    if not data:
                        break
                    sink.sendall(data)
            except OSError:
                pass
            try:
                sink.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        back = threading.Thread(target=pump, args=(far, sock), daemon=True)
        back.start()
        pump(sock, far)
        back.join(30)
        for end in (sock, far):
            try:
                end.close()
            except OSError:
                pass
        with self.lock:
            self.open = [s for s in self.open if s is not sock and s is not far]

    def close(self):
        self.running = False
        self.choose(None)
        for sock in self.listeners + [self.link]:
            try:
                sock.close()
            except OSError:
                pass
