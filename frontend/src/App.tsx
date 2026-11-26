import { AppNav, AutomationShell } from './automation/AutomationShell'
import { useHashRoute } from './automation/router'
import { ApprovalsPage } from './automation/pages/ApprovalsPage'
import { BuildsPage } from './automation/pages/BuildsPage'
import { ConfigPage } from './automation/pages/ConfigPage'
import { DiscoveryPage } from './automation/pages/DiscoveryPage'
import { LogsPage } from './automation/pages/LogsPage'
import { OverviewPage } from './automation/pages/OverviewPage'
import { PipelinePage } from './automation/pages/PipelinePage'
import { PullRequestsPage } from './automation/pages/PullRequestsPage'
import { TracksPage } from './automation/pages/TracksPage'
import { DashboardPage } from './pages/DashboardPage'

// One nav strip for every section. The package dashboard keeps its own header;
// the automation sections share the automation shell's.
export default function App() {
  const { path, params } = useHashRoute()
  const track = params.get('track')

  if (path === '/packages') {
    return (
      <>
        <AppNav current={path} />
        <DashboardPage />
      </>
    )
  }

  const page = (() => {
    switch (path) {
      case '/tracks': return <TracksPage selected={track} />
      case '/discovery': return <DiscoveryPage key={track ?? ''} initialTrack={track} />
      case '/approvals': return <ApprovalsPage />
      case '/pipeline': return <PipelinePage track={track} batch={params.get('batch')} />
      case '/builds': return <BuildsPage initialTrack={track} />
      case '/pull-requests': return <PullRequestsPage initialTrack={track} />
      case '/logs': return <LogsPage />
      case '/config': return <ConfigPage />
      default: return <OverviewPage />
    }
  })()

  return (
    <>
      <AppNav current={['/tracks', '/discovery', '/approvals', '/pipeline', '/builds',
        '/pull-requests', '/logs', '/config'].includes(path) ? path : '/'} />
      <AutomationShell>{page}</AutomationShell>
    </>
  )
}
