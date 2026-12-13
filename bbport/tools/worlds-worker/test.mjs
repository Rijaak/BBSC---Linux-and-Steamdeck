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
    assert.deepEqual(await put(d, { address: '1.2.3.4' }), { ok: true, address: '8.8.4.4', expires: EXPIRES });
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
