// The frame around every automation section: who you are acting as, whether
// the worker is alive, and the section itself.

import { createContext, useContext, useEffect, useState } from 'react'
import type { ReactNode } from 'react'

import { Badge } from '../components/ui'
import { useAsyncData } from '../hooks/useApi'
import { automationApi } from '../services/automationApi'
import {
  automationToken, devUser, setAutomationToken, setDevUser,
} from '../services/api'
import type { Identity, Identities } from '../types/automation'
import { Link } from './router'
import { AutomationError, formatTime, useAutoRefresh } from './shared'

export const SECTIONS: { path: string; label: string }[] = [
  { path: '/', label: 'Overview' },
  { path: '/tracks', label: 'Tracks' },
  { path: '/discovery', label: 'Discovery' },
  { path: '/approvals', label: 'Approvals' },
  { path: '/pipeline', label: 'Pipeline' },
  { path: '/builds', label: 'Builds & Tests' },
  { path: '/pull-requests', label: 'Pull Requests' },
  { path: '/logs', label: 'Logs & Audit' },
  { path: '/config', label: 'Configuration' },
  { path: '/packages', label: 'Packages' },
]

export function AppNav({ current }: { current: string }) {
  return (
    <nav className="app-nav" aria-label="Sections">
      <div className="inner">
        {SECTIONS.map((section) => (
          <Link
            key={section.path} to={section.path}
            className={current === section.path ? 'active' : undefined}
          >
            {section.label}
          </Link>
        ))}
      </div>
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

export function AutomationShell({ children }: { children: ReactNode }) {
  const [version, setVersion] = useState(0)
  const identities = useAsyncData(() => automationApi.identities(), [])
  const me = useAsyncData(() => automationApi.me(), [version])
  const worker = useAsyncData(() => automationApi.worker(), [])
  useAutoRefresh(worker.reload)

  const mode = identities.data?.mode ?? ''
  return (
    <IdentityContext.Provider value={{ me: me.data, mode, version }}>
      <header className="app-header">
        <div className="inner">
          <h1>ARCoS Package Manager · Automation</h1>
          <p>RT3 / ST7 release-track updates: monitor, approve, cherry-pick, build, test, review.</p>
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
      <main className="app">
        {mode === 'dev' && (
          <div className="alert warn" role="note">
            <h3>DEV MODE – identities are claimed, not verified</h3>
            <p>Anyone who can reach this server can act as any configured identity. Use it only on your own machine.</p>
          </div>
        )}
        {worker.data && !worker.data.running && (
          <div className="alert warn" role="status">
            <p>
              The automation worker is not running, so nothing will advance: approvals are
              recorded but no discovery, cherry-pick, build or test happens until it starts
              (<code>apm automation worker</code>).
            </p>
          </div>
        )}
        <AutomationError error={identities.error} onRetry={identities.reload} />
        {children}
      </main>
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
