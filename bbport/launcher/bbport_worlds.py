"""1.5.0.5.3: the worlds directory, a list of worlds that are open now.

Each host still runs its own co-op server (1.5.0.5.2). What is shared is only a small list, kept by
a directory service (tools/worlds_directory.py, or the Cloudflare Worker in tools/worlds-worker/):
a hosting launcher that chose to list its world announces it once a minute, and every launcher can
read the list and join one. The directory keeps no accounts and carries no game traffic; an entry
that stops announcing is gone after EXPIRES seconds.

What an entry is: an id this install made up, the host's name (the co-op account's, letters and
digits), the co-op release and the address. The ADDRESS IS NOT SENT: the directory takes it from the
connection that announced, so nobody can list somebody else's address, and a host learns its own
internet address from the answer. Listing therefore shows the host's internet address to everyone
who reads the list: it is the host's choice, off by default ('list_world' in coop.json).

The community's directory is built in (DEFAULT_DIRECTORY); coop.json 'directory' names another,
'none' turns the list off.
"""
import base64
from pathlib import Path
import http.client
import json
import os
import re
import secrets
import socket
import struct
import threading
import time
import urllib.parse
import urllib.error
import urllib.request

ANNOUNCE_EVERY = 60      # seconds between a listed host's announcements
COUNT_LOOK = 3           # seconds between looks at the hunter count while waiting
COUNT_GAP = 5            # the soonest a changed count is announced after the last announcement
EXPIRES = 150            # the directory drops an entry this long after its last one
TIMEOUT = 6.0
PROBE_TIMEOUT = 1.5
NAME = re.compile(r'[A-Za-z0-9_-]{3,16}')
WORLD_ID = re.compile(r'[0-9a-f]{16,32}')
RELEASE = re.compile(r'[0-9A-Za-z.+-]{1,24}')
ADDRESS = re.compile(r'\d{1,3}(?:\.\d{1,3}){3}')
MAX_LIST = 200
KEY = re.compile(r'[0-9a-f]{32}')
EXTRA_HEADERS = {}       # tests: what a local directory needs to see (the caller's address)
# The community's directory (a Cloudflare Worker of tools/worlds-worker, deployed 2026-12-13 under the
# community account). coop.json 'directory' names another one; 'none' turns the list off.
DEFAULT_DIRECTORY = 'https://yt-worlds.yharnam-together.workers.dev'


def directory_url(settings):
    """The directory's address: the co-op settings' own, else the community's (DEFAULT_DIRECTORY); ''
    when the settings say 'none' or name something that is not an http(s) address."""
    url = (settings.get('directory') or '').strip().rstrip('/') or DEFAULT_DIRECTORY
    if url.lower() == 'none':
        return ''
    return url if re.fullmatch(r'https?://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[A-Za-z0-9._~/-]*)?', url) else ''


def new_identity():
    """(id, token) for this install's world: the id names the entry, the token is what lets only this
    install renew or withdraw it. Kept in coop.json ('world_id', 'world_token')."""
    return secrets.token_hex(8), secrets.token_hex(16)


# The directory is always asked over IPv4. The game and its server speak IPv4 only, and the directory
# lists the address an announcement came from: a PC that reached it over IPv6 (most home connections
# prefer it) was refused, "only a public internet address can be listed" (found on the first real
# deployment, 2026-12-13). Binding the connection to 0.0.0.0 leaves only the IPv4 route.
class _V4Connection(http.client.HTTPConnection):
    def __init__(self, *args, **options):
        options['source_address'] = ('0.0.0.0', 0)
        super().__init__(*args, **options)


class _V4SecureConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **options):
        options['source_address'] = ('0.0.0.0', 0)
        super().__init__(*args, **options)


class _V4Handler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_V4Connection, request)


class _V4SecureHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_V4SecureConnection, request, context=self._context)


_v4_opener = None


def open_v4(request, timeout=TIMEOUT):
    """urlopen over IPv4 only, with the launcher's own certificate checking (Windows' store through
    truststore where the launcher has it)."""
    global _v4_opener
    if _v4_opener is None:
        context = None
        try:
            import bbport_auth
            context = bbport_auth.truststore_context()
        except Exception:  # noqa: BLE001 - a source run without it: Python's own certificates
            context = None
        _v4_opener = urllib.request.build_opener(_V4Handler(), _V4SecureHandler(context=context))
    return _v4_opener.open(request, timeout=timeout)


def _call(url, payload=None, opener=None):
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    request = urllib.request.Request(url, data=data, method='GET' if data is None else 'POST',
                                     headers={'Content-Type': 'application/json',
                                              'User-Agent': 'YharnamTogether-launcher', **EXTRA_HEADERS})
    with (opener or open_v4)(request, timeout=TIMEOUT) as response:
        body = response.read(256 * 1024)
    answer = json.loads(body.decode('utf-8'))
    if not isinstance(answer, dict):
        raise ValueError('the directory answered something that is not a list of worlds')
    return answer


def announce(url, world_id, token, name, release, opener=None, tunnel=0, players=None):
    """Lists (or renews) this world. Returns the directory's answer: {'ok': True, 'address': the internet
    address it saw this PC at} or {'ok': False, 'error': why}. Raises OSError/ValueError when the
    directory cannot be reached or answers nonsense. `tunnel` (1.5.0.5.4): the outside port of this
    host's tunnel socket, 0 for none."""
    payload = {'id': world_id, 'token': token, 'name': name, 'release': release}
    if tunnel:
        payload['tunnel'] = int(tunnel)
    if valid_players(players):   # how many hunters the host's server holds now (server_players)
        payload['players'] = players
    return _call(url + '/announce', payload, opener)


def knock(url, world_id, port, key, opener=None, lan=None):
    """1.5.0.5.4, a guest: asks a listed host to punch towards this PC's tunnel socket (its outside
    `port`; `key` is 32 hex digits both sides then send each other). Returns {'ok': True, 'address',
    'port'}: where to punch, or {'ok': False, 'error'}. Raises OSError/ValueError as announce does."""
    payload = {'id': world_id, 'port': int(port), 'key': key}
    if lan:   # (this PC's home-network address, the socket's port): used when the host is behind the same router
        payload.update(lan=lan[0], lan_port=int(lan[1]))
    answer = _call(url + '/knock', payload, opener)
    if answer.get('ok') and not (isinstance(answer.get('address'), str) and ADDRESS.fullmatch(answer['address'])
                                 and valid_port(answer.get('port'))):
        raise ValueError('the directory answered a knock with no address')
    return answer


def valid_players(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 99


def server_players(port=31315, timeout=1.5):
    """How many games this PC's co-op server holds right now: its WebAPI's /status says so since
    1.5.0.5.4. None when no server answers here or it is an older one that does not say."""
    try:
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
        try:
            connection.request('GET', '/status')
            found = json.loads(connection.getresponse().read(4096).decode('utf-8')).get('players')
        finally:
            connection.close()
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None
    return found if valid_players(found) else None


LOG_LINE = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+\s+INFO\s+server link: (\S+) \(\S+\) in \d+ frames')
LOG_FRESH_S = 25.0      # the server writes a line a linked game every 10 s


def log_players(install, now=None):
    """How many games the co-op server of this install holds, from its own log: it writes a line for
    every linked game every ten seconds (`server link: <player> (<address>) in N frames/...`). This is
    how an official server (a Windows host's: it has no count in /status) is counted without its host
    being in the game (found in a server's log, 2026-12-14). None when there is no log to read."""
    path = Path(install) / 'user' / 'log' / 'shadnet.txt'
    try:
        with open(path, 'rb') as log:
            log.seek(0, os.SEEK_END)
            size = log.tell()
            log.seek(max(0, size - 32768))
            lines = log.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return None
    now = time.time() if now is None else now
    seen = set()
    for line in lines:
        found = LOG_LINE.match(line)
        if not found:
            continue
        try:
            at = time.mktime(time.strptime(found.group(1), '%Y-%m-%d %H:%M:%S'))
        except (ValueError, OverflowError):
            continue
        if 0 <= now - at <= LOG_FRESH_S:
            seen.add(found.group(2))
    return min(len(seen), 99)


def valid_port(value):
    return isinstance(value, int) and not isinstance(value, bool) and 1024 <= value <= 65535


def clean_knock(message):
    """A knock as the host's line delivered it: {'address', 'port', 'key'}, None when it is not one."""
    found = message.get('knock') if isinstance(message, dict) else None
    if not (isinstance(found, dict) and isinstance(found.get('address'), str) and ADDRESS.fullmatch(found['address'])
            and valid_port(found.get('port')) and isinstance(found.get('key'), str) and KEY.fullmatch(found['key'])):
        return None
    try:
        socket.inet_aton(found['address'])
    except OSError:
        return None
    knocked = {'address': found['address'], 'port': found['port'], 'key': found['key']}
    if isinstance(found.get('lan'), str) and ADDRESS.fullmatch(found['lan']) and valid_port(found.get('lan_port')):
        try:
            socket.inet_aton(found['lan'])
            knocked.update(lan=found['lan'], lan_port=found['lan_port'])
        except OSError:
            pass
    return knocked


def withdraw(url, world_id, token, opener=None):
    """Takes this world off the list now (hosting ended). Never raises: the entry expires anyway."""
    try:
        return bool(_call(url + '/withdraw', {'id': world_id, 'token': token}, opener).get('ok'))
    except (OSError, ValueError):
        return False


def clean(entry):
    """One entry of the directory's list as the launcher shows it, None when it is not a valid one
    (the list is somebody else's data: nothing of it is trusted to be well formed)."""
    if not isinstance(entry, dict):
        return None
    name, address, release = entry.get('name'), entry.get('address'), entry.get('release', '')
    world_id, age = entry.get('id'), entry.get('age', 0)
    if not (isinstance(name, str) and NAME.fullmatch(name) and isinstance(address, str)
            and ADDRESS.fullmatch(address) and isinstance(world_id, str) and WORLD_ID.fullmatch(world_id)
            and isinstance(release, str) and (not release or RELEASE.fullmatch(release))
            and isinstance(age, (int, float)) and not isinstance(age, bool)):
        return None
    try:
        socket.inet_aton(address)
    except OSError:
        return None
    found = {'id': world_id, 'name': name, 'address': address, 'release': release, 'age': max(0, int(age))}
    if valid_players(entry.get('players')):
        found['players'] = entry['players']   # 1.5.0.5.4: the hunters in that world now
    if valid_port(entry.get('tunnel')):
        found['tunnel'] = entry['tunnel']   # 1.5.0.5.4: the host can be reached through its tunnel
    return found


def worlds(url, opener=None):
    """The worlds open now, newest announcement first: [{'id', 'name', 'address', 'release', 'age'}].
    Raises OSError/ValueError when the directory cannot be read."""
    listed = _call(url + '/worlds', None, opener).get('worlds')
    if not isinstance(listed, list):
        raise ValueError('the directory sent no list')
    found = [entry for entry in map(clean, listed[:MAX_LIST]) if entry]
    return sorted(found, key=lambda entry: entry['age'])


def reachable(address, port, timeout=PROBE_TIMEOUT):
    """Whether this PC can open a connection to a listed world's port right now: a world behind a router
    that did not open its ports is listed but cannot be joined, and the list says so."""
    try:
        with socket.create_connection((address, port), timeout=timeout):
            return True
    except OSError:
        return False


def default_name():
    """A world's name when the host typed none. Not this PC's user name: on many PCs that is the
    owner's real name, and the list is public."""
    return 'Hunter'


def world_name(settings):
    name = (settings.get('world_name') or '').strip()
    return name if NAME.fullmatch(name) else default_name()


def wants_listing(settings, hosts_here):
    """Whether this PC's world goes on the list while it hosts: the host chose it, a directory is set,
    and the settings host here."""
    return settings.get('list_world') == '1' and bool(directory_url(settings)) and hosts_here


def list_world(settings, release, still, said=None, save=None, every=ANNOUNCE_EVERY, opener=None, tunnel=None,
               players=server_players):
    """Starts announcing this PC's world (wants_listing was checked by the caller) and returns the
    Announcer. The entry's id and token are made the first time and kept (`save(settings)`)."""
    if not (WORLD_ID.fullmatch(settings.get('world_id') or '') and settings.get('world_token')):
        settings['world_id'], settings['world_token'] = new_identity()
        if save:
            save(settings)
    return Announcer(directory_url(settings), settings['world_id'], settings['world_token'],
                     world_name(settings), release, still, said, every, opener, tunnel, players).start()


class Announcer:
    """Keeps this world on the list while `still()` is true (the server runs and the host wants it
    listed), from a thread of its own. `said(state, text)` hears 'listed' (text: the internet address
    the directory saw), 'refused' (text: why) and 'unreachable' (text: the error); the same state is
    not said twice in a row. stop() withdraws the entry."""

    def __init__(self, url, world_id, token, name, release, still, said=None, every=ANNOUNCE_EVERY,
                 opener=None, tunnel=None, players=server_players):
        self.url, self.world_id, self.token, self.name, self.release = url, world_id, token, name, release
        self.players = players or (lambda: None)
        self.tunnel = tunnel or (lambda: 0)   # 1.5.0.5.4: the tunnel socket's outside port right now
        self.still, self.said, self.every, self.opener = still, said or (lambda state, text: None), every, opener
        self.address = ''
        self._stop = threading.Event()
        self._last = None
        self._told = None    # the hunter count last announced
        self._thread = None

    def once(self):
        """One announcement. Returns the state said."""
        try:
            self._told = self.players()
            answer = announce(self.url, self.world_id, self.token, self.name, self.release, self.opener,
                              self.tunnel(), self._told)
        except (OSError, ValueError) as error:
            state, text = 'unreachable', str(error)
        else:
            if answer.get('ok') and isinstance(answer.get('address'), str) and ADDRESS.fullmatch(answer['address']):
                state, text = 'listed', answer['address']
                self.address = text
            else:
                state, text = 'refused', str(answer.get('error') or 'the directory refused the entry')[:200]
        if (state, text) != self._last:
            self._last = (state, text)
            self.said(state, text)
        return state

    def _run(self):
        while not self._stop.is_set() and self.still():
            self.once()
            # In short waits: a host who stops or unlists is off the list within a second, not at the
            # next announcement (found 2026-12-14: the in-game switch left the world listed a minute).
            began = time.monotonic()
            until, looked = began + self.every, began
            while time.monotonic() < until and not self._stop.is_set() and self.still():
                self._stop.wait(min(1.0, max(0.0, until - time.monotonic())))
                # A hunter came or left: the list hears it now, not at the next minute (Wraith
                # 2026-12-14: "it took a minute to show hunters=1"). Looked at every few seconds, and
                # never announced more often than every COUNT_GAP.
                now = time.monotonic()
                if now - looked >= COUNT_LOOK and now - began >= COUNT_GAP:
                    looked = now
                    try:
                        changed = self.players() != self._told
                    except Exception:  # noqa: BLE001 - a count that cannot be read changes nothing
                        changed = False
                    if changed:
                        break
        withdraw(self.url, self.world_id, self.token, self.opener)

    def alive(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='worlds-announcer', daemon=True)
            self._thread.start()
        return self

    def stop(self, wait=3.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(wait)
            self._thread = None


# --- 1.5.0.5.4: the host's line to the directory -----------------------------------------------------
# A guest's knock has to reach the host at once, and the host's router lets nothing in: so the host
# keeps one WebSocket open to the directory (GET /host), and the directory hands each knock down it.
# A WebSocket by hand (RFC 6455), over IPv4 as everything else here: text frames only, "ping" every
# PING_EVERY seconds answered "pong" (the Worker answers it without waking).
PING_EVERY = 30.0
LINE_QUIET = 75.0
LINE_RETRY = (2, 5, 15, 30, 60)


class LineError(OSError):
    pass


def _line_context():
    try:
        import bbport_auth
        context = bbport_auth.truststore_context()
    except Exception:  # noqa: BLE001
        context = None
    if context is None:
        import ssl
        context = ssl.create_default_context()
    return context


def line_open(url, world_id, token, timeout=TIMEOUT):
    """Opens the host's WebSocket to the directory and returns its socket. Raises OSError (LineError
    with the directory's words when it refused)."""
    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme == 'https'
    port = parts.port or (443 if secure else 80)
    sock = socket.create_connection((parts.hostname, port), timeout=timeout, source_address=('0.0.0.0', 0))
    try:
        if secure:
            sock = _line_context().wrap_socket(sock, server_hostname=parts.hostname)
        nonce = base64.b64encode(os.urandom(16)).decode('ascii')
        headers = {'Host': parts.netloc, 'Upgrade': 'websocket', 'Connection': 'Upgrade',
                   'Sec-WebSocket-Key': nonce, 'Sec-WebSocket-Version': '13', 'X-World-Token': token,
                   'User-Agent': 'YharnamTogether-launcher', **EXTRA_HEADERS}
        path = (parts.path.rstrip('/') or '') + '/host?id=' + urllib.parse.quote(world_id)
        sock.sendall((f'GET {path} HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in headers.items())
                      + '\r\n').encode('ascii'))
        head = b''
        while b'\r\n\r\n' not in head:
            chunk = sock.recv(1)
            if not chunk or len(head) > 8192:
                raise LineError('the directory closed the line')
            head += chunk
        status = head.split(b'\r\n', 1)[0].decode('latin-1')
        if ' 101 ' not in status + ' ':
            raise LineError(status.split(' ', 1)[-1])
        return sock
    except BaseException:
        sock.close()
        raise


def line_send(sock, text, opcode=1):
    data = text.encode('utf-8') if isinstance(text, str) else text
    mask = os.urandom(4)
    size = len(data)
    head = bytes([0x80 | opcode]) + (bytes([0x80 | size]) if size < 126 else bytes([0x80 | 126]) + struct.pack('!H', size))
    sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


def _line_read(sock, count):
    data = b''
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise LineError('the directory closed the line')
        data += chunk
    return data


def line_receive(sock):
    """One message: (opcode, bytes). Pings are answered here; a close raises LineError. A socket timeout
    (nothing arrived) is socket.timeout, as the socket's own."""
    first = sock.recv(1)   # the only place a timeout may strike: between messages
    if not first:
        raise LineError('the directory closed the line')
    second = _line_read(sock, 1)[0]
    opcode, size = first[0] & 0x0F, second & 0x7F
    old = sock.gettimeout()
    sock.settimeout(TIMEOUT)
    try:
        if size == 126:
            size = struct.unpack('!H', _line_read(sock, 2))[0]
        elif size == 127:
            size = struct.unpack('!Q', _line_read(sock, 8))[0]
        if size > 65536:
            raise LineError('the directory sent too much')
        mask = _line_read(sock, 4) if second & 0x80 else None
        data = _line_read(sock, size)
    finally:
        sock.settimeout(old)
    if mask:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    if opcode == 8:
        raise LineError('the directory closed the line')
    if opcode == 9:
        line_send(sock, data, opcode=10)
    return opcode, data


class HostLine:
    """Keeps the host's line open while `still()` is true and calls `knocked(knock)` for each guest's
    knock ({'address', 'port', 'key'}), from a thread of its own. The world must be listed first (the
    directory refuses a line for a world it does not list): a refusal is tried again later."""

    def __init__(self, url, world_id, token, still, knocked, said=None, retry=LINE_RETRY, ping=PING_EVERY):
        self.url, self.world_id, self.token, self.still, self.knocked = url, world_id, token, still, knocked
        self.said, self.retry, self.ping = said or (lambda text: None), retry, ping
        self.open = False
        self._stop = threading.Event()
        self._sock = None
        self._thread = None

    def _session(self):
        sock = self._sock = line_open(self.url, self.world_id, self.token)
        self.open = True
        self.said('line open')
        sock.settimeout(1.0)
        pinged = heard = time.monotonic()
        while not self._stop.is_set() and self.still():
            now = time.monotonic()
            if now - pinged >= self.ping:
                line_send(sock, 'ping')
                pinged = now
            if now - heard > max(LINE_QUIET, 2.5 * self.ping):
                raise LineError('the line went quiet')
            try:
                opcode, data = line_receive(sock)
            except socket.timeout:
                continue
            heard = time.monotonic()
            if opcode != 1 or data == b'pong':
                continue
            try:
                found = clean_knock(json.loads(data.decode('utf-8')))
            except (ValueError, UnicodeDecodeError):
                found = None
            if found:
                try:
                    self.knocked(found)
                except Exception:  # noqa: BLE001 - one knock gone wrong never closes the line
                    pass

    def _run(self):
        tries = 0
        while not self._stop.is_set() and self.still():
            try:
                self._session()
                tries = 0
            except (OSError, ValueError) as error:
                if self.open:
                    tries = 0
                self.said(f'line closed: {error}')
            finally:
                self.open = False
                if self._sock is not None:
                    try:
                        self._sock.close()
                    except OSError:
                        pass
            self._stop.wait(self.retry[min(tries, len(self.retry) - 1)])
            tries += 1

    def alive(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='worlds-host-line', daemon=True)
            self._thread.start()
        return self

    def stop(self, wait=3.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(wait)
            self._thread = None
