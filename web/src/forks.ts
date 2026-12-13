// JEV fork 面板: 最近三次"选路判断"(定档/挑包/调遣/重试/升档/风险闸), 按截图拓扑。
import type { OrchEvent } from './types'

export interface ForkRow {
  label: string
  p: number | null
  verdict: 'sharp' | 'split' | 'warn' | 'bad'
  desc: string
}

export const FORK_TYPES = [
  'jev.note', 'skill.activated', 'skill.injected', 'step.retry',
  'step.escalated', 'step.risk_gate', 'flow.planned', 'flow.derived',
  'step.routed',
] as const

export function forkRow(d: OrchEvent): ForkRow {
  switch (d.type) {
    case 'jev.note':
      return { label: 'which tier', p: d.confidence ?? null,
        verdict: (d.confidence ?? 0) >= 0.7 ? 'sharp' : 'split', desc: d.difficulty ?? '' }
    case 'step.routed':
      if (d.by === 'jev-fit-cost') return { label: 'fit + cost', p: null, verdict: 'sharp', desc: `${d.provider ?? ''}·by ${d.by}` }
      return { label: 'which model', p: d.p ?? null,
        verdict: d.by === 'jev' && (d.p ?? 0) >= 0.7 ? 'sharp' : 'split', desc: `${d.provider ?? ''}·by ${d.by ?? 'unknown'}` }
    case 'skill.injected':
      return { label: 'which pack', p: d.p ?? null,
        verdict: (d.p ?? 0) >= 0.8 ? 'sharp' : 'split', desc: `${d.skill ?? ''}·${d.routed_by ?? ''}` }
    case 'skill.activated':
      return { label: 'which skill', p: null,
        verdict: d.routed_by === 'jev' ? 'sharp' : 'split', desc: `${d.skill ?? ''}·${d.routed_by ?? 'main'}` }
    case 'step.retry':
      return { label: 'retry or stop', p: null, verdict: 'warn', desc: `retry·${d.tier ?? ''}` }
    case 'step.escalated':
      return { label: 'retry or stop', p: null, verdict: 'split',
        desc: `${d.error_class ?? ''}→${d.to_tier ?? ''}` }
    case 'step.risk_gate':
      return { label: 'risk gate', p: null, verdict: d.verdict === 'blocked' ? 'bad' : 'warn', desc: d.verdict ?? '' }
    case 'flow.planned':
      return { label: 'which flow', p: null, verdict: 'sharp', desc: `主脑定${d.count ?? 0}步` }
    case 'flow.derived':
      return { label: 'derive path', p: null, verdict: 'sharp', desc: `${d.count ?? 0}步` }
    default:
      return { label: d.type, p: null, verdict: 'split', desc: '' }
  }
}
