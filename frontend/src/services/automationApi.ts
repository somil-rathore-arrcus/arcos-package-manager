// The automation API (/api/automation). Reads are open; every POST carries the
// caller's automation identity (X-APM-User in dev mode, X-APM-Token otherwise),
// added by `request` in services/api.ts. A POST records intent - the worker
// does the work - so none of these calls waits for git, a build or a test.

import { post, query, request } from './api'
import type {
  Approval, AuditEntry, AutomationConfig, Batch, BatchDetail, Build, BuildLog,
  Identities, Identity, LogEntry, NotificationEntry, Overview, Pipeline,
  PullRequest, Run, TrackView, Update, WorkerStatus,
} from '../types/automation'

const A = '/automation'

export interface UpdateFilters {
  track?: string
  priority?: string
  cve?: string
  repository?: string
  status?: string
  q?: string
}

export const automationApi = {
  me: () => request<Identity>(`${A}/me`),
  identities: () => request<Identities>(`${A}/identities`),
  worker: () => request<WorkerStatus>(`${A}/worker`),
  config: () => request<AutomationConfig>(`${A}/config`),

  overview: () => request<Overview>(`${A}/overview`),
  tracks: () => request<TrackView[]>(`${A}/tracks`),
  track: (id: string) => request<TrackView>(`${A}/tracks/${encodeURIComponent(id)}`),
  discover: (id: string) => post<Run>(`${A}/tracks/${encodeURIComponent(id)}/discover`, {}),
  pause: (id: string) => post<TrackView>(`${A}/tracks/${encodeURIComponent(id)}/pause`, {}),
  resume: (id: string) => post<TrackView>(`${A}/tracks/${encodeURIComponent(id)}/resume`, {}),

  trackPipeline: (id: string) =>
    request<Pipeline>(`${A}/tracks/${encodeURIComponent(id)}/pipeline`),
  batchPipeline: (id: number) => request<Pipeline>(`${A}/batches/${id}/pipeline`),

  updates: (filters: UpdateFilters) => request<Update[]>(`${A}/updates${query({ ...filters })}`),
  // Manual review of an update that is in no batch: make it a candidate, or
  // set it aside. A reason is required and recorded in the audit trail.
  reviewUpdate: (id: number, status: 'CANDIDATE' | 'NOT_RELEVANT', reason: string) =>
    post<Update>(`${A}/updates/${id}/review`, { status, reason }),

  batches: (track?: string) => request<Batch[]>(`${A}/batches${query({ track })}`),
  batch: (id: number) => request<BatchDetail>(`${A}/batches/${id}`),
  createBatch: (body: { track: string; component: string; update_ids: number[]; title?: string }) =>
    post<Batch>(`${A}/batches`, body),
  cancel: (id: number, reason: string) => post<Batch>(`${A}/batches/${id}/cancel`, { reason }),
  retry: (id: number) => post<Batch>(`${A}/batches/${id}/retry`, {}),
  rollback: (id: number, reason: string) =>
    post<Batch>(`${A}/batches/${id}/rollback`, { reason }),
  skipConflicts: (id: number) => post<Batch>(`${A}/batches/${id}/skip-conflicts`, {}),
  ownerReview: (id: number, decision: 'APPROVED' | 'CHANGES_REQUESTED', comment: string) =>
    post<Batch>(`${A}/batches/${id}/review`, { decision, comment }),
  recordMerged: (id: number, mergeSha: string, comment: string) =>
    post<Batch>(`${A}/batches/${id}/merged`, { merge_sha: mergeSha, comment }),
  recordQa: (id: number, result: 'PASSED' | 'FAILED', comment: string) =>
    post<Approval>(`${A}/batches/${id}/qa`, { result, comment }),

  approvals: (params: { state?: string; track?: string; type?: string } = {}) =>
    request<Approval[]>(`${A}/approvals${query(params)}`),
  approve: (id: number, comment: string) =>
    post<Approval>(`${A}/approvals/${id}/approve`, { comment }),
  reject: (id: number, comment: string) =>
    post<Approval>(`${A}/approvals/${id}/reject`, { comment }),

  builds: (track?: string) => request<Build[]>(`${A}/builds${query({ track })}`),
  buildLog: (id: number) => request<BuildLog>(`${A}/builds/${id}/log`),

  pullRequests: (track?: string) =>
    request<PullRequest[]>(`${A}/pull-requests${query({ track })}`),

  runs: (track?: string) => request<Run[]>(`${A}/runs${query({ track })}`),
  logs: (params: { track?: string; level?: string; batch_id?: number }) =>
    request<LogEntry[]>(`${A}/logs${query(params)}`),
  audit: (track?: string) => request<AuditEntry[]>(`${A}/audit${query({ track })}`),
  notifications: (track?: string) =>
    request<NotificationEntry[]>(`${A}/notifications${query({ track })}`),
}
