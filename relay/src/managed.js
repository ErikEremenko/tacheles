import {
  UPSTREAM,
  counterKeys,
  forwardHeaders,
  logLine,
  problem,
  relayToken,
  responseHeaders,
  retryAfter,
  seenKey,
  tokenHash,
  tooLarge,
} from './relay.js';

export async function handleManaged(request, env, ctx, url, matched, started) {
  let label = null;
  const length = request.headers.get('content-length');
  function logged(response) {
    console.log(logLine({
      kind: matched.kind,
      label,
      status: response.status,
      bytes: Number(length) || null,
      ms: Date.now() - started,
    }) + ' mode=managed');
    return response;
  }

  if (!env.OPENAI_API_KEY) {
    return logged(problem(503, 'This relay has no managed key.'));
  }
  const token = relayToken(request.headers);
  if (!token) {
    return logged(problem(401, 'No relay token. Send it as X-Relay-Token.'));
  }
  const hash = await tokenHash(token);
  const device = await env.DEVICE_TOKENS.get(`token:${hash}`, { type: 'json' });
  if (!device || device.disabled) {
    return logged(problem(401, 'Unknown relay token.'));
  }
  label = typeof device.label === 'string' ? device.label : 'device';
  if (device.managed !== true) {
    return logged(problem(403, 'This relay token is not enabled for managed mode.'));
  }
  ctx.waitUntil?.(
    env.DEVICE_TOKENS.put(seenKey(hash), new Date().toISOString(), {
      expirationTtl: 60 * 60 * 24 * 400,
    }),
  );

  const oversize = tooLarge(length);
  if (oversize) {
    return logged(problem(413, `Recording is ${oversize}. Split it, or transcribe it locally.`));
  }

  let over;
  try {
    const limiter = env.MANAGED_LIMITS.getByName('relay');
    const result = await limiter.fetch(request.url, { method: 'POST', body: hash });
    if (!result.ok) throw new Error('Managed limiter unavailable');
    over = await result.json();
  } catch {
    return logged(problem(503, 'The managed relay could not check its request limits.'));
  }
  if (over) {
    const { subject, name, max, wait } = over;
    const period = name === 'day' ? 'daily' : `${name}ly`;
    return logged(problem(
      429,
      `This ${subject} has used its ${period} allowance (${max} requests). ` +
        `It resets in ${Math.ceil(wait / 60)} minutes.`,
      { 'retry-after': String(wait) },
    ));
  }

  const headers = forwardHeaders(request.headers);
  headers.set('authorization', `Bearer ${env.OPENAI_API_KEY}`);
  headers.delete('openai-organization');
  headers.delete('openai-project');
  let response;
  try {
    response = await fetch(new URL(matched.managedPath + url.search, UPSTREAM), {
      method: request.method,
      headers,
      body: request.method === 'GET' ? undefined : request.body,
      redirect: 'manual',
    });
  } catch {
    return logged(problem(502, 'Could not reach api.openai.com.'));
  }
  if (response.status >= 300 && response.status < 400) {
    if (response.body) ctx.waitUntil?.(response.body.cancel());
    return logged(problem(502, 'Unexpected redirect from api.openai.com.'));
  }
  if (response.status === 401 || response.status === 403) {
    if (response.status === 403 && matched.kind === 'transcription') {
      const { error } = (await response.json().catch(() => null)) ?? {};
      const message = error?.message;
      if (error?.code === 'model_not_found' || (typeof message === 'string' &&
        /\bmodel\b/i.test(message) && /\b(does not exist|do not have access|no such model)\b/i.test(message))) {
        return logged(problem(403, 'The requested model does not exist or you do not have access to it.'));
      }
    } else if (response.body) {
      ctx.waitUntil?.(response.body.cancel());
    }
    return logged(problem(response.status, 'OpenAI rejected the managed key. Contact the relay operator.'));
  }
  return logged(new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers: responseHeaders(response.headers),
  }));
}

function ceiling(value, fallback) {
  const raw = String(value ?? '').trim();
  const max = Number(raw);
  return raw && Number.isSafeInteger(max) && max >= 0 ? max : fallback;
}

function managedWindows(env, hash, now) {
  const seconds = Math.floor(now / 1000);
  const today = Math.floor(seconds / 86400);
  const date = new Date(now);
  const year = date.getUTCFullYear();
  const month = date.getUTCMonth();
  return [
    ...counterKeys(hash, now).map(({ key, name, max }) => ({
      key, name, max, end: seconds + retryAfter(name, now), subject: 'device',
    })),
    {
      key: `managed:day:${today}`,
      name: 'day',
      max: ceiling(env.MANAGED_DAILY_MAX, 500),
      end: (today + 1) * 86400,
      subject: 'relay',
    },
    {
      key: `managed:${hash}:month:${year}-${month + 1}`,
      name: 'month',
      max: ceiling(env.MANAGED_MONTHLY_MAX, 1500),
      end: Date.UTC(year, month + 1, 1) / 1000,
      subject: 'device',
    },
  ];
}

/** One object for the relay so concurrent requests reserve every window together. */
export class ManagedLimits {
  constructor(ctx, env) {
    this.storage = ctx.storage;
    this.env = env;
    this.storage.sql.exec(`
      CREATE TABLE IF NOT EXISTS counters (
        key TEXT PRIMARY KEY,
        used INTEGER NOT NULL,
        expires INTEGER NOT NULL
      )
    `);
    this.storage.sql.exec('CREATE INDEX IF NOT EXISTS counters_expires ON counters (expires)');
  }

  async fetch(request) {
    const hash = await request.text();
    const now = Date.now();
    const seconds = Math.floor(now / 1000);
    const windows = managedWindows(this.env, hash, now);
    const { sql } = this.storage;
    const over = this.storage.transactionSync(() => {
      sql.exec('DELETE FROM counters WHERE expires <= ?', seconds);
      for (const { key, name, max, end, subject } of windows) {
        const [counter] = sql.exec('SELECT used FROM counters WHERE key = ?', key).toArray();
        if ((counter?.used ?? 0) >= max) return { subject, name, max, wait: end - seconds };
      }
      for (const { key, end } of windows) {
        sql.exec(
          'INSERT INTO counters VALUES (?, 1, ?) ON CONFLICT(key) DO UPDATE SET used = used + 1',
          key,
          end,
        );
      }
      return null;
    });
    return Response.json(over);
  }
}
