// Small pieces every automation page shares: status colours, a confirmation
// dialog that can insist on a comment, polling, and errors explained in the
// automation's own terms.

import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { ErrorAlert } from '../components/ErrorAlert'
import { Badge } from '../components/ui'
import { ApiError } from '../services/api'

const GOOD = new Set([
  'PASSED', 'SUCCESS', 'SUCCEEDED', 'APPROVED', 'MERGED', 'APPLIED', 'HEALTHY', 'SENT',
  'READY', 'OPEN', 'RELEVANT', 'UNIQUE',
])
const INFO = new Set([
  'RUNNING', 'QUEUED', 'CANDIDATE', 'SELECTED', 'READY_FOR_REVIEW', 'IN_REVIEW',
  'MERGE_APPROVED', 'MEDIUM', 'DISCOVERED', 'PREVIEW', 'INFO',
])
const WARN = new Set([
  'PENDING', 'WAITING_APPROVAL', 'WAITING_QA', 'PASSED_WITH_WARNINGS', 'NEEDS_REVIEW',
  'CONFLICT', 'ATTENTION', 'WORKER_STOPPED', 'HIGH', 'REVIEW', 'WARNING', 'UNCERTAIN',
  'CHANGES_REQUESTED',
])
const BAD = new Set([
  'FAILED', 'FAILURE', 'REJECTED', 'BLOCKED', 'ERROR', 'TIMEOUT', 'ABORTED', 'CRITICAL',
])

export function statusTone(status?: string | null): string {
  const value = (status ?? '').toUpperCase()
  if (GOOD.has(value)) return 'tone-good'
  if (BAD.has(value)) return 'tone-bad'
  if (WARN.has(value)) return 'tone-warn'
  if (INFO.has(value)) return 'tone-info'
  return 'tone-neutral'
}

export const label = (value?: string | null) =>
  (value ?? '').replace(/_/g, ' ').toLowerCase()

export function StatusBadge({ status }: { status?: string | null }) {
  if (!status) return <span className="muted small">—</span>
  return <Badge tone={statusTone(status)}>{label(status)}</Badge>
}

export const formatTime = (value?: string | null) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toISOString().replace('T', ' ').slice(0, 19) + 'Z'
}

export const formatDuration = (seconds?: number | null) => {
  if (seconds == null) return ''
  if (seconds < 60) return `${Math.round(seconds)}s`
  const minutes = Math.floor(seconds / 60)
  return minutes < 60 ? `${minutes}m ${Math.round(seconds % 60)}s`
    : `${Math.floor(minutes / 60)}h ${minutes % 60}m`
}

export const repoName = (url?: string | null) =>
  (url ?? '').replace(/\/+$/, '').split('/').pop()?.replace(/\.git$/, '') ?? ''

/** Reload every `ms` while the page is visible, so read views stay current. */
export function useAutoRefresh(reload: () => void, ms = 5000) {
  const latest = useRef(reload)
  latest.current = reload
  useEffect(() => {
    const timer = setInterval(() => {
      if (typeof document === 'undefined' || document.visibilityState !== 'hidden') {
        latest.current()
      }
    }, ms)
    return () => clearInterval(timer)
  }, [ms])
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="muted small empty">{children}</div>
}

// The automation reuses some error codes with its own meaning; the generic
// guidance (written for GitHub tokens) would point the reader the wrong way.
const AUTOMATION_GUIDANCE: Record<string, { title: string; text: string }> = {
  IDENTITY_REQUIRED: {
    title: 'An automation identity is needed',
    text: 'Choose who you are acting as (dev mode) or paste your personal automation token at the top of the page, then repeat the action.',
  },
  FORBIDDEN: {
    title: 'Not allowed for this identity',
    text: 'Your identity lacks the role, or is not listed as an owner of this track for this kind of approval. Ask a track owner.',
  },
  CONFLICT: {
    title: 'Not possible in the current state',
    text: 'The batch or approval has moved on since this page loaded. The view refreshes itself; check the current state and try again.',
  },
  AUTOMATION_UNAVAILABLE: {
    title: 'Automation is not configured',
    text: 'The backend could not load its automation config or state database. See docs/automation-platform/17-LOCAL-SETUP-AND-EXECUTION.md.',
  },
}

export function AutomationError({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  if (!error) return null
  const code = error instanceof ApiError ? error.code : ''
  const known = AUTOMATION_GUIDANCE[code]
  if (!known) return <ErrorAlert error={error} onRetry={onRetry} />
  return (
    <div className="alert error" role="alert">
      <h3>{known.title}</h3>
      <p>{error instanceof Error ? error.message : String(error)}</p>
      <p style={{ marginTop: 6 }}>{known.text}</p>
      {onRetry && (
        <div className="actions" style={{ marginTop: 8 }}>
          <button onClick={onRetry}>Try again</button>
        </div>
      )}
    </div>
  )
}

export interface ConfirmRequest {
  title: string
  description: ReactNode
  confirmLabel: string
  danger?: boolean
  /** Whether a comment must be written before confirming. */
  requireComment?: boolean
  commentLabel?: string
  /** Extra single-line input, e.g. a merge commit SHA. */
  extraLabel?: string
  onConfirm: (comment: string, extra: string) => Promise<unknown> | void
}

/** A modal that states what will happen and, when asked, insists on a comment. */
export function ConfirmDialog({ request, onClose }: {
  request: ConfirmRequest | null
  onClose: () => void
}) {
  const [comment, setComment] = useState('')
  const [extra, setExtra] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)

  useEffect(() => { setComment(''); setExtra(''); setError(null); setBusy(false) }, [request])
  if (!request) return null
  const blocked = request.requireComment && !comment.trim()

  return (
    <div className="modal-backdrop">
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
        <h3 id="confirm-title">{request.title}</h3>
        <div className="small" style={{ marginBottom: 10 }}>{request.description}</div>
        <label className="field" htmlFor="confirm-comment">
          <span>{request.commentLabel ?? 'Comment'}{request.requireComment ? ' (required)' : ' (optional)'}</span>
        </label>
        <textarea
          id="confirm-comment" rows={3} value={comment}
          onChange={(event) => setComment(event.target.value)}
        />
        {request.extraLabel && (
          <>
            <label className="field" htmlFor="confirm-extra" style={{ marginTop: 8 }}>
              <span>{request.extraLabel}</span>
            </label>
            <input id="confirm-extra" type="text" value={extra}
              onChange={(event) => setExtra(event.target.value)} />
          </>
        )}
        {blocked && <p className="small muted">A comment is required for this action.</p>}
        <AutomationError error={error} />
        <div className="actions" style={{ marginTop: 12, justifyContent: 'flex-end' }}>
          <button type="button" onClick={onClose} disabled={busy}>Cancel</button>
          <button
            type="button" className={request.danger ? 'danger' : 'primary'}
            disabled={busy || blocked}
            onClick={async () => {
              setBusy(true); setError(null)
              try {
                await request.onConfirm(comment.trim(), extra.trim())
                onClose()
              } catch (caught) {
                setError(caught)
                setBusy(false)
              }
            }}
          >
            {busy ? 'Working…' : request.confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}

/** The tracks select shared by the filter bars. */
export function TrackSelect({ id, value, tracks, onChange, allowAll = true }: {
  id: string
  value: string
  tracks: { id: string; name: string }[]
  onChange: (value: string) => void
  allowAll?: boolean
}) {
  return (
    <select id={id} value={value} onChange={(event) => onChange(event.target.value)}>
      {allowAll && <option value="">All tracks</option>}
      {tracks.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
    </select>
  )
}
