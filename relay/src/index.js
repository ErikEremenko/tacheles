// The v1 BYOK transcription endpoint for Tacheles clients. Managed v2 has its own handler.
//
// It holds no OpenAI key. Every caller sends their own, as `Authorization: Bearer sk-...`, and it
// is forwarded to api.openai.com untouched — never read, never stored, never logged. So the
// relay is a reachable address, not a credential holder, and deploying one creates nothing that
// is worth stealing.
//
// Access is gated by a separate header, `X-Relay-Token`, checked against hashes in KV, so a
// deployed relay is not an open path to OpenAI for anyone who finds the hostname. Each device
// gets its own token and can be revoked on its own.
//
// Everything it refuses is as deliberate as what it accepts: any other path is a 404, an upload
// over 25 MB is a 413, and a request without a known relay token is a 401 that never reaches
// OpenAI.

import {
  DISCLAIMER,
  UPSTREAM,
  counterKeys,
  forwardHeaders,
  hasUpstreamKey,
  logLine,
  problem,
  relayToken,
  responseHeaders,
  retryAfter,
  route,
  seenKey,
  tokenHash,
  tooLarge,
} from './relay.js';
import { handleManaged } from './managed.js';

export { ManagedLimits } from './managed.js';

export default {
  async fetch(request, env, ctx) {
    const started = Date.now();
    const url = new URL(request.url);
    const matched = route(request.method, url.pathname);

    if (!matched) {
      // Deliberately a 404 and not a 403: this relay serves two endpoints and nothing else, so
      // there is nothing here to have been forbidden.
      return problem(404, 'This relay serves POST /v1/audio/transcriptions and GET /v1/models.');
    }
    if (matched.managedPath) {
      return handleManaged(request, env, ctx, url, matched, started);
    }
    if (matched.kind === 'health') {
      return new Response('ok\n', { headers: { 'content-type': 'text/plain; charset=utf-8' } });
    }
    if (matched.kind === 'about') {
      return new Response(DISCLAIMER, {
        headers: { 'content-type': 'text/plain; charset=utf-8' },
      });
    }

    // The access gate. ALLOW_OPEN exists for a relay deliberately left open, and the README says
    // why that is almost never what you want.
    const open = String(env.ALLOW_OPEN ?? '').toLowerCase() === 'true';
    const token = relayToken(request.headers);
    let label = 'open';
    let limitKey = null;

    if (token) {
      const hash = await tokenHash(token);
      const device = await env.DEVICE_TOKENS.get(`token:${hash}`, { type: 'json' });
      if (!device || device.disabled) {
        console.log(logLine({ kind: matched.kind, label: null, status: 401, bytes: null, ms: 0 }));
        return problem(401, 'Unknown relay token.');
      }
      label = typeof device.label === 'string' ? device.label : 'device';
      limitKey = hash;
      // Recorded beside the token rather than in it, so a concurrent revoke cannot be undone by
      // this write. `relay-keys list` reads it; nothing else does.
      ctx.waitUntil?.(
        env.DEVICE_TOKENS.put(seenKey(hash), new Date().toISOString(), {
          expirationTtl: 60 * 60 * 24 * 400,
        }),
      );
    } else if (!open) {
      return problem(
        401,
        'No relay token. Send it as X-Relay-Token. Your OpenAI key goes in Authorization.',
      );
    } else {
      // Open mode still gets a ceiling, keyed on a hash of whichever OpenAI key was presented.
      // The key itself is never stored; only its digest, and only as a counter name.
      limitKey = (await tokenHash(request.headers.get('authorization') ?? '')).slice(0, 32);
    }

    if (!hasUpstreamKey(request.headers)) {
      return problem(
        401,
        'No OpenAI key. This relay holds none of its own: send yours as Authorization: Bearer.',
      );
    }

    const oversize = tooLarge(request.headers.get('content-length'));
    if (oversize) {
      console.log(logLine({ kind: matched.kind, label, status: 413, bytes: null, ms: 0 }));
      return problem(413, `Recording is ${oversize}. Split it, or transcribe it locally.`);
    }

    const over = await spend(env, limitKey);
    if (over) {
      const wait = retryAfter(over.name);
      console.log(logLine({ kind: matched.kind, label, status: 429, bytes: null, ms: 0 }));
      return problem(
        429,
        `This device has used its ${over.name}ly allowance (${over.max} requests). ` +
          `It resets in ${Math.ceil(wait / 60)} minutes.`,
        { 'retry-after': String(wait) },
      );
    }

    const upstream = new URL(url.pathname + url.search, UPSTREAM);
    let response;
    try {
      response = await fetch(upstream, {
        method: request.method,
        headers: forwardHeaders(request.headers),
        body: request.method === 'GET' ? undefined : request.body,
      });
    } catch (err) {
      const ms = Date.now() - started;
      console.log(logLine({ kind: matched.kind, label, status: 502, bytes: null, ms }));
      return problem(502, `Could not reach api.openai.com: ${err}`);
    }

    console.log(
      logLine({
        kind: matched.kind,
        label,
        status: response.status,
        bytes: Number(request.headers.get('content-length') ?? 0) || null,
        ms: Date.now() - started,
      }),
    );
    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: responseHeaders(response.headers),
    });
  },
};

/**
 * Count one request against every window, and say which one it went over.
 *
 * KV is eventually consistent, so under bursts these counters can run slightly low. That is an
 * acceptable trade here — the limit stops a relay being used as an open path to OpenAI, it does
 * not draw a billing boundary, and the bill is the caller's own in any case.
 */
async function spend(env, limitKey) {
  const windows = counterKeys(limitKey);
  for (const window of windows) {
    const used = Number((await env.DEVICE_TOKENS.get(window.key)) ?? 0);
    if (used >= window.max) return window;
  }
  await Promise.all(
    windows.map((window) =>
      env.DEVICE_TOKENS.get(window.key).then((raw) =>
        env.DEVICE_TOKENS.put(window.key, String(Number(raw ?? 0) + 1), {
          // Expire a little after the window ends, so a stale counter cannot outlive its window.
          expirationTtl: window.seconds + 60,
        }),
      ),
    ),
  );
  return null;
}
