// E. Automation pipeline: one batch's way from monitoring to merge, stage by
// stage, with what failed, what is blocked, and what readiness still lacks.

import { useEffect, useState } from 'react'

import { Card, Loading } from '../../components/ui'
import { useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import type { Batch, BatchDetail, Pipeline, StageRow } from '../../types/automation'
import { useIdentity } from '../../layout/AppShell'
import { navigate } from '../router'
import {
  AutomationError, ConfirmDialog, Empty, StatusBadge, TrackSelect, formatTime, label,
  statusTone, useAutoRefresh, type ConfirmRequest,
} from '../shared'

const STAGE_LABEL: Record<string, string> = {
  MONITORING: 'Monitoring',
  ANALYSIS: 'Analysis',
  SELECTION_APPROVAL: 'Approval',
  BRANCH_PREP: 'Branch prep',
  CHERRY_PICK: 'Cherry-pick',
  BUILD: 'Build',
  TESTING: 'Testing',
  QA: 'QA',
  PR_PREPARATION: 'PR preparation',
  OWNER_REVIEW: 'Owner review',
  MERGE: 'Merge',
}

export function PipelinePage({ track: initialTrack, batch: initialBatch }: {
  track?: string | null
  batch?: string | null
}) {
  const tracks = useAsyncData(() => automationApi.tracks(), [])
  const trackId = initialTrack || tracks.data?.[0]?.id || ''
  const batchId = initialBatch ? Number(initialBatch) : null
  const batches = useAsyncData(() => automationApi.batches(trackId), [trackId], !!trackId)

  const go = (track: string, batch?: number | null) =>
    navigate(`/pipeline?track=${track}${batch ? `&batch=${batch}` : ''}`)

  return (
    <>
      <Card title="Track and batch">
        <div className="filters">
          <div className="field">
            <label htmlFor="p-track"><span>Track</span></label>
            <TrackSelect id="p-track" value={trackId} tracks={tracks.data ?? []}
              allowAll={false} onChange={(value) => go(value)} />
          </div>
          <div className="field">
            <label htmlFor="p-batch"><span>Batch</span></label>
            <select id="p-batch" value={batchId ?? ''}
              onChange={(event) => go(trackId, event.target.value ? Number(event.target.value) : null)}>
              <option value="">Latest batch</option>
              {(batches.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>#{b.number} {b.component} – {label(b.status)}</option>
              ))}
            </select>
          </div>
        </div>
        <AutomationError error={tracks.error} onRetry={tracks.reload} />
      </Card>
      {trackId && <PipelineView trackId={trackId} batchId={batchId} />}
    </>
  )
}

function PipelineView({ trackId, batchId }: { trackId: string; batchId: number | null }) {
  const { version } = useIdentity()
  const pipeline = useAsyncData<Pipeline>(
    () => (batchId ? automationApi.batchPipeline(batchId) : automationApi.trackPipeline(trackId)),
    [trackId, batchId, version])
  const id = batchId ?? pipeline.data?.batch?.id ?? null
  const detail = useAsyncData<BatchDetail | null>(
    () => (id ? automationApi.batch(id) : Promise.resolve(null)), [id, version])
  const reload = () => { pipeline.reload(); detail.reload() }
  useAutoRefresh(reload)

  if (pipeline.loading && !pipeline.data) return <Loading what="the pipeline" />
  const data = pipeline.data
  return (
    <>
      <AutomationError error={pipeline.error} onRetry={pipeline.reload} />
      {data && (
        <Card
          title={data.batch ? data.batch.title : 'No batch yet'}
          actions={data.batch && <StatusBadge status={data.batch.status} />}
        >
          {data.batch && (
            <p className="small" style={{ marginTop: 0 }}>
              <span className="mono">{data.batch.working_branch}</span> → <span className="mono">{data.batch.protected_branch}</span>
              {data.batch.head_sha && <> · head <span className="mono">{data.batch.head_sha.slice(0, 12)}</span></>}
              {data.batch.error && <span style={{ color: 'var(--bad-fg)' }}> · {data.batch.error}</span>}
            </p>
          )}
          <StageFlow stages={data.stages} />
          {data.readiness && <Readiness readiness={data.readiness} />}
        </Card>
      )}
      {data?.batch && <BatchActions batch={data.batch} stages={data.stages} onDone={reload} />}
      {detail.data && <BatchItems detail={detail.data} />}
      {data && !data.batch && (
        <Empty>No batch exists for this track yet. Discovery proposes one when it finds candidates.</Empty>
      )}
    </>
  )
}

export function StageFlow({ stages }: { stages: StageRow[] }) {
  return (
    <ol className="stage-flow" aria-label="Pipeline stages">
      {stages.map((stage) => (
        <li
          key={stage.stage} className={`stage ${statusTone(stage.status)}`}
          data-status={stage.status} aria-label={`${STAGE_LABEL[stage.stage] ?? stage.stage}: ${label(stage.status)}`}
        >
          <div className="stage-name">{STAGE_LABEL[stage.stage] ?? label(stage.stage)}</div>
          <div className="stage-status">{label(stage.status)}{(stage.attempt ?? 1) > 1 ? ` · attempt ${stage.attempt}` : ''}</div>
          {stage.summary && <div className="stage-summary">{stage.summary}</div>}
          {stage.failure_reason && <div className="stage-failure">{stage.failure_reason}</div>}
          {stage.finished_at && <div className="stage-time">{formatTime(stage.finished_at)}</div>}
        </li>
      ))}
    </ol>
  )
}

function Readiness({ readiness }: { readiness: NonNullable<Pipeline['readiness']> }) {
  return (
    <div className={`alert ${readiness.ready ? 'info' : 'neutral'}`} style={{ marginTop: 14 }}>
      <h3>{readiness.ready ? 'Ready for review' : 'Not ready for review'}</h3>
      <ul className="checks">
        {readiness.checks.map((check) => (
          <li key={check.check} className={check.ok ? 'ok' : 'not-ok'}>
            <span aria-hidden>{check.ok ? '✓' : '✗'}</span> {check.check}
            <span className="small muted"> – {check.detail}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function BatchActions({ batch, stages, onDone }: {
  batch: Batch
  stages: StageRow[]
  onDone: () => void
}) {
  const [dialog, setDialog] = useState<ConfirmRequest | null>(null)
  const [error, setError] = useState<unknown>(null)
  useEffect(() => setError(null), [batch.id])
  const closed = ['MERGED', 'REJECTED', 'CANCELLED'].includes(batch.status)
  const current = stages.find((s) => s.stage === batch.current_stage)
  const stuck = current && ['FAILED', 'BLOCKED'].includes(current.status)
  const conflictStop = batch.current_stage === 'CHERRY_PICK' && stuck
  const waitingQa = batch.status === 'WAITING_QA'

  const act = async (fn: () => Promise<unknown>) => {
    setError(null)
    try { await fn(); onDone() } catch (caught) { setError(caught) }
  }
  if (closed) return null
  return (
    <Card title="Actions">
      <div className="actions">
        <button disabled={!stuck} onClick={() => act(() => automationApi.retry(batch.id))}
          title="Run the failed stage again (a new attempt is recorded)">Retry failed stage</button>
        {conflictStop && (
          <button onClick={() => act(() => automationApi.skipConflicts(batch.id))}>
            Skip conflicting commits and continue
          </button>
        )}
        <button
          disabled={batch.status === 'MERGE_APPROVED' || !batch.base_sha}
          onClick={() => setDialog({
            title: `Roll back batch ${batch.number}`,
            description: `Reset ${batch.working_branch} to its base and start again from branch preparation. Only the apm/ working branch is touched.`,
            confirmLabel: 'Roll back', danger: true, requireComment: true,
            commentLabel: 'Reason',
            onConfirm: async (reason) => { await automationApi.rollback(batch.id, reason); onDone() },
          })}
        >Roll back</button>
        <button
          className="danger" disabled={batch.status === 'MERGE_APPROVED'}
          onClick={() => setDialog({
            title: `Cancel batch ${batch.number}`,
            description: 'The worker stops the batch, cancels a running build and returns its updates to the candidate list.',
            confirmLabel: 'Cancel batch', danger: true, requireComment: true, commentLabel: 'Reason',
            onConfirm: async (reason) => { await automationApi.cancel(batch.id, reason); onDone() },
          })}
        >Cancel batch</button>
        {waitingQa && (
          <>
            <button
              className="primary"
              onClick={() => setDialog({
                title: 'Record QA result: PASSED',
                description: 'Records the QA acceptance for this batch (QA role and track QA owner required).',
                confirmLabel: 'Record PASSED',
                onConfirm: async (comment) => { await automationApi.recordQa(batch.id, 'PASSED', comment); onDone() },
              })}
            >QA passed</button>
            <button
              className="danger"
              onClick={() => setDialog({
                title: 'Record QA result: FAILED',
                description: 'Records that QA rejected this batch. It cannot become ready for review.',
                confirmLabel: 'Record FAILED', danger: true, requireComment: true,
                commentLabel: 'What failed',
                onConfirm: async (comment) => { await automationApi.recordQa(batch.id, 'FAILED', comment); onDone() },
              })}
            >QA failed</button>
          </>
        )}
        {batch.cancel_requested ? <span className="small muted">Cancellation requested; the worker applies it.</span> : null}
      </div>
      <AutomationError error={error} />
      <ConfirmDialog request={dialog} onClose={() => setDialog(null)} />
    </Card>
  )
}

function BatchItems({ detail }: { detail: BatchDetail }) {
  if (!detail.items.length) return null
  return (
    <Card title={`Commits in batch ${detail.batch.number} (${detail.items.length})`}>
      <table>
        <thead>
          <tr><th>#</th><th>Upstream</th><th>Subject</th><th>Priority</th><th>CVE</th><th>Cherry-pick</th></tr>
        </thead>
        <tbody>
          {detail.items.map((item, index) => (
            <tr key={item.update_id}>
              <td className="shrink">{index + 1}</td>
              <td className="mono shrink">{item.short_sha}</td>
              <td>
                {item.subject}
                {item.conflict_files && item.conflict_files.length > 0 && (
                  <div className="small" style={{ color: 'var(--bad-fg)' }}>
                    conflicts in {item.conflict_files.join(', ')}
                  </div>
                )}
              </td>
              <td><StatusBadge status={item.priority} /></td>
              <td className="small mono">{(item.cves ?? []).join(', ') || '—'}</td>
              <td>
                {item.pick_result ? <StatusBadge status={item.pick_result} /> : <span className="muted small">not yet</span>}
                {item.picked_sha && <div className="small muted mono">{item.picked_sha.slice(0, 12)}</div>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  )
}
