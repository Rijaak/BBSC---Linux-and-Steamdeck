// SPDX-License-Identifier: GPL-3.0-or-later
// The worlds directory of Yharnam Together on Cloudflare Workers (free plan): one Durable Object
// holds the list in memory. Nothing is stored: when Cloudflare restarts the object the list is
// empty until the hosts' next announcements, a minute at most.
// The caller's address is CF-Connecting-IP, which Cloudflare sets and a caller cannot forge.
import { DurableObject } from 'cloudflare:workers';
import { Directory, MAX_BODY } from './directory.mjs';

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
    }

    async fetch(request) {
        const url = new URL(request.url);
        if (request.method === 'GET' && url.pathname === '/worlds') return json(this.directory.listing());
        if (request.method === 'GET' && url.pathname === '/')
            return json({ service: 'Yharnam Together worlds directory', version: 1 });
        if (request.method !== 'POST') return json({ ok: false, error: 'not found' }, 404);
        const text = await request.text();
        if (text.length === 0 || text.length > MAX_BODY) return json({ ok: false, error: 'bad size' }, 413);
        let body = null;
        try { body = JSON.parse(text); } catch { body = null; }
        if (body === null || typeof body !== 'object' || Array.isArray(body))
            return json({ ok: false, error: 'not JSON' }, 400);
        if (url.pathname === '/announce')
            return json(await this.directory.announce(request.headers.get('CF-Connecting-IP') || '', body));
        if (url.pathname === '/withdraw') return json(await this.directory.withdraw(body));
        return json({ ok: false, error: 'not found' }, 404);
    }
}

export default {
    async fetch(request, env) {
        const length = Number(request.headers.get('Content-Length') || '0');
        if (length > MAX_BODY) return json({ ok: false, error: 'bad size' }, 413);
        return env.WORLDS.get(env.WORLDS.idFromName('worlds')).fetch(request);
    },
};
