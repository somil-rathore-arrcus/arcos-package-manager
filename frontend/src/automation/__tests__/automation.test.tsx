import { StrictMode } from 'react'
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { setAutomationToken, setDevUser } from '../../services/api'
import { mockAutomationApi, type AutomationCall } from '../../test/automationServer'
import { errorResponse } from '../../test/server'

const user = userEvent.setup()

function open(hash: string, overrides: Record<string, unknown> = {}): AutomationCall[] {
  window.location.hash = hash
  const calls = mockAutomationApi(overrides)
  render(<StrictMode><App /></StrictMode>)
  return calls
}

const posts = (calls: AutomationCall[]) => calls.filter((c) => c.method === 'POST')

beforeEach(() => { window.location.hash = '' })
afterEach(() => {
  cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks()
  setDevUser(''); setAutomationToken(''); sessionStorage.clear()
})

describe('executive overview', () => {
  it('shows the health, the counters and both tracks', async () => {
    open('#/')
    expect(await screen.findByText('Pipeline health')).toBeInTheDocument()
    expect(screen.getByText(/Needs attention/)).toBeInTheDocument()
    const updates = screen.getByText('Updates discovered').closest('.stat')!
    expect(within(updates as HTMLElement).getByText('20')).toBeInTheDocument()
    const approvals = screen.getByText('Approvals pending').closest('.stat')!
    expect(within(approvals as HTMLElement).getByText('2')).toBeInTheDocument()
    expect(screen.getByText('RT3 track')).toBeInTheDocument()
    expect(screen.getByText('ST7 track')).toBeInTheDocument()
    expect(screen.getByText(/6\.1\.55 → target 6\.1\.57/)).toBeInTheDocument()
    expect(screen.getByText(/6\.1\.56 → target 6\.1\.57/)).toBeInTheDocument()
    // Mock integrations are said to be mock, not presented as real.
    expect(screen.getByText(/simulated builds; no Jenkins is contacted/)).toBeInTheDocument()
  })

  it('warns in dev mode that identities are claimed', async () => {
    open('#/')
    expect(await screen.findByText(/DEV MODE – identities are claimed, not verified/))
      .toBeInTheDocument()
  })

  it('warns when the worker is not running', async () => {
    open('#/', { 'GET /worker': { running: false, last_heartbeat: null, id: null } })
    expect(await screen.findByText(/automation worker is not running/)).toBeInTheDocument()
  })

  it('explains an unconfigured automation backend', async () => {
    open('#/', { 'GET /overview': errorResponse('AUTOMATION_UNAVAILABLE', 'no config', 503) })
    expect(await screen.findByText('Automation is not configured')).toBeInTheDocument()
  })
})

describe('navigation', () => {
  it('moves between sections and keeps the package dashboard reachable', async () => {
    open('#/')
    await screen.findByText('Pipeline health')
    const nav = screen.getByRole('navigation', { name: 'Sections' })

    await user.click(within(nav).getByRole('link', { name: 'Approvals' }))
    expect(await screen.findByText(/Pending approvals/)).toBeInTheDocument()
    expect(window.location.hash).toBe('#/approvals')

    await user.click(within(nav).getByRole('link', { name: 'Configuration' }))
    expect(await screen.findByText('Source and access')).toBeInTheDocument()

    await user.click(within(nav).getByRole('link', { name: 'Packages' }))
    expect(await screen.findByLabelText('Debian release')).toBeInTheDocument()
    // One header: the package dashboard's own, not the automation shell's too.
    expect(screen.getAllByRole('banner')).toHaveLength(1)
    expect(screen.getByRole('heading', { name: 'ARCoS Package Manager' })).toBeInTheDocument()
  })
})

describe('update discovery', () => {
  it('sends the chosen filters as the query string', async () => {
    const calls = open('#/discovery')
    await screen.findByText(/netfilter: nf_tables/)
    await waitFor(() => expect(screen.getByLabelText('Track').querySelectorAll('option').length).toBe(3))

    await user.selectOptions(screen.getByLabelText('Track'), 'rt3')
    await user.selectOptions(screen.getByLabelText('Priority'), 'CRITICAL')
    await user.selectOptions(screen.getByLabelText('Status'), 'CANDIDATE')
    await user.type(screen.getByLabelText('CVE'), 'CVE-2026-31001')
    await user.type(screen.getByLabelText('Repository'), 'stable')
    await user.type(screen.getByLabelText('SHA or subject'), 'nf_tables')
    await user.click(screen.getByRole('button', { name: 'Apply filters' }))

    await waitFor(() => {
      const last = calls.filter((c) => c.path.startsWith('/automation/updates')).pop()!
      const params = new URL(last.path, 'http://x').searchParams
      expect(Object.fromEntries(params)).toEqual({
        track: 'rt3', priority: 'CRITICAL', status: 'CANDIDATE', cve: 'CVE-2026-31001',
        repository: 'stable', q: 'nf_tables',
      })
    })
  })

  it('creates a batch from the selected updates of one track', async () => {
    setDevUser('operator@example.invalid')
    const calls = open('#/discovery')
    await screen.findByText(/netfilter: nf_tables/)

    // A duplicate cannot be selected.
    expect(screen.getByRole('checkbox', { name: 'Select aaaaaaaaaaa3' })).toBeDisabled()
    await user.click(screen.getByRole('checkbox', { name: 'Select aaaaaaaaaaa1' }))
    await user.click(screen.getByRole('checkbox', { name: 'Select aaaaaaaaaaa2' }))
    await user.click(screen.getByRole('button', { name: 'Create batch (2)' }))

    await screen.findByText(/waits for\s+UPDATE_SELECTION approval/)
    const created = posts(calls).find((c) => c.path === '/automation/batches')!
    expect(created.body).toEqual({ track: 'rt3', component: 'linux', update_ids: [1, 2] })
    expect(created.headers['X-APM-User']).toBe('operator@example.invalid')
  })

  it('records a manual review with its reason', async () => {
    setDevUser('operator@example.invalid')
    const calls = open('#/discovery')
    await screen.findByText(/netfilter: nf_tables/)
    await user.click(screen.getByRole('button', { name: 'Mark aaaaaaaaaaa1 not relevant' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Mark not relevant' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Reason/), 'driver not in the ARCoS config')
    await user.click(within(dialog).getByRole('button', { name: 'Mark not relevant' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const sent = posts(calls).find((c) => c.path.endsWith('/review'))!
    expect(sent.path).toBe('/automation/updates/1/review')
    expect(sent.body).toEqual({ status: 'NOT_RELEVANT', reason: 'driver not in the ARCoS config' })
  })

  it('refuses to mix tracks in one batch', async () => {
    open('#/discovery')
    await screen.findByText(/netfilter: nf_tables/)
    await user.click(screen.getByRole('checkbox', { name: 'Select aaaaaaaaaaa1' }))
    await user.click(screen.getByRole('checkbox', { name: 'Select aaaaaaaaaaa4' }))
    expect(screen.getByRole('button', { name: 'Create batch (2)' })).toBeDisabled()
    expect(screen.getByText(/tracks never share a batch/)).toBeInTheDocument()
  })
})

describe('approval center', () => {
  it('approves with the comment only after confirmation', async () => {
    setDevUser('rt3-approver@example.invalid')
    const calls = open('#/approvals')
    await user.click(await screen.findByRole('button', { name: 'Approve update selection 5' }))

    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/selects these upstream commits/)).toBeInTheDocument()
    expect(posts(calls)).toHaveLength(0)

    await user.type(within(dialog).getByLabelText(/Comment/), 'reviewed the CVE list')
    await user.click(within(dialog).getByRole('button', { name: 'Approve' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    const approve = posts(calls).find((c) => c.path === '/automation/approvals/5/approve')!
    expect(approve.body).toEqual({ comment: 'reviewed the CVE list' })
    expect(approve.headers['X-APM-User']).toBe('rt3-approver@example.invalid')
  })

  it('blocks a rejection without a comment', async () => {
    const calls = open('#/approvals')
    await user.click(await screen.findByRole('button', { name: 'Reject update selection 5' }))
    const dialog = screen.getByRole('dialog')
    const confirm = within(dialog).getByRole('button', { name: 'Reject' })
    expect(confirm).toBeDisabled()
    expect(within(dialog).getByText('A comment is required for this action.')).toBeInTheDocument()
    await user.click(confirm)
    expect(posts(calls)).toHaveLength(0)

    await user.type(within(dialog).getByLabelText(/Reason for rejecting/), 'wrong batch')
    expect(confirm).not.toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(posts(calls)).toHaveLength(0)
  })

  it('shows the decision history', async () => {
    open('#/approvals')
    expect(await screen.findByText('go ahead')).toBeInTheDocument()
    expect(screen.getByText('rt3-approver@example.invalid')).toBeInTheDocument()
  })

  it('explains a refusal for an identity that may not approve', async () => {
    setDevUser('operator@example.invalid')
    open('#/approvals', {
      'POST /approvals/5/approve': errorResponse(
        'FORBIDDEN', 'operator@example.invalid does not have the approver role', 403),
    })
    await user.click(await screen.findByRole('button', { name: 'Approve update selection 5' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Approve' }))
    expect(await screen.findByText('Not allowed for this identity')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
})

describe('pipeline', () => {
  it('renders every stage with its status, failure and readiness blockers', async () => {
    open('#/pipeline?track=st7')
    const flow = await screen.findByRole('list', { name: 'Pipeline stages' })
    const stages = within(flow).getAllByRole('listitem')
    expect(stages).toHaveLength(11)
    expect(stages[0]).toHaveAccessibleName('Monitoring: passed')
    const build = within(flow).getByLabelText('Build: failed')
    expect(build).toHaveAttribute('data-status', 'FAILED')
    expect(build).toHaveClass('tone-bad')
    expect(within(build).getByText(/compile error/)).toBeInTheDocument()
    expect(within(flow).getByLabelText('Testing: blocked')).toHaveAttribute('data-status', 'BLOCKED')
    expect(within(flow).getByLabelText('Merge: blocked')).toBeInTheDocument()
    expect(screen.getByText('Not ready for review')).toBeInTheDocument()
    expect(screen.getByText('build succeeded')).toBeInTheDocument()
  })

  it('retries the failed stage through the API', async () => {
    setDevUser('operator@example.invalid')
    const calls = open('#/pipeline?track=st7')
    await user.click(await screen.findByRole('button', { name: 'Retry failed stage' }))
    await waitFor(() =>
      expect(posts(calls).map((c) => c.path)).toContain('/automation/batches/3/retry'))
  })

  it('requires a reason to cancel a batch', async () => {
    setDevUser('operator@example.invalid')
    const calls = open('#/pipeline?track=st7')
    await user.click(await screen.findByRole('button', { name: 'Cancel batch' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('button', { name: 'Cancel batch' })).toBeDisabled()
    await user.type(within(dialog).getByLabelText(/Reason/), 'superseded')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel batch' }))
    await waitFor(() => {
      const cancel = posts(calls).find((c) => c.path === '/automation/batches/3/cancel')!
      expect(cancel.body).toEqual({ reason: 'superseded' })
    })
  })
})

describe('configuration', () => {
  it('names the credential variables and shows no secret value', async () => {
    open('#/config')
    expect(await screen.findByText('Credential variables')).toBeInTheDocument()
    expect(screen.getByText('APM_JENKINS_API_TOKEN')).toBeInTheDocument()
    expect(screen.getByText('APM_SLACK_WEBHOOK_URL')).toBeInTheDocument()
    expect(screen.getByText('APM_SMTP_PASSWORD')).toBeInTheDocument()
    expect(screen.getByText('rt3.build.parameters.BRANCH')).toBeInTheDocument()
    const text = document.body.textContent ?? ''
    expect(text).not.toMatch(/hooks\.slack\.com|ghp_|Bearer |password\s*[:=]/i)
  })
})

describe('identity', () => {
  it('sends the chosen dev identity on writes', async () => {
    const calls = open('#/tracks?track=rt3')
    const picker = await screen.findByLabelText('Act as')
    await waitFor(() => expect(picker.querySelectorAll('option').length).toBe(3))
    await user.selectOptions(picker, 'operator@example.invalid')
    await user.click(await screen.findByRole('button', { name: 'Check upstream now' }))

    expect(await screen.findByText(/Discovery run 42 is queued/)).toBeInTheDocument()
    const discover = posts(calls).find((c) => c.path === '/automation/tracks/rt3/discover')!
    expect(discover.headers['X-APM-User']).toBe('operator@example.invalid')
  })

  it('sends a personal token in tokens mode', async () => {
    const calls = open('#/tracks?track=rt3', {
      'GET /identities': { mode: 'tokens', identities: [] },
    })
    const field = await screen.findByLabelText('Personal token')
    await user.type(field, 'my-personal-token')
    await user.click(screen.getByRole('button', { name: 'Use for this tab' }))
    await user.click(await screen.findByRole('button', { name: 'Check upstream now' }))
    await waitFor(() => {
      const discover = posts(calls).find((c) => c.path === '/automation/tracks/rt3/discover')!
      expect(discover.headers['X-APM-Token']).toBe('my-personal-token')
      expect(discover.headers['X-APM-User']).toBeUndefined()
    })
    expect(screen.queryByText(/DEV MODE/)).toBeNull()
  })
})

describe('tracks', () => {
  it('shows each track separately with its unconfirmed values', async () => {
    open('#/tracks?track=st7')
    expect(await screen.findByText('ST7 · ST7 label')).toBeInTheDocument()
    expect(screen.getByText('st7.components[0].protected_branch')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'RT3' }))
    expect(await screen.findByText('RT3 · RT3 label')).toBeInTheDocument()
    expect(screen.queryByText('st7.components[0].protected_branch')).toBeNull()
  })
})

describe('builds', () => {
  it('opens a build log with its evidence', async () => {
    open('#/builds')
    await user.click(await screen.findByRole('button', { name: 'Log & tests' }))
    expect(await screen.findByLabelText('Build log')).toHaveTextContent('implicit declaration')
    expect(screen.getByText('net/bridge/br_fdb.c:412:9: error')).toBeInTheDocument()
    await act(async () => {})
  })
})
