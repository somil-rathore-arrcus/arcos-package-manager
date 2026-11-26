// B. Release tracks: one view per track (RT3, ST7), never mixed.

import { useEffect, useState } from 'react'

import { Card, Loading } from '../../components/ui'
import { useAsyncAction, useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import type { TrackView } from '../../types/automation'
import { useIdentity } from '../../layout/AppShell'
import { Link, navigate } from '../router'
import {
  AutomationError, Empty, StatusBadge, formatTime, label, repoName, useAutoRefresh,
} from '../shared'

export function TracksPage({ selected }: { selected?: string | null }) {
  const tracks = useAsyncData(() => automationApi.tracks(), [])
  useAutoRefresh(tracks.reload)
  const list = tracks.data ?? []
  const current = list.find((t) => t.id === selected) ?? list[0]

  if (tracks.loading && !tracks.data) return <Loading what="tracks" />
  return (
    <>
      <AutomationError error={tracks.error} onRetry={tracks.reload} />
      {tracks.data && list.length === 0 && <Empty>No tracks are configured.</Empty>}
      {list.length > 0 && (
        <div className="tabs" role="tablist" aria-label="Release tracks">
          {list.map((track) => (
            <button
              key={track.id} role="tab" aria-selected={track.id === current?.id}
              className={track.id === current?.id ? 'tab active' : 'tab'}
              onClick={() => navigate(`/tracks?track=${track.id}`)}
            >
              {track.name}
            </button>
          ))}
        </div>
      )}
      {current && <TrackDetail track={current} onChanged={tracks.reload} />}
    </>
  )
}

function TrackDetail({ track, onChanged }: { track: TrackView; onChanged: () => void }) {
  const { version } = useIdentity()
  const discover = useAsyncAction((id: string) => automationApi.discover(id))
  const pause = useAsyncAction((id: string, paused: boolean) =>
    paused ? automationApi.pause(id) : automationApi.resume(id))
  const [queued, setQueued] = useState<number | null>(null)
  useEffect(() => { discover.reset(); pause.reset(); setQueued(null) },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [track.id, version])

  const batch = track.latest_batch
  const run = track.latest_run
  return (
    <>
      <Card
        title={`${track.name} · ${track.release_label || 'no release label'}`}
        actions={(
          <span className="actions">
            {track.paused && <StatusBadge status="PAUSED" />}
            <StatusBadge status={track.mode} />
          </span>
        )}
      >
        <p style={{ marginTop: 0 }}>{track.description}</p>
        <div className="actions">
          <button
            className="primary" disabled={discover.loading}
            onClick={async () => {
              const result = await discover.run(track.id)
              if (result) { setQueued(result.id); onChanged() }
            }}
          >
            {discover.loading ? 'Queuing…' : 'Check upstream now'}
          </button>
          <button
            disabled={pause.loading}
            onClick={async () => { if (await pause.run(track.id, !track.paused)) onChanged() }}
          >
            {track.paused ? 'Resume track' : 'Pause track'}
          </button>
          <span className="small muted">
            Checks every {track.monitoring_interval_minutes} min · last {formatTime(track.last_discovery_at) || 'never'}
            {track.next_discovery_at && <> · next {formatTime(track.next_discovery_at)}</>}
          </span>
        </div>
        {queued != null && (
          <div className="alert info" style={{ marginTop: 10 }}>
            <p>Discovery run {queued} is queued; the worker runs it on its next tick.</p>
          </div>
        )}
        <AutomationError error={discover.error} />
        <AutomationError error={pause.error} />
      </Card>

      {track.unconfirmed.length > 0 && (
        <div className="alert warn">
          <h3>{track.unconfirmed.length} configuration value(s) are not confirmed</h3>
          <ul className="evidence">
            {track.unconfirmed.map((item) => <li key={item}><code>{item}</code></li>)}
          </ul>
          {track.todo.length > 0 && (
            <ul className="evidence">
              {track.todo.map((item) => <li key={item}>{item}</li>)}
            </ul>
          )}
        </div>
      )}

      <Card title="Components">
        <table>
          <thead>
            <tr>
              <th>Component</th><th>Protected branch</th><th>Upstream</th>
              <th>Current</th><th>Target</th><th>Missing</th><th>Checked</th>
            </tr>
          </thead>
          <tbody>
            {track.components.map((component) => (
              <tr key={component.name}>
                <td>
                  <strong>{component.name}</strong>{' '}
                  <span className="small muted">{component.kind}</span>
                  <div className="small muted mono">{repoName(component.repository)}</div>
                </td>
                <td className="mono">{component.protected_branch}</td>
                <td>
                  <span className="mono">{component.upstream_branch}</span>
                  <div className="small muted">{repoName(component.upstream_repository)}</div>
                </td>
                <td>
                  {component.current_version || '—'}
                  <div className="small muted">from {component.version_source}</div>
                </td>
                <td>{component.target_version || '—'}</td>
                <td>{component.missing_commits ?? '—'}</td>
                <td className="small">{formatTime(component.last_checked)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <div className="grid cols-2">
        <Card title="Latest batch">
          {batch ? (
            <dl className="definitions">
              <dt>Batch</dt>
              <dd>
                <Link to={`/pipeline?track=${track.id}&batch=${batch.id}`}>{batch.title}</Link>
              </dd>
              <dt>Working branch</dt><dd className="mono">{batch.working_branch}</dd>
              <dt>Status</dt>
              <dd><StatusBadge status={batch.status} /> <span className="small muted">at {label(batch.current_stage)}</span></dd>
              <dt>Applied / conflicts</dt><dd>{track.applied_commits} / {track.conflicts}</dd>
              <dt>Build</dt>
              <dd>
                {track.build ? (
                  <>
                    <StatusBadge status={track.build.status} />{' '}
                    {track.build.job} #{track.build.build_number ?? '?'}
                  </>
                ) : <span className="muted">not built</span>}
              </dd>
              <dt>Tests</dt>
              <dd>
                {track.tests.total
                  ? `${track.tests.passed} passed, ${track.tests.failed} failed, ${track.tests.blocked} blocked, ${track.tests.pending} pending`
                  : <span className="muted">none yet</span>}
              </dd>
              <dt>QA</dt><dd><StatusBadge status={track.qa_status} /></dd>
              <dt>Pull request</dt>
              <dd>
                {track.pr ? (
                  <><StatusBadge status={track.pr.status} /> <Link to={`/pull-requests?track=${track.id}`}>{track.pr.title}</Link></>
                ) : <span className="muted">none yet</span>}
              </dd>
            </dl>
          ) : <Empty>No batch yet. Approve candidates on the Discovery page or wait for the scheduler's proposal.</Empty>}
        </Card>
        <Card title="Monitoring">
          <dl className="definitions">
            <dt>Latest run</dt>
            <dd>
              {run ? (
                <>
                  #{run.id} <StatusBadge status={run.status} />{' '}
                  <span className="small muted">{run.trigger} · {formatTime(run.finished_at ?? run.created_at)}</span>
                  {run.error && <div className="small" style={{ color: 'var(--bad-fg)' }}>{run.error}</div>}
                </>
              ) : <span className="muted">no run yet</span>}
            </dd>
            <dt>Pending updates</dt><dd>{track.pending_updates}</dd>
            <dt>Security pending</dt><dd>{track.pending_security}</dd>
            <dt>By status</dt>
            <dd>
              {Object.keys(track.update_counts).length === 0 ? <span className="muted">none</span> : (
                <span className="row">
                  {Object.entries(track.update_counts).map(([status, n]) => (
                    <span key={status}><StatusBadge status={status} /> {n}</span>
                  ))}
                </span>
              )}
            </dd>
            <dt>Approvers</dt><dd className="small">{track.owners.approvers.join(', ') || 'none configured'}</dd>
            <dt>QA</dt><dd className="small">{track.owners.qa.join(', ') || 'none configured'}</dd>
            <dt>Builder job</dt><dd className="mono">{track.build_job || 'not configured'}</dd>
          </dl>
        </Card>
      </div>
    </>
  )
}
