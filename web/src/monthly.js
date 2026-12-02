export const metrics = [
  ['commits', '커밋'], ['prs', 'PR'], ['issues', '이슈'], ['reviews', 'PR 리뷰'],
]
export const ACTIVITY_START_MONTH = '2026-10'
export const ALL_PERIOD = 'all'

export function monthlyCsv(rows) {
  const lines = [
    ['월', ...metrics.map(([, label]) => label), '합계'],
    ...rows.map(row => [row.month, ...metrics.map(([key]) => row[key]), row.total]),
  ]
  return '\uFEFF' + lines.map(cells => cells.join(',')).join('\r\n') + '\r\n'
}

export function parseReport(text) {
  const report = JSON.parse(text)
  if (report?.version !== 1 || typeof report.generated_at !== 'string' ||
      !Number.isFinite(Date.parse(report.generated_at)) || !Array.isArray(report.repositories)) {
    throw new Error('월별 활동 파일의 형식을 확인해 주세요.')
  }
  const names = new Set()
  for (const repo of report.repositories) {
    if (typeof repo?.name !== 'string' || !repo.name || names.has(repo.name) ||
        typeof repo.truncated !== 'boolean' || !Array.isArray(repo.months)) {
      throw new Error('저장소 목록을 읽을 수 없습니다.')
    }
    names.add(repo.name)
    for (const row of repo.months) {
      if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(row?.month) ||
          !(row.login === null || (typeof row.login === 'string' && row.login.length > 0)) ||
          !metrics.every(([key]) => Number.isSafeInteger(row[key]) && row[key] >= 0)) {
        throw new Error('월별 활동 건수를 확인해 주세요.')
      }
    }
  }
  return report
}

export function seriesFor(repositories, actor, year, throughMonth, startMonth = ACTIVITY_START_MONTH) {
  const rows = Array.from({ length: 12 }, (_, i) => ({
    month: year + '-' + String(i + 1).padStart(2, '0'),
    commits: 0, prs: 0, issues: 0, reviews: 0, total: 0,
  })).filter(row => row.month >= startMonth && row.month <= throughMonth)
  const byMonth = new Map(rows.map(row => [row.month, row]))
  for (const repo of repositories) {
    for (const entry of repo.months) {
      const row = byMonth.get(entry.month)
      if (!row ||
          (actor !== '*' && (entry.login?.toLowerCase() ?? '') !== actor)) continue
      for (const [key] of metrics) {
        row[key] += entry[key]
        row.total += entry[key]
      }
    }
  }
  return rows
}

export function previousMonth(month) {
  const [year, value] = month.split('-').map(Number)
  return value === 1 ? `${year - 1}-12` : `${year}-${String(value - 1).padStart(2, '0')}`
}

export function reportMonths(throughMonth, startMonth = ACTIVITY_START_MONTH) {
  const months = []
  for (let month = startMonth; month <= throughMonth;) {
    months.push(month)
    const [year, value] = month.split('-').map(Number)
    month = value === 12 ? `${year + 1}-01` : `${year}-${String(value + 1).padStart(2, '0')}`
  }
  return months
}

export function defaultComparisonMonth(throughMonth, startMonth = ACTIVITY_START_MONTH) {
  const prior = previousMonth(throughMonth)
  return prior >= startMonth ? prior : throughMonth
}

export function comparisonBounds(year, throughMonth, startMonth = ACTIVITY_START_MONTH) {
  return {
    start: year === ALL_PERIOD || `${year}-01` < startMonth ? startMonth : `${year}-01`,
    end: year === ALL_PERIOD || `${year}-12` > throughMonth ? throughMonth : `${year}-12`,
  }
}

function emptyCounts() {
  return { commits: 0, prs: 0, issues: 0, reviews: 0, total: 0 }
}

function addCounts(target, source) {
  for (const [key] of metrics) {
    target[key] += source[key]
    target.total += source[key]
  }
}

export function repositoryComparison(repositories, month, startMonth = ACTIVITY_START_MONTH, throughMonth) {
  const allPeriod = month === ALL_PERIOD
  if (allPeriod && !throughMonth) throw new Error('전체 기간의 종료 월이 필요합니다.')
  const prior = !allPeriod && previousMonth(month) >= startMonth ? previousMonth(month) : null
  return repositories.map(repo => {
    const current = emptyCounts()
    const previous = prior ? emptyCounts() : null
    for (const entry of repo.months) {
      if (allPeriod ? entry.month >= startMonth && entry.month <= throughMonth : entry.month === month) {
        addCounts(current, entry)
      }
      if (previous && entry.month === prior) addCounts(previous, entry)
    }
    return {
      name: repo.name, current, previous,
      delta: previous ? current.total - previous.total : null,
    }
  }).sort((a, b) => b.current.total - a.current.total || a.name.localeCompare(b.name))
}

export function contributorComparison(repo, month, metric = 'total', startMonth = ACTIVITY_START_MONTH, throughMonth) {
  if (metric !== 'total' && !metrics.some(([key]) => key === metric)) {
    throw new Error('알 수 없는 활동 종류입니다.')
  }
  const allPeriod = month === ALL_PERIOD
  if (allPeriod && !throughMonth) throw new Error('전체 기간의 종료 월이 필요합니다.')
  const prior = !allPeriod && previousMonth(month) >= startMonth ? previousMonth(month) : null
  const byLogin = new Map()
  for (const entry of repo.months) {
    const inCurrent = allPeriod ? entry.month >= startMonth && entry.month <= throughMonth : entry.month === month
    if (!inCurrent && entry.month !== prior) continue
    const login = entry.login?.toLowerCase() ?? null
    if (!byLogin.has(login)) {
      byLogin.set(login, { login, current: emptyCounts(), previous: prior ? emptyCounts() : null })
    }
    const row = byLogin.get(login)
    addCounts(inCurrent ? row.current : row.previous, entry)
  }
  const ranked = [...byLogin.values()]
    .filter(row => row.current.total > 0 && row.login !== null)
    .sort((a, b) => b.current[metric] - a.current[metric] ||
      b.current.total - a.current.total || a.login.localeCompare(b.login))
  return {
    ranked,
    unlinked: byLogin.get(null)?.current ?? emptyCounts(),
    previousMonth: prior,
  }
}

export function contributorShares(comparison, metric = 'total', limit = 6) {
  const contributors = comparison.ranked.filter(row => row.current[metric] > 0)
  const segments = contributors.slice(0, limit).map(row => ({
    key: row.login, label: row.login, value: row.current[metric], kind: 'account',
  }))
  const other = contributors.slice(limit).reduce((sum, row) => sum + row.current[metric], 0)
  if (other) segments.push({ key: 'other', label: '그 외 기여자', value: other, kind: 'other' })
  const unlinked = comparison.unlinked[metric]
  if (unlinked) segments.push({ key: 'unlinked', label: '계정 미연결', value: unlinked, kind: 'unlinked' })
  return { segments, total: segments.reduce((sum, segment) => sum + segment.value, 0) }
}
