// C. Update discovery: every upstream commit found for each track, why it was
// classified the way it was, and the selection of a batch from it.

import { useMemo, useState } from 'react'

import { Card, Loading } from '../../components/ui'
import { useAsyncAction, useAsyncData } from '../../hooks/useApi'
import { automationApi, type UpdateFilters } from '../../services/automationApi'
import type { Update } from '../../types/automation'
import { Link } from '../router'
import {
  AutomationError, ConfirmDialog, Empty, StatusBadge, TrackSelect, repoName, useAutoRefresh,
  type ConfirmRequest,
} from '../shared'

const PRIORITIES = ['CRITICAL', 'HIGH', 'REVIEW', 'MEDIUM', 'LOW']
const STATUSES = [
  'CANDIDATE', 'NEEDS_REVIEW', 'DISCOVERED', 'SELECTED', 'APPLIED', 'CONFLICT', 'DUPLICATE',
  'NOT_RELEVANT', 'RELEASE_MARKER', 'REJECTED', 'MERGED',
]
// Only these may be put into a new batch (the backend refuses the rest).
const SELECTABLE = new Set(['CANDIDATE', 'NEEDS_REVIEW', 'DISCOVERED'])
// Manual review applies to updates in no batch, in these states.
const REVIEWABLE = new Set(['CANDIDATE', 'NEEDS_REVIEW', 'DISCOVERED', 'NOT_RELEVANT', 'REJECTED'])

export function DiscoveryPage({ initialTrack }: { initialTrack?: string | null }) {
  const tracks = useAsyncData(() => automationApi.tracks(), [])
  const [draft, setDraft] = useState<UpdateFilters>({ track: initialTrack ?? '' })
  const [filters, setFilters] = useState<UpdateFilters>({ track: initialTrack ?? '' })
  const updates = useAsyncData(() => automationApi.updates(filters), [JSON.stringify(filters)])
  useAutoRefresh(updates.reload)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const create = useAsyncAction((body: Parameters<typeof automationApi.createBatch>[0]) =>
    automationApi.createBatch(body))
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)

  const review = (update: Update, status: 'CANDIDATE' | 'NOT_RELEVANT') => setConfirm({
    title: status === 'CANDIDATE' ? 'Make this update a candidate' : 'Set this update aside',
    description: (
      <>
        <span className="mono">{update.short_sha}</span> {update.subject} will become{' '}
        <strong>{status}</strong> for {update.track_id.toUpperCase()}. Nothing is applied: a
        candidate still needs a batch and its approvals.
      </>
    ),
    confirmLabel: status === 'CANDIDATE' ? 'Make candidate' : 'Mark not relevant',
    requireComment: true,
    commentLabel: 'Reason',
    onConfirm: async (reason) => {
      await automationApi.reviewUpdate(update.id, status, reason)
      updates.reload()
    },
  })

  const rows = updates.data ?? []
  const chosen = rows.filter((u) => selected.has(u.id))
  const groups = useMemo(
    () => new Set(chosen.map((u) => `${u.track_id}/${u.component}`)), [chosen])
  const mixed = groups.size > 1

  const set = (key: keyof UpdateFilters) => (value: string) =>
    setDraft((d) => ({ ...d, [key]: value }))

  return (
    <>
      <Card title="Filters">
        <form
          className="filters"
          onSubmit={(event) => { event.preventDefault(); setFilters(draft); setSelected(new Set()) }}
        >
          <div className="field">
            <label htmlFor="f-track"><span>Track</span></label>
            <TrackSelect id="f-track" value={draft.track ?? ''} tracks={tracks.data ?? []}
              onChange={set('track')} />
          </div>
          <div className="field">
            <label htmlFor="f-priority"><span>Priority</span></label>
            <select id="f-priority" value={draft.priority ?? ''}
              onChange={(e) => set('priority')(e.target.value)}>
              <option value="">Any</option>
              {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-status"><span>Status</span></label>
            <select id="f-status" value={draft.status ?? ''}
              onChange={(e) => set('status')(e.target.value)}>
              <option value="">Any</option>
              {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </div>
          <div className="field">
            <label htmlFor="f-cve"><span>CVE</span></label>
            <input id="f-cve" type="text" placeholder="CVE-2026-" value={draft.cve ?? ''}
              onChange={(e) => set('cve')(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="f-repo"><span>Repository</span></label>
            <input id="f-repo" type="text" value={draft.repository ?? ''}
              onChange={(e) => set('repository')(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="f-q"><span>SHA or subject</span></label>
            <input id="f-q" type="text" value={draft.q ?? ''}
              onChange={(e) => set('q')(e.target.value)} />
          </div>
          <div className="actions" style={{ alignSelf: 'end' }}>
            <button type="submit" className="primary">Apply filters</button>
            <button type="button" onClick={() => {
              const cleared = { track: '' }
              setDraft(cleared); setFilters(cleared); setSelected(new Set())
            }}>Clear</button>
          </div>
        </form>
      </Card>

      <Card
        title={`Updates (${rows.length})`}
        actions={(
          <span className="actions">
            <span className="small muted">{selected.size} selected</span>
            <button
              className="primary"
              disabled={!selected.size || mixed || create.loading}
              title={mixed ? 'A batch holds one track and one component' : undefined}
              onClick={async () => {
                const first = chosen[0]
                const batch = await create.run({
                  track: first.track_id, component: first.component,
                  update_ids: chosen.map((u) => u.id),
                })
                if (batch) { setSelected(new Set()); updates.reload() }
              }}
            >
              {create.loading ? 'Creating…' : `Create batch (${selected.size})`}
            </button>
          </span>
        )}
      >
        {mixed && (
          <div className="alert warn"><p>
            The selection spans {[...groups].join(', ')}. A batch belongs to one track and one
            component; tracks never share a batch.
          </p></div>
        )}
        <AutomationError error={create.error} />
        {create.data && (
          <div className="alert info"><p>
            Batch {create.data.number} ({create.data.title}) was created. It waits for
            UPDATE_SELECTION approval in the{' '}
            <Link to="/approvals">Approval Center</Link>; nothing is applied before that.
          </p></div>
        )}
        <AutomationError error={updates.error} onRetry={updates.reload} />
        {updates.loading && !updates.data && <Loading what="updates" />}
        {updates.data && rows.length === 0 && (
          <Empty>No updates match. Run "Check upstream now" on the Tracks page.</Empty>
        )}
        {rows.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th className="shrink" aria-label="Select" />
                  <th>SHA</th><th>Message</th><th>Repository</th><th>CVE</th>
                  <th>Priority</th><th>Track</th><th>Duplicate</th><th>Status</th><th>Approval</th>
                  <th>Review</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((u) => (
                  <UpdateRow
                    key={u.id} update={u} checked={selected.has(u.id)} onReview={review}
                    onToggle={() => setSelected((s) => {
                      const next = new Set(s)
                      if (next.has(u.id)) next.delete(u.id)
                      else next.add(u.id)
                      return next
                    })}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  )
}

function UpdateRow({ update, checked, onToggle, onReview }: {
  update: Update
  checked: boolean
  onToggle: () => void
  onReview: (update: Update, status: 'CANDIDATE' | 'NOT_RELEVANT') => void
}) {
  const reviewable = REVIEWABLE.has(update.status) && update.batch_id == null
  const selectable = SELECTABLE.has(update.status) && update.batch_id == null
  return (
    <tr>
      <td className="shrink">
        <input
          type="checkbox" checked={checked} disabled={!selectable} onChange={onToggle}
          aria-label={`Select ${update.short_sha}`}
        />
      </td>
      <td className="mono shrink">{update.short_sha}</td>
      <td>
        {update.subject}
        {update.status_reason && <div className="small muted">{update.status_reason}</div>}
      </td>
      <td className="small">
        {repoName(update.repository)}
        <div className="muted mono">{update.source_branch}</div>
      </td>
      <td className="small mono">{update.cves.length ? update.cves.join(', ') : '—'}</td>
      <td><StatusBadge status={update.priority} /></td>
      <td className="small">{update.track_id.toUpperCase()} / {update.component}</td>
      <td>
        <StatusBadge status={update.duplicate_status} />
        {update.duplicate_of && <div className="small muted mono">{update.duplicate_of.slice(0, 12)}</div>}
      </td>
      <td>
        <StatusBadge status={update.status} />
        {update.batch_id != null && (
          <div className="small"><Link to={`/pipeline?track=${update.track_id}&batch=${update.batch_id}`}>batch</Link></div>
        )}
      </td>
      <td><StatusBadge status={update.approval_status} /></td>
      <td className="shrink">
        {reviewable && (
          <span className="actions">
            {update.status !== 'CANDIDATE' && (
              <button type="button" className="small"
                aria-label={`Make ${update.short_sha} a candidate`}
                onClick={() => onReview(update, 'CANDIDATE')}>Candidate</button>
            )}
            {update.status !== 'NOT_RELEVANT' && (
              <button type="button" className="small"
                aria-label={`Mark ${update.short_sha} not relevant`}
                onClick={() => onReview(update, 'NOT_RELEVANT')}>Not relevant</button>
            )}
          </span>
        )}
      </td>
    </tr>
  )
}
