import assert from 'node:assert/strict'
import test from 'node:test'
import {
  ALL_PERIOD, comparisonBounds, contributorComparison, contributorShares,
  defaultComparisonMonth, monthlyCsv, parseReport,
  previousMonth, reportMonths, repositoryComparison, seriesFor,
} from '../src/monthly.js'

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

test('compares each repository with the previous month and keeps zero-activity repositories visible', () => {
  const entries = [
    { name: 'team/active', months: [
      month('2026-10', 'alice', 2), month('2026-11', 'alice', 3),
      { month: '2026-11', login: 'bob', commits: 0, prs: 1, issues: 0, reviews: 0 },
    ] },
    { name: 'team/quiet', months: [month('2026-10', 'carol', 4)] },
  ]
  assert.equal(previousMonth('2027-01'), '2026-12')
  assert.deepEqual(reportMonths('2026-12'), ['2026-10', '2026-11', '2026-12'])
  assert.equal(defaultComparisonMonth('2026-12'), '2026-11')
  assert.equal(defaultComparisonMonth('2026-10'), '2026-10')
  assert.deepEqual(repositoryComparison(entries, '2026-10').map(row => [row.name, row.current.total, row.delta]),
    [['team/quiet', 4, null], ['team/active', 2, null]])
  assert.deepEqual(repositoryComparison(entries, '2026-11').map(row => [row.name, row.current.total, row.delta]),
    [['team/active', 4, 2], ['team/quiet', 0, -4]])
})

test('ranks connected GitHub accounts by chosen activity and separates unlinked commits', () => {
  const repo = { months: [
    month('2026-10', 'Alice', 2),
    month('2026-11', 'alice', 3),
    { month: '2026-11', login: 'ALICE', commits: 1, prs: 1, issues: 0, reviews: 0 },
    { month: '2026-11', login: 'bob', commits: 1, prs: 0, issues: 0, reviews: 0 },
    { month: '2026-11', login: 'carl', commits: 0, prs: 2, issues: 0, reviews: 0 },
    month('2026-11', null, 5),
  ] }
  const total = contributorComparison(repo, '2026-11')
  assert.deepEqual(total.ranked.map(row => [row.login, row.current.total]),
    [['alice', 5], ['carl', 2], ['bob', 1]])
  assert.equal(total.ranked[0].previous.commits, 2)
  assert.equal(total.unlinked.commits, 5)
  const prs = contributorComparison(repo, '2026-11', 'prs')
  assert.deepEqual(prs.ranked.map(row => row.login), ['carl', 'alice', 'bob'])
  assert.throws(() => contributorComparison(repo, '2026-11', 'score'))
})

test('whole-period comparison sums October onward through the report month in both tabs', () => {
  const entries = [
    { name: 'team/one', months: [
      month('2026-09', 'Alice', 20), month('2026-10', 'Alice', 2),
      month('2026-11', 'alice', 3), month('2026-11', 'bob', 1),
      month('2026-12', 'bob', 10), month('2026-11', null, 2),
    ] },
    { name: 'team/two', months: [month('2026-10', 'carol', 4)] },
  ]
  const repositories = repositoryComparison(entries, ALL_PERIOD, '2026-10', '2026-11')
  assert.deepEqual(repositories.map(row => [row.name, row.current.total, row.delta]),
    [['team/one', 8, null], ['team/two', 4, null]])
  const contributors = contributorComparison(entries[0], ALL_PERIOD, 'total', '2026-10', '2026-11')
  assert.deepEqual(contributors.ranked.map(row => [row.login, row.current.total, row.previous]),
    [['alice', 5, null], ['bob', 1, null]])
  assert.equal(contributors.unlinked.total, 2)
})

test('year selection limits all-month totals while preserving the all-years view', () => {
  const repo = { name: 'team/one', months: [
    month('2026-09', 'alice', 20), month('2026-10', 'alice', 2),
    month('2026-12', 'bob', 3), month('2027-01', 'alice', 4),
    month('2027-03', 'bob', 8),
  ] }
  const year2026 = comparisonBounds('2026', '2027-02')
  const year2027 = comparisonBounds('2027', '2027-02')
  const allYears = comparisonBounds(ALL_PERIOD, '2027-02')
  assert.deepEqual(year2026, { start: '2026-10', end: '2026-12' })
  assert.deepEqual(year2027, { start: '2027-01', end: '2027-02' })
  assert.deepEqual(allYears, { start: '2026-10', end: '2027-02' })
  assert.equal(repositoryComparison([repo], ALL_PERIOD, year2026.start, year2026.end)[0].current.total, 5)
  assert.equal(repositoryComparison([repo], ALL_PERIOD, year2027.start, year2027.end)[0].current.total, 4)
  assert.equal(repositoryComparison([repo], ALL_PERIOD, allYears.start, allYears.end)[0].current.total, 9)
  assert.deepEqual(contributorComparison(repo, ALL_PERIOD, 'total', year2026.start, year2026.end)
    .ranked.map(row => [row.login, row.current.total]), [['bob', 3], ['alice', 2]])
})

test('contributor chart groups smaller accounts and includes unlinked activity in its total', () => {
  const repo = { months: [
    ...Array.from({ length: 7 }, (_, index) => month('2026-11', `user${index + 1}`, index + 1)),
    month('2026-11', null, 3),
  ] }
  const comparison = contributorComparison(repo, '2026-11', 'commits')
  const chart = contributorShares(comparison, 'commits')
  assert.equal(chart.total, 31)
  assert.deepEqual(chart.segments.map(segment => [segment.label, segment.value]), [
    ['user7', 7], ['user6', 6], ['user5', 5], ['user4', 4], ['user3', 3], ['user2', 2],
    ['그 외 기여자', 1], ['계정 미연결', 3],
  ])
  assert.deepEqual(contributorShares(contributorComparison({ months: [] }, '2026-11')).segments, [])
})
