import { useMemo } from 'react';
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'react-toastify';
import CrudKitAPIClient from '../../data/api';
import DetailPane from '../../components/DetailPane';
import InlineList from '../../components/InlineList';
import Feed from '../../components/Feed';
import History from '../../components/History';
import Permissions from '../../components/Permissions';
import { invalidateObject } from '../../data/invalidate';
import { formatApiError } from '../../utils/apiErrors';
import generateFieldPairs from '../../utils/fieldpairs';
import { useHotkeys } from 'react-hotkeys-hook';
import { url } from '../../utils/urls';
import { handleActionResult } from '../../utils/actionResult';
import { Button, Icon, Kbd, OverflowMenu, useTopbarSlots } from '../../components/ui';
import { APPROVAL_HINT } from '../../shared/ProposalPayload';
import AgentRunOutput, { AGENT_RUN_BLOCK_FIELDS } from '../../components/AgentRunOutput';
import ProgressBar from '../../components/ProgressBar';
import { jobProgressText } from '../../components/JobTray';
import { useJobsFor } from '../../data/jobs';
import { useArtifacts } from '../../data/artifacts';
import ArtifactTool from '../../components/Artifacts/ArtifactTool';

function truncateLabel(s: string, max = 18) {
  if (typeof s !== 'string') return '';
  return s.length > max ? s.slice(0, max - 1) + '…' : s;
}

function InlineTab({ inline, parent_object_id }: any) {
  const [model, fields, , inlineMetadata, createParams, , related_field_name] = inline;
  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-fg-1 capitalize tracking-tight">
          {inlineMetadata.verbose_name_plural}
        </h3>
        {inlineMetadata.can_create && inlineMetadata.inline_create && (
          <Link
            to={
              url(model, 'create') +
              (createParams ? '?' + new URLSearchParams(createParams).toString() : '')
            }
            className="ck-btn ck-btn-secondary ck-btn-sm"
          >
            <Icon name="plus" size={12} color="currentColor" />
            New
          </Link>
        )}
      </div>
      <InlineList
        fields={fields}
        model={model}
        metadata={inlineMetadata}
        parent_object_id={parent_object_id}
        related_field_name={related_field_name}
      />
    </div>
  );
}

function DetailWebTabs({ fieldPairs, object, metadata, layout, type, id, tools, right, primary, notices }: any) {
  const [searchParams, setSearchParams] = useSearchParams();
  const client = useMemo(() => new CrudKitAPIClient(), []);

  // A saved Layout's inlines, else the model's CrudKitSettings.default_inlines.
  const inlineSpecs = layout?.inlines?.length ? layout.inlines : metadata?.default_inlines || [];
  const hasInlines = inlineSpecs.length > 0;

  const inlinesQuery = useQuery({
    queryKey: ['inlines-metadata', type, id],
    enabled: hasInlines && !!metadata,
    queryFn: async () => {
      return Promise.all(
        inlineSpecs.map(async ([mdl, fields]: any) => {
          const related_field_name = metadata.relations.find(
            (r: any) => r.related_model_type === mdl,
          )?.field_name;
          const createParams = related_field_name ? { [related_field_name]: id } : {};
          return [
            mdl,
            fields,
            [],
            await client.metadata(mdl),
            createParams,
            id,
            related_field_name,
          ];
        }),
      );
    },
  });

  const inlines = inlinesQuery.data || [];
  const feedInline = metadata?.can_view_feed ? inlines.find(([m]: any) => m === 'FEI') : undefined;
  const otherInlines = inlines.filter(([m]: any) => m !== 'FEI');

  const inlineCounts = useQueries({
    queries: otherInlines.map(([mdl, , , , , , related_field_name]: any) => ({
      queryKey: ['inline-count', mdl, id],
      enabled: !!related_field_name,
      queryFn: async () => {
        const res = await client.list(mdl, {
          [related_field_name]: id,
          page_size: 1,
          _fields: 'id',
        });
        return res?.count ?? (Array.isArray(res) ? res.length : 0);
      },
    })),
  });

  const tabIds = ['properties'];
  otherInlines.forEach(([mdl]: any) => tabIds.push(`inline-${mdl}`));
  tools.forEach((tool: any) => tabIds.push(`tool-${tool.slug}`));
  tabIds.push('history');
  // Who has access is for the people who may change the record.
  if (metadata?.can_change) tabIds.push('permissions');

  const defaultTab = 'properties';
  const tabParam = searchParams.get('tab');
  const tab = tabParam && tabIds.includes(tabParam) ? tabParam : defaultTab;

  const setTab = (next: string) => {
    if (next === tab) return;
    const params = new URLSearchParams(searchParams);
    if (next === defaultTab) params.delete('tab');
    else params.set('tab', next);
    setSearchParams(params, { replace: true });
  };

  const tabs = (
    <div className="ck-topbar-tabs" role="tablist">
      <button
        type="button"
        role="tab"
        aria-selected={tab === 'properties'}
        className={`ck-tab ${tab === 'properties' ? 'is-on' : ''}`}
        onClick={() => setTab('properties')}
      >
        <span className="capitalize" title={metadata?.verbose_name}>
          {truncateLabel(metadata?.verbose_name) || 'Properties'}
        </span>
      </button>
      {otherInlines.map((inline: any, i: number) => {
        const [mdl, , , inlineMetadata] = inline;
        const tabId = `inline-${mdl}`;
        const count = inlineCounts[i]?.data;
        const isEmpty = count === 0;
        return (
          <button
            key={mdl}
            type="button"
            role="tab"
            aria-selected={tab === tabId}
            className={`ck-tab ${tab === tabId ? 'is-on' : ''} ${isEmpty ? 'is-empty' : ''}`}
            onClick={() => setTab(tabId)}
          >
            <span className="capitalize" title={inlineMetadata.verbose_name_plural}>
              {truncateLabel(inlineMetadata.verbose_name_plural)}
            </span>
            {count != null && <span className="ck-tab-count">{count}</span>}
          </button>
        );
      })}
      {tools.map((tool: any) => {
        const tabId = `tool-${tool.slug}`;
        return (
          <button
            key={tabId}
            type="button"
            role="tab"
            aria-selected={tab === tabId}
            className={`ck-tab ${tab === tabId ? 'is-on' : ''}`}
            onClick={() => setTab(tabId)}
          >
            <span title={tool.title}>{truncateLabel(tool.title)}</span>
          </button>
        );
      })}
      <button
        type="button"
        role="tab"
        aria-selected={tab === 'history'}
        className={`ck-tab ${tab === 'history' ? 'is-on' : ''}`}
        onClick={() => setTab('history')}
      >
        <span>History</span>
      </button>
      {metadata?.can_change && (
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'permissions'}
          className={`ck-tab ${tab === 'permissions' ? 'is-on' : ''}`}
          onClick={() => setTab('permissions')}
        >
          <span>Permissions</span>
        </button>
      )}
    </div>
  );

  // The breadcrumbs end with the record's ID; its name follows them, then its tabs.
  const countsKey = inlineCounts.map((q) => q.data).join(',');
  useTopbarSlots(() => ({
    title: object.label && object.label !== object.id ? { label: object.label } : undefined,
    middle: tabs,
    right,
    primary,
  }), [tab, countsKey, otherInlines.length, tools.length, object.label, object.id, object.deleted, metadata]);

  return (
    <>
      <div className="ck-vt-body">
        {notices}
        {tab === 'properties' && (
          <>
            <DetailPane
              field_pairs={
                type === 'AGR'
                  ? fieldPairs
                      .map((pair: string[]) => pair.filter((f) => !AGENT_RUN_BLOCK_FIELDS.includes(f)))
                      .filter((pair: string[]) => pair.length > 0)
                  : fieldPairs
              }
              object={object}
              metadata={metadata.fields}
              form={null}
            />
            {type === 'AGR' && <AgentRunOutput run={object} />}
            {feedInline && (() => {
              const [mdl, , , inlineMetadata, , parent_object_id, related_field_name] = feedInline;
              return (
                <Feed
                  model={mdl}
                  parent_object_id={parent_object_id}
                  metadata={inlineMetadata}
                  related_field_name={related_field_name}
                  parentType={type}
                  parentMetadata={metadata}
                />
              );
            })()}
          </>
        )}
        {otherInlines.map((inline: any) => {
          const [mdl] = inline;
          if (tab !== `inline-${mdl}`) return null;
          return (
            <InlineTab
              key={mdl}
              inline={inline}
              type={type}
              parent_object_id={id}
            />
          );
        })}
        {tools.map((tool: any) => tab === `tool-${tool.slug}` && (
          <ArtifactTool key={`${tool.slug}:${id}`} slug={tool.slug} record={id} />
        ))}
        {tab === 'history' && <History type={type} id={id} metadata={metadata} />}
        {tab === 'permissions' && <Permissions type={type} id={id} metadata={metadata} />}
      </div>
    </>
  );
}

// The tasks still working on this record; the tray also lists them.
function RunningJobs({ id }: { id: string }) {
  const jobs = useJobsFor(id).filter((job) => job.status === 'running');
  if (jobs.length === 0) return null;
  return (
    <div className="flex flex-col gap-2">
      {jobs.map((job) => (
        <div key={job.id} role="status" className="rounded-md border border-border-1 bg-bg-2 px-3 py-2">
          <div className="mb-1.5 flex items-baseline justify-between gap-3 text-sm">
            <span className="font-medium text-fg-1">{job.label}</span>
            <span className="truncate text-xs text-fg-3">{jobProgressText(job)}</span>
          </div>
          <ProgressBar done={job.done} total={job.total} label={job.label} />
        </div>
      ))}
    </div>
  );
}

function DeletedBanner({ object, onRestore, isRestoring }: any) {
  return (
    <div
      role="status"
      className="flex items-center gap-3 rounded-md border border-border-1 bg-bg-2 px-3 py-2 text-sm"
    >
      <span className="flex-1 text-fg-2">
        <span className="text-danger">●</span>{' '}
        {object.merged_into ? (
          <>
            This record was merged into{' '}
            <Link to={url(object.merged_into)} className="underline">
              {object.merged_into}
            </Link>
            .
          </>
        ) : (
          'This record was deleted.'
        )}
      </span>
      {!object.merged_into && (
        <Button size="sm" icon="rotate-ccw" onClick={onRestore} disabled={isRestoring}>
          Restore
        </Button>
      )}
    </div>
  );
}

export default function Detail() {
  const { segment } = useParams() as { segment: string };
  const id = segment;
  const type = id.substring(0, 3);
  const navigate = useNavigate();
  const client = useMemo(() => new CrudKitAPIClient(), []);
  const queryClient = useQueryClient();

  const currentUrl = useMemo(() => `/${id}`, [id]);

  useHotkeys('e', () => {
    if (id && metadata?.can_change && !objectQuery.data?.deleted) navigate(url(id, 'edit', { next: currentUrl }));
  });

  const actionMutation = useMutation({
    mutationFn: (actionName: string) => client.action(type, id, actionName),
    onSuccess: (response: any) => handleActionResult(response, navigate, queryClient),
    onError: (error: any) => {
      toast.error('Action failed: ' + (error.message || 'Unknown error'));
      console.error('Action error:', error);
    },
  });

  const metadataQuery = useQuery({
    queryKey: ['metadata', type],
    queryFn: () => client.metadata(type),
  });

  const layoutsQuery = useQuery({
    queryKey: ['layouts', type],
    queryFn: () => client.list('LAY', { model: type }),
  });

  // The API hides deleted records unless asked for them; those open with a
  // banner offering to restore them.
  const objectQuery = useQuery({
    queryKey: ['detail', type, id],
    queryFn: async () => {
      try {
        return await client.retrieve(type, id);
      } catch (error: any) {
        if (error.statusCode !== 404) throw error;
        return await client.retrieve(type, id, { deleted: 'True' });
      }
    },
  });

  const restoreMutation = useMutation({
    mutationFn: () => client.restore(type, id),
    onSuccess: () => {
      invalidateObject(queryClient, id);
      toast.success(`${objectQuery.data?.label || id} restored`);
    },
    onError: (error: any) => toast.error(`Restore failed: ${formatApiError(error)}`),
  });

  let layoutData: any = null;
  if (!layoutsQuery.isPending && layoutsQuery.data) {
    const layouts = layoutsQuery.data?.isPaginated ? layoutsQuery.data.results : layoutsQuery.data;
    if (Array.isArray(layouts) && layouts.length > 0) layoutData = layouts[0];
  }

  const object = objectQuery.data;
  const metadata = metadataQuery.data;
  // The tools offered on this kind of record: each gets a tab, and a menu entry opening it on its own page.
  const { data: artifacts } = useArtifacts();
  const tools = useMemo(
    () => (object?.deleted ? [] : (artifacts || []).filter((tool) => tool.record_types.includes(type))),
    [artifacts, object?.deleted, type],
  );
  const layout = layoutData;
  const ready =
    !objectQuery.isPending &&
    !metadataQuery.isPending &&
    !layoutsQuery.isPending &&
    !objectQuery.isError &&
    !metadataQuery.isError &&
    !layoutsQuery.isError &&
    object &&
    metadata;

  const overflowItems = useMemo(() => {
    if (!ready) return [];
    const items: any[] = [];
    (metadata.actions || []).forEach((action: any) => {
      items.push({
        label: action.verbose_name,
        icon: action.requires_approval ? 'shield' : 'zap',
        title: action.requires_approval ? APPROVAL_HINT : undefined,
        onSelect: () => {
          if (window.confirm(`Are you sure you want to ${action.verbose_name.toLowerCase()}?`)) {
            actionMutation.mutate(action.action);
          }
        },
      });
    });
    tools.forEach((tool) => {
      items.push({
        label: `Open ${tool.title}`,
        icon: 'layout-grid',
        onSelect: () => navigate(`/tools/${tool.slug}?record=${id}`),
      });
    });
    items.push({
      label: layout ? 'Edit layout' : 'Create layout',
      icon: 'edit-3',
      onSelect: () =>
        navigate(
          layout
            ? url(layout.id, 'edit', { next: currentUrl })
            : url('LAY', 'create', { model: metadata.type, next: currentUrl }),
        ),
    });
    items.push({
      label: 'History',
      icon: 'history',
      onSelect: () => navigate(`${currentUrl}?tab=history`),
    });
    if (metadata.can_change) {
      items.push({
        label: 'Permissions',
        icon: 'lock',
        onSelect: () => navigate(`${currentUrl}?tab=permissions`),
      });
    }
    if (metadata.can_delete && !object.deleted) {
      items.push({
        label: 'Delete',
        icon: 'trash-2',
        tone: 'danger',
        shortcut: 'X',
        onSelect: () => navigate(url(object.id, 'delete')),
      });
    }
    return items;
    // `actionMutation` intentionally omitted: its `.mutate` reference is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, metadata, layout, currentUrl, id, object, navigate, tools]);

  if (objectQuery.isPending || metadataQuery.isPending || layoutsQuery.isPending) {
    return <div className="px-1 py-6 text-sm text-fg-3 animate-pulse">Loading…</div>;
  }
  if (objectQuery.isError || metadataQuery.isError || layoutsQuery.isError) {
    return <div className="px-1 py-6 text-sm text-danger">Couldn&apos;t load this record.</div>;
  }

  const fieldPairs = generateFieldPairs(metadata, layout);

  return (
    <DetailWebTabs
      fieldPairs={fieldPairs}
      object={object}
      metadata={metadata}
      layout={layout}
      type={type}
      id={id}
      tools={tools}
      right={<OverflowMenu items={overflowItems} size="sm" />}
      primary={metadata.can_change && !object.deleted && (
        <Link to={url(object.id, 'edit', { next: currentUrl })} className="ck-btn ck-btn-primary ck-btn-sm">
          <Icon name="edit-3" size={12} color="currentColor" />
          Edit
          <Kbd>E</Kbd>
        </Link>
      )}
      notices={
        <>
          {object.deleted && (
            <DeletedBanner
              object={object}
              onRestore={() => restoreMutation.mutate()}
              isRestoring={restoreMutation.isPending}
            />
          )}
          <RunningJobs id={id} />
        </>
      }
    />
  );
}
