import { vi } from 'vitest'

import * as ax from './automationFixtures'
import { mockApi } from './server'

export interface AutomationCall {
  method: string
  path: string
  body?: unknown
  headers: Record<string, string>
}

/**
 * Stand in for /api/automation at the fetch boundary, like mockApi does for
 * the package API (which still answers everything else, so the Packages
 * section renders too). Every call is recorded with its headers, so a test can
 * check who the dashboard said it was.
 */
export function mockAutomationApi(overrides: Record<string, unknown> = {}) {
  mockApi()
  const fallback = globalThis.fetch
  const calls: AutomationCall[] = []

  const respond = (value: unknown, status = 200) =>
    Promise.resolve(new Response(JSON.stringify(value), {
      status, headers: { 'Content-Type': 'application/json' },
    }))

  const handler = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const path = url.replace(/^.*\/api/, '')
    if (!path.startsWith('/automation')) return fallback(input, init)
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ method, path, body, headers: { ...(init?.headers as Record<string, string>) } })
    const route = path.replace(/^\/automation/, '').split('?')[0]
    const key = `${method} ${route}`
    if (key in overrides) {
      const value = overrides[key]
      if (value instanceof Response) return value.clone()
      return respond(typeof value === 'function' ? value(body) : value)
    }

    if (method === 'GET') {
      if (route === '/identities') return respond(ax.identities)
      if (route === '/me') {
        const user = (init?.headers as Record<string, string>)?.['X-APM-User']
        return respond({ user: user || 'anonymous', roles: user ? ['operator'] : ['viewer'],
          authenticated: Boolean(user), mode: 'dev' })
      }
      if (route === '/worker') return respond(ax.overview.worker)
      if (route === '/overview') return respond(ax.overview)
      if (route === '/tracks') return respond(ax.tracks)
      if (route.match(/^\/tracks\/[^/]+\/pipeline$/)) return respond(ax.st7Pipeline)
      if (route.match(/^\/batches\/\d+\/pipeline$/)) return respond(ax.st7Pipeline)
      if (route.startsWith('/updates')) return respond(ax.updates)
      if (route === '/batches') return respond([ax.st7Batch, ax.rt3Batch])
      if (route.match(/^\/batches\/\d+$/)) {
        return respond({ batch: ax.st7Batch, items: [], stages: ax.st7Pipeline.stages,
          approvals: [], builds: ax.builds, tests: [], pull_request: null,
          readiness: ax.st7Pipeline.readiness, logs: [] })
      }
      if (route === '/approvals') {
        const state = new URL(url, 'http://x').searchParams.get('state')
        return respond(state === 'PENDING' ? ax.pendingApprovals : ax.approvalHistory)
      }
      if (route === '/builds') return respond(ax.builds)
      if (route.match(/^\/builds\/\d+\/log$/)) {
        return respond({ build_id: 1, status: 'FAILURE', log: '[mock] error: implicit declaration',
          artifacts: [], diagnosis: ['net/bridge/br_fdb.c:412:9: error'] })
      }
      if (route === '/pull-requests') return respond(ax.pullRequests)
      if (route === '/config') return respond(ax.config)
      if (['/logs', '/audit', '/runs', '/notifications'].includes(route)) return respond([])
    }
    if (method === 'POST') {
      if (route.match(/^\/tracks\/[^/]+\/discover$/)) {
        return respond({ id: 42, track_id: 'rt3', kind: 'DISCOVERY', status: 'QUEUED',
          trigger: 'manual', created_at: '2026-11-22T19:02:00+00:00' }, 202)
      }
      if (route === '/batches') {
        return respond({ ...ax.rt3Batch, id: 9, number: 9, status: 'QUEUED',
          title: 'RT3 linux batch 9: 2 commit(s)' }, 201)
      }
      if (route.match(/^\/approvals\/\d+\/(approve|reject)$/)) {
        return respond({ ...ax.pendingApprovals[0], state: route.endsWith('approve') ? 'APPROVED' : 'REJECTED' })
      }
      return respond(ax.rt3Batch)
    }
    return respond({ code: 'NOT_FOUND', message: `no automation stub for ${method} ${path}` }, 404)
  })

  vi.stubGlobal('fetch', handler)
  return calls
}
