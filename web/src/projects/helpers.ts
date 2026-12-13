// 项目工作区纯逻辑助手: 草稿持久化、稳定 request_id、test_commands 解析、
// 活跃 run 推导与历史选中判定。零依赖(类型导入除外), 可离线单测。
import type { OrchEvent, Project, ProjectTurnKind } from '../types'

const TERMINAL_RUN: Record<string, boolean> = {
  completed: true, failed: true, cancelled: true, interrupted: true,
}

export const isTerminalRun = (status: string | undefined | null): boolean =>
  !!status && (TERMINAL_RUN[status] ?? false)

/** 最近一场仍在执行(或待终局投影)的 run; 全部终局后为 null。 */
export function latestActiveRun(project: Project | null | undefined): string | null {
  const runs = project?.runs ?? []
  const active = runs.filter((r) => !isTerminalRun(r.status))
  return active.length ? active[active.length - 1].run_id : null
}

/** 最近一场 run(含终局): 终局后仍可作为订阅目标, 借 SSE 回放重建进度。 */
export function lastRunId(project: Project | null | undefined): string | null {
  const runs = project?.runs ?? []
  return runs.length ? runs[runs.length - 1].run_id : null
}

/**
 * 可重启的尝试: 尚无 run 的草稿、失败/中断的最近尝试, 或执行已完成但
 * 验收失败(且失败验收归属最近一场 run)——都允许按同一修订重启(不追加 change)。
 */
export function canRestartAttempt(project: Project | null | undefined): boolean {
  if (!project) return false
  const runs = project.runs ?? []
  if (latestActiveRun(project)) return false
  const last = runs[runs.length - 1]
  if (!last) return true
  if (last.status === 'failed' || last.status === 'interrupted') return true
  const a = project.acceptance
  return last.status === 'completed' && a?.status === 'failed'
    && (a.run_id === undefined || a.run_id === last.run_id)
}

/** 历史选中: 只针对比当前 revision 旧的显式选择; 当前/未来版本都不是历史。 */
export function isHistoricalSelection(
  project: Project | null | undefined,
  revision: number | null | undefined,
): boolean {
  if (!project || revision === null || revision === undefined) return false
  return revision < project.revision
}

// ── 未发送草稿(每项目一份; localStorage 只保存草稿与显示偏好) ──
const draftKey = (projectId: string) => `at-proj-draft-${projectId}`

export function loadDraft(projectId: string): string | null {
  if (typeof window === 'undefined') return null
  try { return window.localStorage.getItem(draftKey(projectId)) } catch { return null }
}

export function saveDraft(projectId: string, text: string): void {
  if (typeof window === 'undefined' || !projectId) return
  try {
    if (text) window.localStorage.setItem(draftKey(projectId), text)
    else window.localStorage.removeItem(draftKey(projectId))
  } catch { /* 存储不可用时草稿只留在内存 */ }
}

// ── 稳定 request_id: 同一逻辑提交重试复用, 成功后清除 ──
const reqKey = (scope: string) => `at-proj-req-${scope}`

function freshId(): string {
  const g = globalThis as { crypto?: { randomUUID?: () => string } }
  if (g.crypto?.randomUUID) return g.crypto.randomUUID()
  return `req-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

export function stableRequestId(scope: string): string {
  if (typeof window === 'undefined') return freshId()
  try {
    const existing = window.localStorage.getItem(reqKey(scope))
    if (existing) return existing
    const next = freshId()
    window.localStorage.setItem(reqKey(scope), next)
    return next
  } catch { return freshId() }
}

export function clearRequestId(scope: string): void {
  if (typeof window === 'undefined') return
  try { window.localStorage.removeItem(reqKey(scope)) } catch { /* noop */ }
}

// ── payload 绑定: 稳定 request_id 的作用域必须绑定确切提交内容 ──
// 编辑失败的提交 = 新逻辑 ID; 逐字相同的重试 = 复用同一 ID。
export function payloadDigest(text: string): string {
  let h = 0x811c9dc5
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 0x01000193) >>> 0
  }
  return h.toString(16).padStart(8, '0')
}

export const turnScope = (
  projectId: string, revision: number, kind: ProjectTurnKind, text: string,
): string => `turn-${projectId}-r${revision}-${kind}-${payloadDigest(text)}`

export const createScope = (form: {
  title: string; requirement: string; workspace: string; testCommandsRaw: string
}): string => `project-create-${payloadDigest(JSON.stringify([
  form.title, form.requirement, form.workspace, form.testCommandsRaw,
]))}`

// ── 高级设置: test_commands JSON(argv 字符串数组的数组) ──
export function parseTestCommands(raw: string): string[][] {
  const text = raw.trim()
  if (!text) return []
  let parsed: unknown
  try { parsed = JSON.parse(text) } catch { throw new Error('test_commands 不是合法 JSON') }
  if (!Array.isArray(parsed)) throw new Error('test_commands 必须是 argv 数组的数组')
  return parsed.map((cmd, i) => {
    if (!Array.isArray(cmd) || cmd.length === 0 || !cmd.every((a) => typeof a === 'string'))
      throw new Error(`test_commands[${i}] 必须是非空字符串数组(argv)`)
    return cmd as string[]
  })
}

// ── 路由证据投影(T10): 全部展示语义集中在此, 离线可测 ──
// 原则(D3/D5): Jev 置信与实测资格分字段; 无样本=样本不足(不是 0%);
// 费用未知保持未知(不归零); 大树默认折叠并保留溢出计数; run 隔离。
export interface RoutingNodeView {
  step: string
  provider: string | null
  routedBy: string | null
  jevConfidence: number | null
  measured: 'eligible' | 'insufficient' | 'calibrated' | null
  deterministic: string | null
  attempt: number
  handoffs: Array<{ failed_provider: string; reason: string }>
  outcome: string | null
  firstPass: boolean | null
  checks: string
  scopeViolations: string[]
  contextComplete: boolean | null
}

export interface RoutingCostView {
  knownUsd: number
  unknownCalls: number
  reservedOpen: number
  currency: 'USD'
}

export interface RoutingEvidenceView {
  runId: string | null
  mode: string | null
  strategy: { id: string | null; reason: string } | null
  nodes: RoutingNodeView[]
  overflowNodes: number
  costs: RoutingCostView
  costsComplete: boolean
}

const NODE_LIMIT = 12

/** 事件流 → 路由证据视图。events 须已按 run 过滤(调用方职责, 防串 run)。 */
export function routingEvidenceView(
  events: OrchEvent[], runId: string | null,
): RoutingEvidenceView {
  // 防御残缺事件(SSE/回放异常时不许渲染层崩): null/缺 seq 的行跳过
  const safe = events.filter((e): e is OrchEvent => !!e && typeof e.seq === 'number')
  const scoped = (runId ? safe.filter((e) => e.run_id === runId) : safe)
    .slice()
    .sort((a, b) => a.seq - b.seq)
  const byStep = new Map<string, RoutingNodeView>()
  const node = (step: string): RoutingNodeView => {
    let n = byStep.get(step)
    if (!n) {
      n = { step, provider: null, routedBy: null, jevConfidence: null,
            measured: null, deterministic: null, attempt: 0, handoffs: [],
            outcome: null, firstPass: null, checks: '', scopeViolations: [],
            contextComplete: null }
      byStep.set(step, n)
    }
    return n
  }
  let mode: string | null = null
  let strategy: RoutingEvidenceView['strategy'] = null
  const costs: RoutingCostView = { knownUsd: 0, unknownCalls: 0, reservedOpen: 0, currency: 'USD' }
  const settled = new Set<string>()
  let costsComplete = true
  for (const e of scoped) {
    if (e.step) {
      const n = node(e.step)
      if (e.type === 'step.routed' || e.type === 'model.routing.decision') {
        const provider = e.type === 'step.routed' ? e.provider : e.selected
        n.provider = provider ?? n.provider
        n.routedBy = e.by ?? n.routedBy
        if (typeof e.confidence === 'number') n.jevConfidence = e.confidence
      } else if (e.type === 'project.routing.evaluated') {
        // 实测资格只来自确定性评估; calibrated=false 即证据不足, 不装作校准
        n.deterministic = e.deterministic_selected ?? null
        n.measured = e.calibrated === true ? 'calibrated'
          : e.deterministic_by === 'eligible_cheapest' ? 'eligible'
            : e.calibrated === false ? 'insufficient' : n.measured
      } else if (e.type === 'project.execution.handoff') {
        n.handoffs.push({ failed_provider: e.provider ?? '', reason: e.reason ?? '' })
        n.attempt = Math.max(n.attempt, e.attempt ?? 0)
      } else if (e.type === 'project.task.verified') {
        n.outcome = e.outcome ?? null
        n.firstPass = e.first_pass ?? null
        n.scopeViolations = e.scope_violations ?? []
        n.checks = e.verification_status ?? ''
      } else if (e.type === 'project.context.prepared') {
        n.contextComplete = e.complete === true
      }
    }
    if (e.type === 'project.policy.snapshot') mode = e.mode ?? mode
    if (e.type === 'project.contract.plan.validated' && e.strategy_decision)
      strategy = { id: e.strategy_decision.strategy_id ?? null,
                   reason: e.strategy_decision.reason ?? '' }
    if (e.type === 'model.call') {
      if (typeof e.cost_usd === 'number') costs.knownUsd += e.cost_usd
      else if (e.cost_unknown || e.usage_missing) { costs.unknownCalls += 1; costsComplete = false }
    }
    if (e.type === 'project.cost.reserved') costs.reservedOpen += 1
    if (e.type === 'project.cost.settled') {
      if (e.reservation_id) settled.add(e.reservation_id)
      // 金额非有限数(缺失/'x' 等)按未知处理, 缺口可见
      if (e.unknown || !Number.isFinite(Number(e.amount))) costsComplete = false
    }
  }
  costs.reservedOpen = costs.reservedOpen - settled.size
  const ordered = [...byStep.values()]
  return {
    runId,
    mode,
    strategy,
    nodes: ordered.slice(0, NODE_LIMIT),
    overflowNodes: Math.max(0, ordered.length - NODE_LIMIT),
    costs,
    costsComplete: costsComplete && costs.unknownCalls === 0,
  }
}

/** Jev 置信度只作为"建议置信"展示, 永不格式化成成功率百分比。 */
export function jevConfidenceLabel(confidence: number | null): string {
  if (confidence == null) return '—'
  return `建议置信 ${confidence.toFixed(2)}`
}

/** 实测资格文案: 不足=样本不足, 不出现假精度百分比。 */
export function measuredLabel(m: RoutingNodeView['measured']): string {
  if (m === 'calibrated') return '实测资格 ✓'
  if (m === 'eligible') return '实测合格'
  if (m === 'insufficient') return '样本不足'
  return '—'
}

/** 费用摘要: 已知/未知分开, 缺口可见。 */
export function costSummaryLabel(costs: RoutingCostView, complete: boolean): string {
  const known = costs.knownUsd > 0 ? `$${costs.knownUsd.toFixed(4)}` : '$0'
  const unknown = costs.unknownCalls > 0 ? ` · ${costs.unknownCalls} 笔费用未知` : ''
  const open = costs.reservedOpen > 0 ? ` · ${costs.reservedOpen} 笔未结清` : ''
  return `${known}${unknown}${open}${complete ? '' : ' · 费用未完整'}`
}
