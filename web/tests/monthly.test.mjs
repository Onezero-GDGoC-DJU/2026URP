import assert from 'node:assert/strict'
import test from 'node:test'
import { monthlyCsv, parseReport, seriesFor } from '../src/monthly.js'

const month = (month, login, commits) => ({ month, login, commits, prs: 0, issues: 0, reviews: 0 })
const repos = [
  { name: 'org/one', truncated: false, months: [month('2026-01', 'Dev', 2), month('2026-03', null, 1)] },
  { name: 'org/two', truncated: false, months: [month('2026-01', 'dev', 3), month('2025-12', 'dev', 8)] },
]

test('CSV matches filtered rows including zero months and has Excel UTF-8 BOM', () => {
  const rows = seriesFor(repos.slice(0, 1), 'dev', '2026', '2026-03', '2026-01')
  assert.equal(monthlyCsv(rows),
    '\uFEFF월,커밋,PR,이슈,PR 리뷰,합계\r\n' +
    '2026-01,2,0,0,0,2\r\n2026-02,0,0,0,0,0\r\n2026-03,0,0,0,0,0\r\n')
  assert.equal(monthlyCsv([{ month: '2026-04', commits: 1500, prs: 12, issues: 3, reviews: 4, total: 1519 }]).split('\r\n')[1],
    '2026-04,1500,12,3,4,1519')
})

test('filters accounts and repositories, fills empty months and excludes future months', () => {
  const counts = (which, login) => seriesFor(which, login, '2026', '2026-03', '2026-01').map(row => row.total)
  assert.deepEqual(counts(repos, '*'), [5, 0, 1])
  assert.deepEqual(counts(repos, 'dev'), [5, 0, 0])
  assert.deepEqual(counts(repos.slice(0, 1), 'dev'), [2, 0, 0])
  assert.deepEqual(counts(repos, ''), [0, 0, 1])
})

test('activity period begins in October 2026 in both totals and CSV', () => {
  const report = [{ months: [month('2026-09', 'dev', 99), month('2026-10', 'dev', 2), month('2026-11', 'dev', 3)] }]
  const rows = seriesFor(report, '*', '2026', '2026-12')
  assert.deepEqual(rows.map(row => [row.month, row.total]), [['2026-10', 2], ['2026-11', 3], ['2026-12', 0]])
  assert.equal(rows.reduce((sum, row) => sum + row.total, 0), 5)
  assert.ok(!monthlyCsv(rows).includes('2026-09'))
  assert.deepEqual(seriesFor(report, '*', '2025', '2026-12'), [])
  assert.deepEqual(seriesFor(report, '*', '2026', '2026-09'), [])
  assert.deepEqual(seriesFor([{ months: [month('2027-01', 'dev', 4)] }], '*', '2027', '2027-01').map(row => row.total), [4])
})

test('rejects invalid months or counts before displaying a report', () => {
  const read = repositories => parseReport(JSON.stringify({ version: 1, generated_at: '2026-03-01T00:00:00Z', repositories }))
  assert.equal(read(repos).repositories.length, 2)
  for (const invalid of [month('2026-13', 'dev', 1), month('2026-02', null, -1)]) {
    assert.throws(() => read([{ ...repos[0], months: [invalid] }]))
  }
})
