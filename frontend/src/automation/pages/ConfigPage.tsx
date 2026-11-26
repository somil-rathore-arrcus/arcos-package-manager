// I. Configuration, read-only. The API sends the names of the environment
// variables that hold credentials, never their values, and this page shows
// nothing else.

import { Card, Loading } from '../../components/ui'
import { useAsyncData } from '../../hooks/useApi'
import { automationApi } from '../../services/automationApi'
import type { TrackConfig } from '../../types/automation'
import { IntegrationsCard } from './OverviewPage'
import { AutomationError, StatusBadge, label } from '../shared'

const envNames = (value?: string | string[]) =>
  (Array.isArray(value) ? value : value ? [value] : []).map((name) => (
    <code key={name} style={{ marginRight: 6 }}>{name}</code>
  ))

export function ConfigPage() {
  const config = useAsyncData(() => automationApi.config(), [])
  if (config.loading && !config.data) return <Loading what="the configuration" />
  const data = config.data
  return (
    <>
      <AutomationError error={config.error} onRetry={config.reload} />
      {data && (
        <>
          <div className="alert neutral">
            <p>
              Read-only. Credentials live only in the server's environment; this page shows the
              names of the variables that hold them, never their values. Edit{' '}
              <code>{data.source}</code> and restart to change anything.
            </p>
          </div>
          <Card title="Source and access">
            <dl className="definitions">
              <dt>Config file</dt><dd className="mono small">{data.source}</dd>
              <dt>Fingerprint</dt><dd className="mono small">{data.fingerprint}</dd>
              <dt>Identity mode</dt>
              <dd>
                <StatusBadge status={data.auth.mode} />{' '}
                <span className="small">{data.auth.warning}</span>
              </dd>
              <dt>Production-ready auth</dt><dd>{data.auth.production_ready ? 'yes' : 'no'}</dd>
              <dt>Roles</dt>
              <dd>
                <table>
                  <tbody>
                    {Object.entries(data.roles).map(([user, roles]) => (
                      <tr key={user}><td className="small">{user}</td><td className="small">{roles.join(', ')}</td></tr>
                    ))}
                  </tbody>
                </table>
              </dd>
            </dl>
          </Card>
          <IntegrationsCard integrations={data.integrations} authMode={data.auth.mode} />
          <Card title="Credential variables">
            <dl className="definitions">
              <dt>Jenkins</dt><dd>{envNames(data.integrations.builder.credential_env)}</dd>
              <dt>GitHub PRs</dt><dd>{envNames(data.integrations.pull_requests.credential_env)}</dd>
              {Object.entries(data.integrations.notifications).map(([name, value]) => (
                value.credential_env ? (
                  <span key={name} style={{ display: 'contents' }}>
                    <dt>{name}</dt><dd>{envNames(value.credential_env)}</dd>
                  </span>
                ) : null
              ))}
            </dl>
          </Card>
          {data.tracks.map((track) => <TrackConfigCard key={track.id} track={track} />)}
        </>
      )}
    </>
  )
}

function TrackConfigCard({ track }: { track: TrackConfig }) {
  return (
    <Card title={`${track.name} track`} actions={<StatusBadge status={track.enabled ? 'enabled' : 'disabled'} />}>
      {track.unconfirmed.length > 0 && (
        <div className="alert warn">
          <h3>Unconfirmed values</h3>
          <ul className="evidence">{track.unconfirmed.map((u) => <li key={u}><code>{u}</code></li>)}</ul>
        </div>
      )}
      <div className="grid cols-2">
        <dl className="definitions">
          <dt>Components</dt>
          <dd>
            {track.components.map((c) => (
              <div key={c.name} className="small">
                <strong>{c.name}</strong> ({c.kind}): protected <code>{c.protected_branch}</code>,
                follows <code>{c.upstream_branch}</code>
              </div>
            ))}
          </dd>
          <dt>Working branches</dt><dd className="mono small">{track.working_branch_template}</dd>
          <dt>Monitoring</dt>
          <dd className="small">
            {track.monitoring.enabled ? `every ${track.monitoring.interval_minutes} min` : 'off'},
            {' '}up to {track.monitoring.max_commits_per_run} commits per run
          </dd>
          <dt>Update policy</dt>
          <dd className="small">
            {track.update_policy.mode}, minimum {track.update_policy.min_priority},
            {' '}≤ {track.update_policy.max_commits_per_batch} commits per batch,
            {' '}on conflict: {track.update_policy.on_conflict}
            {track.update_policy.auto_propose ? ', proposes batches automatically' : ''}
          </dd>
          <dt>Ignored paths</dt>
          <dd className="small mono">{track.update_policy.relevance.ignore_paths.join(' ') || 'none'}</dd>
          <dt>Approvals required</dt>
          <dd>
            {Object.entries(track.approvals.required).map(([kind, needed]) => (
              <span key={kind} style={{ marginRight: 6 }}>
                <StatusBadge status={needed ? 'REQUIRED' : 'NOT_REQUIRED'} /> <span className="small">{label(kind)}</span>
              </span>
            ))}
            <div className="small muted">self-approval {track.approvals.allow_self_approval ? 'allowed' : 'not allowed'}</div>
          </dd>
        </dl>
        <dl className="definitions">
          <dt>Build job</dt><dd className="mono">{track.build.job || 'not configured'}</dd>
          <dt>Parameters</dt>
          <dd className="small">
            {Object.entries(track.build.parameters).map(([k, v]) => (
              <div key={k}><code>{k}</code> = <code>{v}</code></div>
            ))}
          </dd>
          <dt>Timeout / retries</dt>
          <dd className="small">{track.build.timeout_minutes} min, {track.build.max_retries} automatic retr{track.build.max_retries === 1 ? 'y' : 'ies'}</dd>
          <dt>Test stages</dt>
          <dd className="small">
            {track.tests.stages.map((s) => (
              <div key={s.name}>{label(s.name)}: {s.runner}{s.required ? '' : ' (optional)'}{s.owner ? ` · ${s.owner}` : ''}</div>
            ))}
          </dd>
          <dt>Owners</dt>
          <dd className="small">
            approvers {track.owners.approvers.join(', ') || 'none'}; QA {track.owners.qa.join(', ') || 'none'}
          </dd>
          <dt>Notifications</dt>
          <dd className="small">
            email {track.notifications.email.join(', ') || 'none'}; Slack {track.notifications.slack_channel || 'none'}
            <div className="muted">{track.notifications.events.map(label).join(', ')}</div>
          </dd>
        </dl>
      </div>
    </Card>
  )
}
