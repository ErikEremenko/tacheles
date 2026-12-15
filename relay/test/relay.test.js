import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

import worker from '../src/index.js';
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
