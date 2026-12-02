import { useEffect, useId, useState } from 'react'
import {
  ACTIVITY_START_MONTH, ALL_PERIOD, comparisonBounds, contributorComparison, contributorShares, metrics,
  monthlyCsv, parseReport, reportMonths, repositoryComparison, seriesFor,
} from './monthly'
import './MonthlyActivity.css'

function throughMonth(report) {
  return new Date(Date.parse(report.generated_at) + 9 * 3600_000).toISOString().slice(0, 7)
}

function monthLabel(month) {
  return `${month.slice(0, 4)}년 ${Number(month.slice(5))}월`
}

function periodLabel(year, month) {
  if (month !== ALL_PERIOD) return monthLabel(month)
  return year === ALL_PERIOD ? '전체 기간' : `${year}년`
}

function deltaLabel(delta) {
  if (delta === null) return '비교 기준 없음'
  if (delta === 0) return '변화 없음'
  return `${delta > 0 ? '+' : ''}${delta.toLocaleString()}건`
}

const contributorColors = ['#205397', '#148073', '#c77d24', '#815ba5', '#b84f69', '#4789ac']

function pieBackground(segments, total) {
  let start = 0
  const stops = segments.map((segment, index) => {
    const end = index === segments.length - 1 ? 100 : start + segment.value / total * 100
    const stop = `${segment.color} ${start.toFixed(3)}% ${end.toFixed(3)}%`
    start = end
    return stop
  })
  return `conic-gradient(${stops.join(', ')})`
}

function ActivityView({ report }) {
  const [repoName, setRepoName] = useState('')
  const [actor, setActor] = useState('*')
  const through = throughMonth(report)
  const latestYear = through >= ACTIVITY_START_MONTH ? through.slice(0, 4) : ACTIVITY_START_MONTH.slice(0, 4)
  const [year, setYear] = useState(latestYear)
  const repos = repoName ? report.repositories.filter(r => r.name === repoName) : report.repositories
  const actors = new Set()
  const years = new Set([latestYear])
  for (const repo of report.repositories) {
    for (const row of repo.months) {
      if (row.month < ACTIVITY_START_MONTH || row.month > through) continue
      years.add(row.month.slice(0, 4))
      if (!repoName || repo.name === repoName) actors.add(row.login?.toLowerCase() ?? '')
    }
  }
  const rows = seriesFor(repos, actor, year, through)
  const peak = Math.max(1, ...rows.map(row => row.total))
  const total = rows.reduce((sum, row) => sum + row.total, 0)
  function downloadCsv() {
    const blob = new Blob([monthlyCsv(rows)], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    const account = actor === '*' ? '전체계정' : actor || '계정미연결'
    const filename = ['월별활동', year, repoName || '전체저장소', account].join('_')
    link.href = url
    link.download = filename.replace(/[^a-zA-Z0-9가-힣._-]/g, '_').slice(0, 180) + '.csv'
    document.body.append(link)
    link.click()
    link.remove()
    // Allow the browser to begin reading the blob before releasing its URL.
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <>
    <div className="monthly-filters">
      <label>저장소<select value={repoName} onChange={e => { setRepoName(e.target.value); setActor('*') }}>
        <option value="">전체 저장소 ({report.repositories.length}개)</option>
        {report.repositories.map(r => <option key={r.name}>{r.name}</option>)}
      </select></label>
      <label>활동 계정<select value={actor} onChange={e => setActor(e.target.value)}>
        <option value="*">전체 계정</option>
        {[...actors].sort().map(a => <option key={a} value={a}>{a || 'GitHub 계정 미연결'}</option>)}
      </select></label>
      <label>연도<select value={year} onChange={e => setYear(e.target.value)}>
        {[...years].sort().reverse().map(y => <option key={y}>{y}</option>)}
      </select></label>
    </div>
    <section className="monthly-chart" aria-label="월별 활동 분포">
      <header><h2>{year}년 활동</h2><strong>총 {total.toLocaleString()}건</strong></header>
      <ul className="monthly-legend">{metrics.map(([key, label]) =>
        <li key={key}><i className={'mark-' + key} />{label}</li>)}</ul>
      {!total && <p role="status">선택한 조건에서 수집된 활동이 없습니다.</p>}
      {repos.some(r => r.truncated) && <p>일부 저장소가 수집 상한에 도달해 이전 기록이 빠질 수 있습니다.</p>}
      <div className="monthly-bars" aria-hidden="true">{rows.map(row =>
        <div className="monthly-bar-row" key={row.month}><span>{Number(row.month.slice(-2))}월</span>
          <div className="monthly-track">{metrics.map(([key]) =>
            <i key={key} className={'mark-' + key} style={{ width: (row[key] / peak * 100) + '%' }} />)}</div>
          <b>{row.total.toLocaleString()}</b></div>)}</div>
      <button type="button" className="secondary-button monthly-csv" onClick={downloadCsv}>
        월별 건수 CSV 다운로드
      </button>
      <details><summary>월별 건수 표 보기</summary><div className="monthly-table"><table>
        <caption>{year}년 월별 활동 건수</caption>
        <thead><tr><th>월</th>{metrics.map(([key, label]) => <th key={key}>{label}</th>)}<th>합계</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.month}><th scope="row">{Number(row.month.slice(-2))}월</th>
          {metrics.map(([key]) => <td key={key}>{row[key].toLocaleString()}</td>)}<td>{row.total.toLocaleString()}</td>
        </tr>)}</tbody>
      </table></div></details>
    </section>
  </>
}

function ComparisonView({ report, view, year, onYearChange, month, onMonthChange, repoName, onRepoChange, metric, onMetricChange }) {
  const through = throughMonth(report)
  const months = reportMonths(through)
  const yearMonths = year === ALL_PERIOD ? [] : months.filter(item => item.startsWith(year))
  const bounds = comparisonBounds(year, through)
  const comparisonStart = month === ALL_PERIOD ? bounds.start : ACTIVITY_START_MONTH
  const repoRows = repositoryComparison(report.repositories, month, comparisonStart, bounds.end)
  const repo = report.repositories.find(item => item.name === repoName)
  const people = repo ? contributorComparison(repo, month, metric, comparisonStart, bounds.end) : null
  const visiblePeople = people?.ranked.filter(row => row.current[metric] > 0) ?? []
  const unlinked = people?.unlinked[metric] ?? 0
  const shares = people ? contributorShares(people, metric) : null
  const shareSegments = shares?.segments.map((segment, index) => ({
    ...segment,
    color: segment.kind === 'other' ? '#71859a' :
      segment.kind === 'unlinked' ? '#acb8c6' : contributorColors[index],
  })) ?? []
  const repoPeak = Math.max(1, ...repoRows.map(row => row.current.total))
  const personPeak = Math.max(1, ...visiblePeople.map(row => row.current[metric]))
  const trendMonths = year === ALL_PERIOD ? months : yearMonths
  const trend = repo ? trendMonths.map(item =>
    ({ month: item, ...repositoryComparison([repo], item)[0] })) : []
  const trendPeak = Math.max(1, ...trend.map(row => row.current.total))
  const total = repoRows.reduce((sum, row) => sum + row.current.total, 0)
  const totalDelta = repoRows[0]?.delta == null ? null :
    repoRows.reduce((sum, row) => sum + row.delta, 0)
  const metricLabel = metric === 'total' ? '전체 활동' : metrics.find(([key]) => key === metric)?.[1]

  return <>
    <div className={`comparison-controls${view === 'repositories' ? ' repository-only' : ''}`}>
      <label>연도<select value={year} onChange={event => onYearChange(event.target.value)}>
        {[...new Set(months.map(item => item.slice(0, 4)))].reverse().map(item =>
          <option key={item} value={item}>{item}년</option>)}
        <option value={ALL_PERIOD}>전체 연도</option>
      </select></label>
      <label>월<select value={month} onChange={event => onMonthChange(event.target.value)} disabled={year === ALL_PERIOD}>
        <option value={ALL_PERIOD}>전체</option>
        {[...yearMonths].reverse().map(item =>
          <option key={item} value={item}>{Number(item.slice(5))}월{item === through ? ' · 진행 중' : ''}</option>)}
      </select></label>
      {view === 'contributors' && <label>기여를 볼 저장소<select value={repoName} onChange={event => onRepoChange(event.target.value)}>
        {report.repositories.map(item => <option key={item.name} value={item.name}>{item.name}</option>)}
      </select></label>}
    </div>
    {month === through && <p className="comparison-note" role="note">
      이번 달은 집계 중입니다. 지난달 전체와 비교한 증감은 월말에 달라질 수 있습니다.
    </p>}
    {month === ALL_PERIOD && bounds.end === through && <p className="comparison-note" role="note">
      선택한 기간에는 집계 중인 이번 달도 포함됩니다. 누적 건수는 갱신될 수 있습니다.
    </p>}
    {view === 'repositories' && <section className="comparison-panel" aria-labelledby="repo-compare-title">
      <div className="comparison-heading">
        <div><h2 id="repo-compare-title">{periodLabel(year, month)} 저장소별 {month === ALL_PERIOD ? '활동' : '변화'}</h2>
          <p>팀 연결 정보가 없어 저장소를 비교 단위로 표시합니다. 같은 팀의 여러 저장소는 합산하지 않습니다. 저장소를 누르면 아래에서 월별 추이를 볼 수 있습니다.</p></div>
        <div className="comparison-summary"><strong>{total.toLocaleString()}건</strong>
          <span>{month === ALL_PERIOD ? `${periodLabel(year, month)} 누적 활동` : `전월 대비 ${deltaLabel(totalDelta)}`}</span></div>
      </div>
      <ol className="comparison-repo-list">{repoRows.map(row =>
        <li key={row.name}>
          <button type="button" className={row.name === repoName ? 'selected' : ''}
            aria-pressed={row.name === repoName} onClick={() => onRepoChange(row.name)}>
            <span className="comparison-name">{row.name}</span>
            <span className="comparison-track" aria-hidden="true">
              <i style={{ width: `${row.current.total / repoPeak * 100}%` }} /></span>
            <strong>{row.current.total.toLocaleString()}건</strong>
            <span className={row.delta > 0 ? 'delta-up' : row.delta < 0 ? 'delta-down' : ''}>
              {month === ALL_PERIOD ? '누적' : deltaLabel(row.delta)}</span>
          </button>
        </li>)}</ol>
      {!repoRows.length && <p role="status">비교할 저장소가 없습니다.</p>}
    </section>}
    {view === 'repositories' && repo &&
      <section className="comparison-panel" aria-labelledby="repo-trend-title">
        <div className="comparison-heading"><div>
          <h2 id="repo-trend-title">{repo.name} 월별 추이</h2>
          <p>{year === ALL_PERIOD ? '2026년 10월부터' : `${year}년`}의 활동 건수와 전월 차이입니다.</p>
        </div></div>
        <div className="comparison-trend">{trend.map(row =>
          <div className="comparison-trend-row" key={row.month}>
            <span>{monthLabel(row.month)}</span>
            <span className="comparison-track" aria-hidden="true">
              <i style={{ width: `${row.current.total / trendPeak * 100}%` }} /></span>
            <strong>{row.current.total.toLocaleString()}건</strong>
            <span className={row.delta > 0 ? 'delta-up' : row.delta < 0 ? 'delta-down' : ''}>
              {deltaLabel(row.delta)}</span>
          </div>)}</div>
      </section>}
    {view === 'contributors' && !repo && <p role="status">비교할 저장소가 없습니다.</p>}
    {view === 'contributors' && repo &&
      <section className="comparison-panel" aria-labelledby="contributors-title">
        <div className="comparison-heading">
          <div><h2 id="contributors-title">{repo.name} 기여자 비교</h2>
            <p>{periodLabel(year, month)} GitHub 계정별 기록입니다.</p></div>
          <label>비교 지표<select value={metric} onChange={event => onMetricChange(event.target.value)}>
            <option value="total">전체 활동</option>
            {metrics.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
        </div>
        {shares.total > 0 && <figure className="contributor-share">
          <div className="contributor-pie" style={{ background: pieBackground(shareSegments, shares.total) }}
            role="img" aria-label={`${periodLabel(year, month)} ${repo.name} ${metricLabel} 기여 비중`}>
            <div className="contributor-pie-center"><strong>{shares.total.toLocaleString()}건</strong><span>{metricLabel}</span></div>
          </div>
          <figcaption><h3>기여 비중</h3><ul>
            {shareSegments.map(segment => <li key={segment.key}>
              <span className="contributor-swatch" style={{ background: segment.color }} aria-hidden="true" />
              <span className="contributor-share-name">{segment.label}</span>
              <strong>{(segment.value / shares.total * 100).toLocaleString('ko-KR', { maximumFractionDigits: 1 })}%</strong>
              <span>{segment.value.toLocaleString()}건</span>
            </li>)}
          </ul></figcaption>
        </figure>}
        {visiblePeople.length ? <ol className="contributor-list">
          {visiblePeople.map((row, index) =>
            <li key={row.login}>
              <span className="contributor-login">{index + 1}위 · {row.login}</span>
              <span className="comparison-track" aria-hidden="true">
                <i style={{ width: `${row.current[metric] / personPeak * 100}%` }} /></span>
              <strong>{row.current[metric].toLocaleString()}건</strong>
              <span className={row.previous && row.current[metric] > row.previous[metric] ? 'delta-up' :
                row.previous && row.current[metric] < row.previous[metric] ? 'delta-down' : ''}>
                {month === ALL_PERIOD ? '누적' : deltaLabel(row.previous ? row.current[metric] - row.previous[metric] : null)}</span>
            </li>)}
        </ol> : <p role="status">선택한 기간과 지표에 기록된 기여자가 없습니다.</p>}
        {unlinked > 0 && <p className="comparison-note">
          GitHub 계정이 연결되지 않은 {metricLabel} {unlinked.toLocaleString()}건은 개인 순위에서 제외했습니다.
        </p>}
        {repo.truncated && <p className="comparison-note">수집 상한에 도달해 일부 이전 기록이 빠질 수 있습니다.</p>}
        <p className="comparison-caveat">건수는 작업의 규모나 품질을 평가한 점수가 아닙니다. 전체 활동은 커밋·PR·이슈·리뷰 건수를 더한 값입니다.</p>
        <details><summary>기여자별 건수 표 보기</summary><div className="monthly-table"><table>
          <caption>{periodLabel(year, month)} {repo.name} 기여자별 건수</caption>
          <thead><tr><th>계정</th>{metrics.map(([, label]) => <th key={label}>{label}</th>)}<th>합계</th></tr></thead>
          <tbody>{[...people.ranked, ...(people.unlinked.total ? [{ login: null, current: people.unlinked }] : [])]
            .map(row => <tr key={row.login ?? 'unlinked'}><th scope="row">{row.login ?? 'GitHub 계정 미연결'}</th>
              {metrics.map(([key]) => <td key={key}>{row.current[key].toLocaleString()}</td>)}
              <td>{row.current.total.toLocaleString()}</td></tr>)}</tbody>
        </table></div></details>
      </section>}
  </>
}

export default function MonthlyActivity({ initialReport = null }) {
  const [report, setReport] = useState(initialReport)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('monthly')
  const [comparisonYear, setComparisonYear] = useState(null)
  const [comparisonMonth, setComparisonMonth] = useState(ALL_PERIOD)
  const [selectedRepoName, setSelectedRepoName] = useState(null)
  const [metric, setMetric] = useState('total')
  const tabId = useId()
  const year = comparisonYear ?? (report ? throughMonth(report).slice(0, 4) : ACTIVITY_START_MONTH.slice(0, 4))
  const month = year === ALL_PERIOD ? ALL_PERIOD : comparisonMonth
  const bounds = comparisonBounds(year, report ? throughMonth(report) : ACTIVITY_START_MONTH)
  const repoName = selectedRepoName ??
    (report ? repositoryComparison(report.repositories, month, bounds.start, bounds.end)[0]?.name ?? '' : '')
  const tabs = ['monthly', 'repositories', 'contributors']
  function changeComparisonYear(nextYear) {
    setComparisonYear(nextYear)
    setComparisonMonth(ALL_PERIOD)
  }
  useEffect(() => {
    if (initialReport) return
    const controller = new AbortController()
    fetch('/activity-data/monthly.json', { cache: 'no-store', signal: controller.signal })
      .then(response => {
        if (!response.ok) throw new Error('Report unavailable')
        return response.text()
      })
      .then(text => setReport(parseReport(text)))
      .catch(() => {
        if (!controller.signal.aborted) setError('월별 활동 집계를 불러올 수 없습니다.')
      })
    return () => controller.abort()
  }, [initialReport])
  return <section className="monthly-page">
    <h1>월별 활동</h1>
    <p>2026년 10월부터의 커밋, PR, 이슈, 리뷰 건수를 저장소와 GitHub 계정별로 확인합니다.</p>
    {report && <div className="monthly-file">
      <span>집계 시각 · {new Date(report.generated_at).toLocaleString('ko-KR', { timeZone: 'Asia/Seoul' })} (한국시간)</span>
    </div>}
    {error && <p role="alert">{error}</p>}
    {!report && !error && <p role="status">월별 활동을 불러오는 중입니다.</p>}
    {report && <>
      <div className="monthly-tabs" role="tablist" aria-label="활동 분석 화면" onKeyDown={event => {
        const direction = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
        const next = direction ? tabs[(tabs.indexOf(tab) + direction + tabs.length) % tabs.length] : null
        if (!next) return
        event.preventDefault()
        setTab(next)
        document.getElementById(`${tabId}-${next}-tab`)?.focus()
      }}>
        <button type="button" role="tab" id={`${tabId}-monthly-tab`}
          aria-controls={`${tabId}-monthly-panel`} aria-selected={tab === 'monthly'}
          tabIndex={tab === 'monthly' ? 0 : -1} onClick={() => setTab('monthly')}>월별 활동</button>
        <button type="button" role="tab" id={`${tabId}-repositories-tab`}
          aria-controls={`${tabId}-repositories-panel`} aria-selected={tab === 'repositories'}
          tabIndex={tab === 'repositories' ? 0 : -1} onClick={() => setTab('repositories')}>저장소 비교</button>
        <button type="button" role="tab" id={`${tabId}-contributors-tab`}
          aria-controls={`${tabId}-contributors-panel`} aria-selected={tab === 'contributors'}
          tabIndex={tab === 'contributors' ? 0 : -1} onClick={() => setTab('contributors')}>저장소 내 기여자 비교</button>
      </div>
      <div role="tabpanel" id={`${tabId}-monthly-panel`} aria-labelledby={`${tabId}-monthly-tab`}
        hidden={tab !== 'monthly'}><ActivityView report={report} /></div>
      <div role="tabpanel" id={`${tabId}-repositories-panel`} aria-labelledby={`${tabId}-repositories-tab`}
        hidden={tab !== 'repositories'}><ComparisonView report={report} view="repositories" year={year}
          onYearChange={changeComparisonYear} month={month}
          onMonthChange={setComparisonMonth} repoName={repoName} onRepoChange={setSelectedRepoName}
          metric={metric} onMetricChange={setMetric} /></div>
      <div role="tabpanel" id={`${tabId}-contributors-panel`} aria-labelledby={`${tabId}-contributors-tab`}
        hidden={tab !== 'contributors'}><ComparisonView report={report} view="contributors" year={year}
          onYearChange={changeComparisonYear} month={month}
          onMonthChange={setComparisonMonth} repoName={repoName} onRepoChange={setSelectedRepoName}
          metric={metric} onMetricChange={setMetric} /></div>
    </>}
  </section>
}
