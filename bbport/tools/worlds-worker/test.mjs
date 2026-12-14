// node --test tools/worlds-worker/test.mjs : the rules of tests/test_worlds_directory.py, on directory.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { Directory, listable, EXPIRES, PER_ADDRESS } from './directory.mjs';

const A = 'a'.repeat(16), TA = '1'.repeat(32), TB = '2'.repeat(32);
const make = () => { const c = { t: 1000 }; return [new Directory(() => c.t, (x) => createHash('sha256').update(x).digest('hex')), c]; };
const put = (d, over = {}, address = '8.8.4.4') => d.announce(address, { id: A, token: TA, name: 'Wraith', release: '1.5.0', ...over });

test('listed with the caller address; body address ignored', async () => {
    const [d] = make();
    assert.deepEqual(await put(d, { address: '1.2.3.4' }), { ok: true, address: '8.8.4.4', expires: EXPIRES, changed: true });
    assert.deepEqual(d.listing().worlds, [{ id: A, name: 'Wraith', address: '8.8.4.4', release: '1.5.0', age: 0 }]);
});
test('only public addresses', async () => {
    for (const a of ['192.168.1.5', '10.0.0.1', '100.112.83.115', '127.0.0.1', 'nonsense', '::1', '', '999.1.1.1', '172.20.1.1', '169.254.1.1', '224.0.0.1'])
        assert.equal(listable(a), false, a);
    for (const a of ['8.8.4.4', '26.1.2.3', '100.63.0.1', '172.32.0.1']) assert.equal(listable(a), true, a);
    const [d] = make();
    assert.equal((await put(d, {}, '192.168.1.5')).ok, false);
});
test('bad names, ids, tokens', async () => {
    const [d] = make();
    for (const name of ['ab', 'x'.repeat(17), 'bad name', '<script>', '', null, 5]) assert.equal((await put(d, { name })).ok, false);
    assert.equal((await put(d, { id: 'XYZ' })).ok, false);
    assert.equal((await put(d, { token: 'short' })).ok, false);
    assert.equal((await put(d, { release: '1.5.0 <b>' })).ok, false);
    assert.deepEqual(d.listing().worlds, []);
});
test('expires and renews', async () => {
    const [d, c] = make();
    await put(d); c.t += EXPIRES - 1; assert.equal(d.listing().worlds.length, 1);
    await put(d); c.t += EXPIRES - 1; assert.equal(d.listing().worlds[0].age, EXPIRES - 1);
    c.t += 2; assert.deepEqual(d.listing().worlds, []);
});
test('only the token renews or withdraws; token not listed', async () => {
    const [d] = make();
    await put(d);
    assert.equal((await put(d, { token: TB, name: 'Thief' })).ok, false);
    assert.equal(d.listing().worlds[0].name, 'Wraith');
    assert.equal('token' in d.listing().worlds[0], false);
    assert.deepEqual(await d.withdraw({ id: A, token: TB }), { ok: false });
    assert.deepEqual(await d.withdraw({ id: A, token: TA }), { ok: true });
    assert.deepEqual(d.listing().worlds, []);
});
test('caps', async () => {
    const [d] = make();
    for (let n = 0; n < PER_ADDRESS; n++) assert.equal((await put(d, { id: n.toString(16).padStart(16, '0') })).ok, true);
    assert.equal((await put(d, { id: 'f'.repeat(16) })).ok, false);
    assert.equal((await put(d, { id: 'f'.repeat(16) }, '8.8.8.8')).ok, true);
});

// --- 1.5.0.5.4: the tunnel's port and the knock ---
import { KNOCKS, KNOCKS_IN } from './directory.mjs';
const KEY = 'ab'.repeat(16);
test('a tunnel port is listed, a bad one refused, and a change is told to the keeper', async () => {
    const [d] = make();
    assert.equal((await put(d, { tunnel: 80 })).ok, false);
    assert.equal((await put(d, { tunnel: '40001' })).ok, false);
    assert.equal((await put(d, { tunnel: 40001 })).changed, true);
    assert.equal((await put(d, { tunnel: 40001 })).changed, undefined);
    assert.equal((await put(d, { tunnel: 40002 })).changed, true);
    assert.equal(d.listing().worlds[0].tunnel, 40002);
    const [e] = make();
    await put(e);
    assert.equal('tunnel' in e.listing().worlds[0], false);
});
test('a knock is handed on with the address the platform saw', async () => {
    const [d] = make();
    await put(d, { tunnel: 40001 });
    assert.deepEqual(d.knock('9.9.9.9', { id: A, port: 50123, key: KEY, address: '1.1.1.1' }),
        { ok: true, address: '8.8.4.4', port: 40001, message: { knock: { address: '9.9.9.9', port: 50123, key: KEY } } });
});
test('knocks that are refused', async () => {
    const [d, c] = make();
    await put(d);
    assert.equal(d.knock('9.9.9.9', { id: A, port: 50123, key: KEY }).error, 'this host has no tunnel');
    await put(d, { tunnel: 40001 });
    assert.equal(d.knock('192.168.1.9', { id: A, port: 50123, key: KEY }).ok, false);
    assert.equal(d.knock('9.9.9.9', { id: 'b'.repeat(16), port: 50123, key: KEY }).ok, false);
    for (const bad of [{ port: 80 }, { port: '50123' }, { key: 'short' }, { key: 5 }, { id: 7 }])
        assert.equal(d.knock('9.9.9.9', { id: A, port: 50123, key: KEY, ...bad }).ok, false);
    for (let n = 0; n < KNOCKS; n++) assert.equal(d.knock('9.9.9.9', { id: A, port: 50123, key: KEY }).ok, true);
    assert.equal(d.knock('9.9.9.9', { id: A, port: 50123, key: KEY }).ok, false, 'too many');
    assert.equal(d.knock('9.9.9.10', { id: A, port: 50123, key: KEY }).ok, true, 'another address may');
    c.t += KNOCKS_IN + 1;
    await put(d, { tunnel: 40001 });
    assert.equal(d.knock('9.9.9.9', { id: A, port: 50123, key: KEY }).ok, true, 'and again a minute later');
    c.t += EXPIRES + 1;
    assert.equal(d.knock('9.9.9.9', { id: A, port: 50123, key: KEY }).error, 'this world is not listed any more');
});
test('the host line is for the token that listed the world', async () => {
    const [d] = make();
    await put(d);
    assert.equal(await d.owns(A, TA), true);
    assert.equal(await d.owns(A, TB), false);
    assert.equal(await d.owns('b'.repeat(16), TA), false);
    assert.equal(await d.owns(A, null), false);
});
test('a guest behind the same router hands its home address to the host only', async () => {
    const [d] = make();
    await put(d, { tunnel: 40001 });
    const same = d.knock('8.8.4.4', { id: A, port: 50123, key: KEY, lan: '192.168.1.70', lan_port: 51000 });
    assert.deepEqual(same.message.knock, { address: '8.8.4.4', port: 50123, key: KEY, lan: '192.168.1.70', lan_port: 51000 });
    assert.equal('lan' in same, false);
    const other = d.knock('9.9.9.9', { id: A, port: 50123, key: KEY, lan: '192.168.1.70', lan_port: 51000 });
    assert.deepEqual(other.message.knock, { address: '9.9.9.9', port: 50123, key: KEY });
    for (const bad of [{ lan: '8.8.8.8' }, { lan: 'x' }, { lan: 5 }, { lan_port: 80 }, { lan: '192.168.1.999' }])
        assert.equal('lan' in d.knock('8.8.4.4', { id: A, port: 50123, key: KEY, lan: '192.168.1.70', lan_port: 51000, ...bad }).message.knock, false);
});
test('a host says how many hunters it holds; the count changes without a write', async () => {
    const [d] = make();
    assert.equal((await put(d, { players: 2 })).changed, true);
    assert.equal(d.listing().worlds[0].players, 2);
    assert.equal((await put(d, { players: 3 })).changed, undefined);
    assert.equal(d.listing().worlds[0].players, 3);
    assert.equal((await put(d, { players: 0 })).ok, true);
    assert.equal(d.listing().worlds[0].players, 0);
    await put(d);
    assert.equal('players' in d.listing().worlds[0], false);
    for (const bad of [-1, 100, 2.5, '2', null]) assert.equal((await put(d, { players: bad })).ok, false, String(bad));
});
