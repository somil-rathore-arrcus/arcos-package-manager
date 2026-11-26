import { useHashRoute } from './automation/router'
import { ApprovalsPage } from './automation/pages/ApprovalsPage'
import { BuildsPage } from './automation/pages/BuildsPage'
import { ConfigPage } from './automation/pages/ConfigPage'
import { DiscoveryPage } from './automation/pages/DiscoveryPage'
import { LogsPage } from './automation/pages/LogsPage'
import { PipelinePage } from './automation/pages/PipelinePage'
import { PullRequestsPage } from './automation/pages/PullRequestsPage'
import { TracksPage } from './automation/pages/TracksPage'
import { AppShell, SECTION_PATHS } from './layout/AppShell'
import { DashboardPage } from './pages/DashboardPage'
import { UnifiedOverviewPage } from './pages/OverviewPage'

// One application: one shell (header, identity, sidebar) around every section.
// Package Manager and Automation are sections of it, not separate dashboards.
export default function App() {
  const { path, params } = useHashRoute()
  const track = params.get('track')

  const page = (() => {
    switch (path) {
      case '/packages': return <DashboardPage />
      case '/tracks': return <TracksPage selected={track} />
      case '/discovery': return <DiscoveryPage key={track ?? ''} initialTrack={track} />
      case '/approvals': return <ApprovalsPage />
      case '/pipeline': return <PipelinePage track={track} batch={params.get('batch')} />
      case '/builds': return <BuildsPage initialTrack={track} />
      case '/pull-requests': return <PullRequestsPage initialTrack={track} />
      case '/logs': return <LogsPage />
      case '/config': return <ConfigPage />
      default: return <UnifiedOverviewPage />
    }
  })()

  return (
    <AppShell current={SECTION_PATHS.includes(path) ? path : '/'}>
      {page}
    </AppShell>
  )
}
