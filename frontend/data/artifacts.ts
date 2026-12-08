import CrudKitAPIClient, { withChangeSet } from './api';
import type { ArtifactContext } from '../components/Artifacts/bridge';
import { useQuery } from '@tanstack/react-query';

export type ArtifactSummary = { slug: string; title: string; record_types: string[] };
export type Artifact = ArtifactSummary & {
  html: string;
  operations: Record<string, { label: string; write: boolean }>;
  create_types: string[];
  context: ArtifactContext;
};

const client = new CrudKitAPIClient();
const root = 'api/v1/artifacts/';

export function useArtifacts() {
  return useQuery<ArtifactSummary[]>({
    queryKey: ['artifacts'],
    queryFn: async () => (await client.httpGet(root)).json(),
  });
}

// `record` is the CK-ID of the record the tool is opened for, if any.
export function useArtifact(slug: string, record = '') {
  return useQuery<Artifact>({
    queryKey: ['artifacts', slug, record],
    queryFn: async () => (await client.httpGet(`${root}${encodeURIComponent(slug)}/`, record ? { record } : {})).json(),
    retry: false,
    gcTime: 0,
  });
}

export async function artifactRequest(slug: string, path: string, body: Record<string, unknown>) {
  return withChangeSet(await client.httpPost(`${root}${encodeURIComponent(slug)}/${path}/`, body));
}
