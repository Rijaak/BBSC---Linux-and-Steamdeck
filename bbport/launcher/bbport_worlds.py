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
import http.client
import json
import re
import secrets
import socket
import threading
import urllib.error
import urllib.request

ANNOUNCE_EVERY = 60      # seconds between a listed host's announcements
EXPIRES = 150            # the directory drops an entry this long after its last one
TIMEOUT = 6.0
PROBE_TIMEOUT = 1.5
NAME = re.compile(r'[A-Za-z0-9_-]{3,16}')
WORLD_ID = re.compile(r'[0-9a-f]{16,32}')
RELEASE = re.compile(r'[0-9A-Za-z.+-]{1,24}')
ADDRESS = re.compile(r'\d{1,3}(?:\.\d{1,3}){3}')
MAX_LIST = 200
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
                                              'User-Agent': 'YharnamTogether-launcher'})
    with (opener or open_v4)(request, timeout=TIMEOUT) as response:
        body = response.read(256 * 1024)
    answer = json.loads(body.decode('utf-8'))
    if not isinstance(answer, dict):
        raise ValueError('the directory answered something that is not a list of worlds')
    return answer


def announce(url, world_id, token, name, release, opener=None):
    """Lists (or renews) this world. Returns the directory's answer: {'ok': True, 'address': the internet
    address it saw this PC at} or {'ok': False, 'error': why}. Raises OSError/ValueError when the
    directory cannot be reached or answers nonsense."""
    return _call(url + '/announce', {'id': world_id, 'token': token, 'name': name, 'release': release},
                 opener)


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
    return {'id': world_id, 'name': name, 'address': address, 'release': release, 'age': max(0, int(age))}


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


def list_world(settings, release, still, said=None, save=None, every=ANNOUNCE_EVERY, opener=None):
    """Starts announcing this PC's world (wants_listing was checked by the caller) and returns the
    Announcer. The entry's id and token are made the first time and kept (`save(settings)`)."""
    if not (WORLD_ID.fullmatch(settings.get('world_id') or '') and settings.get('world_token')):
        settings['world_id'], settings['world_token'] = new_identity()
        if save:
            save(settings)
    return Announcer(directory_url(settings), settings['world_id'], settings['world_token'],
                     world_name(settings), release, still, said, every, opener).start()


class Announcer:
    """Keeps this world on the list while `still()` is true (the server runs and the host wants it
    listed), from a thread of its own. `said(state, text)` hears 'listed' (text: the internet address
    the directory saw), 'refused' (text: why) and 'unreachable' (text: the error); the same state is
    not said twice in a row. stop() withdraws the entry."""

    def __init__(self, url, world_id, token, name, release, still, said=None, every=ANNOUNCE_EVERY,
                 opener=None):
        self.url, self.world_id, self.token, self.name, self.release = url, world_id, token, name, release
        self.still, self.said, self.every, self.opener = still, said or (lambda state, text: None), every, opener
        self.address = ''
        self._stop = threading.Event()
        self._last = None
        self._thread = None

    def once(self):
        """One announcement. Returns the state said."""
        try:
            answer = announce(self.url, self.world_id, self.token, self.name, self.release, self.opener)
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
            self._stop.wait(self.every)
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
