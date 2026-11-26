// Shapes returned by /api/automation. Hand-written from the backend's read
// models (src/apm/automation/service.py); fields the UI does not use are left
// out, and the store's rows may carry more.

export type Status = string

export interface Identity {
  user: string
  roles: string[]
  authenticated: boolean
  mode: string
}

export interface Identities {
  mode: 'dev' | 'tokens' | string
  identities: { user: string; roles: string[] }[]
}

export interface WorkerStatus {
  running: boolean
  last_heartbeat: string | null
  id: string | null
  age_seconds?: number | null
}

export interface BatchSummary {
  id: number
  number: number
  track_id: string
  component: string
  title: string
  status: Status
  current_stage: string
  working_branch: string
  protected_branch: string
}

export interface Batch extends BatchSummary {
  repository: string
  base_sha: string | null
  head_sha: string | null
  created_by: string
  created_at: string
  updated_at: string
  cancel_requested: number
  error: string | null
  item_count?: number
}

export interface Run {
  id: number
  track_id: string
  kind: string
  status: Status
  trigger: string
  requested_by: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  summary: { components?: Record<string, Record<string, number | boolean>> } | null
  error: string | null
}

export interface StageRow {
  stage: string
  status: Status
  attempt?: number
  started_at?: string | null
  finished_at?: string | null
  summary?: string | null
  failure_reason?: string | null
  details?: Record<string, unknown> | null
}

export interface TrackComponent {
  name: string
  kind: string
  repository: string
  protected_branch: string
  upstream_repository: string
  upstream_branch: string
  current_version: string
  target_version: string
  version_source: string
  missing_commits: number | null
  last_checked: string | null
  patch_id_note: string | null
}

export interface TrackView {
  id: string
  name: string
  description: string
  release_label: string
  enabled: boolean
  paused: boolean
  mode: string
  working_branch_template: string
  components: TrackComponent[]
  last_discovery_at: string | null
  next_discovery_at: string | null
  monitoring_interval_minutes: number
  update_counts: Record<string, number>
  pending_security: number
  pending_updates: number
  applied_commits: number
  conflicts: number
  latest_run: Run | null
  latest_batch: Batch | null
  stages: StageRow[]
  build: {
    id: number; job: string; build_number: number | null; status: Status
    url: string | null; attempt: number; failure_reason: string | null; provider: string
  } | null
  tests: { total: number; passed: number; failed: number; pending: number; blocked: number }
  qa_status: Status | null
  pr: {
    id: number; status: Status; title: string; external_number: string | null
    url: string | null; compare_url: string | null; review_status: string
  } | null
  owners: { approvers: string[]; qa: string[]; operators: string[]; resolvers: string[] }
  unconfirmed: string[]
  todo: string[]
  build_job: string
}

export interface Overview {
  generated_at: string
  total_runs: number
  total_batches: number
  updates_discovered: number
  security_pending: number
  approvals_pending: number
  cherry_picks: { applied: number; conflicts: number; already_present: number; errors: number }
  builds: { succeeded: number; failed: number; running: number }
  tests: { passed: number; failed: number; blocked: number }
  qa_pending: number
  prs_ready: number
  batches_failing: number
  pipeline_health: string
  worker: WorkerStatus
  tracks: {
    id: string; name: string; paused: boolean; mode: string
    pending_updates: number; pending_security: number
    latest_batch: BatchSummary | null
    current_version: string | null; target_version: string | null
  }[]
  integrations: Integrations
  auth: AuthInfo
}

export interface AuthInfo {
  mode: string
  production_ready: boolean
  warning: string
  tokens_configured: boolean
}

export interface Integrations {
  git: { mode: string; push: boolean; provider: string; push_effective: boolean }
  builder: {
    provider: string; active: string; jenkins_url: string | null
    credential_env: string[]; disabled_reason: string | null
  }
  tests: { provider: string }
  pull_requests: {
    provider: string; enabled: boolean; active: string
    credential_env: string; disabled_reason: string | null
  }
  notifications: Record<string, {
    enabled: boolean; configured?: boolean; credential_env?: string | string[]
  }>
}

export interface Update {
  id: number
  track_id: string
  component: string
  sha: string
  short_sha: string
  subject: string
  author?: string
  repository: string
  source_branch: string
  kind: string
  cves: string[]
  fixes?: string[]
  cc_stable?: boolean
  priority: string
  evidence?: string[]
  relevance?: string
  relevance_reason?: string
  duplicate_status: string
  duplicate_of: string | null
  status: Status
  status_reason: string | null
  approval_status: string
  batch_id: number | null
}

export interface Approval {
  id: number
  track_id: string
  batch_id: number | null
  type: string
  state: Status
  requested_action: string
  risk: string
  requested_by: string
  requested_at: string
  decided_by: string | null
  decided_at: string | null
  comment: string | null
  batch?: BatchSummary | null
}

export interface ReadinessCheck { check: string; ok: boolean; detail: string }

export interface Pipeline {
  track_id: string | null
  batch: Batch | null
  stages: StageRow[]
  readiness: { ready: boolean; blockers: string[]; checks: ReadinessCheck[] } | null
}

export interface BatchItem {
  batch_id: number
  update_id: number
  position: number
  pick_result: string | null
  picked_sha: string | null
  conflict_files: string[] | null
  error: string | null
  sha: string
  short_sha: string
  subject: string
  priority: string
  cves: string[] | null
  update_status: string
}

export interface TestRow {
  id?: number
  stage: string
  attempt: number
  required: number | boolean
  runner?: string
  status: Status
  summary: string | null
  failure_reason?: string | null
  owner?: string | null
  started_at?: string | null
  finished_at?: string | null
  passed?: number
  failed?: number
  skipped?: number
  recorded_by?: string | null
}

export interface Artifact { name: string; path: string; url: string | null }

export interface Build {
  id: number
  batch_id: number
  track_id: string
  attempt: number
  provider: string
  job: string
  branch: string
  build_number: number | null
  url: string | null
  status: Status
  queued_at: string | null
  started_at: string | null
  finished_at: string | null
  duration_seconds: number | null
  failure_reason: string | null
  failure_category: string | null
  artifacts: Artifact[] | null
  params: Record<string, string> | null
  batch_number: number
  tests: TestRow[]
}

export interface BuildLog {
  build_id: number
  status: Status
  log: string
  artifacts: Artifact[]
  diagnosis: string[]
}

export interface BatchDetail {
  batch: Batch
  items: BatchItem[]
  stages: StageRow[]
  approvals: Approval[]
  builds: Build[]
  tests: TestRow[]
  pull_request: PullRequest | null
  readiness: Pipeline['readiness']
  logs: LogEntry[]
}

export interface PrPayload {
  title: string
  body: string
  base: string
  head: string
  commits: { sha: string; subject: string; priority: string; cves: string[] }[]
  conflicts: { sha: string; subject: string; files: string[] }[]
  cves: string[]
  build_status: string | null
  tests: { stage: string; status: string; required: boolean }[]
  qa_status: string | null
  compare_url: string | null
}

export interface PullRequest {
  id: number
  batch_id: number
  track_id: string
  provider: string
  status: Status
  title: string
  base: string
  head: string
  repository: string
  external_number: string | null
  url: string | null
  compare_url: string | null
  review_status: string
  created_at: string
  updated_at: string
  payload: PrPayload | null
  batch_status?: string
  batch_number?: number
}

export interface LogEntry {
  id: number
  ts: string
  level: string
  track_id: string | null
  batch_id: number | null
  run_id: number | null
  stage: string | null
  message: string
  data: Record<string, unknown> | null
}

export interface AuditEntry {
  id: number
  ts: string
  actor: string
  action: string
  track_id: string | null
  batch_id: number | null
  subject_type: string | null
  subject_id: string | null
  details: Record<string, unknown> | null
}

export interface NotificationEntry {
  id: number
  event: string
  track_id: string | null
  batch_id: number | null
  channel: string
  target: string | null
  subject: string
  message: string
  status: Status
  error: string | null
  created_at: string
}

export interface TrackConfig {
  id: string
  name: string
  description: string
  release_label: string
  enabled: boolean
  components: Omit<TrackComponent, 'version_source' | 'missing_commits' | 'last_checked' | 'patch_id_note'>[]
  working_branch_template: string
  monitoring: { enabled: boolean; interval_minutes: number; max_commits_per_run: number }
  update_policy: {
    mode: string; auto_propose: boolean; min_priority: string; max_commits_per_batch: number
    on_conflict: string; block_ready_on_conflicts: boolean
    relevance: { ignore_paths: string[]; include_paths: string[] }
  }
  build: {
    job: string; parameters: Record<string, string>; timeout_minutes: number
    poll_seconds: number; max_retries: number; artifact_path_template: string
  }
  tests: { stages: { name: string; required: boolean; runner: string; job: string; owner: string }[] }
  approvals: { required: Record<string, boolean>; allow_self_approval: boolean }
  owners: TrackView['owners']
  notifications: { email: string[]; slack_channel: string; events: string[] }
  pull_request?: { jira_key: string }
  todo: string[]
  unconfirmed: string[]
}

export interface AutomationConfig {
  source: string
  fingerprint: string
  integrations: Integrations
  auth: AuthInfo
  roles: Record<string, string[]>
  tracks: TrackConfig[]
}
