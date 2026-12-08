export type ArtifactRequest =
  | { id: string; method: 'call'; name: string; inputs: Record<string, unknown> }
  | { id: string; method: 'openCreateForm'; type: string; values: Record<string, unknown> };

export type ArtifactContext = { record: { id: string; type: string; label: string } | null };

export function isObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

export function isArtifactRequest(value: unknown): value is ArtifactRequest {
  if (!isObject(value) || typeof value.id !== 'string' || value.id.length > 64) return false;
  try { if (JSON.stringify(value).length > 65_536) return false; }
  catch { return false; }
  if (value.method === 'call') return typeof value.name === 'string' && isObject(value.inputs);
  if (value.method === 'openCreateForm') return typeof value.type === 'string' && isObject(value.values);
  return false;
}

// An opaque frame has origin "null". A private port binds requests to one frame load instead.
export function connectArtifactFrame(
  frame: HTMLIFrameElement,
  handle: (request: ArtifactRequest, signal: AbortSignal) => Promise<unknown>,
) {
  const channel = new MessageChannel();
  const controller = new AbortController();
  const pending = new Set<string>();
  let active = true;
  channel.port1.onmessage = async ({ data }: MessageEvent<unknown>) => {
    if (!active) return;
    if (!isArtifactRequest(data)) {
      // An author's malformed call fails at once instead of waiting for the SDK's timeout.
      if (isObject(data) && typeof data.id === 'string') channel.port1.postMessage({ id: data.id, error: 'Invalid request.' });
      return;
    }
    if (pending.has(data.id)) return;
    if (pending.size >= 16) {
      channel.port1.postMessage({ id: data.id, error: 'Too many pending requests.' });
      return;
    }
    pending.add(data.id);
    try {
      const result = await handle(data, controller.signal);
      if (active) channel.port1.postMessage({ id: data.id, result });
    } catch (error) {
      if (active) channel.port1.postMessage({ id: data.id, error: error instanceof Error ? error.message : 'Request failed.' });
    } finally {
      pending.delete(data.id);
    }
  };
  frame.contentWindow?.postMessage({ type: 'crudkit:connect' }, '*', [channel.port2]);
  return () => {
    active = false;
    controller.abort();
    channel.port1.onmessage = null;
    channel.port1.close();
    channel.port2.close();
  };
}

const SDK = `(context => {
  let port;
  let nextId = 0;
  const pending = new Map();
  const ready = new Promise(resolve => {
    const connect = event => {
      if (event.source !== parent || event.data?.type !== 'crudkit:connect' || !event.ports[0]) return;
      window.removeEventListener('message', connect);
      port = event.ports[0];
      port.onmessage = ({data}) => {
        const entry = pending.get(data?.id);
        if (!entry) return;
        clearTimeout(entry.timer);
        pending.delete(data.id);
        if (data.error) entry.reject(new Error(data.error)); else entry.resolve(data.result);
      };
      resolve();
    };
    window.addEventListener('message', connect);
  });
  async function request(payload) {
    await ready;
    if (pending.size >= 16) throw new Error('Too many pending requests.');
    const id = String(++nextId);
    const message = JSON.parse(JSON.stringify({...payload, id}));
    if (JSON.stringify(message).length > 65536) throw new Error('Request is too large.');
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error('Request timed out. Check the result before retrying a write.'));
      }, 300000);
      pending.set(id, {resolve, reject, timer});
      port.postMessage(message);
    });
  }
  Object.defineProperty(window, 'crudkit', {value: Object.freeze({
    context: Object.freeze({record: context.record && Object.freeze(context.record)}),
    call: (name, inputs = {}) => request({method: 'call', name, inputs}),
    openCreateForm: (type, values = {}) => request({method: 'openCreateForm', type, values}),
  })});
})`;

export function artifactDocument(html: string, context: ArtifactContext): string {
  // "<" is escaped so a record's label cannot end the script element.
  const sdk = `${SDK}(${JSON.stringify(context).replace(/</g, '\\u003c')});`;
  const policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; frame-src 'none'; worker-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'";
  return `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}"><meta name="referrer" content="no-referrer"><script>${sdk}</script>${html}`;
}
