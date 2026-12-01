export const metrics = [
  ['commits', '커밋'], ['prs', 'PR'], ['issues', '이슈'], ['reviews', 'PR 리뷰'],
]
export const ACTIVITY_START_MONTH = '2026-10'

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
