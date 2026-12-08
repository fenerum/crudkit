import { type ArtifactContext, type ArtifactRequest, artifactDocument, connectArtifactFrame } from './bridge';
import { useEffect, useMemo, useRef } from 'react';

type Props = {
  title: string;
  html: string;
  context: ArtifactContext;
  onRequest: (request: ArtifactRequest, signal: AbortSignal) => Promise<unknown>;
  onInvalidated: () => void;
};

export default function ArtifactFrame({ title, html, context, onRequest, onInvalidated }: Props) {
  const frame = useRef<HTMLIFrameElement>(null);
  const disconnect = useRef<(() => void) | null>(null);
  const loaded = useRef(false);
  const handle = useRef(onRequest);
  handle.current = onRequest;
  const document = useMemo(() => artifactDocument(html, context), [html, context]);

  useEffect(() => () => disconnect.current?.(), []);

  return <iframe
    ref={frame}
    title={title}
    srcDoc={document}
    sandbox="allow-scripts"
    referrerPolicy="no-referrer"
    allow="camera 'none'; microphone 'none'; geolocation 'none'; clipboard-read 'none'; clipboard-write 'none'"
    className="w-full border-0 rounded-md bg-white"
    style={{ height: 'max(620px, calc(100dvh - 180px))' }}
    onLoad={() => {
      disconnect.current?.();
      // A subsequent document must not inherit the original tool's capabilities.
      if (loaded.current) { onInvalidated(); return; }
      if (!frame.current) return;
      loaded.current = true;
      disconnect.current = connectArtifactFrame(frame.current, (request, signal) => handle.current(request, signal));
    }}
  />;
}
