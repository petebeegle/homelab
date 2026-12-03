import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';

// Run against the real libsql client: tools/vpn's pinned copy (`npm ci --prefix tools/vpn`),
// or the one inside the wg-easy image.
const pinned = new URL('./node_modules/@libsql/client/lib-esm/node.js', import.meta.url);
const library = process.env.WG_TEST_LIBSQL
  || (existsSync(pinned) ? fileURLToPath(pinned) : '/app/server/node_modules/@libsql/client/lib-esm/node.js');
const { createClient } = await import(pathToFileURL(resolve(library)).href);
const manifest = await readFile(process.env.WG_TEST_CONFIG || 'kubernetes/infra/network/vpn/global-config.yaml', 'utf8');
const source = manifest.split('  reconcile-wg-easy-defaults.mjs: |\n')[1]
  .split('\n').map(line => line.replace(/^    /, '')).join('\n')
  .replace('/app/server/node_modules/@libsql/client/lib-esm/node.js', pathToFileURL(resolve(library)).href);
const root = await mkdtemp(join(tmpdir(), 'wg-defaults-'));
const script = join(root, 'reconcile.mjs');
await writeFile(script, source);
// The interface hooks wg-easy 15 creates, as they are in production.
const POST_UP = 'iptables-nft -t nat -A POSTROUTING -s {{ipv4Cidr}} -o {{device}} -j MASQUERADE; iptables-nft -A FORWARD -i wg0 -j ACCEPT; iptables-nft -A FORWARD -o wg0 -j ACCEPT;';
const POST_DOWN = 'iptables-nft -t nat -D POSTROUTING -s {{ipv4Cidr}} -o {{device}} -j MASQUERADE; iptables-nft -D FORWARD -i wg0 -j ACCEPT; iptables-nft -D FORWARD -o wg0 -j ACCEPT;';
const clamp = (op, mss4, mss6) => ['-i', '-o'].flatMap(dir => [
  `iptables-nft -t mangle -${op} FORWARD ${dir} wg0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss ${mss4};`,
  `ip6tables-nft -t mangle -${op} FORWARD ${dir} wg0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss ${mss6};`,
]);
let passed = 0;
async function test(name, fn) {
  const directory = await mkdtemp(join(root, 'case-'));
  const path = join(directory, 'test.db');
  const db = createClient({ url: 'file:' + path });
  try {
    await db.execute(`CREATE TABLE user_configs_table (id TEXT PRIMARY KEY, host TEXT, port INTEGER,
      default_allowed_ips TEXT, default_dns TEXT, default_mtu INTEGER)`);
    await db.execute(`INSERT INTO user_configs_table VALUES
      ('wg0', 'old.example.net', 30000, '["192.168.40.0/24"]', '["192.168.40.250"]', 1420),
      ('untouched', 'other.example.net', 12345, '[]', '[]', 1420)`);
    await db.execute('CREATE TABLE interfaces_table (name TEXT PRIMARY KEY, mtu INTEGER, private_key TEXT)');
    await db.execute("INSERT INTO interfaces_table VALUES ('wg0', 1420, 'interface-key-preserve'), ('untouched', 1420, 'other-key')");
    await db.execute('CREATE TABLE hooks_table (id TEXT PRIMARY KEY, pre_up TEXT, post_up TEXT, pre_down TEXT, post_down TEXT)');
    await db.execute({ sql: "INSERT INTO hooks_table VALUES ('wg0', '', ?, '', ?), ('untouched', '', 'other-up', '', 'other-down')", args: [POST_UP, POST_DOWN] });
    await db.execute('CREATE TABLE clients_table (id INTEGER, private_key TEXT, mtu INTEGER)');
    await db.execute("INSERT INTO clients_table VALUES (1, 'test-key-preserve', 1420)");
    const run = (extra = {}) => spawnSync(process.execPath, [script], { encoding: 'utf8', env: {
      ...process.env, WG_EASY_DB_PATH: path, WG_EASY_CONFIG_ID: 'wg0',
      WG_EASY_HOST: 'new.example.net', WG_EASY_DEFAULT_ALLOWED_IPS: '192.168.40.0/24',
      WG_EASY_DEFAULT_DNS: '192.168.40.250', WG_EASY_MTU: '1280', ...extra,
    }});
    await fn({ db, run, path });
    console.log('PASS ' + name);
    passed++;
  } finally { db.close(); }
}
try {
  await test('corrects stale host and preserves port, peers, and unrelated config', async ({ db, run }) => {
    const beforePeers = (await db.execute('SELECT * FROM clients_table')).rows;
    const beforeOther = (await db.execute("SELECT * FROM user_configs_table WHERE id='untouched'")).rows;
    const result = run();
    assert.equal(result.status, 0, result.stderr);
    const row = (await db.execute("SELECT * FROM user_configs_table WHERE id='wg0'")).rows[0];
    assert.equal(row.host, 'new.example.net');
    assert.equal(row.port, 30000);
    assert.equal(row.default_allowed_ips, '["192.168.40.0/24"]');
    assert.equal(row.default_dns, '["192.168.40.250"]');
    assert.deepEqual((await db.execute('SELECT * FROM clients_table')).rows, beforePeers);
    assert.deepEqual((await db.execute("SELECT * FROM user_configs_table WHERE id='untouched'")).rows, beforeOther);
  });
  await test('second reconciliation performs no database update', async ({ db, run }) => {
    assert.equal(run().status, 0);
    for (const table of ['user_configs_table', 'interfaces_table', 'hooks_table']) {
      await db.execute(`CREATE TRIGGER reject_${table} BEFORE UPDATE ON ${table} BEGIN SELECT RAISE(FAIL, 'unexpected write'); END`);
    }
    const result = run();
    assert.equal(result.status, 0, result.stderr);
  });
  await test('still corrects DNS and allowed IP defaults together with host', async ({ db, run }) => {
    const result = run({ WG_EASY_DEFAULT_DNS: '192.0.2.53', WG_EASY_DEFAULT_ALLOWED_IPS: '192.0.2.0/24' });
    assert.equal(result.status, 0, result.stderr);
    const row = (await db.execute("SELECT * FROM user_configs_table WHERE id='wg0'")).rows[0];
    assert.equal(row.host, 'new.example.net');
    assert.equal(row.default_dns, '["192.0.2.53"]');
    assert.equal(row.default_allowed_ips, '["192.0.2.0/24"]');
  });
  await test('sets the MTU on the interface and for new clients, not on existing clients', async ({ db, run }) => {
    const beforeOther = (await db.execute("SELECT * FROM interfaces_table WHERE name='untouched'")).rows;
    const result = run();
    assert.equal(result.status, 0, result.stderr);
    assert.equal((await db.execute("SELECT default_mtu FROM user_configs_table WHERE id='wg0'")).rows[0].default_mtu, 1280);
    const iface = (await db.execute("SELECT * FROM interfaces_table WHERE name='wg0'")).rows[0];
    assert.equal(iface.mtu, 1280);
    assert.equal(iface.private_key, 'interface-key-preserve');
    assert.deepEqual((await db.execute("SELECT * FROM interfaces_table WHERE name='untouched'")).rows, beforeOther);
    assert.equal((await db.execute('SELECT mtu FROM clients_table')).rows[0].mtu, 1420);
  });
  await test('adds TCP MSS clamping to the interface hooks, once', async ({ db, run }) => {
    assert.equal(run().status, 0);
    assert.equal(run().status, 0);
    const hooks = (await db.execute("SELECT * FROM hooks_table WHERE id='wg0'")).rows[0];
    assert.equal(hooks.post_up, POST_UP + ' ' + clamp('A', 1240, 1220).join(' '));
    assert.equal(hooks.post_down, POST_DOWN + ' ' + clamp('D', 1240, 1220).join(' '));
    assert.deepEqual((await db.execute("SELECT post_up, post_down FROM hooks_table WHERE id='untouched'")).rows[0],
      { post_up: 'other-up', post_down: 'other-down' });
  });
  await test('a new MTU replaces the clamping for the old one', async ({ db, run }) => {
    assert.equal(run().status, 0);
    assert.equal(run({ WG_EASY_MTU: '1360' }).status, 0);
    const hooks = (await db.execute("SELECT * FROM hooks_table WHERE id='wg0'")).rows[0];
    assert.equal(hooks.post_up, POST_UP + ' ' + clamp('A', 1320, 1300).join(' '));
    assert.equal(hooks.post_down, POST_DOWN + ' ' + clamp('D', 1320, 1300).join(' '));
  });
  await test('rejects an invalid MTU without modifying the database', async ({ db, run }) => {
    for (const mtu of ['', 'abc', '1279.5', '500', '9001']) {
      const before = [(await db.execute('SELECT * FROM user_configs_table')).rows, (await db.execute('SELECT * FROM hooks_table')).rows];
      assert.notEqual(run({ WG_EASY_MTU: mtu }).status, 0, mtu);
      assert.deepEqual([(await db.execute('SELECT * FROM user_configs_table')).rows, (await db.execute('SELECT * FROM hooks_table')).rows], before, mtu);
    }
  });
  await test('rejects a missing host without modifying the database', async ({ db, run }) => {
    const before = (await db.execute('SELECT * FROM user_configs_table')).rows;
    assert.notEqual(run({ WG_EASY_HOST: '' }).status, 0);
    assert.deepEqual((await db.execute('SELECT * FROM user_configs_table')).rows, before);
  });
  await test('fresh installation without a database is left to wg-easy setup', async ({ run, path }) => {
    const result = run({ WG_EASY_DB_PATH: path + '.absent' });
    assert.equal(result.status, 0, result.stderr);
  });
  await test('missing wg0 row does not overwrite other configurations', async ({ db, run }) => {
    await db.execute("DELETE FROM user_configs_table WHERE id='wg0'");
    const before = (await db.execute('SELECT * FROM user_configs_table')).rows;
    const result = run();
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual((await db.execute('SELECT * FROM user_configs_table')).rows, before);
  });
  console.log(passed + ' tests passed');
} finally { await rm(root, { recursive: true, force: true }); }
