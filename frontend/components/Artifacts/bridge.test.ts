import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactDocument, connectArtifactFrame, isArtifactRequest } from './bridge';

class Port {
  onmessage: ((event: { data: unknown }) => Promise<void>) | null = null;
  postMessage = vi.fn();
  close = vi.fn();
}

class Channel {
  static current: Channel;
  port1 = new Port();
  port2 = new Port();
  constructor() { Channel.current = this; }
}

beforeEach(() => vi.stubGlobal('MessageChannel', Channel));
afterEach(() => { vi.unstubAllGlobals(); document.body.replaceChildren(); });

function frame() {
  const iframe = document.createElement('iframe');
  document.body.append(iframe);
  const send = vi.spyOn(iframe.contentWindow!, 'postMessage').mockImplementation(() => {});
  return { iframe, send };
}

describe('artifact bridge', () => {
  it('transfers a private port only to the mounted frame', async () => {
    const { iframe, send } = frame();
    const handle = vi.fn().mockResolvedValue({ price: 12 });
    connectArtifactFrame(iframe, handle);
    const channel = Channel.current;
    expect(send).toHaveBeenCalledWith({ type: 'crudkit:connect' }, '*', [channel.port2]);
    await channel.port1.onmessage!({ data: { id: '1', method: 'call', name: 'prices', inputs: {} } });
    expect(handle).toHaveBeenCalledOnce();
    expect(channel.port1.postMessage).toHaveBeenCalledWith({ id: '1', result: { price: 12 } });
  });

  it('ignores malformed or oversized messages', () => {
    for (const data of [null, [], {}, { id: '1', method: 'eval' }, {
      id: '1', method: 'call', name: 'prices', inputs: { large: 'x'.repeat(66_000) },
    }]) expect(isArtifactRequest(data)).toBe(false);
    expect(isArtifactRequest({ id: '2', method: 'openCreateForm', type: 'BOK', values: {} })).toBe(true);
  });

  it('tells the SDK about a malformed request instead of leaving it pending', async () => {
    const { iframe } = frame();
    const handle = vi.fn();
    connectArtifactFrame(iframe, handle);
    const channel = Channel.current;
    await channel.port1.onmessage!({ data: { id: '1', method: 'call', name: 'prices', inputs: null } });
    expect(handle).not.toHaveBeenCalled();
    expect(channel.port1.postMessage).toHaveBeenCalledWith({ id: '1', error: 'Invalid request.' });
  });

  it('does not execute duplicate in-flight request IDs', async () => {
    const { iframe } = frame();
    let finish!: () => void;
    const handle = vi.fn(() => new Promise<void>(resolve => { finish = resolve; }));
    connectArtifactFrame(iframe, handle);
    const receive = Channel.current.port1.onmessage!;
    const message = { data: { id: '1', method: 'call', name: 'save', inputs: {} } };
    const pending = receive(message);
    await receive(message);
    expect(handle).toHaveBeenCalledOnce();
    finish();
    await pending;
  });

  it('closes both ports and drops late responses after unmount', async () => {
    const { iframe } = frame();
    let finish!: (result: string) => void;
    const disconnect = connectArtifactFrame(iframe, () => new Promise(resolve => { finish = resolve; }));
    const channel = Channel.current;
    const receive = channel.port1.onmessage!;
    const pending = receive({ data: { id: '1', method: 'call', name: 'prices', inputs: {} } });
    disconnect();
    finish('late result');
    await pending;
    await receive({ data: { id: '2', method: 'call', name: 'prices', inputs: {} } });
    expect(channel.port1.close).toHaveBeenCalledOnce();
    expect(channel.port2.close).toHaveBeenCalledOnce();
    expect(channel.port1.onmessage).toBeNull();
    expect(channel.port1.postMessage).not.toHaveBeenCalled();
  });

  it('puts the restrictive policy and SDK before project content', () => {
    const html = artifactDocument('<script>customCode()</script>', { record: null });
    expect(html.indexOf('Content-Security-Policy')).toBeLessThan(html.indexOf('customCode()'));
    expect(html).toContain("connect-src 'none'");
    expect(html).toContain("form-action 'none'");
    expect(html).toContain('event.source !== parent');
    expect(html).not.toContain('accessToken');
  });

  it('tells the tool its record without letting a label end the script', () => {
    const record = { id: 'CUS1', type: 'CUS', label: '</script><script>alert(1)</script>' };
    const html = artifactDocument('<p>Tool</p>', { record });
    expect(html).not.toContain('</script><script>alert(1)');
    const literal = html.slice(html.lastIndexOf('})(') + 3, html.indexOf(');</script>'));
    expect(JSON.parse(literal)).toEqual({ record });
  });
});
