
import express from 'express'
import session from 'express-session'
import cors from 'cors'
import dotenv from 'dotenv'
import crypto from 'node:crypto'

dotenv.config()

const app = express()

const PORT = Number(process.env.PORT || 4000)
const NODE_ENV = process.env.NODE_ENV || 'development'
const IS_PRODUCTION = NODE_ENV === 'production'

const FRONTEND_URL = (
  process.env.FRONTEND_URL || 'http://localhost:5173'
).replace(/\/+$/, '')

const BACKEND_URL = (
  process.env.BACKEND_URL || 'http://localhost:4000'
).replace(/\/+$/, '')

const GITHUB_CLIENT_ID = process.env.GITHUB_CLIENT_ID || ''
const GITHUB_CLIENT_SECRET = process.env.GITHUB_CLIENT_SECRET || ''
const SESSION_SECRET = process.env.SESSION_SECRET || ''

const OAUTH_CALLBACK_URL =
  `${BACKEND_URL}/auth/github/callback`

// ====================================
// 환경변수 확인
// ====================================

if (SESSION_SECRET.length < 32) {
  console.error(
    'SESSION_SECRET은 32자 이상의 무작위 값이어야 합니다.'
  )
  process.exit(1)
}

if (
  IS_PRODUCTION &&
  (!FRONTEND_URL.startsWith('https://') ||
    !BACKEND_URL.startsWith('https://'))
) {
  console.error('운영 환경에서는 HTTPS 주소가 필요합니다.')
  process.exit(1)
}

// ====================================
// Express 설정
// ====================================

app.disable('x-powered-by')

app.use(
  cors({
    origin: FRONTEND_URL,
    credentials: true,
  })
)

app.use(express.json({ limit: '100kb' }))

if (IS_PRODUCTION) {
  const trustProxy = Number(process.env.TRUST_PROXY || 0)

  if (trustProxy > 0) {
    app.set('trust proxy', trustProxy)
  }
}

app.use(
  session({
    name: 'swuniv.sid',
    secret: SESSION_SECRET,
    resave: false,
    saveUninitialized: false,
    cookie: {
      httpOnly: true,
      secure: IS_PRODUCTION,
      sameSite: 'lax',
      maxAge: 1000 * 60 * 60 * 8,
    },
  })
)

// ====================================
// 세션 함수
// ====================================

function saveSession(req) {
  return new Promise((resolve, reject) => {
    req.session.save((error) => {
      if (error) reject(error)
      else resolve()
    })
  })
}

function regenerateSession(req) {
  return new Promise((resolve, reject) => {
    req.session.regenerate((error) => {
      if (error) reject(error)
      else resolve()
    })
  })
}

function destroySession(req) {
  return new Promise((resolve, reject) => {
    req.session.destroy((error) => {
      if (error) reject(error)
      else resolve()
    })
  })
}

function redirectToFrontend(res, errorCode = '') {
  const url = new URL(FRONTEND_URL)

  if (errorCode) {
    url.searchParams.set('auth_error', errorCode)
  }

  res.redirect(302, url.toString())
}

function githubConfigured() {
  return Boolean(GITHUB_CLIENT_ID && GITHUB_CLIENT_SECRET)
}

function safeStateEquals(expected, actual) {
  if (
    typeof expected !== 'string' ||
    typeof actual !== 'string'
  ) {
    return false
  }

  const left = Buffer.from(expected, 'utf8')
  const right = Buffer.from(actual, 'utf8')

  return (
    left.length === right.length &&
    crypto.timingSafeEqual(left, right)
  )
}

async function fetchWithTimeout(url, options = {}) {
  const controller = new AbortController()

  const timer = setTimeout(() => {
    controller.abort()
  }, 10000)

  try {
    return await fetch(url, {
      ...options,
      signal: controller.signal,
    })
  } finally {
    clearTimeout(timer)
  }
}

// ====================================
// 상태 확인
// ====================================

app.get('/health', (req, res) => {
  res.json({
    status: 'ok',
    service: 'sw-university-api',
  })
})

// ====================================
// GitHub OAuth 로그인 시작
// ====================================

app.get('/auth/github', async (req, res) => {
  if (!githubConfigured()) {
    return res.status(503).json({
      error: 'OAUTH_NOT_CONFIGURED',
      message: 'GitHub OAuth 설정이 필요합니다.',
    })
  }

  try {
    const state = crypto.randomBytes(32).toString('hex')

    req.session.oauthState = state
    req.session.oauthCreatedAt = Date.now()

    await saveSession(req)

    const url = new URL(
      'https://github.com/login/oauth/authorize'
    )

    url.searchParams.set('client_id', GITHUB_CLIENT_ID)
    url.searchParams.set('redirect_uri', OAUTH_CALLBACK_URL)
    url.searchParams.set('state', state)
    url.searchParams.set('scope', 'read:user')

    res.redirect(302, url.toString())
  } catch (error) {
    console.error('OAuth 시작 오류:', error)

    res.status(500).json({
      error: 'OAUTH_START_FAILED',
      message: '로그인을 시작하지 못했습니다.',
    })
  }
})

// ====================================
// GitHub OAuth 콜백
// ====================================

app.get('/auth/github/callback', async (req, res) => {
  const { code, state, error } = req.query

  if (error) {
    delete req.session.oauthState
    delete req.session.oauthCreatedAt

    try {
      await saveSession(req)
    } catch (saveError) {
      console.error('OAuth 취소 세션 오류:', saveError)
    }

    return redirectToFrontend(res, 'oauth_denied')
  }

  const expectedState = req.session.oauthState
  const createdAt = req.session.oauthCreatedAt

  delete req.session.oauthState
  delete req.session.oauthCreatedAt

  const validState =
    safeStateEquals(expectedState, state) &&
    typeof createdAt === 'number' &&
    Date.now() - createdAt >= 0 &&
    Date.now() - createdAt < 10 * 60 * 1000

  if (
    !validState ||
    typeof code !== 'string' ||
    code.length === 0
  ) {
    try {
      await saveSession(req)
    } catch {
      return redirectToFrontend(res, 'session_error')
    }

    return redirectToFrontend(res, 'invalid_oauth_state')
  }

  if (!githubConfigured()) {
    return redirectToFrontend(res, 'oauth_not_configured')
  }

  try {
    await saveSession(req)

    const tokenResponse = await fetchWithTimeout(
      'https://github.com/login/oauth/access_token',
      {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          client_id: GITHUB_CLIENT_ID,
          client_secret: GITHUB_CLIENT_SECRET,
          code,
          redirect_uri: OAUTH_CALLBACK_URL,
        }),
      }
    )

    if (!tokenResponse.ok) {
      throw new Error(
        `GitHub token HTTP ${tokenResponse.status}`
      )
    }

    const tokenData = await tokenResponse.json()

    if (
      tokenData.error ||
      typeof tokenData.access_token !== 'string'
    ) {
      throw new Error('GitHub 토큰 발급 실패')
    }

    const userResponse = await fetchWithTimeout(
      'https://api.github.com/user',
      {
        headers: {
          Accept: 'application/vnd.github+json',
          Authorization: `Bearer ${tokenData.access_token}`,
          'User-Agent': 'sw-university-capstone',
        },
      }
    )

    if (!userResponse.ok) {
      throw new Error(
        `GitHub user HTTP ${userResponse.status}`
      )
    }

    const githubUser = await userResponse.json()

    if (
      !Number.isSafeInteger(githubUser.id) ||
      typeof githubUser.login !== 'string'
    ) {
      throw new Error('GitHub 사용자 정보 형식 오류')
    }

    await regenerateSession(req)

    req.session.user = {
      id: githubUser.id,
      login: githubUser.login,
      name: githubUser.name || githubUser.login,
      avatar_url: githubUser.avatar_url || null,
    }

    await saveSession(req)

    return redirectToFrontend(res)
  } catch (callbackError) {
    console.error(
      'GitHub OAuth 콜백 오류:',
      callbackError.message
    )

    return redirectToFrontend(
      res,
      'oauth_callback_failed'
    )
  }
})

// ====================================
// 로그인 사용자 확인
// ====================================

app.get('/api/me', (req, res) => {
  if (!req.session.user) {
    return res.status(401).json({
      error: 'UNAUTHORIZED',
      message: '로그인이 필요합니다.',
    })
  }

  res.json(req.session.user)
})

// ====================================
// 로그아웃
// ====================================

app.post('/auth/logout', async (req, res) => {
  const origin = req.get('origin')
  const referer = req.get('referer')

  let originAllowed = false

  try {
    if (origin) {
      originAllowed = origin === FRONTEND_URL
    } else if (referer) {
      originAllowed =
        new URL(referer).origin === FRONTEND_URL
    }
  } catch {
    originAllowed = false
  }

  if (!originAllowed) {
    return res.status(403).json({
      error: 'FORBIDDEN_ORIGIN',
      message: '허용되지 않은 요청 출처입니다.',
    })
  }

  try {
    await destroySession(req)

    res.clearCookie('swuniv.sid', {
      httpOnly: true,
      secure: IS_PRODUCTION,
      sameSite: 'lax',
      path: '/',
    })

    res.json({
      message: '로그아웃되었습니다.',
    })
  } catch (error) {
    console.error('로그아웃 오류:', error)

    res.status(500).json({
      error: 'LOGOUT_FAILED',
      message: '로그아웃에 실패했습니다.',
    })
  }
})

// ====================================
// 개발 전용 목업 API
//
// 운영 환경에서는 비활성화
// 실제 DB 및 관리자 인증은 추후 연결
// ====================================

if (!IS_PRODUCTION) {
  let teams = [
    {
      id: 1,
      name: '캡스톤 A팀',
      description: '웹 서비스 개발팀',
    },
    {
      id: 2,
      name: '캡스톤 B팀',
      description: 'AI 서비스 개발팀',
    },
    {
      id: 3,
      name: '캡스톤 C팀',
      description: '모바일 앱 개발팀',
    },
  ]

  let projects = [
    {
      id: 1,
      teamId: 1,
      name: '헬스케어 플랫폼',
      description: '건강 관리 웹 서비스',
    },
    {
      id: 2,
      teamId: 2,
      name: 'AI 학습 도우미',
      description: 'AI 기반 학습 지원 서비스',
    },
    {
      id: 3,
      teamId: 3,
      name: '캠퍼스 모바일 앱',
      description: '교내 정보 제공 앱',
    },
  ]

  let repos = [
    {
      id: 1,
      projectId: 1,
      name: 'health-frontend',
      status: 'CONNECTED',
      lastSyncAt: null,
    },
    {
      id: 2,
      projectId: 1,
      name: 'health-backend',
      status: 'CONNECTED',
      lastSyncAt: null,
    },
    {
      id: 3,
      projectId: 2,
      name: 'ai-learning',
      status: 'CONNECTED',
      lastSyncAt: null,
    },
    {
      id: 4,
      projectId: 3,
      name: 'campus-mobile',
      status: 'DISCONNECTED',
      lastSyncAt: null,
    },
  ]

  let nextTeamId = 4
  let nextProjectId = 4
  let nextRepoId = 5

  // ------------------------------
  // 공통 함수
  // ------------------------------

  function parseId(value) {
    const id = Number(value)

    return Number.isSafeInteger(id) && id > 0
      ? id
      : null
  }

  function validName(value) {
    return (
      typeof value === 'string' &&
      value.trim().length > 0 &&
      value.trim().length <= 100
    )
  }

  function validDescription(value) {
    return (
      typeof value === 'string' &&
      value.length <= 500
    )
  }

  function badRequest(res, message) {
    return res.status(400).json({
      error: 'BAD_REQUEST',
      message,
    })
  }

  function notFound(res, resource) {
    return res.status(404).json({
      error: `${resource}_NOT_FOUND`,
      message: '요청한 항목을 찾을 수 없습니다.',
    })
  }

  function conflict(res, message) {
    return res.status(409).json({
      error: 'CONFLICT',
      message,
    })
  }

  function getTeam(id) {
    return teams.find((item) => item.id === id)
  }

  function getProject(id) {
    return projects.find((item) => item.id === id)
  }

  function getRepo(id) {
    return repos.find((item) => item.id === id)
  }

  function decorateRepo(repo) {
    const project = getProject(repo.projectId)
    const team = project
      ? getTeam(project.teamId)
      : null

    return {
      ...repo,
      projectName: project?.name || null,
      teamId: team?.id || null,
      teamName: team?.name || null,
    }
  }

  // ------------------------------
  // 팀 조회
  // ------------------------------

  app.get('/api/teams', (req, res) => {
    res.json({
      mock: true,
      items: teams,
      total: teams.length,
    })
  })

  app.get('/api/teams/:id', (req, res) => {
    const team = getTeam(parseId(req.params.id))

    if (!team) {
      return notFound(res, 'TEAM')
    }

    res.json({
      mock: true,
      item: team,
    })
  })

  // ------------------------------
  // 팀 생성
  // ------------------------------

  app.post('/api/teams', (req, res) => {
    const { name, description = '' } = req.body || {}

    if (
      !validName(name) ||
      !validDescription(description)
    ) {
      return badRequest(
        res,
        '팀 이름은 1~100자, 설명은 500자 이하로 입력하세요.'
      )
    }

    const team = {
      id: nextTeamId++,
      name: name.trim(),
      description: description.trim(),
    }

    teams.push(team)

    res.status(201).json({
      mock: true,
      message: '목업 팀이 생성되었습니다.',
      item: team,
    })
  })

  // ------------------------------
  // 팀 수정 [신규]
  // ------------------------------

  app.patch('/api/teams/:id', (req, res) => {
    const team = getTeam(parseId(req.params.id))

    if (!team) {
      return notFound(res, 'TEAM')
    }

    const { name, description } = req.body || {}

    if (name === undefined && description === undefined) {
      return badRequest(
        res,
        '수정할 항목을 입력하세요.'
      )
    }

    if (name !== undefined && !validName(name)) {
      return badRequest(
        res,
        '팀 이름은 1~100자로 입력하세요.'
      )
    }

    if (
      description !== undefined &&
      !validDescription(description)
    ) {
      return badRequest(
        res,
        '설명은 500자 이하로 입력하세요.'
      )
    }

    if (name !== undefined) {
      team.name = name.trim()
    }

    if (description !== undefined) {
      team.description = description.trim()
    }

    res.json({
      mock: true,
      message: '목업 팀 정보가 수정되었습니다.',
      item: team,
    })
  })

  // ------------------------------
  // 팀 삭제 [신규]
  // 프로젝트가 있으면 삭제 금지
  // ------------------------------

  app.delete('/api/teams/:id', (req, res) => {
    const id = parseId(req.params.id)
    const team = getTeam(id)

    if (!team) {
      return notFound(res, 'TEAM')
    }

    const hasProjects = projects.some(
      (project) => project.teamId === id
    )

    if (hasProjects) {
      return conflict(
        res,
        '등록된 프로젝트가 있는 팀은 삭제할 수 없습니다. 프로젝트를 먼저 정리하세요.'
      )
    }

    teams = teams.filter((item) => item.id !== id)

    res.json({
      mock: true,
      message: '목업 팀이 삭제되었습니다.',
      deletedId: id,
    })
  })

  // ------------------------------
  // 프로젝트 조회
  // ------------------------------

  app.get('/api/projects', (req, res) => {
    const hasFilter = req.query.teamId !== undefined
    const teamId = hasFilter
      ? parseId(req.query.teamId)
      : null

    if (hasFilter && !teamId) {
      return badRequest(
        res,
        'teamId가 올바르지 않습니다.'
      )
    }

    const items = hasFilter
      ? projects.filter(
          (project) => project.teamId === teamId
        )
      : projects

    res.json({
      mock: true,
      items,
      total: items.length,
    })
  })

  app.get('/api/projects/:id', (req, res) => {
    const project = getProject(parseId(req.params.id))

    if (!project) {
      return notFound(res, 'PROJECT')
    }

    res.json({
      mock: true,
      item: project,
    })
  })

  // ------------------------------
  // 프로젝트 생성
  // ------------------------------

  app.post('/api/projects', (req, res) => {
    const {
      teamId,
      name,
      description = '',
    } = req.body || {}

    const parsedTeamId = parseId(teamId)

    if (!parsedTeamId || !getTeam(parsedTeamId)) {
      return badRequest(
        res,
        '존재하는 팀의 teamId를 입력하세요.'
      )
    }

    if (
      !validName(name) ||
      !validDescription(description)
    ) {
      return badRequest(
        res,
        '프로젝트 이름은 1~100자, 설명은 500자 이하로 입력하세요.'
      )
    }

    const project = {
      id: nextProjectId++,
      teamId: parsedTeamId,
      name: name.trim(),
      description: description.trim(),
    }

    projects.push(project)

    res.status(201).json({
      mock: true,
      message: '목업 프로젝트가 등록되었습니다.',
      item: project,
    })
  })

  // ------------------------------
  // 프로젝트 수정 [신규]
  // ------------------------------

  app.patch('/api/projects/:id', (req, res) => {
    const project = getProject(parseId(req.params.id))

    if (!project) {
      return notFound(res, 'PROJECT')
    }

    const {
      teamId,
      name,
      description,
    } = req.body || {}

    if (
      teamId === undefined &&
      name === undefined &&
      description === undefined
    ) {
      return badRequest(
        res,
        '수정할 항목을 입력하세요.'
      )
    }

    let parsedTeamId

    if (teamId !== undefined) {
      parsedTeamId = parseId(teamId)

      if (!parsedTeamId || !getTeam(parsedTeamId)) {
        return badRequest(
          res,
          '존재하는 팀의 teamId를 입력하세요.'
        )
      }
    }

    if (name !== undefined && !validName(name)) {
      return badRequest(
        res,
        '프로젝트 이름은 1~100자로 입력하세요.'
      )
    }

    if (
      description !== undefined &&
      !validDescription(description)
    ) {
      return badRequest(
        res,
        '설명은 500자 이하로 입력하세요.'
      )
    }

    if (parsedTeamId !== undefined) {
      project.teamId = parsedTeamId
    }

    if (name !== undefined) {
      project.name = name.trim()
    }

    if (description !== undefined) {
      project.description = description.trim()
    }

    res.json({
      mock: true,
      message: '목업 프로젝트 정보가 수정되었습니다.',
      item: project,
    })
  })

  // ------------------------------
  // 프로젝트 삭제 [신규]
  // 저장소가 있으면 삭제 금지
  // ------------------------------

  app.delete('/api/projects/:id', (req, res) => {
    const id = parseId(req.params.id)
    const project = getProject(id)

    if (!project) {
      return notFound(res, 'PROJECT')
    }

    const hasRepos = repos.some(
      (repo) => repo.projectId === id
    )

    if (hasRepos) {
      return conflict(
        res,
        '등록된 저장소가 있는 프로젝트는 삭제할 수 없습니다. 저장소를 먼저 정리하세요.'
      )
    }

    projects = projects.filter(
      (item) => item.id !== id
    )

    res.json({
      mock: true,
      message: '목업 프로젝트가 삭제되었습니다.',
      deletedId: id,
    })
  })

  // ------------------------------
  // 저장소 조회
  // ------------------------------

  app.get('/api/repos', (req, res) => {
    const hasFilter =
      req.query.projectId !== undefined

    const projectId = hasFilter
      ? parseId(req.query.projectId)
      : null

    if (hasFilter && !projectId) {
      return badRequest(
        res,
        'projectId가 올바르지 않습니다.'
      )
    }

    const items = hasFilter
      ? repos.filter(
          (repo) => repo.projectId === projectId
        )
      : repos

    res.json({
      mock: true,
      items: items.map(decorateRepo),
      total: items.length,
    })
  })

  app.get('/api/repos/:id', (req, res) => {
    const repo = getRepo(parseId(req.params.id))

    if (!repo) {
      return notFound(res, 'REPO')
    }

    res.json({
      mock: true,
      item: decorateRepo(repo),
    })
  })

  // ------------------------------
  // 저장소 생성
  // ------------------------------

  app.post('/api/repos', (req, res) => {
    const { projectId, name } = req.body || {}
    const parsedProjectId = parseId(projectId)

    if (
      !parsedProjectId ||
      !getProject(parsedProjectId)
    ) {
      return badRequest(
        res,
        '존재하는 프로젝트의 projectId를 입력하세요.'
      )
    }

    if (!validName(name)) {
      return badRequest(
        res,
        '저장소 이름은 1~100자로 입력하세요.'
      )
    }

    const duplicate = repos.some(
      (repo) =>
        repo.projectId === parsedProjectId &&
        repo.name.toLowerCase() ===
          name.trim().toLowerCase()
    )

    if (duplicate) {
      return conflict(
        res,
        '이미 등록된 목업 저장소입니다.'
      )
    }

    const repo = {
      id: nextRepoId++,
      projectId: parsedProjectId,
      name: name.trim(),
      status: 'DISCONNECTED',
      lastSyncAt: null,
    }

    repos.push(repo)

    res.status(201).json({
      mock: true,
      message: '목업 저장소가 등록되었습니다.',
      item: decorateRepo(repo),
    })
  })

  // ------------------------------
  // 저장소 수정 [기능 확장]
  // 이름/소속 프로젝트/목업 상태
  // ------------------------------

  app.patch('/api/repos/:id', (req, res) => {
    const repo = getRepo(parseId(req.params.id))

    if (!repo) {
      return notFound(res, 'REPO')
    }

    const {
      name,
      projectId,
      status,
    } = req.body || {}

    if (
      name === undefined &&
      projectId === undefined &&
      status === undefined
    ) {
      return badRequest(
        res,
        '수정할 항목을 입력하세요.'
      )
    }

    let parsedProjectId = repo.projectId

    if (projectId !== undefined) {
      parsedProjectId = parseId(projectId)

      if (
        !parsedProjectId ||
        !getProject(parsedProjectId)
      ) {
        return badRequest(
          res,
          '존재하는 프로젝트의 projectId를 입력하세요.'
        )
      }
    }

    if (name !== undefined && !validName(name)) {
      return badRequest(
        res,
        '저장소 이름은 1~100자로 입력하세요.'
      )
    }

    if (
      status !== undefined &&
      !['CONNECTED', 'DISCONNECTED'].includes(status)
    ) {
      return badRequest(
        res,
        'status는 CONNECTED 또는 DISCONNECTED여야 합니다.'
      )
    }

    const nextName =
      name !== undefined ? name.trim() : repo.name

    const duplicate = repos.some(
      (item) =>
        item.id !== repo.id &&
        item.projectId === parsedProjectId &&
        item.name.toLowerCase() ===
          nextName.toLowerCase()
    )

    if (duplicate) {
      return conflict(
        res,
        '같은 프로젝트에 동일한 저장소 이름이 있습니다.'
      )
    }

    repo.projectId = parsedProjectId
    repo.name = nextName

    if (status !== undefined) {
      repo.status = status
    }

    res.json({
      mock: true,
      message: '목업 저장소 정보가 수정되었습니다.',
      item: decorateRepo(repo),
    })
  })

  // ------------------------------
  // 저장소 삭제 [신규]
  // ------------------------------

  app.delete('/api/repos/:id', (req, res) => {
    const id = parseId(req.params.id)
    const repo = getRepo(id)

    if (!repo) {
      return notFound(res, 'REPO')
    }

    repos = repos.filter(
      (item) => item.id !== id
    )

    res.json({
      mock: true,
      message: '목업 저장소가 삭제되었습니다.',
      deletedId: id,
    })
  })

  // ------------------------------
  // 개발용 관리자 통계
  // ------------------------------

  app.get('/api/admin/summary', (req, res) => {
    res.json({
      mock: true,
      message: '개발용 관리자 통계입니다.',
      teams: teams.length,
      projects: projects.length,
      repositories: repos.length,
      connectedRepositories: repos.filter(
        (repo) => repo.status === 'CONNECTED'
      ).length,
      disconnectedRepositories: repos.filter(
        (repo) => repo.status === 'DISCONNECTED'
      ).length,
    })
  })
}

// ====================================
// 404 처리
// ====================================

app.use((req, res) => {
  res.status(404).json({
    error: 'NOT_FOUND',
    message: '존재하지 않는 API입니다.',
  })
})

// ====================================
// 오류 처리
// ====================================

app.use((error, req, res, next) => {
  if (error instanceof SyntaxError && 'body' in error) {
    return res.status(400).json({
      error: 'INVALID_JSON',
      message: '요청 JSON 형식이 올바르지 않습니다.',
    })
  }

  console.error('API 오류:', error.message)

  res.status(500).json({
    error: 'INTERNAL_SERVER_ERROR',
    message: '서버 오류가 발생했습니다.',
  })
})

// ====================================
// 서버 시작
// ====================================

const HOST = IS_PRODUCTION
  ? '0.0.0.0'
  : '127.0.0.1'

app.listen(PORT, HOST, () => {
  console.log('')
  console.log('SW중심대학 API 서버 시작')
  console.log(`API 주소: http://localhost:${PORT}`)
  console.log(`프런트 주소: ${FRONTEND_URL}`)
  console.log(
    `GitHub OAuth: ${
      githubConfigured() ? '설정됨' : '설정 필요'
    }`
  )
  console.log(
    `개발용 목업 API: ${
      IS_PRODUCTION ? '비활성화' : '활성화'
    }`
  )
  console.log('수정·삭제 API 코드 준비 완료')
  console.log('')
})
