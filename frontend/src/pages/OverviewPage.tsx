// The front page of the whole dashboard: what the Package Manager knows about
// packages and upstreams, then what the automation is doing with release
// tracks, updates and approvals. Each half is the existing section's own data;
// nothing is recomputed or duplicated here.

import { Card, Loading, Stat } from '../components/ui'
import { useAsyncData } from '../hooks/useApi'
import { Link } from '../automation/router'
import { OverviewPage as AutomationOverview } from '../automation/pages/OverviewPage'
import { api } from '../services/api'

interface MappingInfo {
  rows?: number
  generated_at?: string | null
  statuses?: Record<string, number>
}

const MAPPING_ORDER = ['VERIFIED', 'NEEDS_REVIEW', 'NO_UPSTREAM']
const MAPPING_LABEL: Record<string, string> = {
  VERIFIED: 'Upstream verified',
  NEEDS_REVIEW: 'Needs review',
  NO_UPSTREAM: 'No upstream',
}

function PackageSummary() {
  const health = useAsyncData(() => api.health(), [])
  const releases = useAsyncData(() => api.releases(), [])

  if (health.loading && !health.data) return <Loading what="the package summary" />
  const caps = health.data?.capabilities ?? {}
  const mapping = (caps.mapping ?? {}) as MappingInfo
  const statuses = mapping.statuses ?? {}
  const known = MAPPING_ORDER.filter((s) => s in statuses)
  const others = Object.keys(statuses).filter((s) => !MAPPING_ORDER.includes(s))

  return (
    <Card
      title="Package Manager"
      actions={<Link to="/packages">Open packages</Link>}
    >
      {health.error != null && (
        <p className="small muted">
          The package service did not answer, so this summary is unavailable.
        </p>
      )}
      {health.data && (
        <>
          <div className="stat-row">
            <Stat value={releases.data?.length ?? '–'} label="Debian releases" />
            <Stat value={mapping.rows ?? '–'} label="Mapped packages" />
            {[...known, ...others].map((status) => (
              <Stat
                key={status} value={statuses[status]}
                label={MAPPING_LABEL[status] ?? status}
              />
            ))}
          </div>
          <p className="small muted" style={{ marginBottom: 0 }}>
            {mapping.generated_at
              ? <>Upstream mapping generated {mapping.generated_at}. </>
              : <>No upstream mapping has been generated yet. </>}
            {caps.push_enabled === true
              ? 'Pushing branches is enabled on this deployment. '
              : 'Pushing is disabled on this deployment. '}
            The tool never opens a pull request; a person opens each one.
          </p>
        </>
      )}
    </Card>
  )
}

export function UnifiedOverviewPage() {
  return (
    <>
      <PackageSummary />
      <h2 className="section-title">Release-track automation</h2>
      <AutomationOverview />
    </>
  )
}
