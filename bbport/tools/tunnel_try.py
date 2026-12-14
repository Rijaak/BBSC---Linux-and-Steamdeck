#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tries the 1.5.0.5.4 tunnel between two real networks, without the game.

  On the hosting PC (at home):      python3 tunnel_try.py host
  On another network (a guest):     python3 tunnel_try.py join

`host` lists a world named TunnelTest for as long as it runs (Ctrl+C ends it and takes it off the list)
and punches towards whoever knocks. `join` knocks at TunnelTest, and when the path opens it asks the
host's co-op server for its status through the tunnel. Run beside bbport_tunnel.py and bbport_worlds.py.
"""
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'launcher'))
import bbport_tunnel as tunnel  # noqa: E402
import bbport_worlds as worlds  # noqa: E402

URL = worlds.DEFAULT_DIRECTORY
NAME = 'TunnelTest'


def say(text):
    print(time.strftime('%H:%M:%S'), text, flush=True)


def host():
    world_id, token = worlds.new_identity()
    side = tunnel.Host(say)
    if not side.public:
        say('RESULT: no STUN server answered: this PC cannot learn its internet address.')
        return 1
    if side.kind == 'strict':
        say("RESULT: this router gives every destination another port (strict NAT): it cannot host a tunnel.")
        return 1
    announcer = worlds.Announcer(URL, world_id, token, NAME, 'tunnel-test', lambda: True,
                                 lambda state, text: say(f'list: {state}' + ('' if state == 'listed' else f' ({text})')),
                                 tunnel=side.port)
    side.changed = announcer.once
    announcer.start()
    line = worlds.HostLine(URL, world_id, token, lambda: True, side.knocked, lambda text: say(f'directory {text}')).start()
    say('Hosting. Leave this running and run "join" on the other network. Ctrl+C ends it.')
    try:
        seen = 0
        while True:
            time.sleep(1)
            if side.guests() != seen:
                seen = side.guests()
                say(f'RESULT so far: {seen} guest(s) joined through the tunnel.')
    except KeyboardInterrupt:
        pass
    line.stop()
    announcer.stop()
    side.close()
    say('Ended; the world is off the list.')
    return 0


def join():
    try:
        listed = worlds.worlds(URL)
    except (OSError, ValueError) as error:
        say(f'RESULT: the worlds list cannot be read: {error}')
        return 1
    found = [entry for entry in listed if entry['name'] == NAME and entry.get('tunnel')]
    if not found:
        say(f'RESULT: no world named {NAME} with a tunnel is listed. Is "host" running on the other PC?')
        return 1
    world = found[0]
    say(f"found {NAME}, announced {world['age']} s ago")
    endpoint, peer, why = tunnel.join(lambda port, key, lan=None: worlds.knock(URL, world['id'], port, key, lan=lan), say,
                                      ports=(41314, (41315, 41443)))
    if endpoint is None:
        say(f'RESULT: no tunnel. {why}')
        return 1
    say('RESULT: the tunnel is open. Both routers let the path through.')
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        started = time.time()
        with opener.open('http://127.0.0.1:41315/status', timeout=8) as reply:
            body = reply.read(300)
        say(f"the host's co-op server answered through the tunnel in {int((time.time() - started) * 1000)} ms: {body[:120]!r}")
    except OSError as error:
        say(f"(no co-op server answered on the host: {error}. That is fine if none runs there; the tunnel itself is open.)")
    time.sleep(2)
    endpoint.close()
    return 0


if __name__ == '__main__':
    mode = sys.argv[1:2]
    sys.exit(host() if mode == ['host'] else join() if mode == ['join'] else (print(__doc__), 2)[1])
