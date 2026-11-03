
import { useEffect, useMemo, useState } from 'react'
import './App.css'

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ||
  'http://localhost:4000'
).replace(/\/+$/, '')

const GITHUB_APP_SLUG = (
  import.meta.env.VITE_GITHUB_APP_SLUG || ''
).trim()

const MENU = [
  { id: 'home', label: '홈', icon: '⌂' },
  { id: 'teams', label: '팀·프로젝트', icon: '▦' },
  { id: 'repos', label: '저장소 관리', icon: '▤' },
  { id: 'activity', label: '활동 조회', icon: '◷' },
  { id: 'admin', label: '관리자 현황', icon: '◈' },
  { id: 'guide', label: '이용 안내', icon: 'ⓘ' },
]

const INITIAL_TEAM_FORM = {
  name: '',
  description: '',
}

const INITIAL_PROJECT_FORM = {
  teamId: '',
  name: '',
  description: '',
}

const INITIAL_REPO_FORM = {
  projectId: '',
  name: '',
}

const DEMO_ACTIVITIES = [
  {
    id: 1,
    type: 'Commit',
    repo: 'health-frontend',
    title: '메인 화면 UI 개선',
    detail: '예시 데이터 · 2시간 전',
  },
  {
    id: 2,
    type: 'Pull Request',
    repo: 'health-backend',
    title: '인증 API 구조 추가',
    detail: '예시 데이터 · 5시간 전',
  },
  {
    id: 3,
    type: 'Issue',
    repo: 'ai-learning',
    title: '대시보드 필터 기능 논의',
    detail: '예시 데이터 · 1일 전',
  },
]

async function apiRequest(path, options = {}) {
  let response

  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...options,
      headers: {
        ...(options.body
          ? { 'Content-Type': 'application/json' }
          : {}),
        ...options.headers,
      },
    })
  } catch {
    throw new Error(
      'API 서버에 연결할 수 없습니다. localhost:4000 서버를 확인해 주세요.'
    )
  }

  const data = await response.json().catch(() => ({}))

  if (!response.ok) {
    throw new Error(
      data.message ||
        `API 요청에 실패했습니다. (${response.status})`
    )
  }

  return data
}

function StatusBadge({ status }) {
  const connected = status === 'CONNECTED'

  return (
    <span
      className={`status-badge ${
        connected ? 'status-connected' : 'status-disconnected'
      }`}
    >
      <span className="status-dot" />
      {connected ? '연결 표시' : '미연결'}
    </span>
  )
}

function SectionHeader({ eyebrow, title, description, children }) {
  return (
    <div className="section-header">
      <div>
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h2>{title}</h2>
        {description && (
          <p className="section-description">{description}</p>
        )}
      </div>
      {children && (
        <div className="section-actions">{children}</div>
      )}
    </div>
  )
}

function EmptyState({ title, description }) {
  return (
    <div className="empty-state">
      <div className="empty-icon">◇</div>
      <strong>{title}</strong>
      <p>{description}</p>
    </div>
  )
}

function StatCard({ label, value, icon, description }) {
  return (
    <div className="stat-card">
      <div className="stat-card-top">
        <span>{label}</span>
        <span className="stat-icon">{icon}</span>
      </div>
      <strong className="stat-value">{value}</strong>
      <span className="stat-description">{description}</span>
    </div>
  )
}

export default function App() {
  const [activeMenu, setActiveMenu] = useState('home')
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)

  const [teams, setTeams] = useState([])
  const [projects, setProjects] = useState([])
  const [repos, setRepos] = useState([])
  const [summary, setSummary] = useState(null)

  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [saving, setSaving] = useState(false)

  const [user, setUser] = useState(null)
  const [authLoading, setAuthLoading] = useState(true)

  const [repoSearch, setRepoSearch] = useState('')
  const [repoFilter, setRepoFilter] = useState('ALL')
  const [teamSearch, setTeamSearch] = useState('')

  const [teamForm, setTeamForm] = useState(INITIAL_TEAM_FORM)
  const [projectForm, setProjectForm] = useState(
    INITIAL_PROJECT_FORM
  )
  const [repoForm, setRepoForm] = useState(INITIAL_REPO_FORM)

  const [openForm, setOpenForm] = useState('')

  const isInstallComplete =
    window.location.pathname === '/install/complete'

  const installationId = new URLSearchParams(
    window.location.search
  ).get('installation_id')

  const authError = new URLSearchParams(
    window.location.search
  ).get('auth_error')

  const loadDashboard = async (showSpinner = false) => {
    if (showSpinner) {
      setRefreshing(true)
    }

    try {
      setError('')

      const [
        teamData,
        projectData,
        repoData,
        summaryData,
      ] = await Promise.all([
        apiRequest('/api/teams'),
        apiRequest('/api/projects'),
        apiRequest('/api/repos'),
        apiRequest('/api/admin/summary'),
      ])

      setTeams(teamData.items || [])
      setProjects(projectData.items || [])
      setRepos(repoData.items || [])
      setSummary(summaryData)
    } catch (loadError) {
      setError(loadError.message)
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }

  useEffect(() => {
    loadDashboard()

    let active = true

    async function checkLogin() {
      try {
        const result = await apiRequest('/api/me')

        if (active) {
          setUser(result)
        }
      } catch {
        if (active) {
          setUser(null)
        }
      } finally {
        if (active) {
          setAuthLoading(false)
        }
      }
    }

    checkLogin()

    return () => {
      active = false
    }
  }, [])

  const filteredRepos = useMemo(() => {
    const keyword = repoSearch.trim().toLowerCase()

    return repos.filter((repo) => {
      const matchesSearch = [
        repo.name,
        repo.projectName,
        repo.teamName,
      ].some((value) =>
        String(value || '').toLowerCase().includes(keyword)
      )

      const matchesStatus =
        repoFilter === 'ALL' || repo.status === repoFilter

      return matchesSearch && matchesStatus
    })
  }, [repos, repoSearch, repoFilter])

  const filteredTeams = useMemo(() => {
    const keyword = teamSearch.trim().toLowerCase()

    return teams.filter((team) =>
      `${team.name} ${team.description}`
        .toLowerCase()
        .includes(keyword)
    )
  }, [teams, teamSearch])

  const currentPage =
    MENU.find((item) => item.id === activeMenu) || MENU[0]

  function navigate(menu) {
    setActiveMenu(menu)
    setMobileMenuOpen(false)
    setError('')
    setNotice('')
    setOpenForm('')
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  function startGithubLogin() {
    window.location.assign(`${API_BASE_URL}/auth/github`)
  }

  async function logout() {
    try {
      await apiRequest('/auth/logout', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
      })

      setUser(null)
      setNotice('로그아웃되었습니다.')
    } catch (logoutError) {
      setError(logoutError.message)
    }
  }

  function installGithubApp() {
    if (!GITHUB_APP_SLUG) {
      setNotice(
        'GitHub App이 아직 등록되지 않았습니다. App 생성 후 web/.env.local에 VITE_GITHUB_APP_SLUG를 설정해 주세요.'
      )
      return
    }

    window.location.assign(
      `https://github.com/apps/${encodeURIComponent(
        GITHUB_APP_SLUG
      )}/installations/new`
    )
  }

  async function submitTeam(event) {
    event.preventDefault()
    setSaving(true)
    setError('')
    setNotice('')

    try {
      await apiRequest('/api/teams', {
        method: 'POST',
        body: JSON.stringify(teamForm),
      })

      setTeamForm(INITIAL_TEAM_FORM)
      setOpenForm('')
      await loadDashboard()
      setNotice('새로운 목업 팀을 생성했습니다.')
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  async function submitProject(event) {
    event.preventDefault()
    setSaving(true)
    setError('')
    setNotice('')

    try {
      await apiRequest('/api/projects', {
        method: 'POST',
        body: JSON.stringify({
          ...projectForm,
          teamId: Number(projectForm.teamId),
        }),
      })

      setProjectForm(INITIAL_PROJECT_FORM)
      setOpenForm('')
      await loadDashboard()
      setNotice('새로운 목업 프로젝트를 등록했습니다.')
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  async function submitRepo(event) {
    event.preventDefault()
    setSaving(true)
    setError('')
    setNotice('')

    try {
      await apiRequest('/api/repos', {
        method: 'POST',
        body: JSON.stringify({
          ...repoForm,
          projectId: Number(repoForm.projectId),
        }),
      })

      setRepoForm(INITIAL_REPO_FORM)
      setOpenForm('')
      await loadDashboard()
      setNotice(
        '목업 저장소를 등록했습니다. 실제 GitHub 연결은 아직 수행되지 않았습니다.'
      )
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSaving(false)
    }
  }

  async function toggleRepoStatus(repo) {
    const nextStatus =
      repo.status === 'CONNECTED'
        ? 'DISCONNECTED'
        : 'CONNECTED'

    setSaving(true)
    setError('')
    setNotice('')

    try {
      await apiRequest(`/api/repos/${repo.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          status: nextStatus,
        }),
      })

      await loadDashboard()

      setNotice(
        `${repo.name} 저장소의 목업 상태를 변경했습니다. 실제 GitHub 연결 상태에는 영향을 주지 않습니다.`
      )
    } catch (updateError) {
      setError(updateError.message)
    } finally {
      setSaving(false)
    }
  }

  function refresh() {
    loadDashboard(true)
  }

  function renderHome() {
    return (
      <>
        <section className="hero">
          <div className="hero-copy">
            <span className="hero-kicker">
              SW중심대학 CAPSTONE PLATFORM
            </span>
            <h1>
              캡스톤 디자인의 모든 활동을
              <br />
              <span>한곳에서 관리하세요.</span>
            </h1>
            <p>
              팀과 프로젝트를 등록하고 GitHub 저장소 활동을
              체계적으로 관리하는 캡스톤 디자인 플랫폼입니다.
            </p>

            <div className="hero-buttons">
              <button
                className="btn btn-primary"
                onClick={() => navigate('teams')}
              >
                프로젝트 살펴보기 <span>→</span>
              </button>
              <button
                className="btn btn-outline"
                onClick={installGithubApp}
              >
                GitHub App 설치
              </button>
            </div>

            <p className="hero-note">
              현재 팀·프로젝트·저장소 정보는 개발용 목업
              데이터입니다.
            </p>
          </div>

          <div className="hero-visual">
            <div className="hero-visual-header">
              <span className="window-dots">● ● ●</span>
              <span>Dashboard Preview</span>
            </div>

            <div className="preview-inner">
              <div className="preview-heading">
                <span>프로젝트 현황</span>
                <span className="preview-live">API 연동</span>
              </div>

              <div className="preview-numbers">
                <div>
                  <small>등록된 팀</small>
                  <strong>{teams.length}</strong>
                </div>
                <div>
                  <small>프로젝트</small>
                  <strong>{projects.length}</strong>
                </div>
                <div>
                  <small>저장소</small>
                  <strong>{repos.length}</strong>
                </div>
              </div>

              <div className="preview-list">
                {repos.slice(0, 3).map((repo) => (
                  <div className="preview-item" key={repo.id}>
                    <span className="preview-repo-icon">▤</span>
                    <div>
                      <strong>{repo.name}</strong>
                      <small>{repo.projectName}</small>
                    </div>
                    <span
                      className={`preview-indicator ${
                        repo.status === 'CONNECTED'
                          ? 'on'
                          : ''
                      }`}
                    />
                  </div>
                ))}

                {!loading && repos.length === 0 && (
                  <div className="preview-empty">
                    표시할 저장소가 없습니다.
                  </div>
                )}
              </div>
            </div>
          </div>
        </section>

        <section className="dashboard-section">
          <SectionHeader
            eyebrow="OVERVIEW"
            title="캡스톤 프로젝트 현황"
            description="Express API에서 불러온 개발용 데이터입니다."
          >
            <button
              className="btn btn-light"
              onClick={refresh}
              disabled={refreshing}
            >
              {refreshing ? '새로고침 중...' : '↻ 새로고침'}
            </button>
          </SectionHeader>

          <div className="stats-grid">
            <StatCard
              label="등록된 팀"
              value={teams.length}
              icon="♙"
              description="캡스톤 참여 팀"
            />
            <StatCard
              label="진행 프로젝트"
              value={projects.length}
              icon="▦"
              description="등록된 프로젝트"
            />
            <StatCard
              label="등록 저장소"
              value={repos.length}
              icon="▤"
              description="프로젝트별 저장소"
            />
            <StatCard
              label="연결 표시"
              value={summary?.connectedRepositories ?? 0}
              icon="✓"
              description="목업 기준 연결 상태"
            />
          </div>
        </section>

        <section className="home-content-grid">
          <div className="panel">
            <div className="panel-header">
              <div>
                <h3>최근 등록 프로젝트</h3>
                <p>팀과 프로젝트를 한눈에 확인하세요.</p>
              </div>
              <button
                className="text-button"
                onClick={() => navigate('teams')}
              >
                전체 보기 →
              </button>
            </div>

            <div className="project-list">
              {projects.slice(0, 4).map((project) => {
                const team = teams.find(
                  (item) => item.id === project.teamId
                )

                return (
                  <div className="project-list-item" key={project.id}>
                    <div className="project-icon">▦</div>
                    <div className="project-list-copy">
                      <strong>{project.name}</strong>
                      <span>
                        {team?.name || '팀 정보 없음'} ·{' '}
                        {project.description || '설명 없음'}
                      </span>
                    </div>
                    <span className="item-arrow">›</span>
                  </div>
                )
              })}

              {!loading && projects.length === 0 && (
                <EmptyState
                  title="등록된 프로젝트가 없습니다."
                  description="팀·프로젝트 메뉴에서 등록해 보세요."
                />
              )}
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <div>
                <h3>빠른 시작</h3>
                <p>필요한 기능으로 바로 이동하세요.</p>
              </div>
            </div>

            <div className="quick-links">
              <button onClick={() => navigate('teams')}>
                <span className="quick-icon">♙</span>
                <span>
                  <strong>팀·프로젝트 관리</strong>
                  <small>팀 등록 및 프로젝트 조회</small>
                </span>
                <b>→</b>
              </button>

              <button onClick={() => navigate('repos')}>
                <span className="quick-icon">▤</span>
                <span>
                  <strong>저장소 관리</strong>
                  <small>검색과 연결 상태 확인</small>
                </span>
                <b>→</b>
              </button>

              <button onClick={() => navigate('admin')}>
                <span className="quick-icon">◈</span>
                <span>
                  <strong>관리자 현황</strong>
                  <small>전체 데이터 요약 확인</small>
                </span>
                <b>→</b>
              </button>
            </div>
          </div>
        </section>
      </>
    )
  }

  function renderTeams() {
    return (
      <section className="page-section">
        <SectionHeader
          eyebrow="TEAM & PROJECT"
          title="팀·프로젝트 관리"
          description="캡스톤 참여 팀과 프로젝트를 등록하고 관리합니다."
        >
          <button
            className="btn btn-primary"
            onClick={() =>
              setOpenForm(
                openForm === 'team' ? '' : 'team'
              )
            }
          >
            + 팀 생성
          </button>

          <button
            className="btn btn-outline"
            onClick={() =>
              setOpenForm(
                openForm === 'project' ? '' : 'project'
              )
            }
          >
            + 프로젝트 등록
          </button>
        </SectionHeader>

        {openForm === 'team' && (
          <div className="panel form-panel">
            <h3>새 팀 생성</h3>
            <form onSubmit={submitTeam}>
              <label>
                팀 이름
                <input
                  value={teamForm.name}
                  onChange={(event) =>
                    setTeamForm({
                      ...teamForm,
                      name: event.target.value,
                    })
                  }
                  placeholder="예: 캡스톤 D팀"
                  maxLength={100}
                  required
                />
              </label>

              <label>
                팀 설명
                <input
                  value={teamForm.description}
                  onChange={(event) =>
                    setTeamForm({
                      ...teamForm,
                      description: event.target.value,
                    })
                  }
                  placeholder="팀을 소개해 주세요."
                  maxLength={500}
                />
              </label>

              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-light"
                  onClick={() => setOpenForm('')}
                >
                  취소
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={saving}
                >
                  {saving ? '저장 중...' : '팀 생성'}
                </button>
              </div>
            </form>
          </div>
        )}

        {openForm === 'project' && (
          <div className="panel form-panel">
            <h3>새 프로젝트 등록</h3>

            <form onSubmit={submitProject}>
              <label>
                소속 팀
                <select
                  value={projectForm.teamId}
                  onChange={(event) =>
                    setProjectForm({
                      ...projectForm,
                      teamId: event.target.value,
                    })
                  }
                  required
                >
                  <option value="">팀을 선택하세요.</option>
                  {teams.map((team) => (
                    <option value={team.id} key={team.id}>
                      {team.name}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                프로젝트 이름
                <input
                  value={projectForm.name}
                  onChange={(event) =>
                    setProjectForm({
                      ...projectForm,
                      name: event.target.value,
                    })
                  }
                  placeholder="프로젝트 이름"
                  maxLength={100}
                  required
                />
              </label>

              <label>
                프로젝트 설명
                <input
                  value={projectForm.description}
                  onChange={(event) =>
                    setProjectForm({
                      ...projectForm,
                      description: event.target.value,
                    })
                  }
                  placeholder="프로젝트 소개"
                  maxLength={500}
                />
              </label>

              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-light"
                  onClick={() => setOpenForm('')}
                >
                  취소
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={saving}
                >
                  {saving ? '저장 중...' : '프로젝트 등록'}
                </button>
              </div>
            </form>
          </div>
        )}

        <div className="stats-grid stats-grid-three">
          <StatCard
            label="전체 팀"
            value={teams.length}
            icon="♙"
            description="등록된 팀 수"
          />
          <StatCard
            label="전체 프로젝트"
            value={projects.length}
            icon="▦"
            description="등록된 프로젝트 수"
          />
          <StatCard
            label="프로젝트 저장소"
            value={repos.length}
            icon="▤"
            description="등록된 저장소 수"
          />
        </div>

        <div className="panel">
          <div className="panel-header panel-header-wrap">
            <div>
              <h3>팀 목록</h3>
              <p>팀별로 등록된 프로젝트를 확인할 수 있습니다.</p>
            </div>

            <input
              className="search-input"
              placeholder="팀 이름 검색"
              value={teamSearch}
              onChange={(event) =>
                setTeamSearch(event.target.value)
              }
            />
          </div>

          <div className="team-grid">
            {filteredTeams.map((team) => {
              const teamProjects = projects.filter(
                (project) => project.teamId === team.id
              )

              return (
                <div className="team-card" key={team.id}>
                  <div className="team-card-top">
                    <div className="team-avatar">
                      {team.name.charAt(0)}
                    </div>
                    <span className="small-tag">
                      팀 #{team.id}
                    </span>
                  </div>

                  <h3>{team.name}</h3>
                  <p>{team.description || '팀 설명 없음'}</p>

                  <div className="team-projects">
                    <span className="team-projects-title">
                      등록된 프로젝트 · {teamProjects.length}개
                    </span>

                    {teamProjects.length > 0 ? (
                      teamProjects.map((project) => (
                        <div
                          className="team-project-row"
                          key={project.id}
                        >
                          <span>▦</span>
                          <span>{project.name}</span>
                        </div>
                      ))
                    ) : (
                      <span className="muted">
                        아직 등록된 프로젝트가 없습니다.
                      </span>
                    )}
                  </div>
                </div>
              )
            })}
          </div>

          {filteredTeams.length === 0 && (
            <EmptyState
              title="검색 결과가 없습니다."
              description="다른 팀 이름으로 검색해 보세요."
            />
          )}
        </div>

        <div className="panel">
          <div className="panel-header">
            <div>
              <h3>전체 프로젝트</h3>
              <p>프로젝트와 소속 팀 정보를 확인하세요.</p>
            </div>
          </div>

          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>프로젝트명</th>
                  <th>소속 팀</th>
                  <th>설명</th>
                  <th>저장소 수</th>
                </tr>
              </thead>
              <tbody>
                {projects.map((project) => {
                  const team = teams.find(
                    (item) => item.id === project.teamId
                  )

                  const repoCount = repos.filter(
                    (repo) => repo.projectId === project.id
                  ).length

                  return (
                    <tr key={project.id}>
                      <td>
                        <strong>{project.name}</strong>
                      </td>
                      <td>{team?.name || '-'}</td>
                      <td>{project.description || '-'}</td>
                      <td>{repoCount}개</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {projects.length === 0 && (
            <EmptyState
              title="프로젝트가 없습니다."
              description="새 프로젝트를 등록해 보세요."
            />
          )}
        </div>
      </section>
    )
  }

  function renderRepos() {
    return (
      <section className="page-section">
        <SectionHeader
          eyebrow="REPOSITORY MANAGEMENT"
          title="저장소 관리"
          description="프로젝트별 저장소를 검색하고 목업 연결 상태를 관리합니다."
        >
          <button
            className="btn btn-light"
            onClick={refresh}
            disabled={refreshing}
          >
            ↻ 새로고침
          </button>
          <button
            className="btn btn-primary"
            onClick={() =>
              setOpenForm(
                openForm === 'repo' ? '' : 'repo'
              )
            }
          >
            + 저장소 등록
          </button>
        </SectionHeader>

        <div className="info-banner">
          <span>ⓘ</span>
          <p>
            이 화면의 연결 상태는 테스트 데이터입니다.
            '상태 변경'은 실제 GitHub 저장소 설치나 연결을
            수행하지 않습니다.
          </p>
        </div>

        {openForm === 'repo' && (
          <div className="panel form-panel">
            <h3>저장소 등록</h3>

            <form onSubmit={submitRepo}>
              <label>
                소속 프로젝트
                <select
                  value={repoForm.projectId}
                  onChange={(event) =>
                    setRepoForm({
                      ...repoForm,
                      projectId: event.target.value,
                    })
                  }
                  required
                >
                  <option value="">
                    프로젝트를 선택하세요.
                  </option>
                  {projects.map((project) => (
                    <option
                      value={project.id}
                      key={project.id}
                    >
                      {project.name}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                저장소 이름
                <input
                  value={repoForm.name}
                  onChange={(event) =>
                    setRepoForm({
                      ...repoForm,
                      name: event.target.value,
                    })
                  }
                  placeholder="예: capstone-web"
                  maxLength={100}
                  required
                />
              </label>

              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-light"
                  onClick={() => setOpenForm('')}
                >
                  취소
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={saving}
                >
                  {saving ? '등록 중...' : '저장소 등록'}
                </button>
              </div>
            </form>
          </div>
        )}

        <div className="stats-grid stats-grid-three">
          <StatCard
            label="전체 저장소"
            value={repos.length}
            icon="▤"
            description="등록된 저장소"
          />
          <StatCard
            label="연결 표시"
            value={summary?.connectedRepositories ?? 0}
            icon="✓"
            description="목업 연결 상태"
          />
          <StatCard
            label="미연결"
            value={summary?.disconnectedRepositories ?? 0}
            icon="!"
            description="목업 미연결 상태"
          />
        </div>

        <div className="panel">
          <div className="panel-header panel-header-wrap">
            <div>
              <h3>저장소 목록</h3>
              <p>
                전체 {repos.length}개 중 {filteredRepos.length}개 표시
              </p>
            </div>

            <div className="filter-controls">
              <input
                className="search-input"
                placeholder="저장소·프로젝트·팀 검색"
                value={repoSearch}
                onChange={(event) =>
                  setRepoSearch(event.target.value)
                }
              />

              <select
                className="filter-select"
                value={repoFilter}
                onChange={(event) =>
                  setRepoFilter(event.target.value)
                }
              >
                <option value="ALL">전체 상태</option>
                <option value="CONNECTED">연결 표시</option>
                <option value="DISCONNECTED">미연결</option>
              </select>
            </div>
          </div>

          <div className="table-scroll">
            <table className="data-table repo-table">
              <thead>
                <tr>
                  <th>저장소</th>
                  <th>프로젝트</th>
                  <th>소속 팀</th>
                  <th>상태</th>
                  <th>최근 동기화</th>
                  <th>관리</th>
                </tr>
              </thead>
              <tbody>
                {filteredRepos.map((repo) => (
                  <tr key={repo.id}>
                    <td>
                      <div className="repo-name-cell">
                        <span className="repo-table-icon">▤</span>
                        <strong>{repo.name}</strong>
                      </div>
                    </td>
                    <td>{repo.projectName || '-'}</td>
                    <td>{repo.teamName || '-'}</td>
                    <td>
                      <StatusBadge status={repo.status} />
                    </td>
                    <td>
                      {repo.lastSyncAt
                        ? new Date(
                            repo.lastSyncAt
                          ).toLocaleString('ko-KR')
                        : '동기화 기록 없음'}
                    </td>
                    <td>
                      <button
                        className="table-action"
                        disabled={saving}
                        onClick={() =>
                          toggleRepoStatus(repo)
                        }
                      >
                        상태 변경
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {filteredRepos.length === 0 && (
            <EmptyState
              title="조건에 맞는 저장소가 없습니다."
              description="검색어나 상태 필터를 변경해 보세요."
            />
          )}
        </div>
      </section>
    )
  }

  function renderActivity() {
    return (
      <section className="page-section">
        <SectionHeader
          eyebrow="GITHUB ACTIVITY"
          title="GitHub 활동 조회"
          description="Commit, Pull Request, Issue 활동을 확인하는 화면입니다."
        />

        <div className="info-banner">
          <span>ⓘ</span>
          <p>
            실제 GitHub 활동 집계는 아직 연결되지 않았습니다.
            아래 내역은 화면 디자인 확인을 위한 예시입니다.
          </p>
        </div>

        <div className="panel">
          <div className="panel-header">
            <div>
              <h3>최근 활동</h3>
              <p>GitHub 활동 데이터 표시 예시</p>
            </div>
            <span className="small-tag">DEMO</span>
          </div>

          <div className="activity-list">
            {DEMO_ACTIVITIES.map((activity) => (
              <div className="activity-item" key={activity.id}>
                <span className="activity-icon">
                  {activity.type === 'Commit'
                    ? '⌘'
                    : activity.type === 'Pull Request'
                    ? '⑂'
                    : '◎'}
                </span>

                <div className="activity-copy">
                  <div>
                    <strong>{activity.title}</strong>
                    <span className="activity-type">
                      {activity.type}
                    </span>
                  </div>
                  <p>{activity.repo}</p>
                </div>

                <span className="activity-date">
                  {activity.detail}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div className="panel upcoming-panel">
          <h3>향후 연동 예정 기능</h3>
          <p>
            GitHub App과 데이터 수집 시스템 연결 후
            저장소별 커밋·PR·이슈 통계 및 기간별 활동
            내역을 실제 데이터로 표시할 예정입니다.
          </p>
        </div>
      </section>
    )
  }

  function renderAdmin() {
    return (
      <section className="page-section">
        <SectionHeader
          eyebrow="ADMIN DASHBOARD"
          title="관리자 현황"
          description="팀, 프로젝트, 저장소의 전체 등록 현황을 확인합니다."
        >
          <button
            className="btn btn-light"
            onClick={refresh}
            disabled={refreshing}
          >
            ↻ 새로고침
          </button>
        </SectionHeader>

        <div className="info-banner">
          <span>ⓘ</span>
          <p>
            이 화면은 관리자 기능의 개발용 미리보기입니다.
            현재 서버의 목업 API에는 관리자 권한 검증이
            없으므로 운영 환경에 공개하면 안 됩니다.
          </p>
        </div>

        <div className="stats-grid">
          <StatCard
            label="전체 팀"
            value={summary?.teams ?? 0}
            icon="♙"
            description="등록 팀 현황"
          />
          <StatCard
            label="전체 프로젝트"
            value={summary?.projects ?? 0}
            icon="▦"
            description="프로젝트 등록 현황"
          />
          <StatCard
            label="전체 저장소"
            value={summary?.repositories ?? 0}
            icon="▤"
            description="저장소 등록 현황"
          />
          <StatCard
            label="미연결 저장소"
            value={summary?.disconnectedRepositories ?? 0}
            icon="!"
            description="목업 상태 기준"
          />
        </div>

        <div className="admin-grid">
          <div className="panel">
            <div className="panel-header">
              <div>
                <h3>저장소 연결 현황</h3>
                <p>등록된 저장소의 목업 상태 비율</p>
              </div>
            </div>

            <div className="connection-summary">
              <div className="connection-number">
                <strong>
                  {repos.length
                    ? Math.round(
                        ((summary?.connectedRepositories || 0) /
                          repos.length) *
                          100
                      )
                    : 0}
                  %
                </strong>
                <span>연결 표시 비율</span>
              </div>

              <div className="progress-track">
                <div
                  className="progress-fill"
                  style={{
                    width: `${
                      repos.length
                        ? ((summary?.connectedRepositories || 0) /
                            repos.length) *
                          100
                        : 0
                    }%`,
                  }}
                />
              </div>

              <div className="connection-legend">
                <span>
                  <i className="legend-on" />
                  연결 표시{' '}
                  {summary?.connectedRepositories ?? 0}개
                </span>
                <span>
                  <i className="legend-off" />
                  미연결{' '}
                  {summary?.disconnectedRepositories ?? 0}개
                </span>
              </div>
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <div>
                <h3>관리 메뉴</h3>
                <p>관리 항목으로 바로 이동하세요.</p>
              </div>
            </div>

            <div className="quick-links">
              <button onClick={() => navigate('teams')}>
                <span className="quick-icon">♙</span>
                <span>
                  <strong>팀·프로젝트 관리</strong>
                  <small>등록 현황 및 새 항목 생성</small>
                </span>
                <b>→</b>
              </button>
              <button onClick={() => navigate('repos')}>
                <span className="quick-icon">▤</span>
                <span>
                  <strong>저장소 상태 확인</strong>
                  <small>전체 저장소 검색 및 필터</small>
                </span>
                <b>→</b>
              </button>
            </div>
          </div>
        </div>
      </section>
    )
  }

  function renderGuide() {
    return (
      <section className="page-section">
        <SectionHeader
          eyebrow="GETTING STARTED"
          title="이용 안내"
          description="SW중심대학 캡스톤 플랫폼의 주요 기능을 안내합니다."
        />

        <div className="guide-grid">
          {[
            {
              number: '01',
              title: '팀 등록',
              description:
                '팀·프로젝트 메뉴에서 팀을 생성하고 기본 정보를 입력합니다.',
            },
            {
              number: '02',
              title: '프로젝트 등록',
              description:
                '등록한 팀을 선택하여 캡스톤 프로젝트를 추가합니다.',
            },
            {
              number: '03',
              title: '저장소 등록',
              description:
                '프로젝트별 GitHub 저장소 이름을 등록합니다. 현재는 목업 등록입니다.',
            },
            {
              number: '04',
              title: '활동 현황 확인',
              description:
                '향후 GitHub App 연동 후 실제 활동 정보를 확인할 수 있습니다.',
            },
          ].map((item) => (
            <div className="guide-card" key={item.number}>
              <span>{item.number}</span>
              <h3>{item.title}</h3>
              <p>{item.description}</p>
            </div>
          ))}
        </div>

        <div className="panel guide-bottom">
          <div>
            <h3>GitHub 연동 안내</h3>
            <p>
              GitHub OAuth Client ID·Secret과 GitHub App 설정은
              준비되는 대로 연결할 예정입니다. 현재 개발용
              기능은 해당 설정 없이 테스트할 수 있습니다.
            </p>
          </div>

          <button
            className="btn btn-primary"
            onClick={installGithubApp}
          >
            GitHub App 설치
          </button>
        </div>
      </section>
    )
  }

  function renderPage() {
    switch (activeMenu) {
      case 'teams':
        return renderTeams()
      case 'repos':
        return renderRepos()
      case 'activity':
        return renderActivity()
      case 'admin':
        return renderAdmin()
      case 'guide':
        return renderGuide()
      default:
        return renderHome()
    }
  }

  if (isInstallComplete) {
    return (
      <div className="result-page">
        <div className="result-card">
          <div className="result-icon">✓</div>
          <h1>GitHub App 설치 결과</h1>
          <p>
            GitHub 설치 절차에서 돌아왔습니다.
            실제 설치 및 권한 검증은 아직 구현되지 않았습니다.
          </p>

          {installationId && (
            <div className="installation-id">
              Installation ID: {installationId}
            </div>
          )}

          <a className="btn btn-primary" href="/">
            홈페이지로 돌아가기
          </a>
        </div>
      </div>
    )
  }

  return (
    <div className="app-shell">
      <header className="site-header">
        <div className="header-inner">
          <button
            className="brand"
            onClick={() => navigate('home')}
            aria-label="SW중심대학 홈으로"
          >
            <img
              src="/sw.png"
              alt="SW중심대학 로고"
              className="brand-logo"
            />
            <span className="brand-divider" />
            <span className="brand-text">
              <strong>SW중심대학</strong>
              <small>CAPSTONE DESIGN PLATFORM</small>
            </span>
          </button>

          <nav
            className={`header-nav ${
              mobileMenuOpen ? 'nav-open' : ''
            }`}
            aria-label="주 메뉴"
          >
            {MENU.map((item) => (
              <button
                key={item.id}
                className={`nav-link ${
                  activeMenu === item.id ? 'active' : ''
                }`}
                onClick={() => navigate(item.id)}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <div className="header-actions">
            {user ? (
              <div className="user-actions">
                {user.avatar_url && (
                  <img
                    className="user-avatar"
                    src={user.avatar_url}
                    alt=""
                  />
                )}
                <span className="user-name">
                  {user.name || user.login}
                </span>
                <button
                  className="btn btn-light btn-sm"
                  onClick={logout}
                >
                  로그아웃
                </button>
              </div>
            ) : (
              <button
                className="btn btn-dark btn-sm"
                onClick={startGithubLogin}
                disabled={authLoading}
              >
                <span className="github-mark">●</span>
                {authLoading
                  ? '확인 중...'
                  : 'GitHub 로그인'}
              </button>
            )}

            <button
              className="mobile-menu-button"
              aria-label="메뉴 열기"
              aria-expanded={mobileMenuOpen}
              onClick={() =>
                setMobileMenuOpen(!mobileMenuOpen)
              }
            >
              ☰
            </button>
          </div>
        </div>
      </header>

      <div className="app-main">
        {activeMenu !== 'home' && (
          <div className="breadcrumb">
            <button onClick={() => navigate('home')}>홈</button>
            <span>/</span>
            <strong>{currentPage.label}</strong>
          </div>
        )}

        {authError && (
          <div className="alert alert-error">
            GitHub 로그인 처리 중 문제가 발생했습니다.
            오류 코드: {authError}
          </div>
        )}

        {error && (
          <div className="alert alert-error" role="alert">
            <span>{error}</span>
            <button onClick={() => setError('')}>닫기</button>
          </div>
        )}

        {notice && (
          <div className="alert alert-success" role="status">
            <span>{notice}</span>
            <button onClick={() => setNotice('')}>닫기</button>
          </div>
        )}

        {loading ? (
          <div className="loading-screen">
            <div className="loading-spinner" />
            <strong>데이터를 불러오는 중입니다.</strong>
            <p>SW중심대학 API 서버에 연결하고 있습니다.</p>
          </div>
        ) : (
          renderPage()
        )}
      </div>

      <footer className="site-footer">
        <div className="footer-inner">
          <div className="footer-brand">
            <img src="/sw.png" alt="SW중심대학 로고" />
            <div>
              <strong>SW중심대학</strong>
              <p>캡스톤 디자인 프로젝트 관리 플랫폼</p>
            </div>
          </div>

          <div className="footer-meta">
            <span>개발용 목업 · API 연동 버전</span>
            <span>© 2026 SW중심대학</span>
          </div>
        </div>
      </footer>
    </div>
  )
}
