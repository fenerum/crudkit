import { useQuery } from '@tanstack/react-query';
import CrudKitAPIClient from '../data/api';
import { useAuth } from '../context/AuthContext';
import { Badge } from './ui';

const LEVELS = { edit: 'Can change', view: 'Can see' };

export function mayLabel(person) {
  if (person.delete && person.change) return 'View, change and delete';
  if (person.delete) return 'View and delete';
  if (person.change) return 'View and change';
  return 'View';
}

export function reasons(person) {
  const out = [];
  if (person.superuser) out.push('Superuser');
  person.groups.forEach((group) => out.push(group));
  if (person.direct) out.push('Own permission');
  if (person.owner) out.push('Created it');
  return out;
}

function Level({ level }) {
  if (!level) return <span className="text-fg-4">Hidden</span>;
  return <span className={level === 'edit' ? 'text-fg-1' : 'text-fg-2'}>{LEVELS[level]}</span>;
}

// Who may see this record, what each may do with it and why. The API lists
// only the restricted fields the reader may see themselves.
export default function Permissions({ type, id, metadata }) {
  const client = new CrudKitAPIClient();
  const { user } = useAuth();
  const query = useQuery({
    queryKey: ['permissions', type, id],
    queryFn: () => client.permissions(type, id),
    retry: (count, error) => error?.statusCode !== 403 && count < 3,
  });

  if (query.isPending) return <div className="text-sm text-fg-3 animate-pulse">Loading…</div>;
  if (query.isError && query.error?.statusCode === 403) {
    return <div className="text-sm text-fg-3">Only people who may change this record can see who has access.</div>;
  }
  if (query.isError) return <div className="text-sm text-danger">Couldn&apos;t load who has access.</div>;

  const { people, restricted_fields: fields, restricted_activity: activity } = query.data;
  const fieldLabel = (name) => metadata?.fields?.[name]?.verbose_name || name;
  const count = people.length;

  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-fg-2">
        {count === 1 ? '1 person can see' : `${count} people can see`} this record.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-fg-3">
              <th className="py-1.5 pr-3 font-medium">Person</th>
              <th className="py-1.5 pr-3 font-medium">May</th>
              <th className="py-1.5 pr-3 font-medium">Because</th>
              {fields.map((name) => (
                <th key={name} className="py-1.5 pr-3 font-medium capitalize">{fieldLabel(name)}</th>
              ))}
              {activity && <th className="py-1.5 pr-3 font-medium">Activity</th>}
            </tr>
          </thead>
          <tbody>
            {people.map((person) => (
              <tr key={person.id} className="border-t border-border-1 align-top">
                <td className="py-1.5 pr-3 text-fg-1">
                  {person.label}
                  {person.id === user?.id && <span className="text-fg-3"> (you)</span>}
                </td>
                <td className="py-1.5 pr-3 text-fg-2">{mayLabel(person)}</td>
                <td className="py-1.5 pr-3">
                  <span className="flex flex-wrap gap-1">
                    {reasons(person).map((reason) => (
                      <Badge key={reason}>{reason}</Badge>
                    ))}
                  </span>
                </td>
                {fields.map((name) => (
                  <td key={name} className="py-1.5 pr-3">
                    <Level level={person.fields[name]} />
                  </td>
                ))}
                {activity && (
                  <td className="py-1.5 pr-3">
                    <Level level={person.activity} />
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
