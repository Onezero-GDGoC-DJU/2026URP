import { useRef, useState } from 'react'
import { ACTIVITY_START_MONTH, metrics, monthlyCsv, parseReport, seriesFor } from './monthly'
import './MonthlyActivity.css'

function ActivityView({ report }) {
  const [repoName, setRepoName] = useState('')
  const [actor, setActor] = useState('*')
  const through = new Date(Date.parse(report.generated_at) + 9 * 3600_000).toISOString().slice(0, 7)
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

export default function MonthlyActivity({ initialReport = null }) {
  const [loaded, setLoaded] = useState(initialReport ? { report: initialReport, id: 0 } : null)
  const [error, setError] = useState('')
  const sequence = useRef(0)
  async function openFile(event) {
    const file = event.target.files[0]
    if (!file) return
    event.target.value = ''
    const id = ++sequence.current
    try {
      const report = parseReport(await file.text())
      if (id === sequence.current) { setLoaded({ report, id }); setError('') }
    } catch {
      if (id === sequence.current) setError('파일을 열 수 없습니다. 월별 활동 집계 JSON 파일을 선택해 주세요.')
    }
  }
  return <section className="monthly-page">
    <h1>월별 활동</h1>
    <p>2026년 10월부터의 커밋, PR, 이슈, 리뷰 건수를 저장소와 GitHub 계정별로 확인합니다.</p>
    <div className="monthly-file">
      <label>집계 파일 열기 <input type="file" accept=".json,application/json" onChange={openFile} /></label>
      <span>{loaded ? '집계 시각 · ' + new Date(loaded.report.generated_at).toLocaleString('ko-KR', { timeZone: 'Asia/Seoul' }) + ' (한국시간)' : '파일은 이 브라우저에서만 열립니다.'}</span>
    </div>
    {error && <p role="alert">{error}</p>}
    {loaded && <ActivityView key={loaded.id} report={loaded.report} />}
  </section>
}
