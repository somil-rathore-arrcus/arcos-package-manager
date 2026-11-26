// A hash router small enough to read: `#/section?key=value`. No dependency,
// and the server's catch-all keeps serving index.html for every path.

import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'

export interface Route {
  path: string
  params: URLSearchParams
}

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#/, '') || '/'
  const [path, search = ''] = raw.split('?')
  return { path: path || '/', params: new URLSearchParams(search) }
}

export function navigate(to: string) {
  const target = to.startsWith('#') ? to : `#${to}`
  if (window.location.hash !== target) window.location.hash = target
  // Dispatch ourselves too: some environments do not fire hashchange for a
  // programmatic change, and the listener is idempotent.
  window.dispatchEvent(new HashChangeEvent('hashchange'))
}

export function useHashRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash))
  const update = useCallback(() => setRoute(parseHash(window.location.hash)), [])
  useEffect(() => {
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [update])
  return route
}

export function Link({ to, children, className, title }: {
  to: string
  children: ReactNode
  className?: string
  title?: string
}) {
  return (
    <a
      href={`#${to}`} className={className} title={title}
      onClick={(event) => { event.preventDefault(); navigate(to) }}
    >
      {children}
    </a>
  )
}
