import { useParams, useSearchParams } from 'react-router-dom';
import ArtifactTool from '../../components/Artifacts/ArtifactTool';

export default function Tool() {
  const { slug = '' } = useParams();
  const record = useSearchParams()[0].get('record') || '';
  return <ArtifactTool key={`${slug}:${record}`} slug={slug} record={record} heading />;
}
