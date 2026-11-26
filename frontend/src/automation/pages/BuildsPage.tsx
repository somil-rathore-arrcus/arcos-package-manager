// F. Build and test center: every Jenkins/SIT (or mock) build, its log,
// artifacts and the test stages that ran on it.

import { useState } from 'react'

import { Card, Loading } from '../../components/ui'
import { useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import type { Build } from '../../types/automation'
import { Link } from '../router'
import {
  AutomationError, Empty, StatusBadge, TrackSelect, formatDuration, formatTime, label,
  useAutoRefresh,
} from '../shared'

export function BuildsPage({ initialTrack }: { initialTrack?: string | null }) {
  const tracks = useAsyncData(() => automationApi.tracks(), [])
  const [track, setTrack] = useState(initialTrack ?? '')
  const builds = useAsyncData(() => automationApi.builds(track || undefined), [track])
  useAutoRefresh(builds.reload)
  const [open, setOpen] = useState<number | null>(null)
  const rows = builds.data ?? []
  const selected = rows.find((b) => b.id === open) ?? null

  return (
    <>
      <Card title="Filter">
        <div className="filters"><div className="field">
          <label htmlFor="b-track"><span>Track</span></label>
          <TrackSelect id="b-track" value={track} tracks={tracks.data ?? []} onChange={setTrack} />
        </div></div>
      </Card>
      <Card title={`Builds (${rows.length})`}>
        <AutomationError error={builds.error} onRetry={builds.reload} />
        {builds.loading && !builds.data && <Loading what="builds" />}
        {builds.data && rows.length === 0 && <Empty>No build has run yet.</Empty>}
        {rows.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Job</th><th>Track</th><th>Batch</th><th>Build</th><th>Branch</th>
                <th>Status</th><th>Duration</th><th>Failure</th><th />
              </tr>
            </thead>
            <tbody>
              {rows.map((build) => (
                <tr key={build.id}>
                  <td>
                    <span className="mono">{build.job}</span>
                    <div className="small muted">{build.provider}{build.provider === 'mock' ? ' (simulated)' : ''}</div>
                  </td>
                  <td>{build.track_id.toUpperCase()}</td>
                  <td>
                    <Link to={`/pipeline?track=${build.track_id}&batch=${build.batch_id}`}>#{build.batch_number}</Link>
                  </td>
                  <td>
                    #{build.build_number ?? '?'}
                    <div className="small muted">attempt {build.attempt}</div>
                  </td>
                  <td className="mono small">{build.branch}</td>
                  <td><StatusBadge status={build.status} /></td>
                  <td className="small">{formatDuration(build.duration_seconds)}</td>
                  <td className="small">
                    {build.failure_category && <StatusBadge status={build.failure_category} />}{' '}
                    {build.failure_reason}
                  </td>
                  <td className="shrink">
                    <button onClick={() => setOpen(open === build.id ? null : build.id)}>
                      {open === build.id ? 'Hide' : 'Log & tests'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {selected && <BuildDetail build={selected} />}
    </>
  )
}

function BuildDetail({ build }: { build: Build }) {
  const log = useAsyncData(() => automationApi.buildLog(build.id), [build.id, build.status])
  return (
    <div className="grid cols-2">
      <Card title={`Build #${build.build_number ?? '?'} log`}>
        <p className="small" style={{ marginTop: 0 }}>
          Queued {formatTime(build.queued_at)} · finished {formatTime(build.finished_at) || 'not yet'}
          {build.url && <> · <span className="mono">{build.url}</span></>}
        </p>
        {build.params && (
          <p className="small">
            Parameters: {Object.entries(build.params).map(([k, v]) => (
              <code key={k} style={{ marginRight: 8 }}>{k}={v}</code>
            ))}
          </p>
        )}
        <AutomationError error={log.error} onRetry={log.reload} />
        {log.loading && !log.data && <Loading what="the build log" />}
        {log.data && (
          <>
            {log.data.diagnosis.length > 0 && (
              <div className="alert error"><h3>Evidence from the log</h3>
                <ul className="evidence">{log.data.diagnosis.map((line) => <li key={line} className="mono">{line}</li>)}</ul>
              </div>
            )}
            <pre className="diff" aria-label="Build log">{log.data.log || '(empty log)'}</pre>
            <h4 className="small">Artifacts</h4>
            {log.data.artifacts.length === 0 ? <Empty>No artifacts.</Empty> : (
              <ul className="evidence">
                {log.data.artifacts.map((a) => <li key={a.path} className="mono">{a.name}</li>)}
              </ul>
            )}
          </>
        )}
      </Card>
      <Card title="Test results">
        {build.tests.length === 0 ? <Empty>No tests have run on this batch yet.</Empty> : (
          <table>
            <thead><tr><th>Stage</th><th>Attempt</th><th>Required</th><th>Status</th><th>Summary</th></tr></thead>
            <tbody>
              {build.tests.map((test) => (
                <tr key={`${test.stage}-${test.attempt}`}>
                  <td>{label(test.stage)}</td>
                  <td>{test.attempt}</td>
                  <td>{test.required ? 'yes' : 'no'}</td>
                  <td><StatusBadge status={test.status} /></td>
                  <td className="small">{test.summary}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  )
}
