// SPDX-License-Identifier: GPL-3.0-or-later
// The worlds directory's rules, the same as tools/worlds_directory.py (its tests are this file's
// specification; tools/worlds-worker/test.mjs runs the same cases). No platform calls in here.
export const EXPIRES = 150, PER_ADDRESS = 3, MAX_WORLDS = 500, MAX_BODY = 2048;
const NAME = /^[A-Za-z0-9_-]{3,16}$/, WORLD_ID = /^[0-9a-f]{16,32}$/, TOKEN = /^[0-9a-f]{16,64}$/;
const RELEASE = /^[0-9A-Za-z.+-]{1,24}$/;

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

export class Directory {
    // now(): seconds; hash(token): a hex digest (async allowed).
    constructor(now, hash) {
        this.now = now;
        this.hash = hash;
        this.worlds = new Map();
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
        this.worlds.set(id, { name, address, release, token: hashed, seen: this.now() });
        return { ok: true, address, expires: EXPIRES };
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
            id, name: w.name, address: w.address, release: w.release, age: Math.floor(now - w.seen) }));
        worlds.sort((x, y) => x.age - y.age);
        return { worlds, expires: EXPIRES };
    }
}
