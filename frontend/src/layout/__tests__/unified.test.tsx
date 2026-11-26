import { StrictMode } from 'react'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { setAutomationToken, setDevUser } from '../../services/api'
import { mockAutomationApi } from '../../test/automationServer'

const user = userEvent.setup()

function open(hash: string, overrides: Record<string, unknown> = {}) {
  window.location.hash = hash
  mockAutomationApi(overrides)
  render(<StrictMode><App /></StrictMode>)
}

beforeEach(() => { window.location.hash = '' })
afterEach(() => {
  cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks()
  setDevUser(''); setAutomationToken(''); sessionStorage.clear()
})

describe('one dashboard', () => {
  it('has one header and one sidebar on every section', async () => {
    for (const hash of ['#/', '#/packages', '#/approvals', '#/config']) {
      open(hash)
      expect(await screen.findByRole('navigation', { name: 'Sections' })).toBeInTheDocument()
      expect(screen.getAllByRole('banner')).toHaveLength(1)
      expect(screen.getAllByRole('navigation')).toHaveLength(1)
      expect(screen.getByRole('heading', { name: 'ARCoS Package Manager' })).toBeInTheDocument()
      cleanup()
    }
  })

  it('groups the sidebar into Package Manager and Automation', async () => {
    open('#/')
    const nav = await screen.findByRole('navigation', { name: 'Sections' })
    expect(within(nav).getByText('Package Manager')).toBeInTheDocument()
    expect(within(nav).getByText('Automation')).toBeInTheDocument()
    for (const name of ['Overview', 'Packages', 'Tracks', 'Discovery', 'Approvals',
      'Pipeline', 'Builds & Tests', 'Pull Requests', 'Logs & Audit', 'Configuration']) {
      expect(within(nav).getByRole('link', { name })).toBeInTheDocument()
    }
  })

  it('marks the current section and moves between modules without reloading', async () => {
    open('#/')
    const nav = await screen.findByRole('navigation', { name: 'Sections' })
    expect(within(nav).getByRole('link', { name: 'Overview' })).toHaveClass('active')

    await user.click(within(nav).getByRole('link', { name: 'Packages' }))
    expect(await screen.findByLabelText('Debian release')).toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: 'Packages' })).toHaveClass('active')

    await user.click(within(nav).getByRole('link', { name: 'Pipeline' }))
    expect(within(nav).getByRole('link', { name: 'Pipeline' })).toHaveClass('active')
    expect(window.location.hash).toBe('#/pipeline')
  })

  it('shows one identity control on the package page too', async () => {
    open('#/packages')
    expect(await screen.findByLabelText('Act as')).toBeInTheDocument()
  })
})

describe('unified overview', () => {
  it('shows packages and automation together', async () => {
    open('#/')
    expect(await screen.findByText('Mapped packages')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Open packages' })).toBeInTheDocument()
    expect(await screen.findByText('Pipeline health')).toBeInTheDocument()
    expect(screen.getByText('RT3 track')).toBeInTheDocument()
    expect(screen.getByText('Approvals pending')).toBeInTheDocument()
    // The integrations card says what is simulated rather than live.
    expect(screen.getByText('Integrations')).toBeInTheDocument()
  })

  it('still shows the automation half when the package service fails', async () => {
    window.location.hash = '#/'
    mockAutomationApi()
    const inner = globalThis.fetch
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('/api/health')) {
        return new Response(JSON.stringify({ code: 'X', message: 'down' }), { status: 500 })
      }
      return inner(input, init)
    }))
    render(<StrictMode><App /></StrictMode>)
    expect(await screen.findByText('Pipeline health')).toBeInTheDocument()
    expect(await screen.findByText(/package service did not answer/)).toBeInTheDocument()
  })
})
