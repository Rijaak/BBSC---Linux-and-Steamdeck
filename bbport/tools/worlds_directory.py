#!/usr/bin/env python3
"""The worlds directory of Yharnam Together (community build 1.5.0.5.3): the reference server.

A list of worlds that are open now, and nothing else: no accounts, no passwords, no game traffic,
nothing on disk. Hosting launchers POST /announce once a minute; an entry that stops is dropped after
EXPIRES seconds. Every launcher GETs /worlds. The same rules are in tools/worlds-worker/worker.js
(Cloudflare Workers), which is the one meant to be deployed; this one is for a box of your own and
for the tests.

    python3 worlds_directory.py [--port 8787] [--bind 0.0.0.0] [--trust-proxy]

--trust-proxy takes the caller's address from X-Forwarded-For (behind a TLS proxy of your own ONLY:
without one, anyone could list any address).

Rules (the launcher's bbport_worlds.py relies on them):
  - the address of an entry is the address the announcement came from, never one the caller sends;
  - only public IPv4 addresses are listed (a VPN or home-network address is no use to a stranger);
  - a name is 3-16 letters, digits, _ or -; an id 16-32 hex digits; the token that came with an id's
    first announcement is needed to renew or withdraw it;
  - at most PER_ADDRESS entries per address, MAX_WORLDS in all, MAX_BODY bytes per request.
"""
import argparse
import hashlib
import hmac
import ipaddress
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EXPIRES = 150
PER_ADDRESS = 3
MAX_WORLDS = 500
MAX_BODY = 2048
NAME = re.compile(r'[A-Za-z0-9_-]{3,16}')
WORLD_ID = re.compile(r'[0-9a-f]{16,32}')
TOKEN = re.compile(r'[0-9a-f]{16,64}')
RELEASE = re.compile(r'[0-9A-Za-z.+-]{1,24}')


def listable(address):
    """Whether an address may be listed: a public IPv4 one."""
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return ip.is_global and not ip.is_multicast and ip not in ipaddress.IPv4Network('100.64.0.0/10')


class Directory:
    """The list. `now` is injectable for the tests."""

    def __init__(self, now=time.monotonic):
        self.now = now
        self.worlds = {}   # id -> {'name', 'address', 'release', 'token': sha256 hex, 'seen': time}
        self.lock = threading.Lock()

    def _expire(self):
        limit = self.now() - EXPIRES
        for world_id in [k for k, v in self.worlds.items() if v['seen'] < limit]:
            del self.worlds[world_id]

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode('ascii')).hexdigest()

    def announce(self, address, body):
        world_id, token = body.get('id'), body.get('token')
        name, release = body.get('name'), body.get('release', '')
        if not (isinstance(world_id, str) and WORLD_ID.fullmatch(world_id)
                and isinstance(token, str) and TOKEN.fullmatch(token)):
            return {'ok': False, 'error': 'bad id or token'}
        if not (isinstance(name, str) and NAME.fullmatch(name)):
            return {'ok': False, 'error': 'the name must be 3-16 letters, digits, _ or -'}
        if not (isinstance(release, str) and (not release or RELEASE.fullmatch(release))):
            return {'ok': False, 'error': 'bad release'}
        if not listable(address):
            return {'ok': False, 'error': 'only a public internet address can be listed', 'address': address}
        with self.lock:
            self._expire()
            known = self.worlds.get(world_id)
            if known and not hmac.compare_digest(known['token'], self._hash(token)):
                return {'ok': False, 'error': 'this id belongs to another host'}
            if not known:
                if len(self.worlds) >= MAX_WORLDS:
                    return {'ok': False, 'error': 'the list is full'}
                if sum(1 for v in self.worlds.values() if v['address'] == address) >= PER_ADDRESS:
                    return {'ok': False, 'error': 'too many worlds from this address'}
            self.worlds[world_id] = {'name': name, 'address': address, 'release': release,
                                     'token': self._hash(token), 'seen': self.now()}
        return {'ok': True, 'address': address, 'expires': EXPIRES}

    def withdraw(self, body):
        world_id, token = body.get('id'), body.get('token')
        if not (isinstance(world_id, str) and isinstance(token, str) and TOKEN.fullmatch(token)):
            return {'ok': False}
        with self.lock:
            known = self.worlds.get(world_id)
            if known and hmac.compare_digest(known['token'], self._hash(token)):
                del self.worlds[world_id]
                return {'ok': True}
        return {'ok': False}

    def listing(self):
        with self.lock:
            self._expire()
            now = self.now()
            listed = [{'id': k, 'name': v['name'], 'address': v['address'], 'release': v['release'],
                       'age': int(now - v['seen'])} for k, v in self.worlds.items()]
        return {'worlds': sorted(listed, key=lambda w: w['age']), 'expires': EXPIRES}


def handler(directory, trust_proxy=False):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'YTWorlds/1'

        def log_message(self, *args):  # no addresses in a log by default
            pass

        def _caller(self):
            if trust_proxy:
                forwarded = self.headers.get('X-Forwarded-For', '').split(',')[0].strip()
                if forwarded:
                    return forwarded
            return self.client_address[0]

        def _send(self, code, payload):
            data = json.dumps(payload).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == '/worlds':
                self._send(200, directory.listing())
            elif self.path == '/':
                self._send(200, {'service': 'Yharnam Together worlds directory', 'version': 1})
            else:
                self._send(404, {'ok': False, 'error': 'not found'})

        def do_POST(self):
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                self._send(413, {'ok': False, 'error': 'bad size'})
                return
            try:
                body = json.loads(self.rfile.read(length).decode('utf-8'))
            except (ValueError, UnicodeDecodeError):
                body = None
            if not isinstance(body, dict):
                self._send(400, {'ok': False, 'error': 'not JSON'})
            elif self.path == '/announce':
                self._send(200, directory.announce(self._caller(), body))
            elif self.path == '/withdraw':
                self._send(200, directory.withdraw(body))
            else:
                self._send(404, {'ok': False, 'error': 'not found'})

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--port', type=int, default=8787)
    parser.add_argument('--bind', default='0.0.0.0')
    parser.add_argument('--trust-proxy', action='store_true')
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.bind, args.port), handler(Directory(), args.trust_proxy))
    print(f'worlds directory on {args.bind}:{args.port}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
