import { Link, useNavigate } from 'react-router-dom';
import { artifactRequest, useArtifact } from '../../data/artifacts';
import { useCallback, useEffect, useRef, useState } from 'react';
import ArtifactFrame from './ArtifactFrame';
import type { ArtifactRequest } from './bridge';
import Modal from '../Modal';
import { formatApiError } from '../../utils/apiErrors';
import { showSuccessToast } from '../SuccessToast';
import { toast } from 'react-toastify';
import { useQueryClient } from '@tanstack/react-query';

type Approval = {
  label: string;
  inputs: Record<string, unknown>;
  confirmation: string;
  operation: string;
  resolve: (result: unknown) => void;
  reject: (error: Error) => void;
};

type Props = {
  slug: string;
  // The record the tool is opened for, as its CK-ID.
  record?: string;
  heading?: boolean;
};

// A tool's frame with the confirmation its writes need. Give it a `key` of
// its slug and record, so another tool or record starts afresh.
export default function ArtifactTool({ slug, record = '', heading = false }: Props) {
  const { data: artifact, isPending } = useArtifact(slug, record);
  const navigate = useNavigate();
  const queries = useQueryClient();
  const [approval, setApproval] = useState<Approval | null>(null);
  const current = useRef<Approval | null>(null);
  const submitting = useRef(false);
  const mounted = useRef(true);
  const [saving, setSaving] = useState(false);
  const [frameInvalidated, setFrameInvalidated] = useState(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      current.current?.reject(new Error('Tool closed.'));
      current.current = null;
    };
  }, []);

  const request = useCallback(async (message: ArtifactRequest, signal: AbortSignal) => {
    if (!artifact) throw new Error('Tool not loaded.');
    if (signal.aborted) throw new Error('Tool disconnected.');
    if (message.method === 'openCreateForm') {
      if (!artifact.create_types.includes(message.type)) throw new Error('This tool may not prepare that form.');
      const form = await artifactRequest(slug, 'prepare-form', { type: message.type, values: message.values });
      if (mounted.current && !signal.aborted) navigate(`/${form.type}/create`, { state: { initialValues: form.values } });
      return null;
    }
    if (!Object.hasOwn(artifact.operations, message.name)) throw new Error('Operation not available.');
    if (artifact.operations[message.name].write && current.current) throw new Error('Review the pending operation first.');
    const result = await artifactRequest(slug, `operations/${encodeURIComponent(message.name)}`, { inputs: message.inputs });
    if (result.status !== 'confirmation_required') return result.result;
    if (!mounted.current || signal.aborted) throw new Error('Tool closed.');
    if (current.current) throw new Error('Review the pending operation first.');
    return new Promise((resolve, reject) => {
      const next = {
        ...result,
        operation: message.name,
        resolve: (value: unknown) => { signal.removeEventListener('abort', abort); resolve(value); },
        reject: (error: Error) => { signal.removeEventListener('abort', abort); reject(error); },
      };
      function abort() {
        next.reject(new Error('Tool disconnected.'));
        if (current.current === next) {
          current.current = null;
          if (mounted.current) setApproval(null);
        }
      }
      signal.addEventListener('abort', abort, { once: true });
      current.current = next;
      setApproval(next);
    });
  }, [artifact, navigate, slug]);

  function cancel() {
    if (submitting.current) return;
    current.current?.reject(new Error('Operation cancelled.'));
    current.current = null;
    setApproval(null);
  }

  async function confirm() {
    const next = current.current;
    if (!next || submitting.current) return;
    submitting.current = true;
    setSaving(true);
    try {
      const result = await artifactRequest(slug, `operations/${encodeURIComponent(next.operation)}`, {
        inputs: next.inputs, confirmation: next.confirmation,
      });
      next.resolve(result.result);
      const refresh = () => void queries.invalidateQueries({ predicate: query => query.queryKey[0] !== 'artifacts' });
      showSuccessToast({ label: next.label, verb: 'completed', changeSet: result._change_set, onUndone: refresh });
      refresh();
    } catch (error) {
      const message = formatApiError(error) || 'Operation failed.';
      next.reject(new Error(message));
      toast.error(message);
    } finally {
      submitting.current = false;
      if (current.current === next) current.current = null;
      if (mounted.current) { setApproval(null); setSaving(false); }
    }
  }

  if (isPending) return <p className="text-sm text-fg-3" role="status">Loading tool…</p>;
  // A failed background refetch keeps the loaded tool: its operations recheck access themselves.
  if (!artifact) return <p className="text-sm text-danger" role="alert">This tool is unavailable, or you do not have access.</p>;

  const opened = artifact.context.record;

  return <div className="space-y-4">
    {heading && <h1 className="text-xl font-semibold text-fg-1">{artifact.title}</h1>}
    {heading && opened && <p className="text-sm text-fg-3">
      For <Link to={`/${opened.id}`} className="underline">{opened.label}</Link>
    </p>}
    {frameInvalidated ? <p role="alert" className="text-sm text-danger">This tool navigated away. Reload the page to reconnect.</p> :
    <ArtifactFrame key={artifact.html + JSON.stringify(artifact.context)} title={artifact.title}
      html={artifact.html} context={artifact.context}
      onInvalidated={() => setFrameInvalidated(true)}
      onRequest={async (message, signal) => {
        try { return await request(message, signal); }
        catch (error) { throw new Error(formatApiError(error) || 'Request failed.'); }
      }} />}
    {approval && <Modal onClose={cancel} labelledBy="artifact-confirm-title" className="max-w-lg">
      <h2 id="artifact-confirm-title" className="text-lg font-semibold text-fg-1">{approval.label}</h2>
      <p className="text-sm text-fg-3 mt-2">{artifact.title} wants to make this change. Review the inputs before confirming.</p>
      <pre className="text-sm bg-bg-1 rounded p-3 my-4 overflow-auto max-h-72 whitespace-pre-wrap">{JSON.stringify(approval.inputs, null, 2)}</pre>
      <div className="flex justify-end gap-2">
        <button className="ck-btn ck-btn-secondary" onClick={cancel} disabled={saving}>Cancel</button>
        <button className="ck-btn ck-btn-primary" onClick={confirm} disabled={saving} autoFocus>{saving ? 'Applying…' : 'Confirm'}</button>
      </div>
    </Modal>}
  </div>;
}
