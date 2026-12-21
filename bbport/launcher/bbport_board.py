# SPDX-License-Identifier: GPL-2.0-or-later
"""The board keeper (1.5.0.5.4): what the in-game worlds screen talks to.

While a co-op game runs, the launcher keeps the switchboard (bbport_tunnel.Switchboard): the game talks
to this PC only, and the keeper sends it on to the world chosen. The game's worlds screen and the keeper
talk through three small files in the install's user folder, because the game and the launcher are two
programs on one PC and a file is something both can read and write on every system:

  coop-ask.json     the game writes: {"seq": n, "ask": "refresh" | "join" | "host" | "list" | "leave", ...}
                    seq goes up with every ask; "join" names the world's "id", "list" says "on": true/false.
                    "players": n rides along when the game knows how many hunters its server holds.
  coop-worlds.json  the keeper writes: the worlds open now, each with its name, hunters, release and
                    "reach": "direct" (this PC reaches the host), "tunnel" (through its tunnel), "no".
  coop-state.json   the keeper writes: {"seq": the last ask answered, "busy": ..., "status": words for the
                    screen, "world": {"kind": "own" | "world" | "address", "id", "name"}, "hosting",
                    "listed", "account", "password", "key"}: who the game is with now, and the id and the
                    server key to say hello with there.

Each file is written whole and put in place by a rename, so a reader never sees half of one.

The game's overlay has no JSON reader, so each file has a plain twin the game uses (the JSON ones are
for tools and tests): coop-ask.txt and coop-state.txt are `key=value` lines with the same keys (the
world's as kind, id, name; true and false as 1 and 0), and coop-worlds.txt is `error=...` on its first
line, then one world a line: id, name, reach, players, same_release (1/0), release, tab between them.
"""
import json
import os
import threading
import time
from pathlib import Path

ASK, WORLDS, STATE = 'coop-ask.json', 'coop-worlds.json', 'coop-state.json'
ASK_TXT, WORLDS_TXT, STATE_TXT = 'coop-ask.txt', 'coop-worlds.txt', 'coop-state.txt'
FILES = (ASK, WORLDS, STATE, ASK_TXT, WORLDS_TXT, STATE_TXT)
POLL_S = 0.25
WORLDS_FRESH_S = 20.0       # a list read this long ago is read again when the screen asks


def swap_in(temporary, path):
    """The rename over the old file. On Windows it is refused while the game has the file open to read it
    (found by the keeper's tests on Windows, 2026-12-21: PermissionError, and the keeper's thread ended
    with it, so the worlds screen got no more answers): tried again for a second, then written in place."""
    for _attempt in range(40):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            time.sleep(0.025)
    Path(path).write_bytes(Path(temporary).read_bytes())


def put(path, data):
    """Writes `data` as JSON to `path`, whole (a rename over the old file)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.new')
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    swap_in(temporary, path)


def take(path):
    """The JSON object in `path`, None when there is none or it is not one."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def one_line(value):
    """A value for a `key=value` line or a tab-separated field: one line, no tabs."""
    if isinstance(value, bool):
        return '1' if value else '0'
    return ' '.join(str(value).split())


def put_text(path, lines):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.new')
    temporary.write_text(''.join(line + '\n' for line in lines), encoding='utf-8')
    swap_in(temporary, path)


def take_ask(user):
    """The game's ask: the plain file's when it is there (the newer of the two), else the JSON one's."""
    try:
        text = (Path(user) / ASK_TXT).read_text(encoding='utf-8')
    except OSError:
        return take(Path(user) / ASK)
    found = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    try:
        ask = {'seq': int(found['seq']), 'ask': found.get('ask', '')}
    except (KeyError, ValueError):
        return None
    if 'id' in found:
        ask['id'] = found['id']
    if 'on' in found:
        ask['on'] = found['on'] == '1'
    if found.get('players', '').isdigit():
        ask['players'] = int(found['players'])
    return ask


class Keeper:
    """`settings` are the co-op settings (changed in place and saved through `save` when the screen
    turns listing on or off). `coop`, `worlds`, `tunnel` are the launcher's modules (bbport_coop,
    bbport_worlds, bbport_tunnel); tests hand in stand-ins."""

    def __init__(self, install, settings, coop, worlds, tunnel, save=None, said=None, board=None, lists=None):
        self.install, self.settings = Path(install), settings
        self.coop, self.worlds, self.tunnel = coop, worlds, tunnel
        self.save = save or (lambda changed: None)
        self.lists = lists          # the launcher window's own listing (it keeps the announcer then), or None
        self.said = said or (lambda text: None)
        self.user = self.install / 'user'
        self.board = board or tunnel.Switchboard(said=self.said)
        self.lock = threading.Lock()
        self.seq = 0
        self.busy = False
        self.status = ''
        self.world = {'kind': '', 'id': '', 'name': ''}
        self.server = ''            # the real host of the world chosen: ids and keys are kept by it
        self.guest = None           # the tunnel's guest Endpoint towards the world chosen
        self.listing = None         # (Announcer, Host) while this PC's world is listed
        self.listed = []            # the last list read
        self.listed_at = 0.0
        self.game_players = None    # what the game last said its server holds
        self.running = True
        for name in FILES:
            try:
                (self.user / name).unlink()
            except OSError:
                pass
        self.write_state()
        threading.Thread(target=self.run, daemon=True).start()

    # -- what the files say --
    def write_state(self):
        account, secret = self.coop.player_id_for(self.settings, self.server) if self.server else ('', '')
        state = {
            'seq': self.seq, 'busy': self.busy, 'status': self.status, 'world': self.world,
            'hosting': self.world['kind'] == 'own', 'listed': self.settings.get('list_world') == '1',
            'account': account, 'password': secret,
            'key': self.coop.link_key_for(self.settings, self.server) if self.server else ''}
        put(self.user / STATE, state)
        flat = dict(state, **state['world'])
        del flat['world']
        put_text(self.user / STATE_TXT, [f'{key}={one_line(value)}' for key, value in flat.items()])

    def say(self, status, busy=False):
        self.status, self.busy = status, busy
        self.write_state()
        self.said(f'board: {status}')

    def players(self):
        """How many hunters this PC's world holds: the server's own count, else what the game said, else
        what the server's log shows."""
        found = self.worlds.server_players()
        if found is None:
            found = self.game_players
        return self.worlds.log_players(self.install) if found is None else found

    # -- choosing --
    def end_guest(self):
        guest, self.guest = self.guest, None
        if guest is not None:
            guest.close()

    def go(self, kind, server, route, world_id='', name=''):
        self.board.choose(route)
        if kind != 'world' or route[0] != 'tunnel':
            self.end_guest()
        self.world, self.server = {'kind': kind, 'id': world_id, 'name': name}, server

    def start(self):
        """The world the settings name, as PLAY found them. Returns words for the player when the
        world cannot be reached (the game still starts: its worlds screen can pick another)."""
        settings = self.settings
        host = settings.get('host_ip', '')
        if self.coop.hosts_here(settings):
            return self.host_here()
        if self.tunnel.wants_tunnel(settings) and not self.worlds.reachable(host, self.tunnel.WEBAPI_PORT):
            return self.join({'id': settings['via_world'], 'name': settings.get('via_name', ''), 'address': host,
                              'tunnel': 1})
        address = self.coop.resolve_host(host)
        if not address:
            self.say(f"Can't find the server {host}.")
            return self.status
        self.go('address', host, ('address', address), name=host)
        self.say('')
        return ''

    def host_here(self):
        """This PC's own world: its server is started when none runs, and listed when the host chose that."""
        self.say('Starting your world…', busy=True)
        own = self.coop.hosting_address() or '127.0.0.1'
        try:
            if not self.coop.servers_running():
                self.coop.start_servers(self.install, own)
        except Exception as error:  # noqa: BLE001 - whatever stops a server from starting, the screen says it
            self.say(f'Your world did not start: {error}')
            return self.status
        self.go('own', own, ('address', '127.0.0.1'), name=self.worlds.world_name(self.settings))
        self.list_world()
        self.say('')
        return ''

    def list_world(self):
        if self.lists is not None:
            if self.world['kind'] == 'own':
                self.lists()
            return
        if self.listing is not None and self.listing[0].alive():
            return
        if self.world['kind'] != 'own' or not self.worlds.wants_listing(self.settings, True):
            return

        def still():
            return (self.running and self.world['kind'] == 'own' and self.settings.get('list_world') == '1'
                    and self.coop.servers_running())
        self.listing = self.tunnel.host_listing(
            self.settings, self.worlds, self.coop.release_version_of(self.install), still, None, self.save, self.said,
            players=self.players)

    def join(self, world):
        """Another host's listed world: straight to it when this PC reaches it, else through its tunnel."""
        name, address = world.get('name', ''), world['address']
        self.say(f'Joining {name}…' if name else 'Joining…', busy=True)
        if self.worlds.reachable(address, self.tunnel.WEBAPI_PORT):
            self.go('world', address, ('address', address), world['id'], name)
            self.say('')
            return ''
        if not world.get('tunnel'):
            self.say(f"{name or 'That world'} can't be reached from here.")
            return self.status
        url = self.worlds.directory_url(self.settings)

        def knock(port, key, lan=None):
            return self.worlds.knock(url, world['id'], port, key, lan=lan)
        # The tunnel's guest end needs no ports of its own here: the switchboard has the game's.
        endpoint, peer, why = self.tunnel.join(knock, self.said, serve=False)
        if endpoint is None:
            self.say(f"Could not reach {name or 'that world'}. {why}")
            return self.status
        self.end_guest()
        self.guest = endpoint
        self.go('world', address, ('tunnel', peer), world['id'], name)
        self.say('')
        return ''

    # -- the list --
    def write_worlds(self, worlds, error=''):
        put(self.user / WORLDS, {'at': time.time(), 'error': error, 'worlds': worlds})
        put_text(self.user / WORLDS_TXT, [f'error={one_line(error)}'] + [
            '\t'.join(one_line(world[key]) for key in ('id', 'name', 'reach', 'players', 'same_release', 'release'))
            for world in worlds])

    def refresh(self):
        url = self.worlds.directory_url(self.settings)
        if not url:
            self.write_worlds([], 'No worlds list is set up.')
            return
        try:
            listed = self.worlds.worlds(url)
        except (OSError, ValueError):
            self.write_worlds([], 'The worlds list cannot be reached right now.')
            return
        own = self.settings.get('world_id', '')
        listed = [world for world in listed if world['id'] != own]
        reach = {}

        def probe(world):
            reach[world['id']] = self.worlds.reachable(world['address'], self.tunnel.WEBAPI_PORT)
        threads = [threading.Thread(target=probe, args=(world,), daemon=True) for world in listed[:40]]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3.0)
        self.listed, self.listed_at = listed, time.monotonic()
        release = self.coop.release_version_of(self.install)
        self.write_worlds([
            {'id': world['id'], 'name': world['name'], 'release': world['release'],
             'same_release': not world['release'] or not release or world['release'] == release,
             'players': world.get('players', -1),
             'reach': 'direct' if reach.get(world['id']) else 'tunnel' if world.get('tunnel') else 'no'}
            for world in listed])

    # -- the asks --
    def answer(self, ask):
        what = ask.get('ask')
        players = ask.get('players')
        if isinstance(players, int) and not isinstance(players, bool) and 0 <= players <= 99:
            self.game_players = players
        if what == 'refresh':
            self.refresh()
        elif what == 'join':
            world = next((w for w in self.listed if w['id'] == ask.get('id')), None)
            if world is None:
                self.refresh()
                world = next((w for w in self.listed if w['id'] == ask.get('id')), None)
            if world is None:
                self.say('That world is not listed any more.')
            else:
                self.join(world)
        elif what == 'host':
            self.host_here()
        elif what == 'list':
            self.settings['list_world'] = '1' if ask.get('on') else '0'
            self.save(self.settings)
            self.list_world()       # turned off: the announcer's own `still` ends the listing
            self.say(self.status)
        elif what == 'leave':
            self.go('', '', None)
            self.say('')

    def run(self):
        while self.running:
            ask = take_ask(self.user)
            seq = ask.get('seq') if ask else None
            if isinstance(seq, int) and not isinstance(seq, bool) and seq != self.seq:
                with self.lock:
                    try:
                        self.answer(ask)
                    except Exception as error:  # noqa: BLE001 - one ask gone wrong never ends the keeper
                        self.status, self.busy = f'Something went wrong: {error}', False
                    self.seq, self.busy = seq, False
                    try:
                        self.write_state()
                    except OSError:
                        pass    # the next ask writes it again: the keeper goes on
            time.sleep(POLL_S)

    def close(self):
        self.running = False
        self.end_guest()
        self.board.close()
        for name in FILES:
            try:
                (self.user / name).unlink()
            except OSError:
                pass


# --- what the launcher calls ---------------------------------------------------------------------------
_now = {'keeper': None}


def players(install=None):
    """The hunters in this PC's world for its listing: the server's own count, else the game's, else
    (a host who is not in the game, on an official server) what the server's log shows."""
    keeper = _now['keeper']
    if keeper is not None:
        return keeper.players()
    import bbport_worlds
    found = bbport_worlds.server_players()
    return bbport_worlds.log_players(install) if found is None and install else found


def server(started_with):
    """The real host of the world the game is with now: what a server key the game learned, or an id a
    server refused, belongs to. `started_with` (the host PLAY named) while no keeper runs or it has no
    world: after a switch from the worlds screen the two differ, and a key filed under the first host
    would have that host refused the next time (found by reading, 2026-12-14)."""
    keeper = _now['keeper']
    return keeper.server if keeper is not None and keeper.server else started_with


def close():
    """The game closed: the keeper, its switchboard and its files go."""
    keeper, _now['keeper'] = _now['keeper'], None
    if keeper is not None:
        keeper.close()


def play_settings(install, live, played, coop, worlds, tunnel, save=None, said=None, lists=None):
    """PLAY, off the window's thread. `live` are the co-op settings as kept (the keeper changes and saves
    them when the worlds screen says so), `played` the ones this start goes by. Returns the settings the
    game starts with: pointed at this PC's switchboard, which the keeper sends on to the world they name.
    On the public server, with 'board' '0', or when the switchboard's ports are taken, the game is
    pointed as before 1.5.0.5.4 (through a tunnel when the settings ask for one)."""
    close()
    if played.get('server_type') == 'global' or live.get('board', '1') == '0':
        return tunnel.guest_settings(played, worlds, said)
    try:
        keeper = Keeper(install, live, coop, worlds, tunnel, save, said, lists=lists)
    except OSError:
        return tunnel.guest_settings(played, worlds, said)
    _now['keeper'] = keeper
    keeper.start()      # a world that cannot be reached is said on the game's worlds screen; the game starts
    board = keeper.board
    return dict(played, via_tunnel=board.address, link_port=str(board.link_port),
                webapi_port=str(board.tcp_ports[0]), backend_port=str(board.tcp_ports[1]))
