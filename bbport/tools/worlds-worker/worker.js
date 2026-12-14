// SPDX-License-Identifier: GPL-3.0-or-later
// The worlds directory of Yharnam Together on Cloudflare Workers (free plan): one Durable Object.
// The caller's address is CF-Connecting-IP, which Cloudflare sets and a caller cannot forge.
//
// 1.5.0.5.4: a host with a tunnel keeps one WebSocket open here (GET /host), and a guest's knock
// (POST /knock) is handed to it at once, so both can punch towards each other. The WebSockets
// hibernate: the object sleeps between events and costs nothing while it waits. A sleeping object
// forgets its memory, so the list is kept in the object's storage too: written when an entry is
// new or changes, and otherwise every WRITE_EVERY seconds, not at every renewal. After a wake an
// entry counts as renewed WRITE_EVERY seconds after its last write at most, so a host that went
// away without a word is gone within EXPIRES + WRITE_EVERY seconds. (The first version counted
// every entry as just renewed at each wake: a dead entry never left the list, 2026-12-13.)
import { DurableObject } from 'cloudflare:workers';
import { Directory, MAX_BODY } from './directory.mjs';

const WRITE_EVERY = 300;

async function sha256(text) {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

const json = (payload, status = 200) => new Response(JSON.stringify(payload), {
    status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } });

export class Worlds extends DurableObject {
    constructor(ctx, env) {
        super(ctx, env);
        this.directory = new Directory(() => Date.now() / 1000, sha256);
        this.kept = new Map();   // id -> when its entry was last written to storage
        // A host's "ping" is answered "pong" without waking the object.
        ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair('ping', 'pong'));
        ctx.blockConcurrencyWhile(async () => {
            const kept = await ctx.storage.list({ prefix: 'w:' });
            const now = Date.now() / 1000;
            for (const [key, { kept: written = 0, ...world }] of kept) {
                this.kept.set(key.slice(2), written);
                this.directory.worlds.set(key.slice(2), { ...world, seen: Math.min(now, written + WRITE_EVERY) });
            }
        });
    }

    // The storage follows the list: what expired or was withdrawn goes, what changed is written.
    async keep(id) {
        const world = this.directory.worlds.get(id);
        if (world) {
            const now = Date.now() / 1000;
            this.kept.set(id, now);
            await this.ctx.storage.put('w:' + id, { ...world, kept: now });
        } else {
            this.kept.delete(id);
            await this.ctx.storage.delete('w:' + id);
        }
    }

    async forget() {
        const before = [...this.directory.worlds.keys()];
        this.directory.expire();
        const gone = before.filter((id) => !this.directory.worlds.has(id));
        if (gone.length) await this.ctx.storage.delete(gone.map((id) => 'w:' + id));
        for (const id of gone) this.kept.delete(id);
        for (const id of gone) for (const socket of this.ctx.getWebSockets(id)) socket.close(1000, 'not listed');
    }

    async fetch(request) {
        const url = new URL(request.url);
        const caller = request.headers.get('CF-Connecting-IP') || '';
        await this.forget();
        if (request.method === 'GET' && url.pathname === '/worlds') return json(this.directory.listing());
        if (request.method === 'GET' && url.pathname === '/')
            return json({ service: 'Yharnam Together worlds directory', version: 3 });
        if (request.method === 'GET' && url.pathname === '/host') {
            if (request.headers.get('Upgrade') !== 'websocket') return json({ ok: false, error: 'a WebSocket is expected' }, 426);
            const id = url.searchParams.get('id') || '';
            if (!(await this.directory.owns(id, request.headers.get('X-World-Token') || '')))
                return json({ ok: false, error: "not this world's host" }, 403);
            for (const old of this.ctx.getWebSockets(id)) old.close(1000, 'replaced');
            const pair = new WebSocketPair();
            this.ctx.acceptWebSocket(pair[1], [id]);
            return new Response(null, { status: 101, webSocket: pair[0] });
        }
        if (request.method !== 'POST') return json({ ok: false, error: 'not found' }, 404);
        const text = await request.text();
        if (text.length === 0 || text.length > MAX_BODY) return json({ ok: false, error: 'bad size' }, 413);
        let body = null;
        try { body = JSON.parse(text); } catch { body = null; }
        if (body === null || typeof body !== 'object' || Array.isArray(body))
            return json({ ok: false, error: 'not JSON' }, 400);
        if (url.pathname === '/announce') {
            const { changed, ...answer } = await this.directory.announce(caller, body);
            if (answer.ok && (changed || Date.now() / 1000 - (this.kept.get(body.id) || 0) >= WRITE_EVERY))
                await this.keep(body.id);
            return json(answer);
        }
        if (url.pathname === '/withdraw') {
            const answer = await this.directory.withdraw(body);
            if (answer.ok) {
                await this.keep(body.id);
                for (const socket of this.ctx.getWebSockets(body.id)) socket.close(1000, 'withdrawn');
            }
            return json(answer);
        }
        if (url.pathname === '/knock') {
            const { message, ...answer } = this.directory.knock(caller, body);
            if (!answer.ok) return json(answer);
            const lines = this.ctx.getWebSockets(body.id);
            if (!lines.length) return json({ ok: false, error: 'the host is not waiting for guests right now' });
            for (const line of lines) line.send(JSON.stringify(message));
            return json(answer);
        }
        return json({ ok: false, error: 'not found' }, 404);
    }

    // A host says nothing but "ping" (answered above without a wake); anything else is ignored.
    async webSocketMessage() {}

    async webSocketClose(socket, code) {
        try { socket.close(code === 1005 || code === 1006 ? 1000 : code, 'closed'); } catch { /* it is closed */ }
    }
}

export default {
    async fetch(request, env) {
        const length = Number(request.headers.get('Content-Length') || '0');
        if (length > MAX_BODY) return json({ ok: false, error: 'bad size' }, 413);
        return env.WORLDS.get(env.WORLDS.idFromName('worlds')).fetch(request);
    },
};
