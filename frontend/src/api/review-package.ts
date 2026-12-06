/** 复审材料包 / 修复方案补审 接口封装。 */
import { request } from './client'

export type RpError = Error & {
  status?: number
  code?: string
  report?: Record<string, unknown> | null
  data?: Record<string, unknown>
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const data = (await response.json().catch(() => ({}))) as Record<string, any>
  if (!response.ok || data.ok === false) {
    const error = new Error(data.message || `接口返回 ${response.status}`) as RpError
    error.status = response.status
    error.code = data.code
    error.report = (data.report as Record<string, unknown>) ?? null
    error.data = data
    throw error
  }
  return data as T
}

function post<T>(path: string, body: Record<string, unknown>, idempotencyKey?: string): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey
  return call<T>(path, { method: 'POST', headers, body: JSON.stringify(body) })
}

export const rpApi = {
  overview: () => call<any>('/api/review-packages/overview'),

  listApplications: () => call<{ ok: boolean; items: ApplicationDetail[] }>('/api/review-packages/applications'),

  applicationDetail: (applicationKey: string) =>
    call<{ ok: boolean } & ApplicationDetail>(
      `/api/review-packages/applications/${encodeURIComponent(applicationKey)}`,
    ),

  chapter: (chapterNo: string) =>
    call<{ ok: boolean; chapter: ReviewChapter; events: any[] }>(
      `/api/review-packages/chapters/${encodeURIComponent(chapterNo)}`,
    ),

  confirmChapter: (chapterNo: string, payload: Record<string, unknown>) =>
    post<{ ok: boolean; message: string; chapter: ReviewChapter }>(
      `/api/review-packages/chapters/${encodeURIComponent(chapterNo)}/confirm`,
      payload,
    ),

  createDownload: (body: Record<string, unknown>, idempotencyKey?: string) =>
    post<DownloadCreateResult>('/api/review-packages/download-requests', body, idempotencyKey),

  listDownloads: (params: Record<string, string | number | undefined> = {}) => {
    const query = new URLSearchParams()
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== '') query.set(key, String(value))
    })
    const qs = query.toString()
    return call<{ ok: boolean; items: DownloadSummary[]; total: number }>(
      `/api/review-packages/downloads${qs ? `?${qs}` : ''}`,
    )
  },

  downloadDetail: (downloadNo: string) =>
    call<{ ok: boolean; download: DownloadDetail }>(
      `/api/review-packages/downloads/${encodeURIComponent(downloadNo)}`,
    ),

  package: (downloadNo: string) =>
    call<{ ok: boolean; package: ReviewPackage }>(
      `/api/review-packages/downloads/${encodeURIComponent(downloadNo)}/package`,
    ),

  verify: (downloadNo: string) =>
    call<{ ok: boolean; verification: Verification }>(
      `/api/review-packages/downloads/${encodeURIComponent(downloadNo)}/verify`,
    ),

  archive: (downloadNo: string) =>
    call<{ ok: boolean; archive: ArchiveData }>(
      `/api/review-packages/downloads/${encodeURIComponent(downloadNo)}/archive`,
    ),

  fileContent: (downloadNo: string, fileNo: string) =>
    call<{ ok: boolean; file: PackageFile }>(
      `/api/review-packages/downloads/${encodeURIComponent(downloadNo)}/files/${encodeURIComponent(fileNo)}`,
    ),

  fileDownloadUrl: (downloadNo: string, fileNo: string) =>
    `/api/review-packages/downloads/${encodeURIComponent(downloadNo)}/files/${encodeURIComponent(fileNo)}?download=1`,

  armFault: (downloadNo: string, failTimes = 1) =>
    post<{ ok: boolean; armed: boolean }>('/api/review-packages/faults/arm', { download_no: downloadNo, fail_times: failTimes }),

  reset: () => post<{ ok: boolean; message: string }>('/api/review-packages/reset', {}),

  scopeVersions: (planId: number | string) =>
    call<{ ok: boolean; items: ScopeVersion[] }>(`/api/remedy_plan/${planId}/scope-versions`),

  submitScopeRevision: (planId: number | string, body: Record<string, unknown>) =>
    post<{ ok: boolean; message: string; scope: ScopeVersion }>(
      `/api/remedy_plan/${planId}/scope-revisions`,
      body,
    ),

  submitSupplement: (planId: number | string | null, body: Record<string, unknown>) => {
    const path = planId
      ? `/api/remedy_plan/${planId}/supplement-reviews`
      : '/api/review-packages/supplement-reviews'
    return post<SupplementResult>(path, body)
  },

  listSlips: (params: Record<string, string | number | undefined> = {}) => {
    const query = new URLSearchParams()
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== '') query.set(key, String(value))
    })
    const qs = query.toString()
    return call<{ ok: boolean; items: SupplementSlip[]; total: number }>(
      `/api/review-packages/supplement-reviews${qs ? `?${qs}` : ''}`,
    )
  },

  slip: (slipNo: string) =>
    call<{ ok: boolean; slip: SupplementSlip }>(`/api/review-packages/supplement-reviews/${encodeURIComponent(slipNo)}`),

  events: (ref?: string) =>
    call<{ ok: boolean; items: AuditEvent[] }>(
      `/api/review-packages/events${ref ? `?ref=${encodeURIComponent(ref)}` : ''}`,
    ),
}

export type Confirmation = {
  state: 'confirmed' | 'unconfirmed' | string
  conclusion?: string
  confirmed_by?: string
  confirmed_at?: string
  confirmed_before_scope_revision?: boolean
}

export type Attachment = {
  attachment_no: string
  name: string
  kind?: string
  required?: boolean
  present: boolean
  size_bytes?: number
  content_excerpt?: string
  missing_reason?: string
}

export type EvidenceExcerpt = {
  evidence_no: string
  source_module?: string
  source_ref?: string
  quote: string
  note?: string
  chapter_no?: string
  chapter_title?: string
}

export type ReviewChapter = {
  chapter_no: string
  application_key: string
  review_id: number
  order: number
  title: string
  opinion: string
  requirement: string
  scope_related?: boolean
  confirmation: Confirmation
  confirmation_history?: Array<Record<string, unknown>>
  attachments: Attachment[]
  evidence_excerpts: EvidenceExcerpt[]
  processing_id?: string
  version_set_id?: string
}

export type ScopeVersion = {
  application_key: string
  plan_id: number
  version: string
  seq: number
  scope_code: string
  name: string
  coverage: string
  boundary_text?: string
  areas?: Array<{ zone: string; area_hm2?: number | string; note?: string }>
  total_area_hm2?: number | string | null
  submitted_by: string
  submitted_at: string
  change_note?: string
  revision_of?: string | null
  is_current?: boolean
}

export type ApplicationRecord = {
  application_key: string
  application_no?: string
  title: string
  plot_number: string
  tech_review_id?: number
  remedy_plan_id: number
  plan_code?: string
  preparer?: string
  tech_owner?: string
  review_status?: string
}

export type DownloadSummary = {
  download_no: string
  package_no: string
  processing_id: string
  version_set_id: string
  application_key: string
  review_id?: number | null
  plan_id: number
  pinned_version: string
  status: string
  replay_count?: number
  created_at: string
  fetched_at?: string | null
  fetch_count?: number
  slip_no?: string | null
  package_sha256?: string
}

export type DownloadDetail = DownloadSummary & {
  package_summary: {
    bundle_sha256: string
    package_sha256: string
    chapter_count: number
    file_count: number
    manifest: { files: Array<Record<string, unknown>> }
  }
  adjustment: ScopeAdjustment | null
  continuation: Continuation
  slip: SupplementSlip | null
}

export type ScopeAdjustment = {
  type: string
  message: string
  pinned_scope_version: string
  pinned_scope_code: string
  current_scope_version: string
  current_scope_code: string
  revised_at: string
  submitted_by: string
  change_note: string
}

export type Continuation = {
  pinned_scope_version: string
  current_scope_version: string
  scope_adjusted: boolean
  carried_chapter_nos: string[]
  complete_unconfirmed_chapter_nos: string[]
  missing_attachment_chapters: Array<{ chapter_no: string; chapter_title: string; missing_attachments: string[] }>
  scope_related_chapter_nos: string[]
  can_submit_pinned_version: boolean
  rule: string
  new_version_package: { available: boolean; target_scope_version?: string; create_endpoint: string; payload_hint: Record<string, unknown> }
}

export type PackageFile = {
  file_no: string
  name: string
  section: string
  media_type: string
  content: string
  bytes: number
  sha256: string
}

export type ReviewPackage = {
  package_no: string
  download_no: string
  processing_id: string
  version_set_id: string
  bundle_sha256: string
  package_sha256?: string
  created_at: string
  application: ApplicationRecord
  version_set: { version_set_id: string; scope_version: string; scope_code: string; assembled_at: string }
  scope: ScopeVersion
  chapters: ReviewChapter[]
  evidence_excerpts: EvidenceExcerpt[]
  manifest: { bundle_sha256: string; files: Array<Record<string, unknown>> }
  files: PackageFile[]
  adjustment?: ScopeAdjustment | null
  continuation?: Continuation
  fetch?: { fetched_at: string; fetch_count: number; read_at: string; replayed_download: boolean }
  linked_slip_no?: string | null
}

export type VerificationCheck = { name: string; ok: boolean; detail?: string; mismatches?: unknown[]; expected?: string; actual?: string }
export type Verification = {
  download_no: string
  processing_id: string
  version_set_id: string
  pinned_scope_version: string
  bundle_sha256: string
  package_sha256: string
  consistent: boolean
  checks: VerificationCheck[]
}

export type ChapterOutcome = {
  chapter_no: string
  title: string
  outcome: string
  decision: string
  conclusion?: string
  response?: string
  carried_before_scope_revision?: boolean
  supplied_attachments: Array<Record<string, unknown>>
  issues: Array<{ code: string; message: string }>
}

export type SupplementSlip = {
  slip_no: string
  slip_label?: string
  download_no: string
  idempotency_key?: string | null
  processing_id: string
  version_set_id: string
  application_key: string
  review_id?: number | null
  plan_id: number
  submitted_by: string
  submitted_at: string
  status: string
  scope_version: string
  current_scope_version_at_submit?: string
  scope_adjusted_at_submit?: boolean
  bundle_sha256: string
  package_sha256: string
  chapter_outcomes: ChapterOutcome[]
  carried_chapter_nos: string[]
  accepted_chapter_nos: string[]
  remark?: string
  report?: SupplementReport
  replayed?: boolean
}

export type SupplementReport = {
  accepted: boolean
  download_no: string
  processing_id: string
  version_set_id: string
  pinned_scope_version: string
  current_scope_version: string
  scope_adjusted: boolean
  chapter_checks: ChapterOutcome[]
  blockers: Array<{ chapter_no: string; chapter_title?: string; code: string; message: string }>
  continuation?: Continuation
}

export type SupplementResult = {
  ok: boolean
  replayed: boolean
  replay_reason?: string | null
  message: string
  slip: SupplementSlip
  report: SupplementReport
}

export type DownloadCreateResult = {
  ok: boolean
  replayed: boolean
  message: string
  download_no: string
  package_no: string
  processing_id: string
  version_set_id: string
  pinned_scope_version: string
  download: DownloadSummary
  package_url: string
  verify_url: string
}

export type ApplicationDetail = {
  application: ApplicationRecord
  scope_versions: ScopeVersion[]
  chapters: ReviewChapter[]
  downloads: DownloadSummary[]
  slips: SupplementSlip[]
  events?: AuditEvent[]
}

export type ArchiveData = {
  download: DownloadDetail
  package: ReviewPackage
  slip: SupplementSlip | null
  archive_note: string
}

export type AuditEvent = {
  id: number
  at: string
  kind: string
  ref?: string | null
  payload: Record<string, unknown>
}
