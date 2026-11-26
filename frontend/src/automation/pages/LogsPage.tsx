// H. Logs and audit: what the automation did (logs, runs, notifications) and
// what people did (audit trail).

import { useState } from 'react'

import { Card, Loading } from '../../components/ui'
import { useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import { Link } from '../router'
import {
  AutomationError, Empty, StatusBadge, TrackSelect, formatTime, label, useAutoRefresh,
} from '../shared'

type Tab = 'logs' | 'audit' | 'runs' | 'notifications'
const TABS: [Tab, string][] = [
  ['logs', 'Structured logs'], ['audit', 'Audit trail'], ['runs', 'Run history'],
  ['notifications', 'Notifications'],
]

export function LogsPage() {
  const tracks = useAsyncData(() => automationApi.tracks(), [])
  const [tab, setTab] = useState<Tab>('logs')
  const [track, setTrack] = useState('')
  const [level, setLevel] = useState('')

  return (
    <>
      <Card title="Filter">
        <div className="filters">
          <div className="field">
            <label htmlFor="l-track"><span>Track</span></label>
            <TrackSelect id="l-track" value={track} tracks={tracks.data ?? []} onChange={setTrack} />
          </div>
          {tab === 'logs' && (
            <div className="field">
              <label htmlFor="l-level"><span>Level</span></label>
              <select id="l-level" value={level} onChange={(e) => setLevel(e.target.value)}>
                <option value="">Any</option>
                {['INFO', 'WARNING', 'ERROR'].map((l) => <option key={l} value={l}>{l}</option>)}
              </select>
            </div>
          )}
        </div>
      </Card>
      <div className="tabs" role="tablist" aria-label="Log views">
        {TABS.map(([id, name]) => (
          <button key={id} role="tab" aria-selected={tab === id}
            className={tab === id ? 'tab active' : 'tab'} onClick={() => setTab(id)}>{name}</button>
        ))}
      </div>
      {tab === 'logs' && <Logs track={track} level={level} />}
      {tab === 'audit' && <Audit track={track} />}
      {tab === 'runs' && <Runs track={track} />}
      {tab === 'notifications' && <Notifications track={track} />}
    </>
  )
}

function Logs({ track, level }: { track: string; level: string }) {
  const logs = useAsyncData(
    () => automationApi.logs({ track: track || undefined, level: level || undefined }), [track, level])
  useAutoRefresh(logs.reload)
  return (
    <Card title="Structured logs">
      <AutomationError error={logs.error} onRetry={logs.reload} />
      {logs.loading && !logs.data && <Loading what="logs" />}
      {logs.data && logs.data.length === 0 && <Empty>No log entries.</Empty>}
      {logs.data && logs.data.length > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>Time</th><th>Level</th><th>Track</th><th>Batch</th><th>Stage</th><th>Message</th></tr></thead>
            <tbody>
              {logs.data.map((entry) => (
                <tr key={entry.id}>
                  <td className="small shrink">{formatTime(entry.ts)}</td>
                  <td><StatusBadge status={entry.level} /></td>
                  <td>{entry.track_id?.toUpperCase() ?? ''}</td>
                  <td>
                    {entry.batch_id != null && entry.track_id && (
                      <Link to={`/pipeline?track=${entry.track_id}&batch=${entry.batch_id}`}>#{entry.batch_id}</Link>
                    )}
                  </td>
                  <td className="small">{label(entry.stage)}</td>
                  <td className="small">
                    {entry.message}
                    {entry.data && Object.keys(entry.data).length > 0 && (
                      <div className="muted mono">{JSON.stringify(entry.data)}</div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function Audit({ track }: { track: string }) {
  const audit = useAsyncData(() => automationApi.audit(track || undefined), [track])
  useAutoRefresh(audit.reload)
  return (
    <Card title="Audit trail">
      <AutomationError error={audit.error} onRetry={audit.reload} />
      {audit.loading && !audit.data && <Loading what="the audit trail" />}
      {audit.data && audit.data.length === 0 && <Empty>No recorded actions.</Empty>}
      {audit.data && audit.data.length > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Track</th><th>Subject</th><th>Details</th></tr></thead>
            <tbody>
              {audit.data.map((entry) => (
                <tr key={entry.id}>
                  <td className="small shrink">{formatTime(entry.ts)}</td>
                  <td className="small">{entry.actor}</td>
                  <td className="mono small">{entry.action}</td>
                  <td>{entry.track_id?.toUpperCase() ?? ''}</td>
                  <td className="small">{entry.subject_type} {entry.subject_id}</td>
                  <td className="small muted mono">{entry.details ? JSON.stringify(entry.details) : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function Runs({ track }: { track: string }) {
  const runs = useAsyncData(() => automationApi.runs(track || undefined), [track])
  useAutoRefresh(runs.reload)
  return (
    <Card title="Run history">
      <AutomationError error={runs.error} onRetry={runs.reload} />
      {runs.loading && !runs.data && <Loading what="runs" />}
      {runs.data && runs.data.length === 0 && <Empty>No runs yet.</Empty>}
      {runs.data && runs.data.length > 0 && (
        <table>
          <thead><tr><th>Run</th><th>Track</th><th>Kind</th><th>Trigger</th><th>Status</th><th>Started</th><th>Finished</th><th>Result</th></tr></thead>
          <tbody>
            {runs.data.map((run) => (
              <tr key={run.id}>
                <td>#{run.id}</td>
                <td>{run.track_id.toUpperCase()}</td>
                <td className="small">{label(run.kind)}</td>
                <td className="small">{run.trigger}{run.requested_by ? ` (${run.requested_by})` : ''}</td>
                <td><StatusBadge status={run.status} /></td>
                <td className="small">{formatTime(run.started_at)}</td>
                <td className="small">{formatTime(run.finished_at)}</td>
                <td className="small">
                  {run.error ?? Object.entries(run.summary?.components ?? {}).map(([name, c]) => (
                    <div key={name}>{name}: {String(c.new ?? 0)} new, {String(c.candidates ?? 0)} candidates, {String(c.duplicates ?? 0)} duplicates</div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}

function Notifications({ track }: { track: string }) {
  const notes = useAsyncData(() => automationApi.notifications(track || undefined), [track])
  useAutoRefresh(notes.reload)
  return (
    <Card title="Notifications">
      <AutomationError error={notes.error} onRetry={notes.reload} />
      {notes.loading && !notes.data && <Loading what="notifications" />}
      {notes.data && notes.data.length === 0 && <Empty>No notifications yet.</Empty>}
      {notes.data && notes.data.length > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>Time</th><th>Event</th><th>Channel</th><th>Status</th><th>Subject</th><th>Target</th></tr></thead>
            <tbody>
              {notes.data.map((note) => (
                <tr key={note.id}>
                  <td className="small shrink">{formatTime(note.created_at)}</td>
                  <td className="small">{label(note.event)}</td>
                  <td className="small">{note.channel}</td>
                  <td>
                    <StatusBadge status={note.status} />
                    {note.error && <div className="small muted">{note.error}</div>}
                  </td>
                  <td className="small">{note.subject}</td>
                  <td className="small">{note.target}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}
