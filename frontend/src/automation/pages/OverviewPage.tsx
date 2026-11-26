// A. Executive overview: is the pipeline healthy, what is waiting for people,
// and where each track stands - in one screen.

import { Card, Loading, Stat } from '../../components/ui'
import { useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import type { Integrations } from '../../types/automation'
import { Link } from '../router'
import { AutomationError, Empty, StatusBadge, label, useAutoRefresh } from '../shared'

const HEALTH_TEXT: Record<string, string> = {
  HEALTHY: 'Healthy',
  ATTENTION: 'Needs attention: a batch has failed or is blocked',
  WORKER_STOPPED: 'Worker stopped: nothing advances',
}

export function OverviewPage() {
  const overview = useAsyncData(() => automationApi.overview(), [])
  useAutoRefresh(overview.reload)
  const data = overview.data

  if (overview.loading && !data) return <Loading what="the overview" />
  return (
    <>
      <AutomationError error={overview.error} onRetry={overview.reload} />
      {data && (
        <>
          <Card title="Pipeline health" actions={<StatusBadge status={data.pipeline_health} />}>
            <p style={{ marginTop: 0 }}>{HEALTH_TEXT[data.pipeline_health] ?? label(data.pipeline_health)}</p>
            <div className="stat-row">
              <Stat value={data.total_runs} label="Automation runs" />
              <Stat value={data.total_batches} label="Batches" />
              <Stat value={data.updates_discovered} label="Updates discovered" />
              <Stat value={data.security_pending} label="Security updates pending" />
              <Stat value={data.approvals_pending} label="Approvals pending" />
              <Stat value={data.qa_pending} label="QA pending" />
              <Stat value={data.prs_ready} label="PRs ready for review" />
              <Stat value={data.batches_failing} label="Batches failed / blocked" />
            </div>
          </Card>

          <div className="grid cols-3">
            <Card title="Cherry-picks">
              <div className="stat-row">
                <Stat value={data.cherry_picks.applied} label="Applied" />
                <Stat value={data.cherry_picks.conflicts} label="Conflicts" />
                <Stat value={data.cherry_picks.already_present} label="Already present" />
                <Stat value={data.cherry_picks.errors} label="Errors" />
              </div>
            </Card>
            <Card title="Builds">
              <div className="stat-row">
                <Stat value={data.builds.succeeded} label="Succeeded" />
                <Stat value={data.builds.failed} label="Failed" />
                <Stat value={data.builds.running} label="Running" />
              </div>
            </Card>
            <Card title="Tests">
              <div className="stat-row">
                <Stat value={data.tests.passed} label="Passed" />
                <Stat value={data.tests.failed} label="Failed" />
                <Stat value={data.tests.blocked} label="Blocked" />
              </div>
            </Card>
          </div>

          <div className="grid cols-2">
            {data.tracks.length === 0 && <Empty>No tracks are configured.</Empty>}
            {data.tracks.map((track) => (
              <Card
                key={track.id} title={`${track.name} track`}
                actions={track.paused ? <StatusBadge status="PAUSED" /> : <StatusBadge status={track.mode} />}
              >
                <dl className="definitions">
                  <dt>Kernel</dt>
                  <dd>
                    {track.current_version || 'unknown'} → target {track.target_version || 'not set'}
                  </dd>
                  <dt>Pending updates</dt><dd>{track.pending_updates}</dd>
                  <dt>Security pending</dt><dd>{track.pending_security}</dd>
                  <dt>Latest batch</dt>
                  <dd>
                    {track.latest_batch ? (
                      <>
                        <Link to={`/pipeline?track=${track.id}&batch=${track.latest_batch.id}`}>
                          {track.latest_batch.title}
                        </Link>{' '}
                        <StatusBadge status={track.latest_batch.status} />{' '}
                        <span className="small muted">at {label(track.latest_batch.current_stage)}</span>
                      </>
                    ) : <span className="muted">none yet</span>}
                  </dd>
                </dl>
                <div className="actions" style={{ marginTop: 10 }}>
                  <Link to={`/tracks?track=${track.id}`}>Track details</Link>
                  <Link to={`/discovery?track=${track.id}`}>Updates</Link>
                </div>
              </Card>
            ))}
          </div>

          <IntegrationsCard integrations={data.integrations} authMode={data.auth.mode} />
        </>
      )}
    </>
  )
}

export function IntegrationsCard({ integrations, authMode }: {
  integrations: Integrations
  authMode: string
}) {
  const rows: [string, string, string][] = [
    ['Git', integrations.git.mode === 'disabled' ? 'disabled' : integrations.git.provider,
      integrations.git.push_effective ? 'pushes apm/* branches' : 'never pushes'],
    ['Builder (Jenkins/SIT)', integrations.builder.active,
      integrations.builder.disabled_reason ?? (integrations.builder.active === 'mock'
        ? 'simulated builds; no Jenkins is contacted' : integrations.builder.jenkins_url ?? '')],
    ['Tests', integrations.tests.provider, ''],
    ['Pull requests', integrations.pull_requests.active,
      integrations.pull_requests.enabled ? 'creation enabled' : 'creation disabled; a person opens each PR'],
    ...Object.entries(integrations.notifications).map(([name, value]) => [
      `Notifications: ${name}`, value.enabled ? 'enabled' : 'disabled',
      value.configured === false && value.enabled ? 'credential missing' : '',
    ] as [string, string, string]),
    ['Identity', authMode, authMode === 'dev' ? 'claimed identities - local only' : 'personal tokens'],
  ]
  return (
    <Card title="Integrations">
      <table>
        <thead><tr><th>Integration</th><th>Active</th><th>Note</th></tr></thead>
        <tbody>
          {rows.map(([name, active, note]) => (
            <tr key={name}>
              <td>{name}</td>
              <td><StatusBadge status={active} /></td>
              <td className="small">{note}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  )
}
