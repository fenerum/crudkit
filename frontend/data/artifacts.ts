import CrudKitAPIClient, { withChangeSet } from './api';
import { useQuery } from '@tanstack/react-query';

export type ArtifactSummary = { slug: string; title: string };
export type Artifact = ArtifactSummary & {
  html: string;
  operations: Record<string, { label: string; write: boolean }>;
  create_types: string[];
};

const client = new CrudKitAPIClient();
const root = 'api/v1/artifacts/';

export function useArtifacts() {
  return useQuery<ArtifactSummary[]>({
    queryKey: ['artifacts'],
    queryFn: async () => (await client.httpGet(root)).json(),
  });
}

export function useArtifact(slug: string) {
  return useQuery<Artifact>({
    queryKey: ['artifacts', slug],
    queryFn: async () => (await client.httpGet(`${root}${encodeURIComponent(slug)}/`)).json(),
    retry: false,
    gcTime: 0,
    enabled: !!slug,
  });
}

export async function artifactRequest(slug: string, path: string, body: Record<string, unknown>) {
  return withChangeSet(await client.httpPost(`${root}${encodeURIComponent(slug)}/${path}/`, body));
}
