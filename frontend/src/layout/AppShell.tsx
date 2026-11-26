// The one frame around every page of the dashboard: a single header (who you
// are acting as, whether the worker is alive), one sidebar, and the page.

import { createContext, useContext, useEffect, useState } from 'react'
import type { ReactNode } from 'react'

import { Badge } from '../components/ui'
import { useAsyncData } from '../hooks/useApi'
import { automationApi } from '../services/automationApi'
import {
  automationToken, devUser, setAutomationToken, setDevUser,
} from '../services/api'
import type { Identity, Identities } from '../types/automation'
import { Link } from '../automation/router'
import { AutomationError, formatTime, useAutoRefresh } from '../automation/shared'

export interface NavGroup {
  heading: string | null
  items: { path: string; label: string }[]
}

// Every section of the application, grouped by what it is for. Package Manager
// is the original tool; Automation is the RT3/ST7 release-track pipeline.
export const NAV_GROUPS: NavGroup[] = [
  { heading: null, items: [{ path: '/', label: 'Overview' }] },
  { heading: 'Package Manager', items: [{ path: '/packages', label: 'Packages' }] },
  {
    heading: 'Automation',
    items: [
      { path: '/tracks', label: 'Tracks' },
      { path: '/discovery', label: 'Discovery' },
      { path: '/approvals', label: 'Approvals' },
      { path: '/pipeline', label: 'Pipeline' },
      { path: '/builds', label: 'Builds & Tests' },
      { path: '/pull-requests', label: 'Pull Requests' },
      { path: '/logs', label: 'Logs & Audit' },
    ],
  },
  { heading: 'System', items: [{ path: '/config', label: 'Configuration' }] },
]

export const SECTION_PATHS = NAV_GROUPS.flatMap((group) => group.items.map((i) => i.path))

export function Sidebar({ current }: { current: string }) {
  return (
    <nav className="app-sidebar" aria-label="Sections">
      {NAV_GROUPS.map((group) => (
        <div className="nav-group" key={group.heading ?? 'top'}>
          {group.heading && <div className="nav-heading">{group.heading}</div>}
          {group.items.map((item) => (
            <Link
              key={item.path} to={item.path}
              className={current === item.path ? 'active' : undefined}
            >
              {item.label}
            </Link>
          ))}
        </div>
      ))}
    </nav>
  )
}

interface IdentityState {
  me: Identity | null
  mode: string
  /** Bumped whenever the acting identity changes, so views can reload. */
  version: number
}

const IdentityContext = createContext<IdentityState>({ me: null, mode: '', version: 0 })
export const useIdentity = () => useContext(IdentityContext)

export function AppShell({ current, children }: { current: string; children: ReactNode }) {
  const [version, setVersion] = useState(0)
  const identities = useAsyncData(() => automationApi.identities(), [])
  const me = useAsyncData(() => automationApi.me(), [version])
  const worker = useAsyncData(() => automationApi.worker(), [])
  useAutoRefresh(worker.reload)

  // The package tool does not depend on the automation service, so an
  // automation problem is reported on the automation pages, not on it.
  const automationPage = current !== '/packages'
  const mode = identities.data?.mode ?? ''
  return (
    <IdentityContext.Provider value={{ me: me.data, mode, version }}>
      <header className="app-header">
        <div className="inner">
          <h1>ARCoS Package Manager</h1>
          <p>Packages, patches and release-track automation in one place.</p>
          <IdentityBar
            identities={identities.data} me={me.data}
            onChange={() => setVersion((n) => n + 1)}
          />
          {worker.data && (
            worker.data.running
              ? <Badge tone="tone-good">Worker running</Badge>
              : (
                <Badge tone="tone-warn">
                  Worker not running{worker.data.last_heartbeat
                    ? ` (last seen ${formatTime(worker.data.last_heartbeat)})` : ''}
                </Badge>
              )
          )}
        </div>
      </header>
      <div className="app-body">
        <Sidebar current={current} />
        <main className="app">
          {mode === 'dev' && (
            <div className="alert warn" role="note">
              <h3>DEV MODE – identities are claimed, not verified</h3>
              <p>Anyone who can reach this server can act as any configured identity. Use it only on your own machine.</p>
            </div>
          )}
          {automationPage && worker.data && !worker.data.running && (
            <div className="alert warn" role="status">
              <p>
                The automation worker is not running, so nothing will advance: approvals are
                recorded but no discovery, cherry-pick, build or test happens until it starts
                (<code>apm automation worker</code>).
              </p>
            </div>
          )}
          {automationPage && (
            <AutomationError error={identities.error} onRetry={identities.reload} />
          )}
          {children}
        </main>
      </div>
    </IdentityContext.Provider>
  )
}

function IdentityBar({ identities, me, onChange }: {
  identities: Identities | null
  me: Identity | null
  onChange: () => void
}) {
  const [user, setUser] = useState(devUser())
  const [token, setToken] = useState('')
  const [hasToken, setHasToken] = useState(Boolean(automationToken()))

  useEffect(() => {
    // A remembered dev identity means nothing outside dev mode.
    if (identities && identities.mode !== 'dev' && devUser()) {
      setDevUser(''); setUser(''); onChange()
    }
  }, [identities, onChange])

  if (!identities) return null
  if (identities.mode === 'dev') {
    return (
      <span className="identity-bar">
        <label htmlFor="act-as" className="small">Act as</label>{' '}
        <select
          id="act-as" value={user}
          onChange={(event) => {
            setUser(event.target.value); setDevUser(event.target.value); onChange()
          }}
        >
          <option value="">— viewer (no identity) —</option>
          {identities.identities.map((identity) => (
            <option key={identity.user} value={identity.user}>
              {identity.user} ({identity.roles.join(', ')})
            </option>
          ))}
        </select>{' '}
        <Badge tone="tone-warn">dev mode</Badge>
      </span>
    )
  }
  return (
    <form
      className="identity-bar"
      onSubmit={(event) => {
        event.preventDefault()
        setAutomationToken(token.trim()); setToken(''); setHasToken(Boolean(token.trim()))
        onChange()
      }}
    >
      {me?.authenticated
        ? <span className="small">Signed in as <strong>{me.user}</strong> ({me.roles.join(', ')})</span>
        : <span className="small muted">Viewing only</span>}{' '}
      <label htmlFor="automation-token" className="small">Personal token</label>{' '}
      <input
        id="automation-token" type="password" autoComplete="off" value={token}
        onChange={(event) => setToken(event.target.value)}
        style={{ width: 180 }}
      />{' '}
      <button type="submit" disabled={!token.trim()}>Use for this tab</button>
      {hasToken && (
        <button type="button" onClick={() => {
          setAutomationToken(''); setHasToken(false); onChange()
        }}>Forget token</button>
      )}
    </form>
  )
}
