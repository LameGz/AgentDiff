// 全局应用状态: 侧边导航 + 当前 run + 事件缓存 + 技能/提供商/智能体连接注册表。
// 集中在这里是为了让组件只做渲染——状态变更全部走这里的 setter。
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, subscribeEvents, type AgentClient, type OrchEvent, type Provider, type Skill, type RunSummary } from './types'

export type Tab = 'compose' | 'live' | 'providers' | 'tiers' | 'projects'

const SSE_TYPES = [
  'run.started', 'step.started', 'step.completed', 'step.failed',
  'run.completed', 'run.failed', 'run.interrupted', 'run.cancel_requested', 'run.cancelled', 'step.produced', 'step.invalidated', 'jev.note', 'flow.planned', 'flow.derived',
  'skill.activated', 'skill.result', 'skill.injected', 'step.retry',
  'step.escalated', 'step.rework', 'step.revised', 'step.risk_gate',
  'step.needs_review', 'step.error_repeat',
  'step.skipped', 'model.call', 'step.tests', 'step.routed', 'run.revised',
  'model.routing.decision', 'model.pool.snapshot', 'project.execution.handoff',
  'project.policy.snapshot', 'project.routing.evaluated', 'project.cost.reserved', 'project.cost.settled', 'project.budget.skipped', 'project.context.prepared', 'project.task.verified', 'project.contract.plan.validated', 'project.integration.verified',
  'project.execution.reserved', 'project.provider.unavailable', 'project.budget.exhausted',
  'memory.snapshot', 'memory.operation', 'memory.conversation',
  'prd.defined', 'prd.audited', 'prd.drafted', 'prd.review_started', 'prd.review_failed',
  'dream.nrem.requested', 'dream.nrem.completed', 'dream.rem.requested', 'dream.rem.completed',
  'dream.run.requested', 'dream.run.completed', 'dream.action.failed',
]

// localStorage 惰性读(Next 静态导出预渲染时 window 不存在); 只接受字符串 ID 数组
const lsGet = (key: string): string[] => {
  if (typeof window === 'undefined') return []
  try {
    const parsed = JSON.parse(window.localStorage.getItem(key) || '[]')
    if (!Array.isArray(parsed)) return []
    if (!parsed.every((x) => typeof x === 'string')) return []
    return parsed
  } catch { return [] }
}

export function useApp() {
  const [tab, setTab] = useState<Tab>('compose')
  const [skills, setSkills] = useState<Record<string, Skill>>({})
  const [skillCats, setSkillCats] = useState<Array<{ cat: string; items: Skill[] }>>([])
  const [providers, setProviders] = useState<Record<string, Provider>>({})
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [curRun, setCurRun] = useState<string | null>(null)
  const [events, setEvents] = useState<Record<string, OrchEvent>>({})
  const [liveStream, setLiveStream] = useState<string | null>(null) // LIVE 页正在直播的 run
  // 项目工作区当前选择(项目 + 可选历史修订); 深链 #project=<id>&revision=<n>
  const [curProject, setCurProject] = useState<string | null>(null)
  const [curProjectRevision, setCurProjectRevision] = useState<number | null>(null)
  const [prefs, setPrefs] = useState<string[]>(() => lsGet('at-flow6'))
  const [pins, setPins] = useState<string[]>(() => lsGet('at-pins'))
  const [agents, setAgents] = useState<AgentClient[]>([])
  const closeES = useRef<(() => void) | null>(null)
  const watchGen = useRef(0)

  const refreshAgents = useCallback(async () => {
    try { setAgents((await api.agents()).agents) } catch { /* 服务不在 */ }
  }, [])

  const refreshSkills = useCallback(async () => {
    const r = await api.skills()
    const map: Record<string, Skill> = {}
    r.cats.forEach((c) => c.items.forEach((s) => (map[s.id] = s)))
    setSkills(map)
    setSkillCats(r.cats)
  }, [])

  const refreshProviders = useCallback(async () => {
    const r = await api.providers()
    const map: Record<string, Provider> = {}
    r.providers.forEach((p) => (map[p.name] = p))
    setProviders(map)
  }, [])

  const refreshRuns = useCallback(async () => {
    const r = await api.runs()
    setRuns(r.runs)
    return r.runs
  }, [])

  // watch 一场 run: 清缓存 → SSE 订阅 → 事件入缓存
  const watch = useCallback((runId: string) => {
    watchGen.current += 1
    const gen = watchGen.current
    const prevClose = closeES.current
    closeES.current = null
    prevClose?.()
    setCurRun(runId)
    setEvents({})
    closeES.current = subscribeEvents(runId, (e) => {
      if (gen !== watchGen.current) return
      if (e.run_id !== runId) return
      setEvents((prev) => ({ ...prev, [`${e.run_id}-${e.ts}-${e.seq}`]: e }))
    }, SSE_TYPES)
    if (typeof window !== 'undefined' && window.history?.replaceState) {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}#watch=${runId}`)
    }
  }, [])

  const unwatch = useCallback(() => {
    watchGen.current += 1
    const prevClose = closeES.current
    closeES.current = null
    prevClose?.()
    setCurRun(null)
    setEvents({})
    if (typeof window !== 'undefined' && window.history?.replaceState) {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`)
    }
  }, [])

  // ── 项目工作区导航(与 #watch 深链并行, 互不覆盖对方入口) ──
  const projectHash = (projectId: string, revision?: number) =>
    `#project=${encodeURIComponent(projectId)}${typeof revision === 'number' && Number.isInteger(revision) ? `&revision=${revision}` : ''}`

  /** 打开项目工作台(可选历史修订); 深链用 pushState, 返回/前进可恢复。 */
  const openProject = useCallback((projectId: string, revision?: number) => {
    setCurProject(projectId)
    setCurProjectRevision(typeof revision === 'number' && Number.isInteger(revision) ? revision : null)
    setTab('projects')
    if (typeof window !== 'undefined' && window.history?.pushState) {
      const hash = projectHash(projectId, revision)
      // back/forward 触发的重放不应再压入新的历史条目
      if (window.location.hash !== hash) {
        window.history.pushState(null, '', `${window.location.pathname}${window.location.search}${hash}`)
      }
    }
  }, [])

  /** 回到项目落地页(项目列表)。 */
  const goProjects = useCallback(() => {
    setTab('projects')
    setCurProject(null)
    setCurProjectRevision(null)
    if (typeof window !== 'undefined' && window.history?.replaceState && window.location.hash) {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`)
    }
  }, [])

  useEffect(() => {
    refreshSkills()
    refreshRuns()
    refreshProviders()
    refreshAgents()
    const t = setInterval(refreshRuns, 10_000)
    const ta = setInterval(refreshAgents, 15_000)
    return () => {
      clearInterval(t)
      clearInterval(ta)
      watchGen.current += 1
      const prevClose = closeES.current
      closeES.current = null
      prevClose?.()
    }
  }, [refreshSkills, refreshRuns, refreshProviders, refreshAgents])

  const persistPrefs = (v: string[]) => {
    setPrefs(v)
    localStorage.setItem('at-flow6', JSON.stringify(v))
  }
  const persistPins = (v: string[]) => {
    setPins(v)
    localStorage.setItem('at-pins', JSON.stringify(v))
  }

  return {
    tab, setTab,
    skills, skillCats, refreshSkills,
    providers, refreshProviders,
    runs, refreshRuns,
    curRun, setCurRun, watch, unwatch,
    events, setEvents,
    liveStream, setLiveStream,
    curProject, curProjectRevision, openProject, goProjects,
    prefs, persistPrefs,
    pins, persistPins,
    agents, refreshAgents,
  }
}

export type AppState = ReturnType<typeof useApp>
