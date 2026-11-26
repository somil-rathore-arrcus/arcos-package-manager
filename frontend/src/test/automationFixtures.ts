// Automation API fixtures, shaped like real responses from the sandbox run.

import type {
  Approval, AutomationConfig, Batch, Build, Overview, Pipeline, PullRequest, TrackView,
  Update,
} from '../types/automation'

const integrations: Overview['integrations'] = {
  git: { mode: 'local', push: false, provider: 'local', push_effective: false },
  builder: {
    provider: 'mock', active: 'mock', jenkins_url: null,
    credential_env: ['APM_JENKINS_USER', 'APM_JENKINS_API_TOKEN'], disabled_reason: null,
  },
  tests: { provider: 'mock' },
  pull_requests: {
    provider: 'mock', enabled: false, active: 'mock',
    credential_env: 'APM_AUTOMATION_GITHUB_TOKEN', disabled_reason: null,
  },
  notifications: {
    mock: { enabled: true },
    slack: { enabled: false, credential_env: 'APM_SLACK_WEBHOOK_URL', configured: false },
    email: {
      enabled: false, configured: false,
      credential_env: ['APM_SMTP_HOST', 'APM_SMTP_USER', 'APM_SMTP_PASSWORD'],
    },
  },
}

const auth = {
  mode: 'dev', production_ready: false,
  warning: 'DEV MODE: identities are claimed, not verified. Local use only.',
  tokens_configured: false,
}

export const rt3Batch: Batch = {
  id: 1, number: 1, track_id: 'rt3', component: 'linux',
  title: 'RT3 linux batch 1: 5 commit(s), 2 critical', status: 'WAITING_QA',
  current_stage: 'QA', working_branch: 'apm/rt3/linux/batch-0001', protected_branch: 'RT3',
  repository: 'ssh://git@github.com/Arrcus/linux.git', base_sha: 'be7e3ea33447'.padEnd(40, '0'),
  head_sha: '6d66fd0cb0eb'.padEnd(40, '1'), created_by: 'scheduler',
  created_at: '2026-11-22T19:00:55+00:00', updated_at: '2026-11-22T19:00:58+00:00',
  cancel_requested: 0, error: null,
}

export const st7Batch: Batch = {
  ...rt3Batch, id: 3, number: 1, track_id: 'st7', title: 'ST7 linux batch 1: 4 commit(s)',
  status: 'FAILED', current_stage: 'BUILD', working_branch: 'apm/st7/linux/batch-0001',
  protected_branch: 'ST7',
  error: 'ST7_ARCOS_BUILDER #101 FAILURE: compile error: net/bridge/br_fdb.c:412:9: error: implicit declaration',
}

export const overview: Overview = {
  generated_at: '2026-11-22T19:01:52+00:00',
  total_runs: 7, total_batches: 3, updates_discovered: 20, security_pending: 3,
  approvals_pending: 2,
  cherry_picks: { applied: 9, conflicts: 1, already_present: 0, errors: 0 },
  builds: { succeeded: 3, failed: 1, running: 0 },
  tests: { passed: 17, failed: 1, blocked: 0 },
  qa_pending: 1, prs_ready: 0, batches_failing: 1, pipeline_health: 'ATTENTION',
  worker: { running: true, last_heartbeat: '2026-11-22T19:01:50+00:00', id: 'w1', age_seconds: 2 },
  tracks: [
    {
      id: 'rt3', name: 'RT3', paused: false, mode: 'security', pending_updates: 2,
      pending_security: 1, latest_batch: rt3Batch, current_version: '6.1.55', target_version: '6.1.57',
    },
    {
      id: 'st7', name: 'ST7', paused: false, mode: 'catch-up', pending_updates: 1,
      pending_security: 2, latest_batch: st7Batch, current_version: '6.1.56', target_version: '6.1.57',
    },
  ],
  integrations, auth,
}

const trackBase = (id: string, name: string, batch: Batch): TrackView => ({
  id, name, description: `${name} sandbox track`, release_label: `${name} label`, enabled: true,
  paused: false, mode: id === 'rt3' ? 'security' : 'catch-up',
  working_branch_template: 'apm/{track}/{component}/batch-{batch_number:04d}',
  components: [{
    name: 'linux', kind: 'kernel', repository: 'ssh://git@github.com/Arrcus/linux.git',
    protected_branch: name, upstream_repository: 'https://git.kernel.org/stable/linux.git',
    upstream_branch: 'linux-6.1.y', current_version: id === 'rt3' ? '6.1.55' : '6.1.56',
    target_version: '6.1.57', version_source: 'repository', missing_commits: 11,
    last_checked: '2026-11-22T19:00:55+00:00', patch_id_note: null,
  }],
  last_discovery_at: '2026-11-22T19:00:55+00:00', next_discovery_at: '2026-11-22T20:00:55+00:00',
  monitoring_interval_minutes: 60,
  update_counts: { CANDIDATE: 2, DUPLICATE: 1, NOT_RELEVANT: 2 },
  pending_security: 1, pending_updates: 2, applied_commits: 4, conflicts: 1,
  latest_run: {
    id: 1, track_id: id, kind: 'DISCOVERY', status: 'SUCCEEDED', trigger: 'schedule',
    requested_by: 'scheduler', created_at: '2026-11-22T19:00:54+00:00',
    started_at: '2026-11-22T19:00:54+00:00', finished_at: '2026-11-22T19:00:55+00:00',
    summary: { components: { linux: { new: 11, candidates: 5, duplicates: 1 } } }, error: null,
  },
  latest_batch: batch, stages: [],
  build: {
    id: 1, job: `${name}_ARCOS_BUILDER`, build_number: 101, status: 'SUCCESS', url: null,
    attempt: 1, failure_reason: null, provider: 'mock',
  },
  tests: { total: 6, passed: 6, failed: 0, pending: 0, blocked: 0 },
  qa_status: 'RUNNING', pr: null,
  owners: { approvers: [`${id}-approver@example.invalid`], qa: ['qa@example.invalid'], operators: [], resolvers: [] },
  unconfirmed: id === 'st7' ? ['st7.components[0].protected_branch'] : [],
  todo: [], build_job: `${name}_ARCOS_BUILDER`,
})

export const tracks: TrackView[] = [trackBase('rt3', 'RT3', rt3Batch), trackBase('st7', 'ST7', st7Batch)]

const update = (id: number, over: Partial<Update>): Update => ({
  id, track_id: 'rt3', component: 'linux', sha: `${id}`.padStart(40, 'a'),
  short_sha: `${id}`.padStart(12, 'a'), subject: `fix ${id}`,
  repository: 'https://git.kernel.org/stable/linux.git', source_branch: 'linux-6.1.y',
  kind: 'commit', cves: [], priority: 'HIGH', duplicate_status: 'UNIQUE', duplicate_of: null,
  status: 'CANDIDATE', status_reason: null, approval_status: 'NOT_REQUESTED', batch_id: null,
  ...over,
})

export const updates: Update[] = [
  update(1, { subject: 'netfilter: nf_tables: fix use-after-free', cves: ['CVE-2026-31001'], priority: 'CRITICAL' }),
  update(2, { subject: 'ext4: fix off-by-one in inode bitmap check' }),
  update(3, { subject: 'mm: fix NULL dereference', status: 'DUPLICATE', duplicate_status: 'REFERENCED', duplicate_of: 'f'.repeat(40) }),
  update(4, { track_id: 'st7', subject: 'igb: fix memory leak on probe failure' }),
]

export const pendingApprovals: Approval[] = [
  {
    id: 5, track_id: 'st7', batch_id: 4, type: 'UPDATE_SELECTION', state: 'PENDING',
    requested_action: 'Select 4 upstream commit(s) for ST7 linux batch 2', risk: 'HIGH',
    requested_by: 'scheduler', requested_at: '2026-11-22T19:00:56+00:00', decided_by: null,
    decided_at: null, comment: null,
    batch: { ...st7Batch, id: 4, number: 2, title: 'ST7 linux batch 2: 4 commit(s)', status: 'WAITING_APPROVAL' },
  },
]

export const approvalHistory: Approval[] = [
  ...pendingApprovals,
  {
    id: 2, track_id: 'rt3', batch_id: 1, type: 'CHERRY_PICK', state: 'APPROVED',
    requested_action: 'Create apm/rt3/linux/batch-0001', risk: 'CRITICAL', requested_by: 'automation',
    requested_at: '2026-11-22T19:00:56+00:00', decided_by: 'rt3-approver@example.invalid',
    decided_at: '2026-11-22T19:00:57+00:00', comment: 'go ahead', batch: rt3Batch,
  },
]

export const st7Pipeline: Pipeline = {
  track_id: 'st7', batch: st7Batch,
  stages: [
    { stage: 'MONITORING', status: 'PASSED', summary: '7 read, 7 new' },
    { stage: 'ANALYSIS', status: 'PASSED', summary: '7 read, 7 new' },
    { stage: 'SELECTION_APPROVAL', status: 'PASSED', attempt: 1, summary: 'approved by st7-approver@example.invalid' },
    { stage: 'BRANCH_PREP', status: 'PASSED', attempt: 1, summary: 'created' },
    { stage: 'CHERRY_PICK', status: 'PASSED', attempt: 1, summary: '4 applied' },
    {
      stage: 'BUILD', status: 'FAILED', attempt: 1,
      failure_reason: 'ST7_ARCOS_BUILDER #101 FAILURE: compile error',
    },
    { stage: 'TESTING', status: 'BLOCKED', attempt: 1, failure_reason: 'blocked: BUILD failed' },
    { stage: 'QA', status: 'BLOCKED', attempt: 1 },
    { stage: 'PR_PREPARATION', status: 'BLOCKED', attempt: 1 },
    { stage: 'OWNER_REVIEW', status: 'BLOCKED', attempt: 1 },
    { stage: 'MERGE', status: 'BLOCKED', attempt: 1 },
  ],
  readiness: {
    ready: false,
    blockers: ['build succeeded: ST7_ARCOS_BUILDER #101: FAILURE'],
    checks: [
      { check: 'selection approved', ok: true, detail: 'UPDATE_SELECTION approval' },
      { check: 'build succeeded', ok: false, detail: 'ST7_ARCOS_BUILDER #101: FAILURE' },
    ],
  },
}

export const builds: Build[] = [{
  id: 1, batch_id: 3, track_id: 'st7', attempt: 1, provider: 'mock', job: 'ST7_ARCOS_BUILDER',
  branch: 'apm/st7/linux/batch-0001', build_number: 101, url: 'mock://jenkins/job/ST7_ARCOS_BUILDER/101/',
  status: 'FAILURE', queued_at: '2026-11-22T19:00:58+00:00', started_at: null,
  finished_at: '2026-11-22T19:01:06+00:00', duration_seconds: 8, failure_reason: 'compile error',
  failure_category: 'COMPILE_ERROR', artifacts: [], params: { BRANCH: 'apm/st7/linux/batch-0001' },
  batch_number: 1, tests: [],
}]

export const pullRequests: PullRequest[] = []

export const config: AutomationConfig = {
  source: '/app/config/tracks.yaml', fingerprint: 'abc123', integrations, auth,
  roles: { 'operator@example.invalid': ['operator'] },
  tracks: [{
    id: 'rt3', name: 'RT3', description: '', release_label: 'R8.7.1A', enabled: true,
    components: [{
      name: 'linux', kind: 'kernel', repository: 'ssh://git@github.com/Arrcus/linux.git',
      protected_branch: 'RT3', upstream_repository: 'https://git.kernel.org/stable/linux.git',
      upstream_branch: 'linux-6.1.y', current_version: '6.1.55', target_version: 'TODO',
    }],
    working_branch_template: 'apm/{track}/{component}/batch-{batch_number:04d}',
    monitoring: { enabled: true, interval_minutes: 360, max_commits_per_run: 2000 },
    update_policy: {
      mode: 'security', auto_propose: true, min_priority: 'HIGH', max_commits_per_batch: 25,
      on_conflict: 'park', block_ready_on_conflicts: false,
      relevance: { ignore_paths: ['Documentation/'], include_paths: [] },
    },
    build: {
      job: 'RT3_ARCOS_BUILDER', parameters: { DEBIAN_RELEASE: 'bookworm', TARGETS: 'sa' },
      timeout_minutes: 240, poll_seconds: 60, max_retries: 1, artifact_path_template: '',
    },
    tests: { stages: [{ name: 'qa_validation', required: true, runner: 'manual', job: '', owner: '' }] },
    approvals: { required: { UPDATE_SELECTION: true, MERGE: true }, allow_self_approval: false },
    owners: { approvers: ['rt3-approver@example.invalid'], qa: [], operators: [], resolvers: [] },
    notifications: { email: [], slack_channel: '', events: ['pr_ready'] },
    todo: [], unconfirmed: ['rt3.build.parameters.BRANCH'],
  }],
}

export const identities = {
  mode: 'dev',
  identities: [
    { user: 'operator@example.invalid', roles: ['operator'] },
    { user: 'rt3-approver@example.invalid', roles: ['approver'] },
  ],
}
