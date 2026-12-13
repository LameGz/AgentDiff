// 前端导航契约: hash <-> 结构化路由。所有值按字符串安全编解码。
// 支持的形态:
//   #project=<id>&revision=<n>  -> 项目工作台(可选历史修订)
//   #watch=<runId>              -> 旧版 Compose 页深链(保留)
//   空 / 其他                   -> Compose 页

export type Navigation =
  | { page: 'compose'; runId?: string }
  | { page: 'project'; projectId: string; revision?: number }

/** 解析 hash(含或不含前导 #); 无法识别的部分安全忽略。 */
export function parseNavigation(hash: string): Navigation {
  const raw = hash.startsWith('#') ? hash.slice(1) : hash
  const params = new URLSearchParams(raw)
  const projectId = params.get('project')
  if (projectId) {
    const nav: Navigation = { page: 'project', projectId }
    const revRaw = params.get('revision')
    if (revRaw !== null) {
      const revision = Number(revRaw)
      if (Number.isInteger(revision)) nav.revision = revision
    }
    return nav
  }
  const runId = params.get('watch')
  if (runId) return { page: 'compose', runId }
  return { page: 'compose' }
}

/** 生成项目工作台深链; revision 为合法整数时才附加。 */
export function formatProjectHash(projectId: string, revision?: number): string {
  let hash = `#project=${encodeURIComponent(projectId)}`
  if (revision !== undefined && Number.isInteger(revision)) hash += `&revision=${revision}`
  return hash
}
