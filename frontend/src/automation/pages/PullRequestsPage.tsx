// G. Pull requests: one consolidated PR per batch, its preview, and the two
// human steps after it - owner review and recording the merge a person made.

import { useState } from 'react'

import { Card, ExternalLink, Loading } from '../../components/ui'
import { useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import type { PullRequest } from '../../types/automation'
import { useIdentity } from '../../layout/AppShell'
import { Link } from '../router'
import {
  AutomationError, ConfirmDialog, Empty, StatusBadge, TrackSelect, formatTime, label,
  useAutoRefresh, type ConfirmRequest,
} from '../shared'

export function PullRequestsPage({ initialTrack }: { initialTrack?: string | null }) {
  const { version } = useIdentity()
  const tracks = useAsyncData(() => automationApi.tracks(), [])
  const [track, setTrack] = useState(initialTrack ?? '')
  const prs = useAsyncData(() => automationApi.pullRequests(track || undefined), [track, version])
  useAutoRefresh(prs.reload)
  const [open, setOpen] = useState<number | null>(null)
  const rows = prs.data ?? []
  const selected = rows.find((p) => p.id === open) ?? rows[0] ?? null

  return (
    <>
      <div className="alert neutral">
        <p>
          APM never merges. A pull request is opened by the configured provider (the mock here)
          or by a person from its compare link; owners review it, approve the merge, merge it
          themselves, and record it here.
        </p>
      </div>
      <Card title="Filter">
        <div className="filters"><div className="field">
          <label htmlFor="pr-track"><span>Track</span></label>
          <TrackSelect id="pr-track" value={track} tracks={tracks.data ?? []} onChange={setTrack} />
        </div></div>
      </Card>
      <Card title={`Consolidated pull requests (${rows.length})`}>
        <AutomationError error={prs.error} onRetry={prs.reload} />
        {prs.loading && !prs.data && <Loading what="pull requests" />}
        {prs.data && rows.length === 0 && (
          <Empty>No batch has reached PR preparation yet.</Empty>
        )}
        {rows.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Title</th><th>Track</th><th>Batch</th><th>Status</th><th>Review</th>
                <th>Provider</th><th />
              </tr>
            </thead>
            <tbody>
              {rows.map((pr) => (
                <tr key={pr.id}>
                  <td>{pr.title}</td>
                  <td>{pr.track_id.toUpperCase()}</td>
                  <td>
                    <Link to={`/pipeline?track=${pr.track_id}&batch=${pr.batch_id}`}>#{pr.batch_number}</Link>
                    <div><StatusBadge status={pr.batch_status} /></div>
                  </td>
                  <td><StatusBadge status={pr.status} /></td>
                  <td><StatusBadge status={pr.review_status} /></td>
                  <td className="small">{pr.provider}{pr.external_number ? ` ${pr.external_number}` : ''}</td>
                  <td className="shrink">
                    <button onClick={() => setOpen(pr.id)} disabled={selected?.id === pr.id}>Preview</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {selected && <PullRequestDetail pr={selected} onDone={prs.reload} />}
    </>
  )
}

function PullRequestDetail({ pr, onDone }: { pr: PullRequest; onDone: () => void }) {
  const [dialog, setDialog] = useState<ConfirmRequest | null>(null)
  const payload = pr.payload
  const reviewing = pr.batch_status === 'READY_FOR_REVIEW' || pr.batch_status === 'IN_REVIEW'
  const mergeApproved = pr.batch_status === 'MERGE_APPROVED'

  return (
    <Card title={`Preview: ${pr.title}`} actions={<StatusBadge status={pr.status} />}>
      <dl className="definitions">
        <dt>Branches</dt>
        <dd><span className="mono">{pr.head}</span> → <span className="mono">{pr.base}</span></dd>
        <dt>Links</dt>
        <dd>
          {pr.url && <ExternalLink href={pr.url.startsWith('http') ? pr.url : null}>{pr.url}</ExternalLink>}
          {pr.compare_url && <> {' '}<ExternalLink href={pr.compare_url}>Compare link</ExternalLink></>}
          {!pr.url && !pr.compare_url && <span className="muted">none (not a GitHub repository)</span>}
        </dd>
        <dt>Build</dt><dd><StatusBadge status={payload?.build_status} /></dd>
        <dt>Tests</dt>
        <dd>
          {(payload?.tests ?? []).map((t) => (
            <span key={t.stage} style={{ marginRight: 8 }}>
              {label(t.stage)} <StatusBadge status={t.status} />{t.required ? '' : ' (optional)'}
            </span>
          ))}
        </dd>
        <dt>QA</dt><dd><StatusBadge status={payload?.qa_status} /></dd>
        <dt>CVEs</dt><dd className="mono small">{payload?.cves.join(', ') || 'none'}</dd>
        <dt>Updated</dt><dd className="small">{formatTime(pr.updated_at)}</dd>
      </dl>

      {payload && payload.commits.length > 0 && (
        <>
          <h4 className="small">Included commits ({payload.commits.length})</h4>
          <table>
            <thead><tr><th>Upstream</th><th>Subject</th><th>Priority</th><th>CVE</th></tr></thead>
            <tbody>
              {payload.commits.map((c) => (
                <tr key={c.sha}>
                  <td className="mono shrink">{c.sha.slice(0, 12)}</td>
                  <td>{c.subject}</td>
                  <td><StatusBadge status={c.priority} /></td>
                  <td className="small mono">{c.cves.join(', ') || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {payload && payload.conflicts.length > 0 && (
        <div className="alert warn" style={{ marginTop: 10 }}>
          <h3>Not included: cherry-pick conflicts ({payload.conflicts.length})</h3>
          <ul className="evidence">
            {payload.conflicts.map((c) => (
              <li key={c.sha}><span className="mono">{c.sha.slice(0, 12)}</span> {c.subject} – {c.files.join(', ')}</li>
            ))}
          </ul>
        </div>
      )}

      <h4 className="small">Description</h4>
      <pre className="pr-body" aria-label="Pull request description">{payload?.body ?? ''}</pre>

      <div className="actions" style={{ marginTop: 12 }}>
        <button
          className="primary" disabled={!reviewing}
          title={reviewing ? undefined : 'Available while the batch waits for owner review'}
          onClick={() => setDialog({
            title: 'Owner review: approve the pull request',
            description: 'Records that the track owners reviewed and approved this PR. The merge still needs its own MERGE approval.',
            confirmLabel: 'Record approval',
            onConfirm: async (comment) => { await automationApi.ownerReview(pr.batch_id, 'APPROVED', comment); onDone() },
          })}
        >Owners approve</button>
        <button
          disabled={!reviewing}
          onClick={() => setDialog({
            title: 'Owner review: request changes',
            description: 'Blocks the batch. Roll it back or cancel it from the Pipeline page.',
            confirmLabel: 'Request changes', danger: true, requireComment: true,
            onConfirm: async (comment) => { await automationApi.ownerReview(pr.batch_id, 'CHANGES_REQUESTED', comment); onDone() },
          })}
        >Request changes</button>
        <button
          disabled={!mergeApproved}
          title={mergeApproved ? undefined : 'Available after MERGE approval'}
          onClick={() => setDialog({
            title: 'Record that a person merged this PR',
            description: 'APM did not and will not merge. Record the merge only after it happened on GitHub.',
            confirmLabel: 'Record merge', requireComment: true,
            extraLabel: 'Merge commit SHA (optional)',
            onConfirm: async (comment, sha) => { await automationApi.recordMerged(pr.batch_id, sha, comment); onDone() },
          })}
        >Record merged</button>
      </div>
      <ConfirmDialog request={dialog} onClose={() => setDialog(null)} />
    </Card>
  )
}
