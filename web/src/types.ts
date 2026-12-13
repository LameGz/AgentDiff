// agentdiff 前端类型层: 与后端 app/ 的事件契约、API 形状一一对应。
// 改后端契约时先改这里——tsc 会在编译期揪出所有没跟上的地方。

// ── Provider(config.yaml / providers.json)──
export interface Provider {
  name: string
  base_url: string
  model: string
  role: string // legacy, 已退役但 GET 仍返回
  tier: 'light' | 'mid' | 'heavy' | 'ultra'
  api: 'openai' | 'anthropic'
  kind?: 'api' | 'cli' | 'image'
  has_key: boolean
  price_in: number
  price_out: number
  price_cache: number
  effort: string
  api_key: string
}

export interface AvailableModel extends Provider {
  strengths?: string[]
  summary?: string
}

export interface ProviderPreset {
  name: string
  base_url: string
  api: string
  tier: string
  price_in: number
  price_out: number
  price_cache: number
  strengths: string
  models: string
  key_env: string
  key_value?: string
  note?: string
}

export interface FreeModel { id: string; name?: string; ctx?: number | null; source: string }
export interface FreeRadar { sources: Array<{ source: string; note?: string; models: FreeModel[] }>;
  notes?: string[]; configured_free: Array<{ name: string; model: string; tier: string; kind: string }>;
  hint?: string }

// ── Skill(技能库)──
export interface Skill {
  id: string
  name: string
  cat: string
  role?: string
  mode?: 'call' | 'pack'
  task?: string
  system?: string
  triggers?: string[]
  provider?: string
  used_count?: number
  last_used?: string
  added_by?: string
  deleted?: boolean
}

export interface SkillCat {
  cat: string
  items: Skill[]
}

// ── Run(编排运行)──
export type RunStatus = 'pending' | 'planning' | 'running' | 'cancelling' | 'cancelled' | 'completed' | 'failed' | 'interrupted'

export interface RunSummary {
  run_id: string
  status: RunStatus
  template: string
  tier?: string
  steps?: Array<{ id: string; title: string; kind: string; role: string }>
}

// Stable project identity connects requirement revisions, runs and acceptance.
export interface ProjectAcceptance {
  // no_change = 后端验证当前交付已满足需求、无需改动(区别于 accepted 的实际改动验收)
  status: 'accepted' | 'no_change' | 'failed' | 'needs_acceptance' | 'invalidated'
  run_id?: string
  revision?: number
  ts?: number
  reason?: string
  /** 覆盖范围信息: complete=false 表示快照不完整(部分文件未能纳入验证) */
  coverage?: { complete?: boolean; files?: number; reason?: string } | null
  checks?: Array<{ argv: string[]; ok: boolean; returncode: number | null; output?: string }>
  files?: Record<string, string>
  changed?: string[]
  removed?: string[]
  baseline_digest?: string
}

// 规划投影: 后端项目日志落盘的持久规划元数据(不依赖 run SSE), 渲染时带 run 归属
export interface ProjectReusedTask {
  task_id: string
  source_run?: string
  files?: Record<string, string>
  reason?: string
}

export interface ProjectPlanning {
  run?: string
  mode?: string
  change_summary?: string
  affected_paths?: string[]
  reused_tasks?: ProjectReusedTask[]
}

export interface Project {
  id: string
  title: string
  workspace: string
  revision: number
  requirements: string[]
  messages: Array<{ text: string; revision: number; ts: number }>
  test_commands: string[][] | null
  runs: Array<{ run_id: string; revision: number; status: RunStatus }>
  status: RunStatus | 'draft' | 'validating' | 'accepted' | 'needs_acceptance'
  acceptance: ProjectAcceptance | null
  // 契约扩展: 对话轮次与历史修订(消费方须用安全默认值, 见 ProjectTurn/ProjectHistoryEntry)
  turns?: ProjectTurn[]
  history?: ProjectHistoryEntry[]
  planning?: ProjectPlanning
}

// 一次项目轮次: change(可能创建 run 并推进修订) 或 question(只回答, 不动修订)
export type ProjectTurnKind = 'change' | 'question'

export interface ProjectTurn {
  id: string
  request_id: string
  kind: ProjectTurnKind
  text: string
  revision: number
  run_id: string | null
  status: string
  answer?: string | null
  error?: string | null
  evidence_refs?: string[]
  ts?: number
}

export interface ProjectTurnBody {
  request_id: string
  kind: ProjectTurnKind
  expected_revision: number
  text: string
}

export interface ProjectTurnReply {
  turn_id: string
  project_id: string
  kind: ProjectTurnKind
  revision: number
  status: string
  run_id: string | null
  answer?: string | null
}

// 历史修订档案: 每个旧 revision 的尝试链与最终交付
export interface ProjectHistoryAttempt {
  run_id: string
  status: RunStatus
  acceptance?: ProjectAcceptance | null
}

export interface ProjectHistoryDelivery {
  revision?: number
  run_id?: string
  checks?: Array<{ argv: string[]; ok: boolean; returncode: number | null; output?: string }>
  files?: Record<string, string>
  changed?: string[]
  removed?: string[]
  summary?: string
}

export interface ProjectHistoryEntry {
  revision: number
  requirement_refs?: string[]
  attempts: ProjectHistoryAttempt[]
  delivery?: ProjectHistoryDelivery | null
}

export interface ProjectRunReply {
  project_id: string
  run_id: string
  revision: number
  status: RunStatus
}

// ── 事件契约 v1.2(events.jsonl, UI 只是它的渲染器)──
// 契约 v1.3: margin/blast/needs_human/cost_usd
export type ForkEventType =
  | 'jev.note'
  | 'skill.activated'
  | 'skill.injected'
  | 'step.retry'
  | 'step.escalated'
  | 'step.risk_gate'
  | 'flow.planned'
  | 'flow.derived'
  | 'flow.picked'

export interface OrchEvent {
  ts: number
  run_id: string
  seq: number
  type: string
  // step.*
  step?: string
  title?: string
  provider?: string
  // model.routing.decision and step.routed: actual node role and route policy.
  role?: 'planner' | 'coordinator' | 'worker' | 'reviewer'
  selected?: string
  by?: string
  usage_missing?: boolean
  cost_unknown?: boolean
  chars?: number
  tier?: string
  // jev.note
  difficulty?: string
  confidence?: number | null
  reason?: string
  // step.tests
  ok?: boolean
  attempt?: number
  output?: string
  // step.escalated
  from_tier?: string
  to_tier?: string
  error_class?: string
  // step.risk_gate
  verdict?: string
  hits?: string[]
  // step.rework
  review?: string
  budget_left?: number
  // skill.*
  skill?: string
  name?: string
  routed_by?: string
  p?: number
  // flow.*
  count?: number
  steps?: string[]
  adopted?: string[]
  skipped?: Array<{ skill: string; why: string }>
  workflow?: string
  dropped?: string[]
  // flow.planned: 规划元数据(变更摘要/受影响路径/复用任务), 渲染时须带 run 归属
  change_summary?: string
  affected_paths?: string[]
  reused_tasks?: string[]
  // run.*
  error?: string
  template?: string
  resume?: boolean
  // model.call
  latency_s?: number
  usage?: {
    prompt_tokens?: number
    completion_tokens?: number
    reasoning_tokens?: number
    cache_read_tokens?: number
    cost?: number // 供应商返回的美元费用，优先于模型目录估算
  }
  // ── 契约 v1.3: margin/blast/needs_human/cost_usd ──
  // jev.note / step.routed: 前两名概率差, <0.15 视为险胜(UI 琥珀色提示)
  margin?: number
  // step.risk_gate: 可撤销度 0..2, 越高越可逆
  blast?: number
  // step.risk_gate: 需人审程度 0..1
  needs_human?: number
  // step.risk_gate: "model"=模型侧把 warn 升级为 blocked
  blocked_by?: string
  // step.needs_review: { step, p }, 复用上面已有的 step/p 字段
  // step.error_repeat: 同类错误指纹(配合 count 定位重复失败)
  signature?: string
  // run.completed: 本场编排美元成本(后端结算价; 前端拿不到时用 model.call×单价自算)
  cost_usd?: number
  cost_source?: 'provider'
  changed?: boolean // step.routed：是否切换了默认候选
  // 注: run.completed 事件复用上面 usage 键, 但后端形状是
  // {prompt, completion, reasoning}(非 model.call 的 {prompt_tokens,...});
  // 成本展示走 cost_usd, 此形状差异仅作契约备注。
  // instruction
  instruction?: string
  // ── 契约 v1.4: 能力适配交付的路由证据(T8/T9)──
  // model.call 归属(每次真实请求独立 ID; 重试=新 ID)
  call_id?: string
  outcome?: string
  // project.policy.snapshot: 本轮冻结的交付策略
  mode?: 'legacy' | 'shadow' | 'active'
  budget?: { currency: string; limit: string } | null
  evidence_cutoff_ts?: number
  // project.routing.evaluated: legacy 与确定性选择分字段(D3: Jev/实测不混)
  legacy_selected?: string
  legacy_by?: string
  deterministic_selected?: string | null
  deterministic_by?: string | null
  calibrated?: boolean | null
  rejected?: Array<{ provider: string; reason: string }>
  override?: boolean
  // project.contract.plan.validated.strategy_decision
  strategy_decision?: { strategy_id: string | null; reason: string; experimental?: boolean }
  // project.cost.reserved / settled: 预留-结算账本(amount 字符串, null=未知)
  reservation_id?: string
  amount?: string | null
  currency?: string
  unknown?: boolean
  projected?: string | null
  // project.task.verified: 独立验收结果(outcome 枚举见后端 project_verification)
  task_id?: string
  first_pass?: boolean | null
  verification_status?: string
  scope_violations?: string[]
  // project.context.prepared: 上下文包完整性
  complete?: boolean
  insufficient_reason?: string | null
  missing_required_refs?: string[]
}

// ── 路由证据只读接口(GET /api/projects/{id}/routing-evidence)──
export interface RoutingEvidenceItem extends OrchEvent {}
export interface RoutingEvidencePage {
  project_id: string
  run_id: string
  items: RoutingEvidenceItem[]
  next_cursor: number | null
}

// ── 监测聚合(/api/monitor)──
export interface Monitor {
  runs: Array<{ run_id: string; status: string; template?: string; tier?: string }>
  current: { run_id: string; template?: string; tier?: string; steps_done: string[] } | null
  forks: {
    total: number
    by_type: Record<string, number>
    recent: OrchEvent[]
  }
  skills: { total: number; packs: number }
}

// ── Setup(部署引导)──
export interface SetupStatus {
  ready: boolean
  has_api: boolean
  has_cli: boolean
  providers: Array<{ name: string; tier: string; key_env: string; has_key: boolean }>
  missing_keys: string[]
  presets: number
  jev: boolean
  skills: number
  workflows: string[]
  hint: string
}

export interface AgentClient {
  name: string
  via: string
  online: boolean
  last_seen: number
}

// ── 供应商聚合视图(通道≠供应商: 同域名通道归一家) ──
export interface VendorModel { chan: string; model: string; tier: string; price_in: number; price_out: number }
export interface Vendor {
  name: string
  base_url: string
  host: string
  has_key: boolean
  usable?: boolean
  no_key_required?: boolean
  key_env: string
  models: VendorModel[]
}

export interface JevChan { chan: string; model: string; base_url: string; host: string }
export interface JevConfig {
  has_key: boolean
  mode: 'systemone' | 'local'
  base_url: string
  model: string
  chan: string
  chans: JevChan[]
}

export interface GraphNode {
  id: string; kind: string; label: string; step?: string; seq?: number
  text?: string; path?: string; provenance: string
}
export interface GraphEdge { source: string; target: string; relation: string }
export interface GraphReport {
  run_id: string; nodes: GraphNode[]; edges: GraphEdge[]; event_count: number; limitations: string[]
  query?: string; matched?: string[]; truncated?: boolean
}
export interface MemoryExport {
  ok: boolean; project_dir: string; node_count: number; map_path: string
  external_indexed?: boolean; status?: string; warning?: string
}
export interface PrdItemInput { id: string; title: string; acceptance: string; steps: string[] }
export interface PrdItem extends PrdItemInput {
  status: string; execution: string; providers: string[]; skills: string[]; reason: string; reviewer: string
  evidence: Array<{ step: string; quote: string; version?: string; path: string }>
}
export interface PrdReport {
  run_id: string; definition_seq: number | null; items: PrdItem[]
  available_steps: Array<{ id: string; title: string }>; requirement: string; passed: number; total: number
  unscoped_skills: string[]
}
export interface DreamStatus { available: boolean; home?: string; python?: string; reason?: string; real_ready: boolean; config_ready: boolean }
export interface DreamAction { ok: boolean; seq: number; message: string; mode?: string; submitted?: number; skipped?: number; output?: string; truncated?: boolean }
export interface DreamMorning { ok: boolean; seq: number; date: string; content: string; truncated: boolean }

// ── API 客户端 ────────────────────────────────────────────────
const BASE = ''

function apiMessage(value: unknown, fallback: string): string {
  if (typeof value === 'string') return value
  if (value && typeof value === 'object' && 'message' in value && typeof value.message === 'string') return value.message
  return fallback
}

async function get<T>(path: string): Promise<T> {
  const r = await fetch(BASE + path, { cache: 'no-store' })
  if (!r.ok) {
    const body = await r.json().catch(() => ({}))
    throw new ApiError(apiMessage(body.detail ?? body.error, `GET ${path} ${r.status}`), r.status)
  }
  return r.json()
}

async function getText(path: string): Promise<string> {
  const r = await fetch(BASE + path, { cache: 'no-store' })
  if (!r.ok) {
    const body = await r.json().catch(() => ({}))
    throw new ApiError(apiMessage(body.detail ?? body.error, `GET ${path} ${r.status}`), r.status)
  }
  return r.text()
}

async function post<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(BASE + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {}),
  })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new ApiError(apiMessage(j?.detail ?? j?.error, `POST ${path} ${r.status}`), r.status)
  return j as T
}

export class ApiError extends Error {
  /** 数字 HTTP 状态码(网络层失败时为 undefined); 消息保持原语义不变 */
  status?: number
  constructor(message: string, status?: number) {
    super(message)
    this.status = status
  }
}

export const api = {
  projects: () => get<{ projects: Project[] }>('/api/projects'),
  project: (id: string) => get<Project>(`/api/projects/${encodeURIComponent(id)}`),
  projectRoutingEvidence: (id: string, runId?: string, cursor = 0, limit = 100) =>
    get<RoutingEvidencePage>(`/api/projects/${encodeURIComponent(id)}/routing-evidence?run_id=${encodeURIComponent(runId ?? '')}&cursor=${cursor}&limit=${limit}`),
  projectCreate: (input: { requirement: string; title?: string; workspace?: string; test_commands?: string[][]; request_id?: string }) =>
    post<Project>('/api/projects', input),
  projectRun: (id: string, body?: { request_id?: string }) =>
    post<ProjectRunReply>(`/api/projects/${encodeURIComponent(id)}/run`, body),
  projectTurn: (id: string, body: ProjectTurnBody) =>
    post<ProjectTurnReply>(`/api/projects/${encodeURIComponent(id)}/turns`, body),
  projectMessage: (id: string, text: string) =>
    post<ProjectRunReply>(`/api/projects/${encodeURIComponent(id)}/messages`, { text }),
  freeChannelCatalog: (refresh = false) => get<import('./FreeChannelsPanel').FreeChannelCatalog>(`/api/free-channels/catalog?refresh=${refresh}`),
  freeChannelAdopt: (ids: string[]) => post<import('./FreeChannelsPanel').FreeChannelAdoption>('/api/free-channels/adopt', { ids }),
  memoryGraph: (runId: string) => get<GraphReport>(`/api/memory/${encodeURIComponent(runId)}/graph`),
  memorySearch: (runId: string, q: string) => get<GraphReport>(`/api/memory/${encodeURIComponent(runId)}/search?q=${encodeURIComponent(q)}&depth=2&width=5`),
  memorySnapshot: (runId: string) => post<{ ok?: boolean; snapshot_seq?: number; seq?: number }>(`/api/memory/${encodeURIComponent(runId)}/snapshot`),
  memoryExport: (runId: string) => post<MemoryExport>(`/api/memory/${encodeURIComponent(runId)}/export`),
  prdReport: (runId: string) => get<PrdReport>(`/api/prd/${encodeURIComponent(runId)}`),
  prdDefine: (runId: string, items: PrdItemInput[]) => post<{ ok: boolean }>(`/api/prd/${encodeURIComponent(runId)}/define`, { items }),
  prdDraft: (runId: string) => post<{ ok: boolean }>(`/api/prd/${encodeURIComponent(runId)}/draft`),
  prdReview: (runId: string) => post<{ ok: boolean; accepted: string[]; rejected: Array<{ item_id: string | null; reason: string }>; report: PrdReport }>(`/api/prd/${encodeURIComponent(runId)}/review`),
  dreamStatus: () => get<DreamStatus>('/api/dream/status'),
  dreamNrem: (runId: string) => post<DreamAction>(`/api/dream/${encodeURIComponent(runId)}/nrem`),
  dreamRem: (runId: string) => post<DreamAction>(`/api/dream/${encodeURIComponent(runId)}/rem`),
  dreamRun: (runId: string, fake: boolean) => post<DreamAction>(`/api/dream/${encodeURIComponent(runId)}/run`, { fake }),
  dreamMorning: (runId: string, date: string) => get<DreamMorning>(`/api/dream/${encodeURIComponent(runId)}/morning?date=${encodeURIComponent(date)}`),
  dreamConfirm: (runId: string, dream_id: string, verdict: 'recall' | 'trend' | 'cross_time') => post<DreamAction>(`/api/dream/${encodeURIComponent(runId)}/confirm`, { dream_id, verdict }),
  health: () => get<{ ok: boolean }>('/api/health'),
  agents: () => get<{ agents: AgentClient[]; ttl: number }>('/api/agents'),
  agentsHeartbeat: (name: string, via = 'http') =>
    post<{ ok: boolean }>('/api/agents/heartbeat', { name, via }),
  setup: () => get<SetupStatus>('/api/setup'),
  runs: () => get<{ runs: RunSummary[] }>('/api/runs'),
  run: (template: string, requirement: string, packs: string[], preferences: string[] = []) =>
    post<{ run_id: string; auto?: boolean }>('/api/run', {
      template: template || undefined,
      flow: template ? undefined : [],
      requirement,
      packs,
      preferences,
    }),
  revise: (runId: string, step: string, instruction: string, propagate = false) =>
    post<{ run_id: string; revising: string; tier: string }>(`/api/runs/${runId}/revise`, {
      step,
      instruction,
      propagate,
    }),
  result: (runId: string) => getText(`/api/runs/${runId}/result`),
  eventsAll: (runId: string) =>
    get<{ events: OrchEvent[] }>(`/api/events/${runId}/all`).then((r) => r.events),
  monitor: () => get<Monitor>('/api/monitor'),
  skills: () => get<{ cats: SkillCat[] }>('/api/skills'),
  createSkill: (s: { name: string; cat: string; mode: string; task: string; system: string }) =>
    post<{ ok: boolean; skill: Skill }>('/api/skills/create', s),
  importSkill: (text: string) => post<{ ok: boolean; skill: Skill }>('/api/skills/import', { text }),
  importSkillUrl: (url: string, cat?: string) =>
    post<{ ok: boolean; imported: Skill[]; errors: string[]; skipped?: string[] }>('/api/skills/import-url', { url, cat }),
  catsDesc: () => get<{ descs: Record<string, string> }>('/api/skills/cats-desc'),
  saveCatDesc: (cat: string, desc: string) =>
    post<{ ok: boolean }>('/api/skills/cats-desc', { cat, desc }),
  deleteCat: (cat: string) => post<{ ok: boolean; cats: string[] }>('/api/skills/cats/delete', { cat }),
  deleteRun: (runId: string) => post<{ ok: boolean }>(`/api/runs/${runId}/delete`),
  moveSkill: (skill: string, cat: string) =>
    post<{ ok: boolean }>('/api/skills/move', { skill, cat }),
  killRun: (runId: string) => post<{ ok: boolean }>(`/api/runs/${runId}/kill`),
  deleteSkill: (skill: string) => post<{ ok: boolean }>('/api/skills/delete', { skill }),
  templates: () =>
    get<{ templates: Array<{ name: string; title: string; steps: number }> }>('/api/templates'),
  providers: () => get<{ providers: Provider[] }>('/api/providers'),
  vendors: () => get<{ vendors: Vendor[] }>('/api/vendors'),
  vendorSaveKey: (base_url: string, api_key: string) =>
    post<{ ok: boolean; updated: number }>('/api/vendors/key', { base_url, api_key }),
  vendorDelete: (base_url: string) => post<{ ok: boolean }>('/api/vendors/delete', { base_url }),
  saveProviders: (providers: Provider[]) =>
    post<{ ok: boolean; saved: number }>('/api/providers', { providers }),
  probeModels: (base_url: string, api_key: string, api: string, name?: string) =>
    post<{ models: Array<{ id: string; family: string; strengths: string; price_in: number; price_out: number; price_cache: number }> }>(
      '/api/providers/probe',
      { base_url, api_key, api, name },
    ),
  providerPresets: () => get<{ presets: ProviderPreset[] }>('/api/provider-presets'),
  freeModels: () => get<FreeRadar>('/api/models/free'),
  tiers: () => get<{ tiers: Record<string, string[]> }>('/api/tiers'),
  tiersAvailable: () => get<Record<'light' | 'mid' | 'heavy' | 'ultra', AvailableModel[]>>('/api/tiers/available'),
  tiersCatalog: () => get<{ models: Array<{ provider: string; model: string; tier: string; price_in: number; price_out: number; summary?: string }> }>('/api/tiers/catalog'),
  saveTiers: (tiers: Record<string, string[]>) =>
    post<{ ok: boolean; tiers: Record<string, string> }>('/api/tiers', tiers),
  adoptProvider: (p: { name: string; base_url: string; model: string; tier: string; price_in: number; price_out: number }) =>
    post<{ ok: boolean; name: string }>('/api/providers/adopt', p),
  jevKey: () => get<JevConfig>('/api/jevkey'),
  saveJevKey: (cfg: { mode: string; api_key?: string; base_url?: string; model?: string; chan?: string }) =>
    post<{ ok: boolean }>('/api/jevkey', cfg),
}

/** 事件流 SSE: 订阅一场 run 的全部事件(先回放后直播)。返回关闭函数。 */
export function subscribeEvents(
  runId: string,
  onEvent: (e: OrchEvent) => void,
  types: string[],
  onError?: (err: unknown) => void,
): () => void {
  const es = new EventSource(`${BASE}/api/events/${runId}`)
  const handler = (ev: Event) => onEvent(JSON.parse((ev as MessageEvent).data))
  const errHandler = (ev: Event) => onError?.(ev)
  types.forEach((t) => es.addEventListener(t, handler as EventListener))
  if (onError) es.addEventListener('error', errHandler as EventListener)
  return () => {
    types.forEach((t) => es.removeEventListener(t, handler as EventListener))
    if (onError) es.removeEventListener('error', errHandler as EventListener)
    es.close()
  }
}
