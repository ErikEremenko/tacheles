// The parts of the relay that are plain functions, so they can be tested without a Worker
// runtime. The request handler in index.js does nothing but call these and move bytes.

/** Paths this relay serves. Anything else is a 404, including the rest of the OpenAI API. */
export const ROUTES = {
  'POST /v1/audio/transcriptions': { forward: true, kind: 'transcription' },
  'GET /v1/models': { forward: true, kind: 'models' },
  'POST /v2/audio/transcriptions': {
    forward: true, kind: 'transcription', managedPath: '/v1/audio/transcriptions',
  },
  'GET /v2/models': { forward: true, kind: 'models', managedPath: '/v1/models' },
  'GET /healthz': { forward: false, kind: 'health' },
  'GET /': { forward: false, kind: 'about' },
};

/**
 * What this relay is, served at `/` so that anyone who finds the hostname — including its own
 * operator in six months — can read what it does and what it does not promise. Kept plain and
 * short on purpose; it says the same as the README and the MIT licence, in fewer words.
 */
export const DISCLAIMER = `tacheles relay

This relay forwards transcription requests to OpenAI using the caller's own API
key. It does not store audio, transcripts or keys; only status, size and timing
are logged.

Provided as is, without warranty. The operator is not responsible for content
passed through it, or for the caller's use of OpenAI. Users are responsible for
complying with OpenAI's terms and with the rules of the network and device they
use.

Endpoints: POST /v1/audio/transcriptions, GET /v1/models. Access requires a relay
token issued by the operator.

Source: https://github.com/ErikEremenko/tacheles (relay/)
`;

/** Largest upload accepted, matching OpenAI's own limit for the transcription endpoint. */
export const MAX_BODY_BYTES = 25 * 1024 * 1024;

/**
 * Requests one device token may make, per window.
 *
 * The relay holds no API key, so this is not protecting the operator's bill — it is what stops a
 * deployed relay being usable as an open path to OpenAI by anyone who finds the hostname.
 */
export const LIMITS = [
  { name: 'hour', seconds: 3600, max: 60 },
  { name: 'day', seconds: 86400, max: 200 },
];

export const UPSTREAM = 'https://api.openai.com';

/**
 * Headers never passed upstream.
 *
 * `authorization` is deliberately NOT in here: it carries the caller's own OpenAI key, which is
 * the whole point on v1, which forwards it untouched. `x-relay-token` is,
 * because it is this relay's own access gate and means nothing to OpenAI.
 */
const DROP_REQUEST_HEADERS = new Set([
  'x-relay-token',
  'host',
  'connection',
  'keep-alive',
  'transfer-encoding',
  'upgrade',
  'proxy-authorization',
  'proxy-connection',
  'te',
  'trailer',
  'cf-connecting-ip',
  'cf-ipcountry',
  'cf-ray',
  'cf-visitor',
  'x-forwarded-for',
  'x-forwarded-proto',
  'x-real-ip',
]);

/** Headers never passed back: upstream's rate-limit and request ids say nothing useful here. */
const DROP_RESPONSE_HEADERS = new Set([
  'connection',
  'keep-alive',
  'transfer-encoding',
  'upgrade',
  'set-cookie',
  'openai-organization',
  'openai-project',
]);

export function route(method, pathname) {
  return ROUTES[`${method} ${pathname}`] ?? null;
}

/** The access token for this relay, from its own header. Never OpenAI's. */
export function relayToken(headers) {
  const direct = headers.get('x-relay-token');
  return direct && direct.trim() ? direct.trim() : null;
}

/** Whether the caller sent an OpenAI key at all. Its value is never inspected or stored. */
export function hasUpstreamKey(headers) {
  return Boolean(bearer(headers.get('authorization')));
}

/** The bearer token from an Authorization header, or null. */
export function bearer(header) {
  if (typeof header !== 'string') return null;
  const match = /^Bearer\s+(\S+)$/i.exec(header.trim());
  return match ? match[1] : null;
}

/** A token's lookup key. Only the hash is stored, so the namespace holds no usable credential. */
export async function tokenHash(token, subtle = crypto.subtle) {
  const digest = await subtle.digest('SHA-256', new TextEncoder().encode(token));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

/** Where a token's last-used timestamp lives. Separate from the record it belongs to. */
export function seenKey(hash) {
  return `seen:${hash}`;
}

/** Counter keys for one token at one moment, one per window. */
export function counterKeys(hash, now = Date.now()) {
  return LIMITS.map((limit) => ({
    ...limit,
    key: `rate:${hash}:${limit.name}:${Math.floor(now / 1000 / limit.seconds)}`,
  }));
}

/** Seconds until the shortest exceeded window rolls over, for Retry-After. */
export function retryAfter(limitName, now = Date.now()) {
  const limit = LIMITS.find((l) => l.name === limitName) ?? LIMITS[0];
  const elapsed = Math.floor(now / 1000) % limit.seconds;
  return limit.seconds - elapsed;
}

/** Is this body small enough to accept? Returns null when it is, or a reason when it is not. */
export function tooLarge(contentLength) {
  if (contentLength === null || contentLength === undefined || contentLength === '') return null;
  const size = Number(contentLength);
  if (!Number.isFinite(size) || size < 0) return 'a Content-Length that is not a number';
  if (size > MAX_BODY_BYTES) {
    return `${(size / 1024 / 1024).toFixed(1)} MB, over the ${MAX_BODY_BYTES / 1024 / 1024} MB limit`;
  }
  return null;
}

export function forwardHeaders(headers) {
  const out = new Headers();
  for (const [name, value] of headers) {
    if (!DROP_REQUEST_HEADERS.has(name.toLowerCase())) out.set(name, value);
  }
  return out;
}

export function responseHeaders(headers) {
  const out = new Headers();
  for (const [name, value] of headers) {
    if (!DROP_RESPONSE_HEADERS.has(name.toLowerCase())) out.set(name, value);
  }
  return out;
}

/** One log line per request: what happened, never what was said. */
export function logLine({ kind, label, status, bytes, ms }) {
  const size = bytes === null || bytes === undefined ? '-' : `${bytes}B`;
  return `${kind} label=${label ?? '-'} status=${status} size=${size} ${Math.round(ms)}ms`;
}

export function problem(status, message, extraHeaders = {}) {
  return new Response(JSON.stringify({ error: { message, type: 'relay_error' } }) + '\n', {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8', ...extraHeaders },
  });
}
