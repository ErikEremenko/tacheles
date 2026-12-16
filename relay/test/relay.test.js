import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { afterEach, beforeEach, describe, it } from 'node:test';

import worker, * as entrypoint from '../src/index.js';
import {
  LIMITS,
  MAX_BODY_BYTES,
  bearer,
  counterKeys,
  forwardHeaders,
  hasUpstreamKey,
  logLine,
  relayToken,
  responseHeaders,
  retryAfter,
  route,
  tokenHash,
  tooLarge,
} from '../src/relay.js';

// --------------------------------------------------------------------------- routing

describe('routing', () => {
  it('serves the two endpoints a dictation client uses, and health', () => {
    assert.equal(route('POST', '/v1/audio/transcriptions').kind, 'transcription');
    assert.equal(route('GET', '/v1/models').kind, 'models');
    assert.equal(route('GET', '/healthz').kind, 'health');
    assert.equal(route('GET', '/').kind, 'about');
  });

  it('serves nothing else, including the rest of the OpenAI API', () => {
    for (const [method, path] of [
      ['POST', '/v1/chat/completions'],
      ['POST', '/v1/responses'],
      ['GET', '/v1/audio/transcriptions'],
      ['POST', '/v1/models'],
      ['POST', '/'],
      ['GET', '/v1/audio/transcriptions/../chat/completions'],
      ['POST', '/v2/responses'],
      ['GET', '/v2/audio/transcriptions'],
      ['POST', '/v2/models'],
    ]) {
      assert.equal(route(method, path), null, `${method} ${path}`);
    }
  });
});

// --------------------------------------------------------------------------- tokens

describe('device tokens', () => {
  it('reads the relay token from its own header, never from Authorization', () => {
    assert.equal(relayToken(new Headers({ 'x-relay-token': 'dev-token' })), 'dev-token');
    assert.equal(relayToken(new Headers({ 'x-relay-token': '  dev-token  ' })), 'dev-token');
    assert.equal(relayToken(new Headers({ 'x-relay-token': '' })), null);
    // An OpenAI key in Authorization is not this relay's access token.
    assert.equal(relayToken(new Headers({ authorization: 'Bearer sk-abc' })), null);
  });

  it('notices whether an OpenAI key was sent, without looking at it', () => {
    assert.equal(hasUpstreamKey(new Headers({ authorization: 'Bearer sk-abc' })), true);
    assert.equal(hasUpstreamKey(new Headers({ authorization: 'Basic nope' })), false);
    assert.equal(hasUpstreamKey(new Headers()), false);
  });

  it('reads a bearer token and nothing else', () => {
    assert.equal(bearer('Bearer abc123'), 'abc123');
    assert.equal(bearer('bearer abc123'), 'abc123');
    assert.equal(bearer('  Bearer   abc123  '), 'abc123');
    assert.equal(bearer('Basic abc123'), null);
    assert.equal(bearer('abc123'), null);
    assert.equal(bearer(''), null);
    assert.equal(bearer(null), null);
  });

  it('stores only a hash, so the namespace holds no usable credential', async () => {
    const hash = await tokenHash('a-device-token');
    assert.match(hash, /^[0-9a-f]{64}$/);
    assert.ok(!hash.includes('a-device-token'));
    assert.equal(hash, await tokenHash('a-device-token'));
    assert.notEqual(hash, await tokenHash('a-device-tokeN'));
  });
});

// --------------------------------------------------------------------------- limits

describe('rate limiting', () => {
  it('counts each window separately and buckets by time', () => {
    const keys = counterKeys('abc', 1765800000000);
    assert.deepEqual(
      keys.map((k) => k.name),
      ['hour', 'day'],
    );
    assert.ok(keys.every((k) => k.key.startsWith('rate:abc:')));
    // An hour later, the hour bucket moves and the day bucket does not.
    const later = counterKeys('abc', 1765800000000 + 3600_000);
    assert.notEqual(keys[0].key, later[0].key);
    assert.equal(keys[1].key, later[1].key);
  });

  it('says how long until the window rolls over', () => {
    const wait = retryAfter('hour', 1765800000000);
    assert.ok(wait > 0 && wait <= 3600, `${wait}`);
    assert.ok(retryAfter('day', 1765800000000) <= 86400);
  });

  it('keeps a limit on every window, because it is the only cost guard', () => {
    assert.ok(LIMITS.length >= 2);
    assert.ok(LIMITS.every((l) => l.max > 0 && l.seconds > 0));
  });
});

// --------------------------------------------------------------------------- body size

describe('upload size', () => {
  it('accepts a dictation and refuses a file', () => {
    assert.equal(tooLarge(String(900 * 1024)), null);
    assert.equal(tooLarge(String(MAX_BODY_BYTES)), null);
    assert.match(tooLarge(String(MAX_BODY_BYTES + 1)), /over the 25 MB limit/);
  });

  it('does not refuse a request that simply did not declare a length', () => {
    assert.equal(tooLarge(null), null);
    assert.equal(tooLarge(''), null);
  });

  it('refuses a length that is not a number rather than trusting it', () => {
    assert.match(tooLarge('abc'), /not a number/);
    assert.match(tooLarge('-1'), /not a number/);
  });
});

// --------------------------------------------------------------------------- headers

describe('headers', () => {
  it("forwards the caller's own OpenAI key untouched, and strips the relay's own token", () => {
    const out = forwardHeaders(
      new Headers({
        authorization: 'Bearer sk-the-callers-own-key',
        'x-relay-token': 'the-device-token',
        'content-type': 'multipart/form-data; boundary=xyz',
        'cf-connecting-ip': '203.0.113.9',
        'x-forwarded-for': '203.0.113.9',
      }),
    );
    // The relay holds no key of its own; the caller's goes through as it came.
    assert.equal(out.get('authorization'), 'Bearer sk-the-callers-own-key');
    // The access token is this relay's business and means nothing to OpenAI.
    assert.equal(out.get('x-relay-token'), null);
    // The boundary has to survive or the multipart body is unparseable upstream.
    assert.equal(out.get('content-type'), 'multipart/form-data; boundary=xyz');
    assert.equal(out.get('cf-connecting-ip'), null);
    assert.equal(out.get('x-forwarded-for'), null);
  });

  it('does not pass the caller IP upstream', () => {
    const out = forwardHeaders(new Headers({ 'cf-ipcountry': 'DE', 'cf-ray': 'abc' }));
    assert.equal(out.get('cf-ipcountry'), null);
    assert.equal(out.get('cf-ray'), null);
  });

  it('strips the organisation OpenAI names in its response', () => {
    const out = responseHeaders(
      new Headers({
        'content-type': 'application/json',
        'openai-organization': 'org-private',
        'set-cookie': 'a=b',
      }),
    );
    assert.equal(out.get('content-type'), 'application/json');
    assert.equal(out.get('openai-organization'), null);
    assert.equal(out.get('set-cookie'), null);
  });
});

// --------------------------------------------------------------------------- logging

describe('logging', () => {
  it('records what happened and never what was said', () => {
    const line = logLine({ kind: 'transcription', label: 'macbook', status: 200, bytes: 9123, ms: 812 });
    assert.equal(line, 'transcription label=macbook status=200 size=9123B 812ms');
    assert.ok(!line.includes('Bearer'));
  });
});

// --------------------------------------------------------------------------- the handler

function fakeEnv({ tokens = {}, counters = {} } = {}) {
  const store = new Map(Object.entries(counters));
  for (const [hash, device] of Object.entries(tokens)) {
    store.set(`token:${hash}`, JSON.stringify(device));
  }
  return {
    puts: [],
    DEVICE_TOKENS: {
      async get(key, options) {
        const raw = store.get(key);
        if (raw === undefined) return null;
        return options?.type === 'json' ? JSON.parse(raw) : raw;
      },
      async put(key, value) {
        store.set(key, value);
      },
    },
    store,
  };
}

const upstreamCalls = [];
const realFetch = globalThis.fetch;

beforeEach(() => {
  globalThis.fetch = async () => { throw new Error('Unexpected upstream fetch'); };
});

function stubUpstream(response = new Response('{"data":[]}', { status: 200 })) {
  globalThis.fetch = async (url, init) => {
    upstreamCalls.push({ url: String(url), init });
    return response;
  };
}

afterEach(() => {
  globalThis.fetch = realFetch;
  upstreamCalls.length = 0;
});

const CALLER_KEY = 'sk-the-callers-own-key';

async function call(
  env,
  { method = 'GET', path = '/v1/models', token, key = CALLER_KEY, headers = {}, body } = {},
) {
  const all = { ...headers };
  if (token) all['x-relay-token'] = token;
  if (key) all.authorization = `Bearer ${key}`;
  return worker.fetch(
    new Request(`https://relay.example.com${path}`, { method, headers: all, body }),
    env,
    {},
  );
}

describe('the handler', () => {
  it('answers healthz without a token', async () => {
    const res = await call(fakeEnv(), { path: '/healthz', key: null });
    assert.equal(res.status, 200);
    assert.equal((await res.text()).trim(), 'ok');
  });

  it('says what it is at the root, to anyone, with no token', async () => {
    const res = await call(fakeEnv(), { path: '/', key: null });
    assert.equal(res.status, 200);
    // Compared with the line wrapping collapsed, so re-flowing the text cannot break the test
    // while leaving a promise out of it.
    const text = (await res.text()).replace(/\s+/g, ' ');
    for (const promise of [
      "the caller's own API key",
      'does not store audio, transcripts or keys',
      'Provided as is, without warranty',
      'operator is not responsible for content',
      "complying with OpenAI's terms",
    ]) {
      assert.ok(text.includes(promise), promise);
    }
  });

  it('404s any path it does not serve, before looking at the token', async () => {
    stubUpstream();
    const res = await call(fakeEnv(), { method: 'POST', path: '/v1/chat/completions', token: 'x' });
    assert.equal(res.status, 404);
    assert.equal(upstreamCalls.length, 0);
  });

  it('401s without a relay token and never calls upstream', async () => {
    stubUpstream();
    const res = await call(fakeEnv());
    assert.equal(res.status, 401);
    assert.match(await res.text(), /X-Relay-Token/);
    assert.equal(upstreamCalls.length, 0);
  });

  it('401s when the caller sent no OpenAI key of their own', async () => {
    stubUpstream();
    const hash = await tokenHash('good-token');
    const res = await call(fakeEnv({ tokens: { [hash]: { label: 'macbook' } } }), {
      token: 'good-token',
      key: null,
    });
    assert.equal(res.status, 401);
    assert.match(await res.text(), /holds none of its own/);
    assert.equal(upstreamCalls.length, 0);
  });

  it('holds no key of its own, so there is nothing on it worth stealing', async () => {
    stubUpstream();
    const hash = await tokenHash('good-token');
    const env = fakeEnv({ tokens: { [hash]: { label: 'macbook' } } });
    assert.equal(env.OPENAI_API_KEY, undefined);
    const res = await call(env, { token: 'good-token' });
    assert.equal(res.status, 200);
    assert.equal(upstreamCalls[0].init.headers.get('authorization'), `Bearer ${CALLER_KEY}`);
  });

  it('401s an unknown relay token and never calls upstream', async () => {
    stubUpstream();
    const res = await call(fakeEnv(), { token: 'not-a-real-token' });
    assert.equal(res.status, 401);
    assert.equal(upstreamCalls.length, 0);
  });

  it('lets a deliberately open relay through, but still puts a ceiling on it', async () => {
    stubUpstream();
    const env = fakeEnv();
    env.ALLOW_OPEN = 'true';
    const res = await call(env, {});
    assert.equal(res.status, 200);
    // Counted against a digest of the key presented, so an open relay is not unbounded.
    const counted = [...env.store.keys()].filter((k) => k.startsWith('rate:'));
    assert.equal(counted.length, LIMITS.length);
    // And the key itself is nowhere in the namespace, only its digest.
    assert.ok(![...env.store.keys()].some((k) => k.includes(CALLER_KEY)));
  });

  it('401s a token that has been revoked, without removing it', async () => {
    stubUpstream();
    const hash = await tokenHash('retired');
    const res = await call(fakeEnv({ tokens: { [hash]: { label: 'old-laptop', disabled: true } } }), {
      token: 'retired',
    });
    assert.equal(res.status, 401);
    assert.equal(upstreamCalls.length, 0);
  });

  it('forwards a known device to OpenAI with its own key', async () => {
    stubUpstream(new Response('{"data":[{"id":"gpt-transcribe"}]}', { status: 200 }));
    const hash = await tokenHash('good-token');
    const env = fakeEnv({ tokens: { [hash]: { label: 'macbook' } } });
    const res = await call(env, { token: 'good-token' });
    assert.equal(res.status, 200);
    assert.equal(upstreamCalls.length, 1);
    assert.equal(upstreamCalls[0].url, 'https://api.openai.com/v1/models');
    assert.equal(upstreamCalls[0].init.headers.get('authorization'), `Bearer ${CALLER_KEY}`);
    assert.equal(upstreamCalls[0].init.headers.get('x-relay-token'), null);
    assert.match(await res.text(), /gpt-transcribe/);
  });

  it('never attaches the managed key on v1, even for a managed token', async () => {
    stubUpstream();
    const hash = await tokenHash('invited-device');
    const env = fakeEnv({ tokens: { [hash]: { label: 'macbook', managed: true } } });
    env.OPENAI_API_KEY = 'test-owner-credential';
    const refused = await call(env, { token: 'invited-device', key: null });
    assert.equal(refused.status, 401);
    assert.equal(upstreamCalls.length, 0);
    const accepted = await call(env, { token: 'invited-device' });
    assert.equal(accepted.status, 200);
    assert.equal(upstreamCalls[0].init.headers.get('authorization'), `Bearer ${CALLER_KEY}`);
  });

  it('refuses an upload over the limit before sending any of it', async () => {
    stubUpstream();
    const hash = await tokenHash('good-token');
    const res = await call(fakeEnv({ tokens: { [hash]: { label: 'macbook' } } }), {
      method: 'POST',
      path: '/v1/audio/transcriptions',
      token: 'good-token',
      headers: { 'content-length': String(MAX_BODY_BYTES + 1) },
      body: 'x',
    });
    assert.equal(res.status, 413);
    assert.equal(upstreamCalls.length, 0);
  });

  it('429s once a window is used up, and says when it resets', async () => {
    stubUpstream();
    const hash = await tokenHash('good-token');
    const hourKey = counterKeys(hash)[0];
    const env = fakeEnv({
      tokens: { [hash]: { label: 'macbook' } },
      counters: { [hourKey.key]: String(hourKey.max) },
    });
    const res = await call(env, { token: 'good-token' });
    assert.equal(res.status, 429);
    assert.ok(Number(res.headers.get('retry-after')) > 0);
    assert.equal(upstreamCalls.length, 0);
  });

  it('counts a request that went through', async () => {
    stubUpstream();
    const hash = await tokenHash('good-token');
    const env = fakeEnv({ tokens: { [hash]: { label: 'macbook' } } });
    await call(env, { token: 'good-token' });
    for (const window of counterKeys(hash)) {
      assert.equal(await env.DEVICE_TOKENS.get(window.key), '1', window.name);
    }
  });

  it('turns an unreachable upstream into a 502 rather than a crash', async () => {
    globalThis.fetch = async () => {
      throw new Error('connection reset');
    };
    const hash = await tokenHash('good-token');
    const res = await call(fakeEnv({ tokens: { [hash]: { label: 'macbook' } } }), {
      token: 'good-token',
    });
    assert.equal(res.status, 502);
    assert.match(await res.text(), /api\.openai\.com/);
  });

  it('passes an upstream error back as it came, so the client can explain it', async () => {
    stubUpstream(new Response('{"error":{"message":"bad key"}}', { status: 401 }));
    const hash = await tokenHash('good-token');
    const res = await call(fakeEnv({ tokens: { [hash]: { label: 'macbook' } } }), {
      token: 'good-token',
    });
    assert.equal(res.status, 401);
    assert.match(await res.text(), /bad key/);
  });
});

async function managedEnv(t, devices = { 'invited-device': { label: 'laptop', managed: true } }) {
  const tokens = {};
  for (const [token, record] of Object.entries(devices)) tokens[await tokenHash(token)] = record;
  const env = fakeEnv({ tokens });
  const db = new DatabaseSync(':memory:');
  t.after(() => db.close());
  const storage = {
    sql: {
      exec(query, ...args) {
        const statement = db.prepare(query);
        if (statement.columns().length) {
          return { toArray: () => statement.all(...args) };
        }
        statement.run(...args);
      },
    },
    transactionSync(callback) {
      db.exec('BEGIN');
      try {
        const result = callback();
        db.exec('COMMIT');
        return result;
      } catch (error) {
        db.exec('ROLLBACK');
        throw error;
      }
    },
  };
  let limiter;
  env.MANAGED_LIMITS = {
    getByName() {
      limiter ??= new entrypoint.ManagedLimits({ storage }, env);
      return { fetch: (url, init) => limiter.fetch(new Request(url, init)) };
    },
  };
  env.OPENAI_API_KEY = 'test-owner-credential';
  return env;
}

function managedCall(env, options = {}) {
  return call(env, { path: '/v2/models', token: 'invited-device', key: null, ...options });
}

describe('managed mode', () => {
  it('uses the expiry index for cleanup on an existing counter table', (t) => {
    const db = new DatabaseSync(':memory:');
    t.after(() => db.close());
    db.exec(`
      CREATE TABLE counters (key TEXT PRIMARY KEY, used INTEGER NOT NULL, expires INTEGER NOT NULL);
      INSERT INTO counters VALUES ('expired', 1, 100), ('active', 2, 200);
    `);
    const ctx = { storage: { sql: db } };
    new entrypoint.ManagedLimits(ctx, {});
    new entrypoint.ManagedLimits(ctx, {});
    const cleanup = 'DELETE FROM counters WHERE expires <= ?';
    const plan = db.prepare(`EXPLAIN QUERY PLAN ${cleanup}`).all(100);
    assert.ok(plan.some(({ detail }) => detail.includes('USING INDEX counters_expires')));
    assert.equal(db.prepare(cleanup).run(100).changes, 1);
    assert.deepEqual(db.prepare('SELECT key FROM counters').all().map(({ key }) => key), ['active']);
  });

  it('uses the owner key on both v2 endpoints and never forwards caller credentials', async (t) => {
    const env = await managedEnv(t);
    const logs = t.mock.method(console, 'log', () => {});
    stubUpstream(new Response('{"data":[]}', {
      headers: { 'openai-organization': 'private-org', 'openai-project': 'private-project' },
    }));
    const models = await managedCall(env);
    const audio = await managedCall(env, {
      method: 'POST',
      path: '/v2/audio/transcriptions?test=1',
      key: CALLER_KEY,
      headers: {
        'content-type': 'multipart/form-data; boundary=example',
        'content-length': '14',
        'openai-project': 'caller-project',
        'openai-organization': 'caller-org',
      },
      body: 'test-recording',
    });
    for (const res of [models, audio]) {
      assert.equal(res.status, 200);
      assert.equal(res.headers.get('openai-organization'), null);
      assert.equal(res.headers.get('openai-project'), null);
    }
    assert.deepEqual(upstreamCalls.map(({ url }) => url), [
      'https://api.openai.com/v1/models',
      'https://api.openai.com/v1/audio/transcriptions?test=1',
    ]);
    for (const { init } of upstreamCalls) {
      assert.equal(init.headers.get('authorization'), `Bearer ${env.OPENAI_API_KEY}`);
      assert.equal(init.headers.get('x-relay-token'), null);
      assert.equal(init.headers.get('openai-organization'), null);
      assert.equal(init.headers.get('openai-project'), null);
      assert.equal(init.redirect, 'manual');
    }
    assert.equal(await new Response(upstreamCalls[1].init.body).text(), 'test-recording');
    const line = logs.mock.calls[1].arguments[0];
    assert.match(line, /transcription label=laptop status=200 size=14B \d+ms mode=managed/);
    for (const secret of [env.OPENAI_API_KEY, CALLER_KEY, 'invited-device', 'test-recording']) {
      assert.ok(!line.includes(secret));
    }
  });

  it('requires a valid managed token even when v1 is open', async (t) => {
    const env = await managedEnv(t, {
      'byok-device': { label: 'byok' },
      'disabled-device': { managed: true, disabled: true },
    });
    env.ALLOW_OPEN = 'true';
    stubUpstream();
    const byok = await managedCall(env, { token: 'byok-device' });
    assert.equal(byok.status, 403);
    const { error } = await byok.json();
    assert.equal(error.type, 'relay_error');
    assert.match(error.message, /token is not enabled for managed mode/i);
    for (const token of [null, 'unknown', 'disabled-device']) {
      assert.equal((await managedCall(env, { token })).status, 401);
    }
    assert.equal(upstreamCalls.length, 0);
  });

  it('is unavailable when the owner has not configured a key', async (t) => {
    const env = await managedEnv(t);
    delete env.OPENAI_API_KEY;
    stubUpstream();
    const res = await managedCall(env);
    assert.equal(res.status, 503);
    assert.match(await res.text(), /this relay has no managed key/i);
    assert.equal(upstreamCalls.length, 0);
  });

  it('refuses to forward when managed request limits cannot be checked', async (t) => {
    const env = await managedEnv(t);
    delete env.MANAGED_LIMITS;
    stubUpstream();
    const res = await managedCall(env);
    assert.equal(res.status, 503);
    assert.match(await res.text(), /could not check its request limits/i);
    assert.equal(upstreamCalls.length, 0);
  });

  it('enforces the relay-wide daily ceiling across concurrent devices', async (t) => {
    const env = await managedEnv(t, {
      first: { managed: true },
      second: { managed: true },
    });
    env.MANAGED_DAILY_MAX = '1';
    t.mock.method(Date, 'now', () => Date.UTC(2026, 11, 16, 23, 59, 59));
    stubUpstream();
    const results = await Promise.all(['first', 'second'].map((token) => managedCall(env, { token })));
    assert.deepEqual(results.map((res) => res.status).sort(), [200, 429]);
    const refused = results.find((res) => res.status === 429);
    assert.equal(refused.headers.get('retry-after'), '1');
    assert.match(await refused.text(), /relay.*daily allowance/i);
    assert.equal(upstreamCalls.length, 1);
  });

  it('tracks monthly usage per device and resets at the UTC month boundary', async (t) => {
    const env = await managedEnv(t, {
      first: { managed: true },
      second: { managed: true },
    });
    env.MANAGED_MONTHLY_MAX = '1';
    let now = Date.UTC(2026, 11, 30, 23);
    t.mock.method(Date, 'now', () => now);
    stubUpstream();
    assert.equal((await managedCall(env, { token: 'first' })).status, 200);
    now = Date.UTC(2026, 11, 31, 23);
    const refused = await managedCall(env, { token: 'first' });
    assert.equal(refused.status, 429);
    assert.equal(refused.headers.get('retry-after'), '3600');
    assert.match(await refused.text(), /device.*monthly allowance/i);
    assert.equal((await managedCall(env, { token: 'second' })).status, 200);
    now = Date.UTC(2027, 0, 1);
    assert.equal((await managedCall(env, { token: 'first' })).status, 200);
    assert.equal(upstreamCalls.length, 3);
  });

  it('applies the existing per-device hourly and daily caps to managed calls', async (t) => {
    const env = await managedEnv(t);
    t.mock.method(console, 'log', () => {});
    let hour = 0;
    t.mock.method(Date, 'now', () => Date.UTC(2026, 11, 16, hour));
    stubUpstream();
    for (let i = 0; i < 200; i++) {
      if (i === 60) {
        const refused = await managedCall(env);
        assert.equal(refused.status, 429);
        assert.match(await refused.text(), /hourly allowance/i);
      }
      hour = Math.floor(i / 60);
      assert.equal((await managedCall(env)).status, 200);
    }
    const refused = await managedCall(env);
    assert.equal(refused.status, 429);
    assert.match(await refused.text(), /daily allowance/i);
    assert.equal(upstreamCalls.length, 200);
  });

  it('keeps upstream authentication details private', async (t) => {
    const env = await managedEnv(t);
    stubUpstream(new Response('Private authentication detail', { status: 401 }));
    const res = await managedCall(env);
    assert.equal(res.status, 401);
    assert.match(await res.text(), /OpenAI rejected the managed key/i);
  });

  it('preserves model-access refusals without exposing upstream details', async (t) => {
    const env = await managedEnv(t);
    const transcription = { method: 'POST', path: '/v2/audio/transcriptions', body: 'test-recording' };
    for (const [error, expected] of [
      [{ code: 'model_not_found', message: 'Private authentication detail' },
        'The requested model does not exist or you do not have access to it.'],
      [{ message: 'You do not have access to the model. Private authentication detail' },
        'The requested model does not exist or you do not have access to it.'],
      [{ message: 'You do not have access to this project. Private authentication detail' },
        'OpenAI rejected the managed key. Contact the relay operator.'],
    ]) {
      stubUpstream(Response.json({ error }, { status: 403 }));
      const res = await managedCall(env, transcription);
      assert.equal(res.status, 403);
      assert.deepEqual(await res.json(), { error: { message: expected, type: 'relay_error' } });
    }
  });

  it('refuses upstream redirects without sending the managed key to a new URL', async (t) => {
    const env = await managedEnv(t);
    stubUpstream(new Response(null, {
      status: 302,
      headers: { location: 'https://other.example.com' },
    }));
    const res = await managedCall(env);
    assert.equal(res.status, 502);
    assert.equal(res.headers.get('location'), null);
    assert.equal(upstreamCalls.length, 1);
  });
});
