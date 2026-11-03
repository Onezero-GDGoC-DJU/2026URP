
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

// =============================
// 환경변수 검증
// =============================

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
  console.error('운영 환경에서는 HTTPS가 필요합니다.')
  process.exit(1)
}

// =============================
// Express 기본 설정
// =============================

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

// 개발용 세션 저장소
// 운영 환경에서는 Redis 등의 저장소로 교체 필요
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

// =============================
// 세션 관련 공통 함수
// =============================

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

function createRandomState() {
  return crypto.randomBytes(32).toString('hex')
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

  if (left.length !== right.length) {
    return false
  }

  return crypto.timingSafeEqual(left, right)
}

async function fetchWithTimeout(url, options = {}) {
  const controller = new AbortController()

  const timeout = setTimeout(() => {
    controller.abort()
  }, 10000)

  try {
    return await fetch(url, {
      ...options,
      signal: controller.signal,
    })
  } finally {
    clearTimeout(timeout)
  }
}

// =============================
// 서버 상태 확인
// =============================

app.get('/health', (req, res) => {
  res.json({
    status: 'ok',
    service: 'sw-university-api',
  })
})

// =============================
// GitHub OAuth 로그인 시작
// =============================

app.get('/auth/github', async (req, res) => {
  if (!githubConfigured()) {
    return res.status(503).json({
      error: 'OAUTH_NOT_CONFIGURED',
      message: 'GitHub OAuth 설정이 필요합니다.',
    })
  }

  try {
    const state = createRandomState()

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

    return res.redirect(302, url.toString())
  } catch (error) {
    console.error('OAuth 시작 오류:', error.message)

    return res.status(500).json({
      error: 'OAUTH_START_FAILED',
      message: '로그인을 시작하지 못했습니다.',
    })
  }
})

// =============================
// GitHub OAuth Callback
// =============================

app.get('/auth/github/callback', async (req, res) => {
  const { code, state, error } = req.query

  if (error) {
    delete req.session.oauthState
    delete req.session.oauthCreatedAt

    try {
      await saveSession(req)
    } catch (saveError) {
      console.error('OAuth 취소 처리 오류:', saveError)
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

    // GitHub 인증 코드를 Access Token으로 교환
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

    // GitHub 사용자 정보 조회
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
      throw new Error('GitHub 사용자 정보 오류')
    }

    await regenerateSession(req)

    // 액세스 토큰을 브라우저 세션에 저장하지 않음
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
      'OAuth 콜백 오류:',
      callbackError.message
    )

    return redirectToFrontend(res, 'oauth_callback_failed')
  }
})

// =============================
// 로그인 사용자 조회
// =============================

app.get('/api/me', (req, res) => {
  if (!req.session.user) {
    return res.status(401).json({
      error: 'UNAUTHORIZED',
      message: '로그인이 필요합니다.',
    })
  }

  return res.json(req.session.user)
})

// =============================
// 로그아웃
// =============================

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

    return res.json({
      message: '로그아웃되었습니다.',
    })
  } catch (logoutError) {
    console.error('로그아웃 오류:', logoutError.message)

    return res.status(500).json({
      error: 'LOGOUT_FAILED',
      message: '로그아웃에 실패했습니다.',
    })
  }
})

// ==================================================
// 개발 전용 목업 API
//
// OAuth / DB 연동 전에 API 형태를 테스트하기 위한 코드
// 운영 환경에서는 이 API 전체가 비활성화됩니다.
// 개발 서버도 127.0.0.1에서만 실행합니다.
// ==================================================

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

  function validText(value, maxLength = 100) {
    return (
      typeof value === 'string' &&
      value.trim().length > 0 &&
      value.trim().length <= maxLength
    )
  }

  function validDescription(value) {
    return (
      value === undefined ||
      (
        typeof value === 'string' &&
        value.length <= 500
      )
    )
  }

  function validId(value) {
    const id = Number(value)

    return Number.isSafeInteger(id) && id > 0
      ? id
      : null
  }

  function invalidRequest(res, message) {
    return res.status(400).json({
      error: 'BAD_REQUEST',
      message,
    })
  }

  function findProject(id) {
    return projects.find((item) => item.id === id)
  }

  function findTeam(id) {
    return teams.find((item) => item.id === id)
  }

  function decorateRepo(repo) {
    const project = findProject(repo.projectId)
    const team = project ? findTeam(project.teamId) : null

    return {
      ...repo,
      projectName: project?.name || null,
      teamId: team?.id || null,
      teamName: team?.name || null,
    }
  }

  // -----------------------------
  // 팀 API
  // -----------------------------

  app.get('/api/teams', (req, res) => {
    res.json({
      mock: true,
      items: teams,
      total: teams.length,
    })
  })

  app.get('/api/teams/:id', (req, res) => {
    const id = validId(req.params.id)
    const team = teams.find((item) => item.id === id)

    if (!team) {
      return res.status(404).json({
        error: 'TEAM_NOT_FOUND',
        message: '팀을 찾을 수 없습니다.',
      })
    }

    res.json({
      mock: true,
      item: team,
    })
  })

  app.post('/api/teams', (req, res) => {
    const { name, description = '' } = req.body || {}

    if (!validText(name) || !validDescription(description)) {
      return invalidRequest(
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

  // -----------------------------
  // 프로젝트 API
  // -----------------------------

  app.get('/api/projects', (req, res) => {
    const teamId = req.query.teamId
      ? validId(req.query.teamId)
      : null

    if (req.query.teamId && !teamId) {
      return invalidRequest(res, 'teamId가 올바르지 않습니다.')
    }

    const result = teamId
      ? projects.filter((item) => item.teamId === teamId)
      : projects

    res.json({
      mock: true,
      items: result,
      total: result.length,
    })
  })

  app.get('/api/projects/:id', (req, res) => {
    const id = validId(req.params.id)
    const project = findProject(id)

    if (!project) {
      return res.status(404).json({
        error: 'PROJECT_NOT_FOUND',
        message: '프로젝트를 찾을 수 없습니다.',
      })
    }

    res.json({
      mock: true,
      item: project,
    })
  })

  app.post('/api/projects', (req, res) => {
    const {
      teamId,
      name,
      description = '',
    } = req.body || {}

    const parsedTeamId = validId(teamId)

    if (!parsedTeamId || !findTeam(parsedTeamId)) {
      return invalidRequest(
        res,
        '존재하는 팀의 teamId를 입력하세요.'
      )
    }

    if (!validText(name) || !validDescription(description)) {
      return invalidRequest(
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

  // -----------------------------
  // 저장소 API
  // -----------------------------

  app.get('/api/repos', (req, res) => {
    const projectId = req.query.projectId
      ? validId(req.query.projectId)
      : null

    if (req.query.projectId && !projectId) {
      return invalidRequest(res, 'projectId가 올바르지 않습니다.')
    }

    const result = projectId
      ? repos.filter((repo) => repo.projectId === projectId)
      : repos

    res.json({
      mock: true,
      items: result.map(decorateRepo),
      total: result.length,
    })
  })

  app.get('/api/repos/:id', (req, res) => {
    const id = validId(req.params.id)
    const repo = repos.find((item) => item.id === id)

    if (!repo) {
      return res.status(404).json({
        error: 'REPO_NOT_FOUND',
        message: '저장소를 찾을 수 없습니다.',
      })
    }

    res.json({
      mock: true,
      item: decorateRepo(repo),
    })
  })

  app.post('/api/repos', (req, res) => {
    const { projectId, name } = req.body || {}
    const parsedProjectId = validId(projectId)

    if (!parsedProjectId || !findProject(parsedProjectId)) {
      return invalidRequest(
        res,
        '존재하는 프로젝트의 projectId를 입력하세요.'
      )
    }

    if (!validText(name)) {
      return invalidRequest(
        res,
        '저장소 이름은 1~100자로 입력하세요.'
      )
    }

    const normalizedName = name.trim()

    if (
      repos.some(
        (repo) =>
          repo.projectId === parsedProjectId &&
          repo.name.toLowerCase() === normalizedName.toLowerCase()
      )
    ) {
      return res.status(409).json({
        error: 'REPO_ALREADY_EXISTS',
        message: '이미 등록된 목업 저장소입니다.',
      })
    }

    const repo = {
      id: nextRepoId++,
      projectId: parsedProjectId,
      name: normalizedName,
      // GitHub에서 실제 연결한 것은 아님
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

  // 개발용 상태 표시 수정
  // 실제 GitHub App 설치/해제를 수행하지 않습니다.
  app.patch('/api/repos/:id', (req, res) => {
    const id = validId(req.params.id)
    const repo = repos.find((item) => item.id === id)

    if (!repo) {
      return res.status(404).json({
        error: 'REPO_NOT_FOUND',
        message: '저장소를 찾을 수 없습니다.',
      })
    }

    const { status } = req.body || {}

    if (!['CONNECTED', 'DISCONNECTED'].includes(status)) {
      return invalidRequest(
        res,
        'status는 CONNECTED 또는 DISCONNECTED여야 합니다.'
      )
    }

    repo.status = status

    res.json({
      mock: true,
      message: '목업 저장소 상태가 변경되었습니다.',
      item: decorateRepo(repo),
    })
  })

  // -----------------------------
  // 관리자용 API 목업
  // 실제 운영 관리자 권한이 아님
  // -----------------------------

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

// =============================
// 존재하지 않는 API
// =============================

app.use((req, res) => {
  res.status(404).json({
    error: 'NOT_FOUND',
    message: '존재하지 않는 API입니다.',
  })
})

// =============================
// 에러 처리
// =============================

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

// =============================
// 서버 실행
// =============================

// 개발 서버는 다른 컴퓨터에서 접근하지 못하도록
// 로컬 주소에만 연결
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
  console.log('')
})
