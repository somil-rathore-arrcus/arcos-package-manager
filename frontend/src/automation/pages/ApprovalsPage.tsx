// D. Approval center: every human gate waiting for a decision, and the
// decisions already made. Nothing here approves anything on its own.

import { useState } from 'react'

import { Card, Loading } from '../../components/ui'
import { useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import type { Approval } from '../../types/automation'
import { useIdentity } from '../../layout/AppShell'
import { Link } from '../router'
import {
  AutomationError, ConfirmDialog, Empty, StatusBadge, TrackSelect, formatTime, label,
  useAutoRefresh, type ConfirmRequest,
} from '../shared'

const MEANING: Record<string, string> = {
  UPDATE_SELECTION: 'Approving selects these upstream commits for the batch.',
  CHERRY_PICK: 'Approving lets the worker create the apm/ working branch and cherry-pick onto it. The protected branch is never written.',
  BUILD: 'Approving triggers the Jenkins/SIT build of the working branch.',
  QA_ACCEPTANCE: 'Approving records that QA PASSED; rejecting records that QA FAILED.',
  PR_READINESS: 'Approving marks the consolidated pull request ready for owner review. It is refused if any build, test or QA result is missing or failed.',
  MERGE: 'Approving allows a person to merge the reviewed pull request. APM never merges.',
}

export function ApprovalsPage() {
  const { version } = useIdentity()
  const tracks = useAsyncData(() => automationApi.tracks(), [])
  const [track, setTrack] = useState('')
  const pending = useAsyncData(
    () => automationApi.approvals({ state: 'PENDING', track: track || undefined }), [track, version])
  const history = useAsyncData(
    () => automationApi.approvals({ track: track || undefined }), [track, version])
  const reload = () => { pending.reload(); history.reload() }
  useAutoRefresh(reload)
  const [dialog, setDialog] = useState<ConfirmRequest | null>(null)

  const decide = (approval: Approval, approve: boolean) => setDialog({
    title: `${approve ? 'Approve' : 'Reject'} ${label(approval.type)} – ${approval.track_id.toUpperCase()}`,
    description: (
      <>
        <p style={{ margin: '0 0 6px' }}>{approval.requested_action}</p>
        <p className="muted" style={{ margin: 0 }}>{MEANING[approval.type]}</p>
      </>
    ),
    confirmLabel: approve ? 'Approve' : 'Reject',
    danger: !approve,
    requireComment: !approve || approval.type === 'MERGE',
    commentLabel: approve ? 'Comment' : 'Reason for rejecting',
    onConfirm: async (comment) => {
      if (approve) await automationApi.approve(approval.id, comment)
      else await automationApi.reject(approval.id, comment)
      reload()
    },
  })

  const decided = (history.data ?? []).filter((a) => a.state !== 'PENDING')
  return (
    <>
      <Card title="Filter">
        <div className="filters"><div className="field">
          <label htmlFor="a-track"><span>Track</span></label>
          <TrackSelect id="a-track" value={track} tracks={tracks.data ?? []} onChange={setTrack} />
        </div></div>
      </Card>

      <Card title={`Pending approvals (${pending.data?.length ?? 0})`}>
        <AutomationError error={pending.error} onRetry={pending.reload} />
        {pending.loading && !pending.data && <Loading what="approvals" />}
        {pending.data && pending.data.length === 0 && <Empty>Nothing is waiting for a decision.</Empty>}
        {pending.data && pending.data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Type</th><th>Track</th><th>Requested action</th><th>Risk</th>
                <th>Requested by</th><th>Requested</th><th />
              </tr>
            </thead>
            <tbody>
              {pending.data.map((approval) => (
                <tr key={approval.id}>
                  <td><strong>{label(approval.type)}</strong></td>
                  <td>{approval.track_id.toUpperCase()}</td>
                  <td>
                    {approval.requested_action}
                    {approval.batch && (
                      <div className="small">
                        <Link to={`/pipeline?track=${approval.track_id}&batch=${approval.batch.id}`}>
                          {approval.batch.title}
                        </Link>
                      </div>
                    )}
                  </td>
                  <td><StatusBadge status={approval.risk} /></td>
                  <td className="small">{approval.requested_by}</td>
                  <td className="small">{formatTime(approval.requested_at)}</td>
                  <td className="shrink">
                    <span className="actions">
                      <button className="primary" onClick={() => decide(approval, true)}
                        aria-label={`Approve ${label(approval.type)} ${approval.id}`}>Approve</button>
                      <button className="danger" onClick={() => decide(approval, false)}
                        aria-label={`Reject ${label(approval.type)} ${approval.id}`}>Reject</button>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card title="Decision history">
        <AutomationError error={history.error} onRetry={history.reload} />
        {history.data && decided.length === 0 && <Empty>No decisions recorded yet.</Empty>}
        {decided.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Type</th><th>Track</th><th>Batch</th><th>Decision</th>
                  <th>By</th><th>When</th><th>Comment</th>
                </tr>
              </thead>
              <tbody>
                {decided.map((approval) => (
                  <tr key={approval.id}>
                    <td>{label(approval.type)}</td>
                    <td>{approval.track_id.toUpperCase()}</td>
                    <td className="small">{approval.batch?.title ?? '—'}</td>
                    <td><StatusBadge status={approval.state} /></td>
                    <td className="small">{approval.decided_by ?? '—'}</td>
                    <td className="small">{formatTime(approval.decided_at)}</td>
                    <td className="small">{approval.comment ?? ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <ConfirmDialog request={dialog} onClose={() => setDialog(null)} />
    </>
  )
}
