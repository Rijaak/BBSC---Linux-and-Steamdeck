// SPDX-License-Identifier: GPL-3.0-or-later
// The worlds directory's rules, the same as tools/worlds_directory.py (its tests are this file's
// specification; tools/worlds-worker/test.mjs runs the same cases). No platform calls in here.
export const EXPIRES = 150, PER_ADDRESS = 3, MAX_WORLDS = 500, MAX_BODY = 2048;
export const KNOCKS = 10, KNOCKS_IN = 60;   // knocks one address may make, in so many seconds
const NAME = /^[A-Za-z0-9_-]{3,16}$/, WORLD_ID = /^[0-9a-f]{16,32}$/, TOKEN = /^[0-9a-f]{16,64}$/;
const RELEASE = /^[0-9A-Za-z.+-]{1,24}$/, KEY = /^[0-9a-f]{32}$/;
const port = (value) => Number.isInteger(value) && value >= 1024 && value <= 65535;

// Whether an address may be listed: a public IPv4 one.
export function listable(address) {
    if (typeof address !== 'string') return false;
    const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(address);
    if (!m) return false;
    const [a, b, c] = m.slice(1).map(Number);
    if (m.slice(1).some((part) => Number(part) > 255 || (part.length > 1 && part[0] === '0'))) return false;
    if (a === 0 || a === 10 || a === 127 || a >= 224) return false;
    if (a === 100 && b >= 64 && b <= 127) return false;            // carrier NAT, Tailscale
    if (a === 169 && b === 254) return false;
    if (a === 172 && b >= 16 && b <= 31) return false;
    if (a === 192 && b === 168) return false;
    if (a === 192 && b === 0 && (c === 0 || c === 2)) return false;
    if (a === 198 && (b === 18 || b === 19)) return false;
    if (a === 198 && b === 51 && c === 100) return false;
    if (a === 203 && b === 0 && c === 113) return false;
    return true;
}

// A home-network IPv4 address (10/8, 172.16/12, 192.168/16).
export function homely(address) {
    const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(address);
    if (!m || m.slice(1).some((part) => Number(part) > 255 || (part.length > 1 && part[0] === '0'))) return false;
    const [a, b] = m.slice(1).map(Number);
    return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
}

export class Directory {
    // now(): seconds; hash(token): a hex digest (async allowed).
    constructor(now, hash) {
        this.now = now;
        this.hash = hash;
        this.worlds = new Map();
        this.knocks = new Map();   // address -> times of its last knocks
    }

    expire() {
        const limit = this.now() - EXPIRES;
        for (const [id, world] of this.worlds) if (world.seen < limit) this.worlds.delete(id);
    }

    async announce(address, body) {
        const { id, token, name } = body;
        const release = body.release === undefined ? '' : body.release;
        if (typeof id !== 'string' || !WORLD_ID.test(id) || typeof token !== 'string' || !TOKEN.test(token))
            return { ok: false, error: 'bad id or token' };
        if (typeof name !== 'string' || !NAME.test(name))
            return { ok: false, error: 'the name must be 3-16 letters, digits, _ or -' };
        if (typeof release !== 'string' || (release !== '' && !RELEASE.test(release)))
            return { ok: false, error: 'bad release' };
        // 1.5.0.5.4: the outside port of the host's tunnel socket (STUN told it); none: no tunnel.
        const tunnel = body.tunnel === undefined ? 0 : body.tunnel;
        if (tunnel !== 0 && !port(tunnel)) return { ok: false, error: 'bad tunnel port' };
        // 1.5.0.5.4: how many hunters the host's server holds now (its own count); none: not said.
        const players = body.players;
        if (players !== undefined && !(Number.isInteger(players) && players >= 0 && players <= 99))
            return { ok: false, error: 'bad player count' };
        if (!listable(address))
            return { ok: false, error: 'only a public internet address can be listed', address };
        const hashed = await this.hash(token);
        this.expire();
        const known = this.worlds.get(id);
        if (known && known.token !== hashed) return { ok: false, error: 'this id belongs to another host' };
        if (!known) {
            if (this.worlds.size >= MAX_WORLDS) return { ok: false, error: 'the list is full' };
            let same = 0;
            for (const world of this.worlds.values()) if (world.address === address) same++;
            if (same >= PER_ADDRESS) return { ok: false, error: 'too many worlds from this address' };
        }
        const changed = !known || known.name !== name || known.address !== address || known.release !== release
            || known.tunnel !== tunnel;
        this.worlds.set(id, { name, address, release, tunnel, token: hashed, seen: this.now(),
                              ...(players === undefined ? {} : { players }) });
        return { ok: true, address, expires: EXPIRES, ...(changed ? { changed: true } : {}) };
    }

    async withdraw(body) {
        const { id, token } = body;
        if (typeof id !== 'string' || typeof token !== 'string' || !TOKEN.test(token)) return { ok: false };
        const known = this.worlds.get(id);
        if (known && known.token === (await this.hash(token))) {
            this.worlds.delete(id);
            return { ok: true };
        }
        return { ok: false };
    }

    listing() {
        this.expire();
        const now = this.now();
        const worlds = [...this.worlds].map(([id, w]) => ({
            id, name: w.name, address: w.address, release: w.release, age: Math.floor(now - w.seen),
            ...(w.tunnel ? { tunnel: w.tunnel } : {}), ...(w.players === undefined ? {} : { players: w.players }) }));
        worlds.sort((x, y) => x.age - y.age);
        return { worlds, expires: EXPIRES };
    }

    // Whether this token is the listed world's.
    async owns(id, token) {
        if (typeof id !== 'string' || typeof token !== 'string' || !TOKEN.test(token)) return false;
        this.expire();
        const known = this.worlds.get(id);
        return Boolean(known) && known.token === (await this.hash(token));
    }

    // 1.5.0.5.4: a guest asks a listed host to punch towards it. `address` is the guest's, as the
    // platform saw it; the body says the outside port of the guest's tunnel socket and the key both
    // sides will send each other. The answer names the host's address and port, and `message` is
    // what the platform hands the host over its open line.
    knock(address, body) {
        const { id, key } = body;
        if (typeof id !== 'string' || !WORLD_ID.test(id) || typeof key !== 'string' || !KEY.test(key)
            || !port(body.port)) return { ok: false, error: 'bad knock' };
        if (!listable(address)) return { ok: false, error: 'only a public internet address can knock', address };
        this.expire();
        const world = this.worlds.get(id);
        if (!world) return { ok: false, error: 'this world is not listed any more' };
        if (!world.tunnel) return { ok: false, error: 'this host has no tunnel' };
        const now = this.now();
        const times = (this.knocks.get(address) || []).filter((at) => at > now - KNOCKS_IN);
        if (times.length >= KNOCKS) return { ok: false, error: 'too many knocks: wait a minute' };
        times.push(now);
        this.knocks.set(address, times);
        if (this.knocks.size > 4 * MAX_WORLDS)
            for (const [who, when] of this.knocks) if (when[when.length - 1] <= now - KNOCKS_IN) this.knocks.delete(who);
        // A guest behind the same router as the host (the same internet address): its home-network
        // address goes to the host too, and to nobody else, so the two meet without the router.
        const home = address === world.address && typeof body.lan === 'string' && homely(body.lan) && port(body.lan_port)
            ? { lan: body.lan, lan_port: body.lan_port } : {};
        return { ok: true, address: world.address, port: world.tunnel,
                 message: { knock: { address, port: body.port, key, ...home } } };
    }
}
