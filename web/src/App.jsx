
import { Fragment, useEffect, useId, useRef, useState } from 'react'
import QRCode from 'qrcode'
import {
  API_BASE,
  INSTALL_URL,
  api,
  safeLink,
  safeBanner,
} from './api'
import './App.css'

// 설치 가이드는 App 소개 페이지(Install 버튼)부터 안내한다
const APP_PAGE_URL = INSTALL_URL.replace(/\/installations\/new$/, '')

const DEFAULT_BANNER = {
  id: 'install-guide',
  title: 'GitHub App 설치 가이드',
  body: '프로젝트 저장소를 연결하고 활동을 확인하세요.',
  image: '',
  link_url: '/guide/install',
}

const BANNER_FILES = Object.keys(
  import.meta.glob(
    '/public/banners/*.{png,jpg,jpeg,webp,svg}'
  )
).map((name) => name.replace('/public', ''))

const GUIDE_STEPS = [
  {
    title: 'GitHub App 페이지에서 Install 누르기',
    description:
      '아래 "GitHub App 설치하러 가기" 버튼을 누르면 GitHub의 student-github-dashboard 페이지가 열립니다. 오른쪽 위의 초록색 Install 버튼을 누릅니다. GitHub에 로그인되어 있지 않으면 먼저 로그인 화면이 나옵니다.',
    image: '/guide/install-1-app.png',
    install: true,
  },
  {
    title: '팀 저장소가 있는 계정 고르기',
    description:
      '팀 저장소가 내 개인 계정에 있으면 내 계정을, 조직(Organization)에 있으면 그 조직을 고릅니다. 저장소 주소 github.com/<여기>/저장소이름 의 <여기> 부분이 고를 계정입니다.',
    image: '/guide/install-2-account.png',
  },
  {
    title: '팀 저장소만 선택하기',
    description:
      'Only select repositories를 고르고 Select repositories를 누릅니다. 검색창에 팀 저장소 이름을 입력하고 목록에서 클릭합니다. All repositories를 고르면 팀 프로젝트가 아닌 저장소까지 수집되므로 고르지 않습니다.',
    image: '/guide/install-3-repos.png',
  },
  {
    title: '확인하고 Install 누르기',
    description:
      '선택한 저장소가 팀 저장소가 맞는지 확인하고 Install을 누릅니다. 권한은 코드·이슈·PR 읽기 전용입니다. 커밋·PR·이슈의 제목·상태·시각·링크와 작성자의 GitHub 로그인 ID를 저장하고, 코드 내용은 저장하지 않습니다. GitHub이 보내는 원본 이벤트(작성자 이메일 포함)는 90일 동안 보관한 뒤 삭제합니다.',
    image: '/guide/install-4-install.png',
  },
  {
    title: 'Install 대신 Request가 보이면',
    description:
      '조직 저장소인데 조직 Owner 권한이 없으면 Install 대신 Request 버튼이 나옵니다. Request를 누르면 조직 Owner에게 설치 요청이 가고, Owner가 승인해야 설치됩니다. 팀장이나 조직 Owner에게 승인을 부탁하세요.',
    image: '/guide/step3-install.png',
  },
  {
    title: '설치 완료',
    description:
      'Install을 누르면 이 사이트의 설치 완료 화면으로 돌아옵니다. 이후 커밋·PR·이슈 활동은 자동으로 수집되며 따로 할 일은 없습니다. 저장소를 바꾸려면 GitHub Settings → Applications(조직은 조직 Settings → GitHub Apps)에서 Configure를 누릅니다.',
    image: '/guide/install-6-done.png',
  },
]

const MENUS = {
  PUBLIC: [
    ['/', '홈'],
    ['/guide/install', '설치 가이드'],
    ['/teams/public', '다른 팀 현황'],
  ],
  STUDENT: [
    ['/my/repos', '내 저장소'],
    ['/guide/install', '설치 가이드'],
    ['/teams/public', '다른 팀 현황'],
  ],
  GUEST: [
    ['/', '홈'],
    ['/guide/install', '설치 가이드'],
    ['/teams/public', '다른 팀 현황'],
  ],
  SUPER_ADMIN: [
    ['/admin', '저장소 통계'],
    ['/admin/users', '참여자'],
    ['/admin/operators', '운영자 계정'],
    ['/admin/programs', '사업·프로그램 관리'],
    ['/admin/audit', '감사 기록'],
  ],
  ADMIN: [
    ['/admin', '저장소 통계'],
    ['/admin/users', '참여자'],
    ['/admin/programs', '사업·프로그램 관리'],
    ['/admin/audit', '감사 기록'],
  ],
  // 교수: 관리자와 같되 직위 변경·감사 기록은 없음 (API와 같음)
  PROFESSOR: [
    ['/admin', '저장소 통계'],
    ['/admin/users', '참여자'],
    ['/admin/programs', '사업·프로그램 관리'],
    ['/guide/install', '설치 가이드'],
  ],
}

// 직위 (api app.py ROLES와 같음)
const ROLE_LABELS = {
  SUPER_ADMIN: '최고관리자',
  ADMIN: '관리자',
  PROFESSOR: '교수',
  STUDENT: '학생',
  GUEST: '일반',
}

// 통계·참여자·프로그램: 최고관리자·관리자·교수. 직위 변경·감사 기록: 최고관리자·관리자
const STATS_ROLES = ['SUPER_ADMIN', 'ADMIN', 'PROFESSOR']
const MANAGER_ROLES = ['SUPER_ADMIN', 'ADMIN']

// 관리자 화면 경로별 권한 (나머지 /admin/*는 MANAGER_ROLES)
const ADMIN_PAGE_ROLES = {
  '/admin': STATS_ROLES,
  '/admin/users': STATS_ROLES,
  '/admin/programs': STATS_ROLES,
  '/admin/operators': ['SUPER_ADMIN'],
}

// 비밀번호 보안 조건 (api operators.py password_problems와 같음)
const PASSWORD_RULES = [
  '12자 이상',
  '영문 소문자·대문자·숫자·특수문자 중 3가지 이상',
  'ID를 넣지 않기',
  '같은 문자 4번 이상 연속 금지',
  '임시 비밀번호와 다르게',
]

// 회원가입: 개인정보 수집·이용 동의서 (개인정보 보호법 제15조 제2항의 목적·항목·보유 기간·거부 권리와 불이익).
// 근거는 명세 9장·12장, docs/contracts/db-schema.sql, backend/api다. 수집 범위나 보관 정책이 바뀌면 여기도 고친다.
// important: 중요한 내용(보유·이용 기간)은 다른 내용과 구분해 굵게 보여 준다 (개인정보 처리 방법에 관한 고시 제4조)
const SIGNUP_CONSENT_LEAD =
  "SW중심대학 프로젝트 활동 관리 플랫폼(이하 '플랫폼')은 「개인정보 보호법」 제15조에 따라 회원가입과 서비스 운영을 위해 아래와 같이 개인정보를 수집·이용합니다. 내용을 읽고 동의 여부를 정해 주세요."

const SIGNUP_CONSENT = [
  {
    heading: '수집·이용 목적',
    items: [
      '가입자 확인과 계정 관리: GitHub로 로그인한 사람을 확인하고 가입 구분(학생·일반)과 직위를 관리합니다. 한 학번으로 여러 계정이 가입하지 않도록 확인합니다.',
      '사업 참여 현황 관리: GitHub App이 설치된 저장소(이하 연결 저장소)의 활동으로 사업·프로그램별 참여 현황과 활동 통계를 만들고, 관리자와 교수가 확인합니다.',
      '내 저장소 기능(학생): 본인이 GitHub에서 접근할 수 있는 연결 저장소를 보여 주고, 사업·프로그램에 지정할 수 있게 합니다.',
      '공개 통계: 승인된 팀의 주간 활동 합계를 공개 화면에 보여 줍니다.',
      '서비스 운영과 보안: 가입 정보 저장, 저장소의 사업·프로그램 지정, 직위 변경을 누가 언제 했는지 기록합니다.',
    ],
  },
  {
    heading: '수집 항목',
    items: [
      '직접 입력하는 정보: 가입 구분(학생·일반), 이름, 학과(소속), 학번(학생만)',
      'GitHub 로그인 때 받는 정보: GitHub 사용자 번호, 로그인 ID, 본인이 접근할 수 있는 연결 저장소 목록과 확인 시각. 이 정보는 이 화면이 나오기 전, 로그인할 때 저장됩니다. GitHub 접근 토큰과 GitHub 프로필의 이름·이메일은 저장하지 않습니다.',
      '자동으로 생기는 기록: 가입·동의 시각, 감사 기록(누가 언제 어떤 작업을 했는지), 서버 기록(요청 시각·경로, 로그인한 계정의 내부 번호), 로그인 유지용 쿠키(8시간 뒤 만료)',
      '연결 저장소의 활동 정보는 이 동의와 관계없이 수집하며, 5번에 따로 적었습니다.',
    ],
  },
  {
    heading: '보유·이용 기간',
    important: true,
    items: [
      '가입 정보(가입 구분·이름·학번·학과)와 GitHub 로그인 때 받은 정보는 탈퇴할 때까지 보관합니다. 탈퇴나 동의 철회를 요청하면 30일 안에 삭제합니다.',
      '연결 저장소의 활동 정보(작성자로 남은 GitHub 로그인 ID·사용자 번호 포함)는 탈퇴해도 지워지지 않습니다. 삭제를 요청하면 30일 안에 삭제하고, 요청이 없으면 서비스를 끝낼 때 함께 삭제합니다.',
      'GitHub 원본 이벤트는 받은 날부터 90일 뒤 자동 삭제합니다.',
      '데이터베이스에서 지운 정보는 데이터베이스 자동 백업에 최대 7일 동안 남았다가 지워집니다.',
      '감사 기록은 탈퇴한 뒤에도 서비스를 끝낼 때까지 남지만, 이름·학번·GitHub 로그인 ID 없이 내부 번호로만 남습니다. 서버 기록은 서버 프로그램마다 최근 30MB(10MB 파일 3개)까지만 남기고, 넘으면 오래된 것부터 자동 삭제합니다.',
      '프로젝트가 끝나는 2026년 11월 30일에 서비스를 사업단에 인계하지 않으면 서버와 데이터를 모두 삭제합니다. 결과 보고용으로 남기는 데이터베이스 최종 백업에서는 이름·학번·학과를 지웁니다. 사업단에 인계하는 경우에는 인계 전에 받는 곳과 보유 기간을 알리고 다시 동의를 받습니다.',
    ],
  },
  {
    heading: '동의를 거부할 권리와 거부 시 불이익',
    items: [
      '개인정보 수집·이용에 동의하지 않을 수 있습니다.',
      "다만 이 동의는 가입에 필요합니다. 동의하지 않으면 가입을 마칠 수 없고, 학생은 '내 저장소'에서 저장소를 확인하고 사업·프로그램을 지정하는 기능을 이용할 수 없습니다. 일반 계정은 가입한 뒤에도 공개 화면만 이용합니다.",
      '홈, 설치 가이드, 다른 팀 현황 화면은 가입하지 않아도 볼 수 있습니다.',
      "동의하지 않고 가입을 그만두어도 로그인 때 저장한 GitHub 사용자 번호·로그인 ID·저장소 목록은 남고, 최고관리자·관리자·교수의 '참여자' 화면에 보입니다. 지우려면 운영자에게 요청해 주세요.",
    ],
  },
  {
    heading: '연결 저장소에서 수집하는 정보 (이 동의와 관계없음)',
    items: [
      '저장소 소유자가 GitHub App을 설치해 둔 동안, 가입이나 동의와 관계없이 그 저장소의 활동을 수집합니다. App을 설치하기 전의 기록도 같은 항목으로 가져올 수 있습니다.',
      '데이터베이스에 저장하는 항목: 저장소 번호·이름·공개 여부, App이 설치된 계정의 로그인 ID와 사용자 번호, 커밋의 식별값(SHA)·메시지 첫 줄·시각·링크, PR·이슈의 번호·제목·상태·시각·링크, 작성자의 GitHub 로그인 ID와 사용자 번호',
      'GitHub 원본 이벤트: GitHub이 보내는 이벤트 내용 전체를 접근이 제한된 보관소에 90일 동안 그대로 보관합니다. 여기에는 커밋 메시지 전체, 변경된 파일 경로, 커밋 작성자·커미터·push한 사람의 이름과 이메일, PR·이슈 본문이 들어 있습니다.',
      '코드 내용과 변경 내역(diff)은 수집하지 않습니다. 데이터베이스에는 커밋 메시지 첫 줄만 저장하고, 커밋 작성자의 이름·이메일과 PR·이슈 본문은 저장하지 않습니다.',
      '수집을 멈추려면 저장소 소유자(조직 저장소는 조직 Owner)가 GitHub 설정에서 App을 제거하거나 그 저장소를 선택에서 빼야 합니다. 소유자가 아니면 소유자나 운영자에게 요청해 주세요.',
    ],
  },
  {
    heading: '열람 범위',
    items: [
      "이름·학번·학과(소속)는 본인 외에 최고관리자, 관리자(사업단), 교수가 볼 수 있습니다. 이들은 '참여자' 화면에서 GitHub 로그인 ID, 직위, 가입 시각, 연결 저장소 수도 함께 봅니다.",
      '같은 직위는 저장소별 화면에서 커밋·PR·이슈의 제목, 작성자 GitHub 로그인 ID와 가입한 이름, 시각, 링크, 참여자별 활동 수를 볼 수 있습니다. 비공개 저장소도 같습니다.',
      '감사 기록은 최고관리자와 관리자만 볼 수 있습니다.',
      '이 밖에 서비스를 개발·운영하는 팀원이 장애 대응, 탈퇴 처리, 백업을 위해 데이터베이스의 정보를 볼 수 있습니다.',
    ],
  },
  {
    heading: '공개 범위',
    items: [
      '공개 화면(홈, 다른 팀 현황)에는 관리자가 승인한 팀 이름, 팀별 주간 활동 수(커밋·PR·이슈), 전체 합계(팀·저장소·참여자 수와 활동 수)만 나옵니다.',
      '이름·학번·학과, GitHub 로그인 ID, 이메일, 저장소 이름, 커밋 제목은 공개하지 않습니다. 비공개 저장소의 활동은 합계 숫자에만 반영합니다.',
    ],
  },
]

// 가입 화면에서 학생/일반을 고를 수 있는지. 처음 가입하는 계정만 고른다. 가입 정보를 저장한 적이 있으면
// (동의만 다시 받거나, 관리자가 학생으로 바꿔 학번만 빠진 경우) 지금 직위 그대로 빠진 정보만 받는다.
// 화면(renderSignup), 전송(submitSignup), 머리글 배지가 같은 규칙을 쓴다
function signupRoleChoice(session) {
  return Boolean(session?.user) && !session?.registered && !session?.profile?.name
}

// 운영자(관리자·교수) 로그인 화면 주소. 메뉴·화면에 노출하지 않는다.
// 주소를 숨기는 것은 노출을 줄이는 것뿐이고, 실제 권한은 서버가 users.role로 확인한다
const ADMIN_ENTRY = '/oz-7k2m9x'

// 가입 정보가 없어도 가입 화면으로 보내지 않는 공개 화면
const PUBLIC_PATHS = ['/', '/guide/install', '/teams/public', '/install/complete', ADMIN_ENTRY]

// GitHub 로그인을 다녀오는 동안 '어디서 시작했는지' 기억 (운영자면 바로 관리자 화면으로)
const AFTER_LOGIN_KEY = 'sgd-after-login'

// /auth/github/callback이 돌려보내는 ?login= 결과 (api app.py)
const LOGIN_RESULT = new URLSearchParams(window.location.search).get('login')

// GitHub이 Setup URL로 돌려보낼 때 붙이는 값. 표시에만 쓰고 installation_id는 읽지 않는다
const SETUP_ACTION = new URLSearchParams(window.location.search).get('setup_action')

const EMPTY_PROGRAM = {
  id: null,
  year: new Date().getFullYear(),
  business: '',
  name: '',
  is_open: true,
}

const EMPTY_BANNER = {
  id: null,
  title: '',
  body: '',
  image: '',
  link_url: '/guide/install',
  program_id: '',
  sort_order: 0,
  starts_on: '',
  ends_on: '',
  is_active: true,
}

function getItems(data) {
  if (Array.isArray(data?.items)) return data.items
  if (Array.isArray(data)) return data
  return []
}

function numberOf(data, key) {
  return data?.[key] ?? 0
}

function formatDate(value) {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('ko-KR', {
    timeZone: 'Asia/Seoul',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

const ACTIVITY_KIND = {
  COMMIT: 'Commit',
  PR: 'PR',
  ISSUE: 'Issue',
  REVIEW: '리뷰',
}

// 내부 코드값을 화면에 보여 줄 말로
const TEAM_STATUS = { PENDING: '승인 대기', APPROVED: '승인', REJECTED: '반려' }
const TEAM_ROLE = { LEADER: '팀장', MEMBER: '팀원' }
const INSTALL_STATUS = { ACTIVE: '설치됨', SUSPENDED: '일시 중지', REMOVED: '제거됨' }
const ACCOUNT_TYPE = { User: '개인', Organization: '조직' }
const REPO_SELECTION = { selected: '선택한 저장소', all: '모든 저장소' }
const REPO_STATUS = { LINKED: '수집 중', UNLINKED: '제외됨' }
const ITEM_STATE = {
  open: '열림',
  closed: '닫힘',
  merged: '병합',
  approved: '승인',
  changes_requested: '변경 요청',
  commented: '코멘트',
  dismissed: '철회',
}
const AUDIT_ACTIONS = {
  ADMIN_LOGIN: '운영자 로그인',
  ADMIN_LOGIN_FAILED: '운영자 로그인 실패',
  ADMIN_LOCKED: '운영자 계정 잠김',
  ADMIN_LOGOUT: '운영자 로그아웃',
  ADMIN_PASSWORD_OK: '비밀번호 확인',
  ADMIN_OTP_FAILED: 'OTP 실패',
  OTP_ENROLLED: 'OTP 등록',
  PASSWORD_CHANGED: '비밀번호 변경',
  OPERATOR_CREATED: '운영자 계정 생성',
  OPERATOR_UPDATED: '운영자 계정 변경',
  OPERATOR_DELETED: '운영자 계정 삭제',
  OPERATOR_PASSWORD_RESET: '임시 비밀번호 재발급',
  OPERATOR_OTP_RESET: 'OTP·비밀번호 초기화',
  OPERATOR_RESET_BY_SGD: '운영자 계정 복구',
  ROLE_CHANGED: '직위 변경',
  PROFILE_SET: '가입 정보 저장',
  PROFILE_EDITED: '가입 정보 수정',
  USER_DELETED_BY_SGD: '계정 삭제',
  PROGRAM_CREATE: '프로그램 추가',
  PROGRAM_UPDATE: '프로그램 수정',
  REPO_PROGRAM_SET: '저장소 프로그램 지정',
  RECONCILE_REQUESTED: 'GitHub과 다시 맞추기',
}
const AUDIT_FIELDS = { name: '이름', department: '학과', student_id: '학번' }

// 마지막 reconcile 실행 한 줄 (GET /api/admin/reconcile)
function reconcileSummary(run) {
  if (!run) return ''
  if (run.status === 'PENDING' || run.status === 'RUNNING') return '확인 중'
  if (run.status === 'FAILED') return `마지막 확인 실패 · ${formatDate(run.finished_at)}`
  const parts = [`마지막 확인 ${formatDate(run.finished_at)}`, `새로 채운 활동 ${run.added ?? 0}건`]
  if (run.failed_repos) parts.push(`읽지 못한 저장소 ${run.failed_repos}개`)
  return parts.join(' · ')
}

function labelOf(labels, value) {
  return labels[value] || value || '-'
}

// 감사 기록 대상 (예: 'user:12 STUDENT->ADMIN' → '사용자 #12 · 학생 → 관리자')
function formatAuditTarget(target) {
  if (!target) return '-'
  const role = (code) => ROLE_LABELS[code] || code
  return (
    target
      .split(' ')
      .map((part) => {
        let match
        if ((match = /^user:(\d+)$/.exec(part))) return `사용자 #${match[1]}`
        if ((match = /^operator:(\d+)$/.exec(part))) return `운영자 #${match[1]}`
        if ((match = /^repo:(\d+)$/.exec(part))) return `저장소 #${match[1]}`
        if ((match = /^program:(.+)$/.exec(part)))
          return match[1] === '-' ? '프로그램 지정 해제' : `프로그램 #${match[1]}`
        if ((match = /^role:(.+)$/.exec(part))) return match[1] === '-' ? '' : `직위 ${role(match[1])}`
        if ((match = /^([A-Z_]+)->([A-Z_]+)$/.exec(part))) return `${role(match[1])} → ${role(match[2])}`
        if ((match = /^disabled:(.+)$/.exec(part)))
          return { True: '비활성화', False: '활성화' }[match[1]] || ''
        if ((match = /^expires:(.+)$/.exec(part)))
          return match[1] === 'none' ? '만료일 없음' : `만료일 ${match[1]}`
        if ((match = /^username:(.+)$/.exec(part))) return `ID ${match[1]}`
        if (part === 'unknown_id') return '없는 ID'
        if (/^(next|by):/.test(part)) return ''
        if (/^[a-z_]+(,[a-z_]+)*$/.test(part))
          return part.split(',').map((field) => AUDIT_FIELDS[field] || field).join('·')
        return part
      })
      .filter(Boolean)
      .join(' · ') || '-'
  )
}

function Panel({ title, description, action, children }) {
  return (
    <section className="panel">
      <div className="panel-heading">
        <div>
          <h2>{title}</h2>
          {description && <p>{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

// 직위 색 (드롭다운과 표의 직위 표시)
const ROLE_TONES = {
  SUPER_ADMIN: 'navy',
  ADMIN: 'blue',
  PROFESSOR: 'violet',
  STUDENT: 'green',
  GUEST: 'gray',
}
const ROLE_ORDER = ['SUPER_ADMIN', 'ADMIN', 'PROFESSOR', 'STUDENT', 'GUEST']

function roleOption(role) {
  return { value: role, label: ROLE_LABELS[role] || role, tone: ROLE_TONES[role] }
}

function RoleChip({ role }) {
  return (
    <span className={`role-chip tone-${ROLE_TONES[role] || 'gray'}`}>
      {ROLE_LABELS[role] || role}
    </span>
  )
}

// 한국 시각 기준 날짜 (YYYY-MM-DD)
function kstDate(time) {
  return new Date(time + 9 * 3600 * 1000).toISOString().slice(0, 10)
}

function kstToday() {
  return kstDate(Date.now())
}

function kstYearsLater(years) {
  const [year, month, day] = kstToday().split('-').map(Number)
  const date = new Date(Date.UTC(year + years, month - 1, day))
  if (date.getUTCMonth() !== month - 1) date.setUTCDate(0) // 2월 29일 → 2월 28일 (서버와 같은 규칙)
  return date.toISOString().slice(0, 10)
}

function isPast(value) {
  return Boolean(value) && Date.parse(value) <= Date.now()
}

// 운영자 계정 만료 시각(마지막 날 다음 0시) → 마지막 사용일
function lastUsableDay(expiresAt) {
  return expiresAt ? kstDate(Date.parse(expiresAt) - 1) : ''
}

// 기본 select 대신 쓰는 드롭다운: 버튼 + 목록(listbox). 키보드 ↑ ↓ Home End Enter Space Esc
function Dropdown({ label, value, options, onChange, disabled = false, compact = false }) {
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const [place, setPlace] = useState(null)
  const buttonRef = useRef(null)
  const listRef = useRef(null)
  const id = useId()
  const selected = options.find((option) => option.value === value)
  const tone = compact && selected?.tone ? ` tone-${selected.tone} has-tone` : ''

  function show() {
    if (disabled || options.length === 0) return
    const rect = buttonRef.current.getBoundingClientRect()
    const height = Math.min(options.length * 40 + 14, 320)
    const room = window.innerHeight - rect.bottom
    const width = Math.max(rect.width, 168)
    const above = room < height + 8 && rect.top > room
    setPlace({
      left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)),
      minWidth: width,
      maxHeight: Math.min(320, Math.max(120, (above ? rect.top : room) - 14)),
      ...(above ? { bottom: window.innerHeight - rect.top + 6 } : { top: rect.bottom + 6 }),
    })
    setActive(Math.max(0, options.findIndex((option) => option.value === value)))
    setOpen(true)
  }

  function hide() {
    setOpen(false)
    buttonRef.current?.focus()
  }

  function choose(option) {
    hide()
    if (option && option.value !== value) onChange(option.value)
  }

  useEffect(() => {
    if (!open) return undefined
    listRef.current?.focus()
    const outside = (event) => {
      if (!listRef.current?.contains(event.target) && !buttonRef.current?.contains(event.target)) {
        setOpen(false)
      }
    }
    const moved = (event) => {
      if (event.type === 'scroll' && listRef.current?.contains(event.target)) return
      const hadFocus = listRef.current?.contains(document.activeElement)
      setOpen(false)
      if (hadFocus) buttonRef.current?.focus()
    }
    document.addEventListener('pointerdown', outside)
    window.addEventListener('resize', moved)
    window.addEventListener('scroll', moved, true)
    return () => {
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('resize', moved)
      window.removeEventListener('scroll', moved, true)
    }
  }, [open])

  function onListKey(event) {
    const last = options.length - 1
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActive((index) => Math.min(index + 1, last))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((index) => Math.max(index - 1, 0))
    } else if (event.key === 'Home' || event.key === 'PageUp') {
      event.preventDefault()
      setActive(0)
    } else if (event.key === 'End' || event.key === 'PageDown') {
      event.preventDefault()
      setActive(last)
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      choose(options[active])
    } else if (event.key === 'Escape') {
      event.preventDefault()
      hide()
    } else if (event.key === 'Tab') {
      setOpen(false)
    }
  }

  return (
    <div className={compact ? 'dropdown dropdown-compact' : 'dropdown'}>
      <button
        type="button"
        ref={buttonRef}
        className={`dropdown-button${tone}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`${label}: ${selected?.label || '선택 안 함'}`}
        disabled={disabled}
        onClick={() => (open ? hide() : show())}
        onKeyDown={(event) => {
          if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
            event.preventDefault()
            show()
          }
        }}
      >
        {selected?.tone && !compact && (
          <span className={`dropdown-dot tone-${selected.tone}`} aria-hidden="true" />
        )}
        <span className="dropdown-value">{selected?.label || '선택'}</span>
        <svg className="dropdown-chevron" viewBox="0 0 16 16" aria-hidden="true">
          <path
            d="m4 6 4 4 4-4"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>

      {open && (
        <ul
          ref={listRef}
          className="dropdown-list"
          role="listbox"
          tabIndex={-1}
          aria-label={label}
          aria-activedescendant={`${id}-${active}`}
          style={place}
          onKeyDown={onListKey}
        >
          {options.map((option, index) => (
            <li
              key={option.value}
              id={`${id}-${index}`}
              role="option"
              aria-selected={option.value === value}
              className={index === active ? 'dropdown-option is-active' : 'dropdown-option'}
              onPointerEnter={() => setActive(index)}
              onPointerDown={(event) => event.preventDefault()}
              onClick={() => choose(option)}
            >
              {option.tone && (
                <span className={`dropdown-dot tone-${option.tone}`} aria-hidden="true" />
              )}
              <span className="dropdown-option-label">{option.label}</span>
              {option.value === value && (
                <svg className="dropdown-check" viewBox="0 0 16 16" aria-hidden="true">
                  <path
                    d="M3.5 8.5 6.5 11.5 12.5 4.5"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function Empty({ children }) {
  return (
    <div className="empty-state">
      {children || '표시할 데이터가 없습니다.'}
    </div>
  )
}

function Metric({ title, value }) {
  return (
    <div className="metric">
      <span>{title}</span>
      <strong>{value ?? '—'}</strong>
    </div>
  )
}

function DataTable({ headers, rows }) {
  return (
    <>
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              {headers.map((header) => (
                <th key={header}>{header}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={index}>
                {row.map((cell, cellIndex) => (
                  <td key={cellIndex}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length === 0 && <Empty />}
    </>
  )
}

function GuideImage({ src, title }) {
  const [missing, setMissing] = useState(false)

  useEffect(() => {
    setMissing(false)
  }, [src])

  if (missing) return null

  return (
    <img
      className="guide-image"
      src={src}
      alt={`${title} 화면 예시`}
      onError={() => setMissing(true)}
    />
  )
}

export default function App() {
  const [path, setPath] = useState(
    window.location.pathname
  )

  const [session, setSession] = useState(null)
  const [loginChecked, setLoginChecked] = useState(false)
  const [previewRole, setPreviewRole] = useState('')

  const [message, setMessage] = useState(
    LOGIN_RESULT === 'cancelled' ? 'GitHub 로그인을 취소했습니다.' : ''
  )
  const [error, setError] = useState(
    LOGIN_RESULT === 'failed'
      ? 'GitHub 로그인에 실패했습니다. 다시 시도하고, 계속 실패하면 운영자에게 알려 주세요.'
      : ''
  )
  const [busy, setBusy] = useState(false)

  const [banners, setBanners] = useState([DEFAULT_BANNER])
  const [publicTeams, setPublicTeams] = useState([])

  const [teams, setTeams] = useState([])
  const [programs, setPrograms] = useState([])
  // 내 저장소 (GET /api/my/repos). null = 아직 안 불러옴
  const [myRepos, setMyRepos] = useState(null)
  // 회원가입 입력 (이름·학번·학과 + 동의)
  const [signupForm, setSignupForm] = useState({
    role: '',
    name: '',
    student_id: '',
    department: '',
    consent: false,
  })
  // 관리자: 참여자 목록
  const [adminUsers, setAdminUsers] = useState([])
  // 참여자 목록: 검색, 직위·가입 상태 필터, 정렬, 수정 중인 행
  const [userQuery, setUserQuery] = useState('')
  const [userRoleFilter, setUserRoleFilter] = useState('ALL')
  const [userStatusFilter, setUserStatusFilter] = useState('ALL')
  const [userSort, setUserSort] = useState({ key: 'registered_at', dir: 'desc' })
  const [editingUser, setEditingUser] = useState(null)
  const [editError, setEditError] = useState('')
  // 행 안 편집·확인을 닫은 뒤 키보드 포커스를 돌려줄 버튼 (data-focus 값)
  const focusAfterRender = useRef('')
  // 운영자 계정: 만료일 바꾸기 또는 삭제 확인 중인 행 ({ id, mode, expires_on })
  const [operatorEdit, setOperatorEdit] = useState(null)
  // 최고관리자: 운영자 ID 계정
  const [operatorAccounts, setOperatorAccounts] = useState([])
  const [operatorForm, setOperatorForm] = useState({
    username: '',
    name: '',
    role: 'ADMIN',
    expires_on: '',
  })
  // 방금 발급한 임시 비밀번호 (한 번만 보여 줌)
  const [issuedPassword, setIssuedPassword] = useState(null)
  // 운영자 로그인 단계: null(로그인 전) | PASSWORD_CHANGE | OTP_SETUP | OTP | ACTIVE
  const [adminFlow, setAdminFlow] = useState({ stage: null, csrf: '' })
  const [adminLogin, setAdminLogin] = useState({ username: '', password: '' })
  const [adminPassword, setAdminPassword] = useState({
    current: '',
    next: '',
    confirm: '',
  })
  const [adminOtp, setAdminOtp] = useState('')
  const [otpSetup, setOtpSetup] = useState(null)
  const [installations, setInstallations] = useState([])
  const [installRepos, setInstallRepos] = useState([])

  const [teamName, setTeamName] = useState('')
  const [projectForm, setProjectForm] = useState({
    teamId: '',
    title: '',
    programId: '',
  })

  const [selectedProject, setSelectedProject] =
    useState('')

  const [selectedInstallation, setSelectedInstallation] =
    useState('')

  const [stats, setStats] = useState(null)
  const [activities, setActivities] = useState([])
  const [dateRange, setDateRange] = useState({
    from: '',
    to: '',
  })

  const [overview, setOverview] = useState({})
  const [adminRepos, setAdminRepos] = useState([])
  const [selectedAdminRepo, setSelectedAdminRepo] = useState('')
  const [adminRepoDetail, setAdminRepoDetail] = useState(null)
  // 새로고침 버튼이나 같은 저장소 재클릭: 합계·저장소 표·상세를 다시 불러온다 (시연 중 새 활동 확인)
  const [adminRepoReload, setAdminRepoReload] = useState(0)
  const [adminPrograms, setAdminPrograms] = useState([])
  const [adminTeams, setAdminTeams] = useState([])
  const [adminBanners, setAdminBanners] = useState([])
  const [auditLogs, setAuditLogs] = useState([])
  const [reconcileRun, setReconcileRun] = useState(null)

  const [filters, setFilters] = useState({
    program_id: '',
    team_id: '',
    status: 'LINKED',
  })

  const [programForm, setProgramForm] = useState({
    ...EMPTY_PROGRAM,
  })

  const [bannerForm, setBannerForm] = useState({
    ...EMPTY_BANNER,
  })

  // 실제 권한은 /api/me의 user.role로 결정
  const role = session?.user?.role || previewRole || 'PUBLIC'
  const isPreview =
    !session?.user && Boolean(previewRole)

  const csrf = session?.csrf_token || ''
  const myTeams = session?.teams || []

  const projects = teams.flatMap((team) =>
    (team.projects || []).map((project) => ({
      ...project,
      team_id: project.team_id ?? team.id,
      team_name: team.name,
    }))
  )

  const currentProject = projects.find(
    (project) =>
      String(project.id) === String(selectedProject)
  )

  const isLeader = myTeams.some(
    (team) =>
      String(team.id) ===
        String(currentProject?.team_id) &&
      team.my_role === 'LEADER'
  )

  function navigate(nextPath) {
    if (window.location.pathname !== nextPath) {
      window.history.pushState({}, '', nextPath)
    }

    setPath(nextPath)
    setError('')
    window.scrollTo(0, 0)
  }

  function followLink(url) {
    const link = safeLink(url)

    if (!link) return

    if (link.startsWith('/')) {
      navigate(link)
    } else {
      window.open(
        link,
        '_blank',
        'noopener,noreferrer'
      )
    }
  }

  function githubLogin(next = '/') {
    sessionStorage.setItem(AFTER_LOGIN_KEY, next)
    window.location.assign(
      `${API_BASE}/auth/github/login?next=${encodeURIComponent(next)}`
    )
  }

  useEffect(() => {
    if (!focusAfterRender.current) return
    const target = document.querySelector(`[data-focus="${focusAfterRender.current}"]`)
    focusAfterRender.current = ''
    target?.focus()
  })

  async function refreshSession() {
    const afterLogin = sessionStorage.getItem(AFTER_LOGIN_KEY)
    sessionStorage.removeItem(AFTER_LOGIN_KEY)

    try {
      const result = await api('/api/me')

      setSession(result)
      setPreviewRole('')
      // 이미 저장한 가입 정보는 다시 묻지 않게 채워 둔다 (동의만 다시 받거나 학번만 빠진 경우)
      const profile = result.profile || {}
      setSignupForm((form) => ({
        ...form,
        name: form.name || profile.name || '',
        student_id: form.student_id || profile.student_id || '',
        department: form.department || profile.department || '',
      }))

      if (
        afterLogin === ADMIN_ENTRY &&
        window.location.pathname === ADMIN_ENTRY &&
        STATS_ROLES.includes(result.user?.role)
      ) {
        window.history.replaceState({}, '', '/admin')
        setPath('/admin')
      } else if (window.location.pathname === '/') {
        if (STATS_ROLES.includes(result.user?.role)) {
          window.history.replaceState({}, '', '/admin')
          setPath('/admin')
        } else if (result.user?.role === 'STUDENT' && !result.profile_required) {
          window.history.replaceState({}, '', '/my/repos')
          setPath('/my/repos')
        }
      }

      return result
    } catch (err) {
      setSession(null)

      if (err.status !== 401) {
        setMessage('로그인 상태를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.')
      }

      return null
    } finally {
      setLoginChecked(true)
    }
  }

  async function refreshTeams(info = session) {
    const mine = info?.teams || []

    const details = await Promise.all(
      mine.map(async (team) => {
        try {
          const response = await api(
            `/api/teams/${team.id}`
          )

          const data = response.item || response

          return {
            ...team,
            ...data,
            projects:
              data.projects ||
              response.projects ||
              [],
          }
        } catch {
          return {
            ...team,
            projects: [],
          }
        }
      })
    )

    setTeams(details)
  }

  async function refreshMyRepos() {
    const [repos, open] = await Promise.all([
      api('/api/my/repos'),
      api('/api/programs').catch(() => ({ items: [] })),
    ])
    setMyRepos(repos)
    setPrograms(getItems(open))
  }

  async function submitSignup() {
    const signupRole = signupRoleChoice(session) ? signupForm.role : session?.user?.role
    if (!signupForm.name.trim() || !signupForm.department.trim()) {
      setError(
        !signupForm.name.trim()
          ? '이름을 입력해 주세요.'
          : '학과(소속)를 입력해 주세요.'
      )
      return
    }

    setBusy(true)
    setError('')

    try {
      await api('/api/me/profile', {
        method: 'POST',
        csrf,
        body: {
          role: signupRole,
          name: signupForm.name,
          student_id: signupRole === 'STUDENT' ? signupForm.student_id : null,
          department: signupForm.department,
          consent: signupForm.consent,
        },
      })
      const next = await refreshSession()
      if (next && !next.profile_required && !next.consent_required) {
        setMessage('가입이 끝났습니다.')
      } else if (next) {
        setError('가입 정보가 아직 다 저장되지 않았습니다. 빠진 칸을 확인해 주세요.')
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  async function refreshInstallations() {
    const result = await api('/api/installations/mine')
    setInstallations(getItems(result))
  }

  async function refreshAdmin(currentRole) {
    const endpoints = [
      ['/api/admin/overview', setOverview],
      ['/api/admin/programs', setAdminPrograms],
      ['/api/admin/users', setAdminUsers],
      ...(MANAGER_ROLES.includes(currentRole)
        ? [
            ['/api/admin/teams', setAdminTeams],
            ['/api/admin/banners', setAdminBanners],
            ['/api/admin/audit', setAuditLogs],
            ['/api/admin/reconcile', setReconcileRun],
          ]
        : []),
      ...(currentRole === 'SUPER_ADMIN'
        ? [['/api/admin/operators', setOperatorAccounts]]
        : []),
    ]

    await Promise.all(
      endpoints.map(async ([url, setter]) => {
        try {
          const result = await api(url)

          if (url.endsWith('/overview')) {
            setter(result)
          } else if (url.endsWith('/reconcile')) {
            setter(result?.run || null)
          } else {
            setter(getItems(result))
          }
        } catch (err) {
          if (err.status === 403) {
            setError('권한이 없습니다.')
          }

          setter(
            url.endsWith('/overview')
              ? {}
              : url.endsWith('/reconcile')
                ? null
                : []
          )
        }
      })
    )
  }

  async function mutate(method, url, body, successText) {
    if (isPreview) {
      setMessage(
        '개발용 미리보기입니다. 실제 데이터는 저장되지 않습니다.'
      )
      return false
    }

    setBusy(true)
    setError('')
    setMessage('')

    try {
      await api(url, {
        method,
        body,
        csrf,
      })

      setMessage(successText)

      if (STATS_ROLES.includes(role)) {
        await refreshAdmin(role)
      } else {
        const updatedSession = await refreshSession()
        await refreshTeams(updatedSession)
      }

      return true
    } catch (err) {
      setError(err.message)
      return false
    } finally {
      setBusy(false)
    }
  }

  // 운영자 로그인 화면: 로그아웃하고 GitHub 계정 선택 화면으로 (api가 prompt=select_account를 붙임)
  // 운영자 로그인 단계 요청 (단계 세션의 CSRF 토큰을 쓴다)
  async function adminStep(url, body, method = 'POST') {
    setBusy(true)
    setError('')

    try {
      const result = await api(url, {
        method,
        body,
        csrf: adminFlow.csrf,
        anonymous: url === '/auth/admin/login',
      })

      if (result.stage === 'ACTIVE') {
        setAdminFlow({ stage: null, csrf: '' })
        setAdminLogin({ username: '', password: '' })
        setAdminOtp('')
        setOtpSetup(null)
        await refreshSession()
        navigate('/admin')
        return result
      }

      setAdminFlow({
        stage: result.stage,
        csrf: result.csrf_token || adminFlow.csrf,
      })

      if (result.stage === 'OTP_SETUP') {
        await loadOtpSetup()
      }

      return result
    } catch (err) {
      setError(err.message)
      return null
    } finally {
      setBusy(false)
    }
  }

  async function loadOtpSetup() {
    const result = await api('/auth/admin/otp/setup')
    const qr = await QRCode.toDataURL(result.otpauth_uri, { margin: 1, width: 220 })
    setOtpSetup({ secret: result.secret, qr })
  }

  async function submitAdminPassword() {
    if (adminPassword.next !== adminPassword.confirm) {
      setError('새 비밀번호가 서로 다릅니다.')
      return
    }

    const result = await adminStep('/auth/admin/password', {
      current_password: adminPassword.current,
      new_password: adminPassword.next,
    })

    if (result) {
      setAdminPassword({ current: '', next: '', confirm: '' })
    }
  }

  // 최고관리자: 운영자 계정 관리
  async function operatorAction(method, url, body, successText, issuedFor = '') {
    setBusy(true)
    setError('')
    setMessage('')

    try {
      const result = await api(url, { method, body, csrf })

      if (result?.temp_password) {
        setIssuedPassword({
          username: result.item?.username || issuedFor,
          password: result.temp_password,
        })
      }

      setMessage(successText)
      await refreshAdmin(role)
      return true
    } catch (err) {
      setError(err.message)
      return false
    } finally {
      setBusy(false)
    }
  }

  async function logout() {
    if (isPreview) {
      setPreviewRole('')
      navigate('/')
      return
    }

    try {
      await api('/auth/logout', {
        method: 'POST',
        csrf,
      })

      setSession(null)
      navigate('/')
    } catch (err) {
      setError(err.message)
    }
  }

  // 첫 접속: 로그인 상태 확인
  useEffect(() => {
    const handleBack = () => {
      setPath(window.location.pathname)
    }

    window.addEventListener('popstate', handleBack)

    // 로그인 결과 안내는 한 번만 (새로고침하면 다시 뜨지 않게 주소에서 뺌)
    if (LOGIN_RESULT) {
      window.history.replaceState({}, '', window.location.pathname)
    }

    refreshSession()

    return () => {
      window.removeEventListener('popstate', handleBack)
    }
  }, [])

  // 공개 배너 조회
  useEffect(() => {
    let active = true

    api('/api/banners')
      .then((result) => {
        if (!active) return

        const list = getItems(result)

        if (list.length === 0) {
          setBanners([DEFAULT_BANNER])
          return
        }

        const guideBanner = list.find(
          (banner) =>
            banner.link_url === '/guide/install'
        )

        setBanners(
          guideBanner
            ? [
                guideBanner,
                ...list.filter(
                  (item) => item !== guideBanner
                ),
              ]
            : [DEFAULT_BANNER, ...list]
        )
      })
      .catch(() => {
        if (active) {
          setBanners([DEFAULT_BANNER])
        }
      })

    return () => {
      active = false
    }
  }, [])

  // 승인된 팀의 공개 주간 통계
  useEffect(() => {
    fetch('/data/public/teams.json', {
      credentials: 'same-origin',
    })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error('공개 데이터 없음')
        }

        const type =
          response.headers.get('content-type') || ''

        if (!type.includes('json')) {
          throw new Error('JSON 형식이 아닙니다.')
        }

        return response.json()
      })
      .then((data) => {
        const safeTeams = (data.teams || [])
          .filter(
            (team) =>
              !team.status ||
              team.status === 'APPROVED'
          )
          .map((team) => ({
            name: team.name,
            weekly: team.weekly || [],
          }))

        setPublicTeams(safeTeams)
      })
      .catch(() => setPublicTeams([]))
  }, [])

  // 운영자 로그인 화면: 새로 고쳐도 지금 단계를 이어서
  useEffect(() => {
    if (path !== ADMIN_ENTRY || isPreview) return

    let cancelled = false

    api('/auth/admin/state')
      .then(async (state) => {
        if (cancelled || !state.stage || state.stage === 'ACTIVE') return
        setAdminFlow({ stage: state.stage, csrf: state.csrf_token })

        if (state.stage === 'OTP_SETUP') {
          const setup = await api('/auth/admin/otp/setup')
          const qr = await QRCode.toDataURL(setup.otpauth_uri, { margin: 1, width: 220 })
          if (!cancelled) setOtpSetup({ secret: setup.secret, qr })
        }
      })
      .catch(() => {})

    return () => {
      cancelled = true
    }
  }, [path, isPreview])

  // 내 저장소 (로그인한 누구나, 학생은 동의 뒤)
  useEffect(() => {
    if (
      path !== '/my/repos' ||
      !session?.user ||
      session.consent_required ||
      session.profile_required ||
      isPreview
    ) {
      return
    }

    let cancelled = false

    Promise.all([
      api('/api/my/repos'),
      api('/api/programs').catch(() => ({ items: [] })),
    ])
      .then(([repos, open]) => {
        if (cancelled) return
        setMyRepos(repos)
        setPrograms(getItems(open))
      })
      .catch((err) => {
        if (!cancelled) setError(err.message)
      })

    return () => {
      cancelled = true
    }
  }, [path, session, isPreview])

  // STUDENT 전용 데이터
  useEffect(() => {
    if (role !== 'STUDENT' || isPreview) return

    refreshTeams().catch(() => {})

    refreshInstallations().catch(() => {})

    api('/api/programs')
      .then((result) => {
        setPrograms(getItems(result))
      })
      .catch(() => setPrograms([]))
  }, [role, session, isPreview])

  // GitHub App 설치 콜백
  useEffect(() => {
    if (
      path === '/install/complete' &&
      role === 'STUDENT' &&
      !isPreview
    ) {
      // 주소창의 installation_id를 읽지 않습니다.
      // /api/installations/mine이 아직 없으면(404) 공개 설치 완료 화면을 그대로 보여 준다
      refreshInstallations().catch(() => {})
    }
  }, [path, role, isPreview])

  // 설치된 저장소 조회
  useEffect(() => {
    if (
      !selectedInstallation ||
      role !== 'STUDENT' ||
      isPreview
    ) {
      setInstallRepos([])
      return
    }

    api(
      `/api/installations/${encodeURIComponent(
        selectedInstallation
      )}/repos`
    )
      .then((result) => {
        setInstallRepos(getItems(result))
      })
      .catch(() => setInstallRepos([]))
  }, [selectedInstallation, role, isPreview])

  // 프로젝트 상세 경로
  useEffect(() => {
    const match = path.match(/^\/projects\/(\d+)$/)

    if (match) {
      setSelectedProject(match[1])
    }
  }, [path])

  // 내 프로젝트 활동 통계
  useEffect(() => {
    if (
      !selectedProject ||
      role !== 'STUDENT' ||
      isPreview
    ) {
      setStats(null)
      setActivities([])
      return
    }

    const params = new URLSearchParams()

    if (dateRange.from) {
      params.set('from', dateRange.from)
    }

    if (dateRange.to) {
      params.set('to', dateRange.to)
    }

    Promise.all([
      api(
        `/api/projects/${selectedProject}/stats?${params}`
      ),
      api(
        `/api/projects/${selectedProject}/activities?${params}`
      ),
    ])
      .then(([statsResult, activitiesResult]) => {
        setStats(statsResult)
        setActivities(getItems(activitiesResult))
      })
      .catch(() => {
        setStats(null)
        setActivities([])
      })
  }, [
    selectedProject,
    dateRange.from,
    dateRange.to,
    role,
    isPreview,
  ])

  // ADMIN·PROFESSOR 데이터 (통계)
  useEffect(() => {
    if (!STATS_ROLES.includes(role) || isPreview) return

    refreshAdmin(role).catch(() => {})
  }, [role, isPreview, adminRepoReload])

  useEffect(() => {
    if (!STATS_ROLES.includes(role) || isPreview) return

    const params = new URLSearchParams()

    if (filters.program_id) {
      params.set('program_id', filters.program_id)
    }

    if (filters.team_id) {
      params.set('team_id', filters.team_id)
    }

    if (filters.status) {
      params.set('status', filters.status)
    }

    api(`/api/admin/repos?${params}`)
      .then((result) => {
        setAdminRepos(getItems(result))
      })
      .catch(() => setAdminRepos([]))
  }, [
    filters.program_id,
    filters.team_id,
    filters.status,
    role,
    isPreview,
    adminRepoReload,
  ])

  useEffect(() => {
    if (!STATS_ROLES.includes(role) || isPreview || !selectedAdminRepo) {
      return
    }

    let cancelled = false

    api(`/api/admin/repos/${encodeURIComponent(selectedAdminRepo)}`)
      .then((result) => {
        if (!cancelled) setAdminRepoDetail(result)
      })
      .catch((err) => {
        if (!cancelled) {
          setAdminRepoDetail(null)
          setError(err.message)
        }
      })

    return () => {
      cancelled = true
    }
  }, [selectedAdminRepo, adminRepoReload, role, isPreview])

  function renderPublicTeams() {
    return (
      <Panel
        title="다른 팀 현황"
      >
        {publicTeams.length > 0 ? (
          <div className="team-grid">
            {publicTeams.map((team, index) => (
              <article className="team-card" key={index}>
                <h3>{team.name}</h3>

                <DataTable
                  headers={[
                    '주 시작일',
                    'Commit',
                    'PR',
                    'Issue',
                  ]}
                  rows={(team.weekly || []).map((week) => [
                    week.week_start,
                    numberOf(week, 'commits'),
                    numberOf(week, 'prs'),
                    numberOf(week, 'issues'),
                  ])}
                />
              </article>
            ))}
          </div>
        ) : (
          <Empty>공개된 팀 활동이 없습니다.</Empty>
        )}
      </Panel>
    )
  }

  function renderHome() {
    return (
      <>
        <div className="banner-full">
          {banners.map((banner, index) => {
            const image = safeBanner(banner.image)

            return (
              <button
                type="button"
                className="hero-banner"
                key={banner.id || index}
                style={
                  image
                    ? {
                        backgroundImage:
                          `linear-gradient(90deg,` +
                          `rgba(15,41,83,.85),` +
                          `rgba(15,41,83,.25)),` +
                          `url("${image}")`,
                      }
                    : undefined
                }
                onClick={() =>
                  followLink(
                    safeLink(banner.link_url) ||
                      '/guide/install'
                  )
                }
              >
                <span>SW중심대학 · PROGRAM</span>
                <h1>{banner.title}</h1>
                <p>{banner.body}</p>
                <strong>자세히 보기 →</strong>
              </button>
            )
          })}
        </div>

        <div className="shortcut-grid">
          <button onClick={() => navigate('/guide/install')}>
            <span>01</span>
            <strong>GitHub App 설치 가이드</strong>
            <small>단계별 설치 방법 확인</small>
          </button>

          <button onClick={() => navigate('/teams/public')}>
            <span>02</span>
            <strong>다른 팀 현황</strong>
            <small>팀별 활동 비교</small>
          </button>

          <button
            onClick={() =>
              role === 'PUBLIC'
                ? window.open(
                    APP_PAGE_URL,
                    '_blank',
                    'noopener,noreferrer'
                  )
                : navigate(
                    STATS_ROLES.includes(role)
                      ? '/admin'
                      : '/my/repos'
                  )
            }
          >
            <span>03</span>
            <strong>
              {role === 'PUBLIC'
                ? 'GitHub App 설치'
                : '내 대시보드'}
            </strong>
            <small>
              {role === 'PUBLIC'
                ? '팀 저장소에 설치하기 ↗'
                : '플랫폼 이용하기'}
            </small>
          </button>
        </div>

        {renderPublicTeams()}
      </>
    )
  }

  function renderGuide() {
    return (
      <div className="guide-page">
        <h1>GitHub App 설치 가이드</h1>
        <p>
          팀 저장소에 GitHub App을 설치하면 활동이
          자동으로 수집됩니다. 이 사이트에 따로
          로그인하거나 가입할 필요는 없습니다.
        </p>
        <a
          href={APP_PAGE_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="primary-button guide-cta"
        >
          GitHub App 설치하러 가기 ↗
        </a>

        {GUIDE_STEPS.map((step, index) => (
          <section
            className="guide-step"
            key={step.title}
          >
            <div>
              <span>STEP {index + 1}</span>
              <h2>{step.title}</h2>
              <p>{step.description}</p>

              {step.install && (
                <a
                  href={APP_PAGE_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="primary-button"
                >
                  GitHub App 설치하러 가기 ↗
                </a>
              )}
            </div>

            <GuideImage
              src={step.image}
              title={step.title}
            />
          </section>
        ))}

      </div>
    )
  }

  function renderStudent() {
    return (
      <>
        <h1 className="page-title">
          내 팀 현황
        </h1>

        <div className="metric-grid">
          <Metric
            title="내 팀"
            value={myTeams.length}
          />
          <Metric
            title="내 프로젝트"
            value={projects.length}
          />
          <Metric
            title="설치된 GitHub App"
            value={installations.length}
          />
        </div>

        <Panel
          title="내 팀과 프로젝트"
          action={
            <button
              className="primary-button"
              onClick={() =>
                navigate('/student/register')
              }
            >
              저장소 등록
            </button>
          }
        >
          {myTeams.map((team) => (
            <div className="list-row" key={team.id}>
              <div>
                <strong>{team.name}</strong>
                <small>
                  {labelOf(TEAM_STATUS, team.status)} · {labelOf(TEAM_ROLE, team.my_role)}
                </small>
              </div>

              <button
                className="secondary-button"
                onClick={() =>
                  navigate(`/teams/${team.id}`)
                }
              >
                팀 상세
              </button>
            </div>
          ))}

          {projects.map((project) => (
            <div className="list-row" key={project.id}>
              <div>
                <strong>
                  {project.title || project.name}
                </strong>
                <small>{project.team_name}</small>
              </div>

              <button
                className="secondary-button"
                onClick={() =>
                  navigate(
                    `/projects/${project.id}`
                  )
                }
              >
                활동 보기
              </button>
            </div>
          ))}

          {myTeams.length === 0 && (
            <Empty>
              소속 팀이 없습니다. 저장소 등록에서 팀을 만들어 주세요.
            </Empty>
          )}
        </Panel>
      </>
    )
  }

  function renderRegister() {
    return (
      <>
        <h1 className="page-title">
          저장소 등록
        </h1>

        <Panel
          title="1. 팀 만들기"
          description="관리자가 승인하면 공개 화면에 나옵니다."
        >
          <form
            className="form-grid"
            onSubmit={(event) => {
              event.preventDefault()

              mutate(
                'POST',
                '/api/teams',
                { name: teamName },
                '팀 생성 요청을 보냈습니다.'
              )
            }}
          >
            <label>
              팀 이름
              <input
                required
                value={teamName}
                onChange={(event) =>
                  setTeamName(event.target.value)
                }
              />
            </label>

            <button
              className="primary-button"
              disabled={busy}
            >
              팀 만들기
            </button>
          </form>
        </Panel>

        <Panel title="2. 프로젝트 만들기">
          <form
            className="form-grid"
            onSubmit={(event) => {
              event.preventDefault()

              mutate(
                'POST',
                `/api/teams/${projectForm.teamId}/projects`,
                {
                  title: projectForm.title,
                  program_id: Number(
                    projectForm.programId
                  ),
                },
                '프로젝트가 등록되었습니다.'
              )
            }}
          >
            <label>
              소속 팀
              <select
                required
                value={projectForm.teamId}
                onChange={(event) =>
                  setProjectForm({
                    ...projectForm,
                    teamId: event.target.value,
                  })
                }
              >
                <option value="">팀 선택</option>

                {myTeams
                  .filter(
                    (team) =>
                      team.my_role === 'LEADER'
                  )
                  .map((team) => (
                    <option
                      key={team.id}
                      value={team.id}
                    >
                      {team.name}
                    </option>
                  ))}
              </select>
            </label>

            <label>
              프로젝트 이름
              <input
                required
                value={projectForm.title}
                onChange={(event) =>
                  setProjectForm({
                    ...projectForm,
                    title: event.target.value,
                  })
                }
              />
            </label>

            <label>
              사업·프로그램
              <select
                required
                value={projectForm.programId}
                onChange={(event) =>
                  setProjectForm({
                    ...projectForm,
                    programId: event.target.value,
                  })
                }
              >
                <option value="">프로그램 선택</option>

                {programs.map((program) => (
                  <option
                    key={program.id}
                    value={program.id}
                  >
                    {program.year} ·
                    {program.business} /
                    {program.name}
                  </option>
                ))}
              </select>
            </label>

            <button
              className="primary-button"
              disabled={busy}
            >
              프로젝트 만들기
            </button>
          </form>
        </Panel>

        <Panel title="3. GitHub App 설치">
          <div className="button-group">
            <a
              className="primary-button"
              href={INSTALL_URL}
              target="_blank"
              rel="noopener noreferrer"
            >
              GitHub App 설치 ↗
            </a>

            <button
              className="secondary-button"
              onClick={() =>
                navigate('/guide/install')
              }
            >
              설치 가이드
            </button>
          </div>
        </Panel>

        <Panel
          title="4. 저장소 선택"
        >
          <div className="form-grid">
            <label>
              프로젝트 선택
              <select
                value={selectedProject}
                onChange={(event) =>
                  setSelectedProject(event.target.value)
                }
              >
                <option value="">프로젝트 선택</option>

                {projects.map((project) => (
                  <option
                    key={project.id}
                    value={project.id}
                  >
                    {project.team_name} /
                    {project.title || project.name}
                  </option>
                ))}
              </select>
            </label>

            <label>
              설치 계정
              <select
                value={selectedInstallation}
                onChange={(event) =>
                  setSelectedInstallation(
                    event.target.value
                  )
                }
              >
                <option value="">설치 계정 선택</option>

                {installations.map((item) => (
                  <option
                    key={item.installation_id}
                    value={item.installation_id}
                  >
                    {item.account_login} · {labelOf(INSTALL_STATUS, item.status)}
                  </option>
                ))}
              </select>
            </label>

            <button
              type="button"
              className="secondary-button"
              onClick={() =>
                refreshInstallations().catch(
                  (err) => setError(err.message)
                )
              }
            >
              설치 목록 새로고침
            </button>
          </div>

          {installRepos.map((repo) => (
            <div
              className="list-row"
              key={repo.repo_id}
            >
              <div>
                <strong>{repo.full_name}</strong>
                <small>
                  {repo.is_private
                    ? '비공개'
                    : '공개'}
                  {' · '}
                  {repo.registrable
                    ? '등록 가능'
                    : '등록 불가'}
                </small>
              </div>

              <button
                className="primary-button"
                disabled={
                  busy ||
                  !repo.registrable ||
                  !isLeader ||
                  !selectedProject
                }
                onClick={() =>
                  mutate(
                    'POST',
                    `/api/projects/${selectedProject}/repos`,
                    {
                      installation_id:
                        Number(selectedInstallation),
                      repo_id: repo.repo_id,
                    },
                    '저장소가 등록되었습니다.'
                  )
                }
              >
                등록
              </button>
            </div>
          ))}

          {installRepos.length === 0 && (
            <Empty>
              설치 계정을 선택하면 저장소가 표시됩니다.
            </Empty>
          )}
        </Panel>
      </>
    )
  }

  function renderInstallDone() {
    if (SETUP_ACTION === 'request') {
      return (
        <>
          <h1 className="page-title">
            GitHub App 설치 요청
          </h1>

          <Panel title="설치 요청을 보냈습니다.">
            <p>
              조직 Owner가 승인하면 설치가 끝납니다. 팀장이나 조직 Owner에게 승인을 부탁하세요.
            </p>
            <button
              className="primary-button"
              onClick={() => navigate('/')}
            >
              홈으로
            </button>
          </Panel>
        </>
      )
    }

    return (
      <>
        <h1 className="page-title">
          GitHub App 설치 완료
        </h1>

        <Panel title="설치가 완료되었습니다.">
          <p>
            선택한 저장소의 커밋·PR·이슈 활동이 자동으로 수집됩니다.
            별도로 할 일은 없습니다.
          </p>
          <p>
            저장소를 추가하거나 빼려면 GitHub의 Settings →
            Applications(조직은 조직 Settings → GitHub Apps)에서
            student-github-dashboard의 Configure를 누릅니다.
          </p>
          <button
            className="primary-button"
            onClick={() => navigate('/')}
          >
            홈으로
          </button>
        </Panel>
      </>
    )
  }

  function renderInstallComplete() {
    return (
      <>
        <h1 className="page-title">
          GitHub App 설치 확인
        </h1>

        <Panel
          title="내 설치 목록"
          action={
            <button
              className="secondary-button"
              onClick={() =>
                refreshInstallations().catch(
                  (err) => setError(err.message)
                )
              }
            >
              새로고침
            </button>
          }
        >
          {installations.map((item) => (
            <div
              className="list-row"
              key={item.installation_id}
            >
              <div>
                <strong>
                  {item.account_login}
                </strong>
                <small>
                  {labelOf(ACCOUNT_TYPE, item.account_type)} ·{' '}
                  {labelOf(REPO_SELECTION, item.repo_selection)}
                </small>
              </div>

              <span className="status-tag">
                {labelOf(INSTALL_STATUS, item.status)}
              </span>
            </div>
          ))}

          {installations.length === 0 && (
            <Empty>확인된 설치가 없습니다.</Empty>
          )}

          <button
            className="primary-button"
            onClick={() =>
              navigate('/student/register')
            }
          >
            저장소 등록으로
          </button>
        </Panel>
      </>
    )
  }

  function renderTeamDetail() {
    const teamId = path.split('/')[2]

    const team = teams.find(
      (item) => String(item.id) === teamId
    )

    return (
      <>
        <h1 className="page-title">
          {team?.name || '팀 상세'}
        </h1>

        <Panel title="팀 구성원">
          {(team?.members || []).map(
            (member, index) => (
              <div className="list-row" key={index}>
                <strong>
                  {member.name ||
                    member.login ||
                    '구성원'}
                </strong>
              </div>
            )
          )}

          {!team?.members?.length && (
            <Empty>구성원 정보가 없습니다.</Empty>
          )}
        </Panel>

        <Panel title="팀 프로젝트">
          {(team?.projects || []).map((project) => (
            <div
              className="list-row"
              key={project.id}
            >
              <strong>
                {project.title || project.name}
              </strong>

              <button
                className="secondary-button"
                onClick={() =>
                  navigate(`/projects/${project.id}`)
                }
              >
                활동 보기
              </button>
            </div>
          ))}
        </Panel>
      </>
    )
  }

  function renderProjectDetail() {
    const projectId = path.split('/')[2]

    const project = projects.find(
      (item) =>
        String(item.id) === projectId
    )

    const totals = stats?.totals || {}

    return (
      <>
        <h1 className="page-title">
          {project?.title ||
            project?.name ||
            '프로젝트 활동'}
        </h1>

        <div className="form-grid">
          <label>
            시작일
            <input
              type="date"
              value={dateRange.from}
              onChange={(event) =>
                setDateRange({
                  ...dateRange,
                  from: event.target.value,
                })
              }
            />
          </label>

          <label>
            종료일
            <input
              type="date"
              value={dateRange.to}
              onChange={(event) =>
                setDateRange({
                  ...dateRange,
                  to: event.target.value,
                })
              }
            />
          </label>
        </div>

        <div className="metric-grid">
          <Metric
            title="Commit"
            value={totals.commits}
          />
          <Metric
            title="PR"
            value={totals.prs}
          />
          <Metric
            title="Issue"
            value={totals.issues}
          />
        </div>

        <Panel title="주간 활동 추이">
          <DataTable
            headers={[
              '주 시작일',
              'Commit',
              'PR',
              'Issue',
            ]}
            rows={(stats?.weekly || []).map(
              (week) => [
                week.week_start,
                numberOf(week, 'commits'),
                numberOf(week, 'prs'),
                numberOf(week, 'issues'),
              ]
            )}
          />
        </Panel>

        <Panel title="구성원별 활동">
          <DataTable
            headers={[
              '구성원',
              'Commit',
              'PR',
              'Issue',
            ]}
            rows={(stats?.by_actor || []).map(
              (actor) => [
                actor.actor_login,
                numberOf(actor, 'commits'),
                numberOf(actor, 'prs'),
                numberOf(actor, 'issues'),
              ]
            )}
          />
        </Panel>

        <Panel title="저장소별 활동">
          <DataTable
            headers={[
              '저장소',
              'Commit',
              'PR',
              'Issue',
            ]}
            rows={(stats?.by_repo || []).map(
              (repo) => [
                repo.full_name || repo.name,
                numberOf(repo, 'commits'),
                numberOf(repo, 'prs'),
                numberOf(repo, 'issues'),
              ]
            )}
          />
        </Panel>

        <Panel title="최근 활동">
          {activities.map((activity, index) => (
            <div className="list-row" key={index}>
              <div>
                <strong>
                  {activity.title}
                </strong>
                <small>
                  {labelOf(ACTIVITY_KIND, activity.kind)} · {activity.actor_login}
                </small>
              </div>

              {safeLink(activity.url).startsWith(
                'https://github.com/'
              ) && (
                <a
                  href={activity.url}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  보기 ↗
                </a>
              )}
            </div>
          ))}

          {activities.length === 0 && (
            <Empty>활동 데이터가 없습니다.</Empty>
          )}
        </Panel>
      </>
    )
  }

  function renderAdminHome() {
    const totals = overview.totals || overview

    return (
      <>
        <h1 className="page-title">
          저장소 통계
        </h1>

        <div className="reconcile-row">
          <button
            className="secondary-button"
            onClick={() => setAdminRepoReload((count) => count + 1)}
          >
            새로고침
          </button>

          {MANAGER_ROLES.includes(role) && (
            <>
              <button
                className="secondary-button"
                disabled={
                  busy ||
                  ['PENDING', 'RUNNING'].includes(reconcileRun?.status)
                }
                onClick={() =>
                  mutate(
                    'POST',
                    '/api/admin/reconcile',
                    undefined,
                    'GitHub에서 최근 활동을 다시 확인합니다. 몇 분 뒤 새로고침해 주세요.'
                  )
                }
              >
                GitHub과 다시 맞추기
              </button>
              <span className="muted">
                {reconcileSummary(reconcileRun)}
              </span>
            </>
          )}
        </div>

        <div className="metric-grid">
          <Metric
            title="Commit"
            value={totals.commits}
          />
          <Metric
            title="PR"
            value={totals.prs}
          />
          <Metric
            title="Issue"
            value={totals.issues}
          />
          <Metric
            title="리뷰"
            value={totals.reviews}
          />
          <Metric
            title="등록 저장소"
            value={totals.repos}
          />
          <Metric
            title="참여자"
            value={totals.contributors}
          />
        </div>

        <Panel
          title="저장소 목록"
        >
          <div className="form-grid">
            <label>
              상태
              <select
                value={filters.status}
                onChange={(event) =>
                  setFilters({
                    ...filters,
                    status: event.target.value,
                  })
                }
              >
                <option value="LINKED">수집 중</option>
                <option value="UNLINKED">제외됨</option>
                <option value="">전체</option>
              </select>
            </label>

            <label>
              사업·프로그램
              <select
                value={filters.program_id}
                onChange={(event) =>
                  setFilters({
                    ...filters,
                    program_id:
                      event.target.value,
                  })
                }
              >
                <option value="">전체</option>

                {adminPrograms.map((program) => (
                  <option
                    key={program.id}
                    value={program.id}
                  >
                    {program.business} /
                    {program.name}
                  </option>
                ))}
              </select>
            </label>

            <label>
              팀
              <select
                value={filters.team_id}
                onChange={(event) =>
                  setFilters({
                    ...filters,
                    team_id:
                      event.target.value,
                  })
                }
              >
                <option value="">전체</option>

                {adminTeams.map((team) => (
                  <option
                    key={team.id}
                    value={team.id}
                  >
                    {team.name}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <DataTable
            headers={[
              '저장소',
              '프로그램',
              '팀(설치 계정)',
              '상태',
              'Commit',
              'PR',
              'Issue',
              '참여자',
              '최근 활동',
            ]}
            rows={adminRepos.map((repo) => [
              <button
                key="repo"
                className="link-button"
                onClick={() => {
                  const id = String(repo.repo_id)

                  if (id === selectedAdminRepo) {
                    setAdminRepoReload((count) => count + 1)
                  } else {
                    setAdminRepoDetail(null)
                    setSelectedAdminRepo(id)
                  }

                  document
                    .getElementById('admin-repo-detail')
                    ?.scrollIntoView({ behavior: 'smooth' })
                }}
              >
                {repo.full_name || repo.name || '-'}
              </button>,
              repo.program_name || '-',
              repo.team_name || repo.account_login || '-',
              labelOf(REPO_STATUS, repo.status),
              numberOf(repo, 'commits'),
              numberOf(repo, 'prs'),
              numberOf(repo, 'issues'),
              numberOf(repo, 'contributors'),
              formatDate(repo.last_activity_at),
            ])}
          />
        </Panel>

        <div id="admin-repo-detail">
          {renderAdminRepoDetail()}
        </div>
      </>
    )
  }

  function renderAdminRepoDetail() {
    const detail = adminRepoDetail

    return (
      <Panel
        title="저장소 상세"
      >
        <div className="form-grid">
          <label>
            저장소
            <select
              value={selectedAdminRepo}
              onChange={(event) => {
                setAdminRepoDetail(null)
                setSelectedAdminRepo(event.target.value)
              }}
            >
              <option value="">선택</option>

              {adminRepos.map((repo) => (
                <option
                  key={repo.repo_id}
                  value={repo.repo_id}
                >
                  {repo.full_name}
                </option>
              ))}
            </select>
          </label>
        </div>

        {detail && (
          <>
            <div className="form-grid">
              <label>
                사업·프로그램
                <select
                  value={detail.program_id ?? ''}
                  disabled={!STATS_ROLES.includes(role) || busy}
                  onChange={async (event) => {
                    const value = event.target.value
                    const saved = await mutate(
                      'PATCH',
                      `/api/admin/repos/${encodeURIComponent(detail.repo_id)}`,
                      { program_id: value ? Number(value) : null },
                      value
                        ? '저장소를 프로그램에 지정했습니다.'
                        : '저장소의 프로그램 지정을 해제했습니다.'
                    )

                    if (saved) {
                      setAdminRepoReload((count) => count + 1)
                    }
                  }}
                >
                  <option value="">지정 안 함</option>

                  {adminPrograms.map((program) => (
                    <option key={program.id} value={program.id}>
                      {program.year} · {program.business} /{' '}
                      {program.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div className="metric-grid">
              <Metric title="Commit" value={detail.commits} />
              <Metric title="최근 7일 Commit" value={detail.commits_7d} />
              <Metric
                title="PR (병합)"
                value={`${numberOf(detail, 'prs')} (${numberOf(detail, 'prs_merged')})`}
              />
              <Metric
                title="Issue (열림)"
                value={`${numberOf(detail, 'issues')} (${numberOf(detail, 'issues_open')})`}
              />
              <Metric title="리뷰" value={detail.reviews} />
              <Metric title="참여자" value={detail.contributors} />
            </div>

            <h3 className="detail-heading">주간 활동 (최근 12주)</h3>
            <DataTable
              headers={['주 시작(월)', 'Commit', 'PR', 'Issue', '리뷰']}
              rows={(detail.weekly || []).map((week) => [
                week.week_start,
                week.commits,
                week.prs,
                week.issues,
                numberOf(week, 'reviews'),
              ])}
            />

            <h3 className="detail-heading">참여자별</h3>
            <DataTable
              headers={['GitHub', 'Commit', 'PR', 'Issue', '리뷰', '최근 활동']}
              rows={(detail.by_actor || []).map((actor) => [
                actor.name ? `${actor.login} (${actor.name})` : actor.login,
                actor.commits,
                actor.prs,
                actor.issues,
                numberOf(actor, 'reviews'),
                formatDate(actor.last_activity_at),
              ])}
            />

            <h3 className="detail-heading">최근 활동 (30건)</h3>
            <DataTable
              headers={['시각', '종류', '제목', '작성자', '상태']}
              rows={(detail.recent || []).map((item) => {
                const link = safeLink(item.url)
                const label =
                  item.kind === 'REVIEW'
                    ? `PR #${item.parent_ref} 리뷰`
                    : item.title || item.ref

                return [
                  formatDate(item.occurred_at),
                  ACTIVITY_KIND[item.kind] || item.kind,
                  link ? (
                    <a
                      key="title"
                      href={link}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {label}
                    </a>
                  ) : (
                    label
                  ),
                  item.actor_login || '-',
                  labelOf(ITEM_STATE, item.state),
                ]
              })}
            />
          </>
        )}
      </Panel>
    )
  }

  function renderPrograms() {
    const editing = programForm.id !== null

    return (
      <>
        <h1 className="page-title">
          사업·프로그램 관리
        </h1>

        <Panel
          title={
            editing
              ? '프로그램 수정'
              : '프로그램 추가'
          }
        >
          <form
            className="form-grid"
            onSubmit={async (event) => {
              event.preventDefault()

              const saved = await mutate(
                editing ? 'PATCH' : 'POST',
                editing
                  ? `/api/admin/programs/${programForm.id}`
                  : '/api/admin/programs',
                {
                  year: Number(programForm.year),
                  business: programForm.business,
                  name: programForm.name,
                  is_open: programForm.is_open,
                },
                '프로그램 정보가 저장되었습니다.'
              )

              if (saved) {
                setProgramForm({ ...EMPTY_PROGRAM })
              }
            }}
          >
            <label>
              연도
              <input
                required
                type="number"
                min="2000"
                max="2100"
                value={programForm.year}
                onChange={(event) =>
                  setProgramForm({
                    ...programForm,
                    year: event.target.value,
                  })
                }
              />
            </label>

            <label>
              사업명
              <input
                required
                value={programForm.business}
                onChange={(event) =>
                  setProgramForm({
                    ...programForm,
                    business: event.target.value,
                  })
                }
              />
            </label>

            <label>
              프로그램명
              <input
                required
                value={programForm.name}
                onChange={(event) =>
                  setProgramForm({
                    ...programForm,
                    name: event.target.value,
                  })
                }
              />
            </label>

            <label className="checkbox-field">
              <input
                type="checkbox"
                checked={programForm.is_open}
                onChange={(event) =>
                  setProgramForm({
                    ...programForm,
                    is_open:
                      event.target.checked,
                  })
                }
              />
              모집 중
            </label>

            <button
              className="primary-button"
              disabled={busy}
            >
              저장
            </button>

            {editing && (
              <button
                type="button"
                className="secondary-button"
                onClick={() =>
                  setProgramForm({ ...EMPTY_PROGRAM })
                }
              >
                취소
              </button>
            )}
          </form>
        </Panel>

        <Panel title="프로그램 목록">
          {adminPrograms.map((program) => (
            <div
              className="list-row"
              key={program.id}
            >
              <div>
                <strong>
                  {program.year} ·
                  {program.business} /
                  {program.name}
                </strong>
                <small>
                  {program.is_open
                    ? '모집 중'
                    : '모집 종료'}
                  {' · 저장소 '}
                  {program.repos ?? 0}개
                </small>
              </div>

              <button
                className="secondary-button"
                onClick={() =>
                  setProgramForm({
                    id: program.id,
                    year: program.year,
                    business: program.business,
                    name: program.name,
                    is_open: program.is_open,
                  })
                }
              >
                수정
              </button>
            </div>
          ))}

          {adminPrograms.length === 0 && (
            <Empty>등록된 프로그램이 없습니다.</Empty>
          )}
        </Panel>
      </>
    )
  }

  function renderApprovals() {
    return (
      <>
        <h1 className="page-title">팀 승인</h1>

        <Panel
          title="팀 승인·반려"
          description="승인한 팀은 공개 화면에 나옵니다."
        >
          {adminTeams.map((team) => (
            <div
              className="list-row"
              key={team.id}
            >
              <div>
                <strong>{team.name}</strong>
                <small>
                  상태: {labelOf(TEAM_STATUS, team.status)}
                </small>
              </div>

              <div className="button-group">
                <button
                  className="secondary-button"
                  disabled={busy}
                  onClick={() =>
                    mutate(
                      'PATCH',
                      `/api/admin/teams/${team.id}`,
                      { status: 'APPROVED' },
                      '팀을 승인했습니다.'
                    )
                  }
                >
                  승인
                </button>

                <button
                  className="danger-button"
                  disabled={busy}
                  onClick={() =>
                    mutate(
                      'PATCH',
                      `/api/admin/teams/${team.id}`,
                      { status: 'REJECTED' },
                      '팀을 반려했습니다.'
                    )
                  }
                >
                  반려
                </button>
              </div>
            </div>
          ))}

          {adminTeams.length === 0 && (
            <Empty>
              준비 중인 기능입니다.
            </Empty>
          )}
        </Panel>
      </>
    )
  }

  function renderBanners() {
    const editing = bannerForm.id !== null

    function save(event) {
      event.preventDefault()

      if (!safeLink(bannerForm.link_url)) {
        setError(
          '링크는 / 또는 https://로 시작해야 합니다.'
        )
        return
      }

      if (
        bannerForm.starts_on &&
        bannerForm.ends_on &&
        bannerForm.starts_on > bannerForm.ends_on
      ) {
        setError('배너 노출 기간이 올바르지 않습니다.')
        return
      }

      mutate(
        editing ? 'PATCH' : 'POST',
        editing
          ? `/api/admin/banners/${bannerForm.id}`
          : '/api/admin/banners',
        {
          title: bannerForm.title,
          body: bannerForm.body,
          image: bannerForm.image,
          link_url: bannerForm.link_url,
          program_id: bannerForm.program_id
            ? Number(bannerForm.program_id)
            : null,
          sort_order: Number(bannerForm.sort_order),
          starts_on: bannerForm.starts_on || null,
          ends_on: bannerForm.ends_on || null,
          is_active: bannerForm.is_active,
        },
        '배너를 저장했습니다.'
      )
    }

    function change(key, value) {
      setBannerForm({
        ...bannerForm,
        [key]: value,
      })
    }

    return (
      <>
        <h1 className="page-title">배너 관리</h1>

        <Panel title={editing ? '배너 수정' : '배너 추가'}>
          <form
            className="form-grid"
            onSubmit={save}
          >
            <label>
              제목
              <input
                required
                value={bannerForm.title}
                onChange={(event) =>
                  change('title', event.target.value)
                }
              />
            </label>

            <label>
              설명
              <input
                value={bannerForm.body}
                onChange={(event) =>
                  change('body', event.target.value)
                }
              />
            </label>

            <label>
              이미지
              <select
                value={bannerForm.image}
                onChange={(event) =>
                  change('image', event.target.value)
                }
              >
                <option value="">기본 배경</option>

                {BANNER_FILES.map((file) => (
                  <option
                    key={file}
                    value={file}
                  >
                    {file}
                  </option>
                ))}
              </select>
            </label>

            <label>
              링크
              <input
                required
                value={bannerForm.link_url}
                onChange={(event) =>
                  change('link_url', event.target.value)
                }
              />
            </label>

            <label>
              노출 순서
              <input
                type="number"
                min="0"
                value={bannerForm.sort_order}
                onChange={(event) =>
                  change(
                    'sort_order',
                    event.target.value
                  )
                }
              />
            </label>

            <label>
              노출 시작일
              <input
                type="date"
                value={bannerForm.starts_on}
                onChange={(event) =>
                  change(
                    'starts_on',
                    event.target.value
                  )
                }
              />
            </label>

            <label>
              노출 종료일
              <input
                type="date"
                value={bannerForm.ends_on}
                onChange={(event) =>
                  change(
                    'ends_on',
                    event.target.value
                  )
                }
              />
            </label>

            <label className="checkbox-field">
              <input
                type="checkbox"
                checked={bannerForm.is_active}
                onChange={(event) =>
                  change(
                    'is_active',
                    event.target.checked
                  )
                }
              />
              배너 켜기
            </label>

            <div className="button-group">
              <button
                className="primary-button"
                disabled={busy}
              >
                저장
              </button>

              <button
                type="button"
                className="secondary-button"
                onClick={() =>
                  setBannerForm({
                    ...EMPTY_BANNER,
                  })
                }
              >
                새 배너
              </button>
            </div>
          </form>

          <div
            className="banner-preview"
            style={
              safeBanner(bannerForm.image)
                ? {
                    backgroundImage:
                      `linear-gradient(90deg,` +
                      `rgba(15,41,83,.85),` +
                      `rgba(15,41,83,.25)),` +
                      `url("${safeBanner(
                        bannerForm.image
                      )}")`,
                  }
                : undefined
            }
          >
            <h2>
              {bannerForm.title ||
                '배너 미리보기'}
            </h2>
            <p>{bannerForm.body}</p>
          </div>
        </Panel>

        <Panel title="등록된 배너">
          {adminBanners.map((banner) => (
            <div
              className="list-row"
              key={banner.id}
            >
              <div>
                <strong>{banner.title}</strong>
                <small>
                  순서 {banner.sort_order}
                  {' · '}
                  {banner.is_active
                    ? '켜짐'
                    : '꺼짐'}
                </small>
              </div>

              <div className="button-group">
                <button
                  className="secondary-button"
                  onClick={() =>
                    setBannerForm({
                      ...EMPTY_BANNER,
                      ...banner,
                    })
                  }
                >
                  수정
                </button>

                <button
                  className="secondary-button"
                  disabled={busy}
                  onClick={() =>
                    mutate(
                      'PATCH',
                      `/api/admin/banners/${banner.id}`,
                      {
                        is_active:
                          !banner.is_active,
                      },
                      '노출 상태를 변경했습니다.'
                    )
                  }
                >
                  켜기/끄기
                </button>

                <button
                  className="danger-button"
                  disabled={busy}
                  onClick={() => {
                    if (
                      window.confirm(
                        '배너를 삭제하시겠습니까?'
                      )
                    ) {
                      mutate(
                        'DELETE',
                        `/api/admin/banners/${banner.id}`,
                        undefined,
                        '배너를 삭제했습니다.'
                      )
                    }
                  }}
                >
                  삭제
                </button>
              </div>
            </div>
          ))}

          {adminBanners.length === 0 && (
            <Empty>준비 중인 기능입니다.</Empty>
          )}
        </Panel>
      </>
    )
  }

  function renderAudit() {
    return (
      <>
        <h1 className="page-title">감사 기록</h1>

        <Panel title="작업 기록">
          <DataTable
            headers={[
              '시각',
              '작업자',
              '행위',
              '대상',
            ]}
            rows={auditLogs.map((log) => [
              formatDate(log.created_at || log.occurred_at),
              /^deleted:\d+$/.test(log.actor_login || '')
                ? `삭제된 운영자 #${log.actor_login.slice(8)}`
                : log.actor_login || log.actor || '-',
              labelOf(AUDIT_ACTIONS, log.action),
              formatAuditTarget(log.target || log.resource),
            ])}
          />
        </Panel>
      </>
    )
  }

  function renderNotFound() {
    return (
      <Panel title="페이지를 찾을 수 없습니다.">
        <button
          className="secondary-button"
          onClick={() => navigate('/')}
        >
          홈으로 이동
        </button>
      </Panel>
    )
  }

  function renderAdminEntry() {
    const user = session?.user
    const operator = STATS_ROLES.includes(user?.role)
    const stage = adminFlow.stage

    if (operator && !stage) {
      return (
        <>
          <h1 className="page-title">운영자 로그인</h1>
          <Panel title={`${user.name || user.login} · ${ROLE_LABELS[user.role]}로 로그인되어 있습니다.`}>
            <div className="button-group">
              <button className="primary-button" onClick={() => navigate('/admin')}>
                관리자 화면으로
              </button>
              <button className="secondary-button" onClick={logout}>
                로그아웃
              </button>
            </div>
          </Panel>
        </>
      )
    }

    return (
      <>
        <h1 className="page-title">운영자 로그인</h1>

        {!stage && (
          <Panel
            title="ID와 비밀번호"
          >
            <form
              className="form-grid"
              onSubmit={(event) => {
                event.preventDefault()
                adminStep('/auth/admin/login', {
                  username: adminLogin.username,
                  password: adminLogin.password,
                }).then(() => setAdminLogin({ ...adminLogin, password: '' }))
              }}
            >
              <label>
                ID
                <input
                  required
                  autoComplete="username"
                  value={adminLogin.username}
                  onChange={(event) =>
                    setAdminLogin({ ...adminLogin, username: event.target.value })
                  }
                />
              </label>
              <label>
                비밀번호
                <input
                  required
                  type="password"
                  autoComplete="current-password"
                  value={adminLogin.password}
                  onChange={(event) =>
                    setAdminLogin({ ...adminLogin, password: event.target.value })
                  }
                />
              </label>
              <button className="primary-button" disabled={busy}>
                다음
              </button>
            </form>
          </Panel>
        )}

        {stage === 'PASSWORD_CHANGE' && (
          <Panel
            title="비밀번호 변경"
            description="계속하려면 새 비밀번호로 바꿔 주세요."
          >
            <ul className="rule-list">
              {PASSWORD_RULES.map((rule) => (
                <li key={rule}>{rule}</li>
              ))}
            </ul>
            <form
              className="form-grid"
              onSubmit={(event) => {
                event.preventDefault()
                submitAdminPassword()
              }}
            >
              <label>
                임시 비밀번호
                <input
                  required
                  type="password"
                  autoComplete="current-password"
                  value={adminPassword.current}
                  onChange={(event) =>
                    setAdminPassword({ ...adminPassword, current: event.target.value })
                  }
                />
              </label>
              <label>
                새 비밀번호
                <input
                  required
                  type="password"
                  minLength={12}
                  autoComplete="new-password"
                  value={adminPassword.next}
                  onChange={(event) =>
                    setAdminPassword({ ...adminPassword, next: event.target.value })
                  }
                />
              </label>
              <label>
                새 비밀번호 확인
                <input
                  required
                  type="password"
                  minLength={12}
                  autoComplete="new-password"
                  value={adminPassword.confirm}
                  onChange={(event) =>
                    setAdminPassword({ ...adminPassword, confirm: event.target.value })
                  }
                />
              </label>
              <button className="primary-button" disabled={busy}>
                비밀번호 바꾸기
              </button>
            </form>
          </Panel>
        )}

        {stage === 'OTP_SETUP' && (
          <Panel
            title="OTP 등록"
            description="Google Authenticator 같은 OTP 앱으로 QR 코드를 찍고, 앱에 나온 6자리 코드를 넣으세요."
          >
            {otpSetup ? (
              <div className="otp-setup">
                <img src={otpSetup.qr} alt="OTP 등록 QR 코드" width={220} height={220} />
                <p>
                  QR을 찍을 수 없으면 앱에 이 키를 직접 넣으세요: <code>{otpSetup.secret}</code>
                </p>
              </div>
            ) : (
              <Empty>불러오는 중...</Empty>
            )}
            {renderOtpForm('/auth/admin/otp/setup', '등록하고 로그인')}
          </Panel>
        )}

        {stage === 'OTP' && (
          <Panel title="OTP 코드" description="OTP 앱에 나온 6자리 코드를 넣으세요.">
            {renderOtpForm('/auth/admin/otp', '로그인')}
          </Panel>
        )}

        {stage && (
          <button
            className="secondary-button"
            onClick={async () => {
              // 단계 세션의 CSRF로 서버 세션까지 끝낸다 (공용 PC에서 다음 사람이 이어서 쓰지 못하게)
              try {
                await api('/auth/logout', { method: 'POST', csrf: adminFlow.csrf })
              } catch {
                // 이미 끝난 세션이어도 화면은 처음으로
              }
              setAdminFlow({ stage: null, csrf: '' })
              setAdminPassword({ current: '', next: '', confirm: '' })
              setAdminOtp('')
              setOtpSetup(null)
            }}
          >
            처음부터 다시
          </button>
        )}
      </>
    )
  }

  function renderOtpForm(url, label) {
    return (
      <form
        className="form-grid"
        onSubmit={(event) => {
          event.preventDefault()
          adminStep(url, { code: adminOtp.trim() }).then(() => setAdminOtp(''))
        }}
      >
        <label>
          6자리 코드
          <input
            required
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]{6}"
            maxLength={6}
            value={adminOtp}
            onChange={(event) => setAdminOtp(event.target.value.replace(/[^0-9]/g, ''))}
          />
        </label>
        <button className="primary-button" disabled={busy}>
          {label}
        </button>
      </form>
    )
  }

  function renderOperators() {
    const today = kstToday()
    const latest = kstYearsLater(3)
    const statusOf = (account) =>
      [
        account.disabled && '비활성',
        account.expired && '만료',
        account.locked && '잠김',
        account.must_change_password &&
          (isPast(account.temp_password_expires_at) ? '임시 비밀번호 만료' : '임시 비밀번호'),
        !account.otp_enabled && 'OTP 미등록',
      ]
        .filter(Boolean)
        .join(', ') || '정상'
    const expiryOf = (account) =>
      account.expires_at
        ? `${lastUsableDay(account.expires_at)}까지`
        : '기한 없음'

    return (
      <>
        <h1 className="page-title">운영자 계정</h1>

        {issuedPassword && (
          <Panel
            title="임시 비밀번호"
            description="창을 닫으면 다시 볼 수 없으니 계정 사용자에게 직접 전달하세요. 발급 후 3일 안에 첫 로그인을 해야 합니다."
          >
            <p>
              {issuedPassword.username && <>ID <code>{issuedPassword.username}</code> · </>}
              임시 비밀번호 <code>{issuedPassword.password}</code>
            </p>
            <button className="secondary-button" onClick={() => setIssuedPassword(null)}>
              닫기
            </button>
          </Panel>
        )}

        <Panel title="관리자·교수 ID 만들기">
          <form
            className="form-grid"
            onSubmit={async (event) => {
              event.preventDefault()
              const { expires_on: expiresOn, ...account } = operatorForm
              const saved = await operatorAction(
                'POST',
                '/api/admin/operators',
                expiresOn ? { ...account, expires_on: expiresOn } : account,
                `${operatorForm.username} 계정을 만들었습니다.`
              )
              if (saved) setOperatorForm({ username: '', name: '', role: 'ADMIN', expires_on: '' })
            }}
          >
            <label>
              ID
              <input
                required
                pattern="[a-z][a-z0-9._\-]{3,31}"
                title="영문 소문자로 시작하는 4~32자 (영문 소문자, 숫자, . _ -)"
                placeholder="영문 소문자 4~32자"
                value={operatorForm.username}
                onChange={(event) =>
                  setOperatorForm({ ...operatorForm, username: event.target.value.toLowerCase() })
                }
              />
            </label>
            <label>
              이름
              <input
                required
                maxLength={50}
                value={operatorForm.name}
                onChange={(event) => setOperatorForm({ ...operatorForm, name: event.target.value })}
              />
            </label>
            <div className="form-field">
              <span className="form-field-label">직위</span>
              <Dropdown
                label="직위"
                value={operatorForm.role}
                options={['ADMIN', 'PROFESSOR'].map(roleOption)}
                onChange={(next) => setOperatorForm({ ...operatorForm, role: next })}
              />
            </div>
            <label>
              만료일 (선택)
              <input
                type="date"
                min={today}
                max={latest}
                value={operatorForm.expires_on}
                onChange={(event) =>
                  setOperatorForm({ ...operatorForm, expires_on: event.target.value })
                }
              />
            </label>
            <button className="primary-button" disabled={busy}>
              만들기
            </button>
          </form>
        </Panel>

        <Panel title="계정 목록">
          <div className="operator-list">
            <DataTable
              headers={['ID', '이름', '직위', '상태', '만료일', '마지막 로그인', '관리']}
              rows={operatorAccounts.map((account) => {
                const fixed = account.role === 'SUPER_ADMIN' || account.id === session?.user?.id
                const edit = operatorEdit?.id === account.id ? operatorEdit : null
                const url = `/api/admin/operators/${account.id}`
                const finish = (saved, focus) => {
                  if (!saved) return
                  if (focus) focusAfterRender.current = `${focus}-${account.id}`
                  setOperatorEdit(null)
                }
                const cancel = (focus) => {
                  focusAfterRender.current = `${focus}-${account.id}`
                  setOperatorEdit(null)
                }

                return [
                  account.username,
                  account.name || '-',
                  fixed ? (
                    <RoleChip key="role" role={account.role} />
                  ) : (
                    <Dropdown
                      key="role"
                      compact
                      label={`${account.username} 직위`}
                      value={account.role}
                      options={['ADMIN', 'PROFESSOR'].map(roleOption)}
                      disabled={busy}
                      onChange={(next) =>
                        operatorAction(
                          'PATCH',
                          url,
                          { role: next },
                          `${account.username}의 직위를 ${ROLE_LABELS[next]}(으)로 바꿨습니다.`
                        )
                      }
                    />
                  ),
                  statusOf(account),
                  edit?.mode === 'expiry' ? (
                    <div className="inline-edit" key="expiry">
                      <input
                        autoFocus
                        type="date"
                        className="cell-input"
                        aria-label={`${account.username} 만료일`}
                        min={today}
                        max={latest}
                        value={edit.expires_on}
                        onChange={(event) =>
                          setOperatorEdit({ ...edit, expires_on: event.target.value })
                        }
                      />
                      <button
                        type="button"
                        className="primary-button small-button"
                        disabled={busy || !edit.expires_on}
                        onClick={async () =>
                          finish(
                            await operatorAction(
                              'PATCH',
                              url,
                              { expires_on: edit.expires_on },
                              `${account.username}의 만료일을 ${edit.expires_on}(으)로 정했습니다.`
                            ),
                            'expiry'
                          )
                        }
                      >
                        저장
                      </button>
                      <button
                        type="button"
                        className="secondary-button small-button"
                        disabled={busy}
                        onClick={async () =>
                          finish(
                            await operatorAction(
                              'PATCH',
                              url,
                              { expires_on: null },
                              `${account.username}의 만료일을 해제했습니다.`
                            ),
                            'expiry'
                          )
                        }
                      >
                        기한 없음
                      </button>
                      <button
                        type="button"
                        className="secondary-button small-button"
                        onClick={() => cancel('expiry')}
                      >
                        취소
                      </button>
                    </div>
                  ) : (
                    expiryOf(account)
                  ),
                  account.last_login_at ? formatDate(account.last_login_at) : '-',
                  fixed ? (
                    '-'
                  ) : edit?.mode === 'delete' ? (
                    <div className="inline-confirm" key="confirm">
                      <span>{account.username} 계정을 삭제할까요? 되돌릴 수 없습니다.</span>
                      <button
                        type="button"
                        className="danger-button small-button"
                        disabled={busy}
                        onClick={async () =>
                          finish(
                            await operatorAction(
                              'DELETE',
                              url,
                              undefined,
                              `${account.username} 계정을 삭제했습니다.`
                            )
                          )
                        }
                      >
                        삭제
                      </button>
                      <button
                        autoFocus
                        type="button"
                        className="secondary-button small-button"
                        onClick={() => cancel('delete')}
                      >
                        취소
                      </button>
                    </div>
                  ) : (
                    <div className="button-group" key="actions">
                      <button
                        className="secondary-button small-button"
                        disabled={busy}
                        onClick={() =>
                          operatorAction(
                            'POST',
                            `${url}/reset-password`,
                            undefined,
                            `${account.username}의 임시 비밀번호를 다시 발급했습니다.`,
                            account.username
                          )
                        }
                      >
                        임시 비밀번호 재발급
                      </button>
                      <button
                        className="secondary-button small-button"
                        disabled={busy}
                        onClick={() =>
                          operatorAction(
                            'POST',
                            `${url}/reset-otp`,
                            undefined,
                            `${account.username}의 OTP를 초기화하고 임시 비밀번호를 새로 발급했습니다.`,
                            account.username
                          )
                        }
                      >
                        OTP·비밀번호 초기화
                      </button>
                      <button
                        className="secondary-button small-button"
                        data-focus={`expiry-${account.id}`}
                        disabled={busy}
                        onClick={() =>
                          setOperatorEdit({
                            id: account.id,
                            mode: 'expiry',
                            expires_on: lastUsableDay(account.expires_at) || '',
                          })
                        }
                      >
                        만료일
                      </button>
                      <button
                        className="secondary-button small-button"
                        disabled={busy}
                        onClick={() =>
                          operatorAction(
                            'PATCH',
                            url,
                            { disabled: !account.disabled },
                            account.disabled
                              ? `${account.username}을(를) 활성화했습니다.`
                              : `${account.username}을(를) 비활성화했습니다.`
                          )
                        }
                      >
                        {account.disabled ? '활성화' : '비활성화'}
                      </button>
                      <button
                        className="danger-button small-button"
                        data-focus={`delete-${account.id}`}
                        disabled={busy}
                        onClick={() => setOperatorEdit({ id: account.id, mode: 'delete' })}
                      >
                        삭제
                      </button>
                    </div>
                  ),
                ]
              })}
            />
          </div>
        </Panel>
      </>
    )
  }

  function renderSignup() {
    const roleChoice = signupRoleChoice(session)
    const isStudent =
      (roleChoice ? signupForm.role : session?.user?.role) === 'STUDENT'
    const consentRequired = Boolean(session?.consent_required)
    const login = session?.user?.login || ''
    const steps = roleChoice ? ['role', 'info', 'consent'] : ['info', 'consent']
    const stepBadge = (step) => (
      <span className="signup-step-num" aria-hidden="true">
        {steps.indexOf(step) + 1}
      </span>
    )
    const consentDoc = (
      <div className="signup-consent-doc">
        <p className="signup-consent-lead">{SIGNUP_CONSENT_LEAD}</p>

        {SIGNUP_CONSENT.map((section, index) => (
          <div
            className={
              section.important
                ? 'signup-consent-block signup-consent-important'
                : 'signup-consent-block'
            }
            key={section.heading}
          >
            <h3 className="signup-consent-heading">
              {index + 1}. {section.heading}
            </h3>
            <ul className="signup-consent-items">
              {section.items.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    )
    const roleOptions = [
      {
        value: 'STUDENT',
        title: '학생',
        description: '사업에 참여하는 학생입니다. 학번이 필요합니다.',
        icon: (
          <>
            <path d="M12 4 2 9l10 5 10-5-10-5Z" />
            <path d="M6 11.5V16c0 1.7 2.7 3 6 3s6-1.3 6-3v-4.5" />
            <path d="M22 9v6" />
          </>
        ),
      },
      {
        value: 'GUEST',
        title: '일반',
        description: '교수·직원 등. 교수는 일반으로 가입하면 관리자가 교수로 바꿔 드립니다.',
        icon: (
          <>
            <circle cx="12" cy="8" r="3.5" />
            <path d="M5 20c0-3.6 3.1-6 7-6s7 2.4 7 6" />
          </>
        ),
      },
    ]

    return (
      <div className="signup-page">
        <form
          className="signup-card"
          aria-labelledby="signup-title"
          onSubmit={(event) => {
            event.preventDefault()
            submitSignup()
          }}
        >
          <div className="signup-header">
            <div className="signup-header-top">
              <h1 id="signup-title" className="signup-title">
                회원가입
              </h1>

              {login && (
                <p className="signup-account">
                  <span className="signup-account-avatar" aria-hidden="true">
                    {login.charAt(0).toUpperCase()}
                  </span>
                  <span className="signup-sr-only">로그인한 계정:</span>
                  <span>GitHub</span>
                  <span className="signup-account-dot" aria-hidden="true">
                    ·
                  </span>
                  <strong className="signup-account-login">{login}</strong>
                </p>
              )}
            </div>

            {!roleChoice && (
              <p className="signup-subtitle">
                {session?.registered
                  ? '이미 가입한 계정입니다. 계속 이용하려면 가입 정보를 확인하고 개인정보 수집·이용에 동의해 주세요.'
                  : '가입 정보가 더 필요합니다. 빠진 정보를 채우고 저장해 주세요.'}
              </p>
            )}
          </div>

          {roleChoice && (
            <div className="signup-section">
              <fieldset className="signup-fieldset" aria-describedby="signup-role-help">
                <legend className="signup-legend">
                  <h2 className="signup-step-title">
                    {stepBadge('role')}
                    가입 구분
                  </h2>
                </legend>
                <p className="signup-section-desc" id="signup-role-help">
                  해당하는 쪽을 고르세요. 가입한 뒤에는 직접 바꿀 수 없습니다.
                </p>

                <div className="signup-role-grid">
                  {roleOptions.map((option) => (
                    <label className="signup-role" key={option.value}>
                      <input
                        type="radio"
                        className="signup-role-input signup-sr-only"
                        name="signup-role"
                        value={option.value}
                        required
                        aria-labelledby={`signup-role-${option.value}`}
                        aria-describedby={`signup-role-${option.value}-desc`}
                        checked={signupForm.role === option.value}
                        onChange={() =>
                          setSignupForm({ ...signupForm, role: option.value })
                        }
                      />
                      <span className="signup-role-card">
                        <span className="signup-role-icon" aria-hidden="true">
                          <svg
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="1.8"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            {option.icon}
                          </svg>
                        </span>
                        <span className="signup-role-check" aria-hidden="true">
                          <svg
                            viewBox="0 0 16 16"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="2.2"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <path d="M3.5 8.5 6.5 11.5 12.5 4.5" />
                          </svg>
                        </span>
                        <span
                          className="signup-role-title"
                          id={`signup-role-${option.value}`}
                        >
                          {option.title}
                        </span>
                        <span
                          className="signup-role-desc"
                          id={`signup-role-${option.value}-desc`}
                        >
                          {option.description}
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              </fieldset>
            </div>
          )}

          <div className="signup-section">
            <h2 className="signup-step-title">
              {stepBadge('info')}
              기본 정보
            </h2>

            <div className="signup-fields">
              <div className="signup-field">
                <label className="signup-label" htmlFor="signup-name">
                  이름
                </label>
                <input
                  id="signup-name"
                  className="signup-input"
                  required
                  maxLength={50}
                  autoComplete="name"
                  value={signupForm.name}
                  onChange={(event) =>
                    setSignupForm({ ...signupForm, name: event.target.value })
                  }
                />
              </div>

              <div className="signup-field">
                <label className="signup-label" htmlFor="signup-department">
                  {isStudent ? '학과' : '학과(소속)'}
                </label>
                <input
                  id="signup-department"
                  className="signup-input"
                  required
                  maxLength={50}
                  placeholder="예: 컴퓨터공학과"
                  value={signupForm.department}
                  onChange={(event) =>
                    setSignupForm({ ...signupForm, department: event.target.value })
                  }
                />
              </div>

              {isStudent && (
                <div className="signup-field signup-field-wide">
                  <label className="signup-label" htmlFor="signup-student-id">
                    학번
                  </label>
                  <input
                    id="signup-student-id"
                    className="signup-input signup-input-short"
                    required
                    inputMode="numeric"
                    pattern="[0-9]{6,12}"
                    title="숫자 6~12자리"
                    aria-describedby="signup-student-id-help"
                    value={signupForm.student_id}
                    onChange={(event) =>
                      setSignupForm({ ...signupForm, student_id: event.target.value.trim() })
                    }
                  />
                  <p className="signup-help" id="signup-student-id-help">
                    숫자 6~12자리
                  </p>
                </div>
              )}
            </div>

          </div>

          <div className="signup-section">
            <h2 className="signup-step-title" id="signup-consent-title">
              {stepBadge('consent')}
              개인정보 수집·이용 동의
            </h2>

            {consentRequired ? (
              <>
                {consentDoc}
                <label className="signup-agree">
                  <input
                    type="checkbox"
                    className="signup-agree-input"
                    required
                    checked={signupForm.consent}
                    onChange={(event) =>
                      setSignupForm({ ...signupForm, consent: event.target.checked })
                    }
                  />
                  <span>
                    <strong className="signup-agree-tag">[필수]</strong> 위 개인정보
                    수집·이용에 동의합니다.
                  </span>
                </label>
              </>
            ) : (
              <>
                <p className="signup-agree-done">
                  이 계정은 이전에 안내한 내용으로 개인정보 수집·이용에 동의했습니다.
                  현재 기준 안내는 아래에서 볼 수 있습니다.
                </p>
                <details className="signup-consent-more">
                  <summary>현재 개인정보 수집·이용 안내 보기</summary>
                  {consentDoc}
                </details>
              </>
            )}
          </div>

          <div className="signup-actions">
            {error && (
              <p className="signup-form-error" role="alert">
                {error}
              </p>
            )}

            <button
              type="submit"
              className="primary-button signup-submit"
              disabled={busy}
            >
              {busy ? '처리 중...' : roleChoice ? '가입 완료' : '저장하고 계속하기'}
            </button>
            <button type="button" className="signup-logout" onClick={logout}>
              취소하고 로그아웃
            </button>
          </div>
        </form>
      </div>
    )
  }

  function renderAdminUsers() {
    const canEdit = MANAGER_ROLES.includes(role)
    const search = userQuery.trim().toLowerCase()
    const direction = userSort.dir === 'asc' ? 1 : -1
    // 빈 값(가입 전, 학번 없음)은 방향과 상관없이 뒤로
    const emptyLast = (left, right) => (left ? -1 : 0) + (right ? 1 : 0)
    const compare = (a, b) => {
      const key = userSort.key
      if (key === 'repos') return direction * ((a.repos ?? 0) - (b.repos ?? 0))
      if (key === 'role') return direction * (ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role))
      if (key === 'registered_at') {
        if (!a.registered_at || !b.registered_at) return emptyLast(a.registered_at, b.registered_at)
        return direction * (Date.parse(a.registered_at) - Date.parse(b.registered_at))
      }
      const left = String(a[key] || '')
      const right = String(b[key] || '')
      if (!left || !right) return emptyLast(left, right)
      return direction * left.localeCompare(right, 'ko', { numeric: true })
    }
    const users = adminUsers
      .filter((user) => {
        if (userRoleFilter !== 'ALL' && user.role !== userRoleFilter) return false
        if (userStatusFilter === 'REGISTERED' && !user.registered_at) return false
        if (userStatusFilter === 'PENDING' && user.registered_at) return false
        if (!search) return true
        return [user.login, user.name, user.student_id, user.department].some((value) =>
          String(value || '').toLowerCase().includes(search)
        )
      })
      .sort(compare)
    const columns = [
      ['login', 'GitHub'],
      ['name', '이름'],
      ['student_id', '학번'],
      ['department', '학과(소속)'],
      ['role', '직위'],
      ['repos', '저장소 수'],
      ['registered_at', '가입일'],
    ]
    const sortBy = (key) =>
      setUserSort((current) =>
        current.key === key
          ? { key, dir: current.dir === 'asc' ? 'desc' : 'asc' }
          : { key, dir: key === 'registered_at' || key === 'repos' ? 'desc' : 'asc' }
      )
    const editField = (field) => (event) =>
      setEditingUser({ ...editingUser, [field]: event.target.value })
    const openUserEdit = (user) => {
      const original = {
        name: user.name || '',
        student_id: user.student_id || '',
        department: user.department || '',
      }
      setEditError('')
      setEditingUser({ id: user.id, ...original, original })
    }
    const closeUserEdit = (user) => {
      focusAfterRender.current = `edit-${user.id}`
      setEditError('')
      setEditingUser(null)
    }

    async function saveUser(user) {
      const { original } = editingUser
      const name = editingUser.name.trim()
      const department = editingUser.department.trim()
      const studentId = editingUser.student_id.trim()
      if (!name || !department) {
        setEditError('이름과 학과(소속)는 비울 수 없습니다.')
        return
      }
      if (studentId && !/^[0-9]{6,12}$/.test(studentId)) {
        setEditError('학번은 숫자 6~12자리입니다.')
        return
      }
      // 연 뒤에 목록이 새로 고쳐져도 내가 바꾼 칸만 보낸다
      const body = {}
      if (name !== original.name) body.name = name
      if (department !== original.department) body.department = department
      if (studentId !== original.student_id) body.student_id = studentId || null
      if (Object.keys(body).length === 0) {
        closeUserEdit(user)
        return
      }
      if (isPreview) {
        setMessage('개발용 미리보기입니다. 실제 데이터는 저장되지 않습니다.')
        return
      }

      setBusy(true)
      setError('')
      setEditError('')
      try {
        await api(`/api/admin/users/${user.id}`, { method: 'PATCH', body, csrf })
        setMessage(`${user.login}의 정보를 저장했습니다.`)
        closeUserEdit(user)
        await refreshAdmin(role)
      } catch (err) {
        setEditError(err.message)
      } finally {
        setBusy(false)
      }
    }

    return (
      <>
        <h1 className="page-title">참여자</h1>

        <Panel title="참여자 목록">
          <div className="list-toolbar">
            <div className="list-search">
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
                <path d="m10.5 10.5 3 3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
              <input
                type="search"
                aria-label="참여자 검색"
                placeholder="GitHub ID, 이름, 학번, 학과"
                value={userQuery}
                onChange={(event) => setUserQuery(event.target.value)}
              />
            </div>
            <Dropdown
              label="직위"
              value={userRoleFilter}
              options={[
                { value: 'ALL', label: '모든 직위' },
                ...['ADMIN', 'PROFESSOR', 'STUDENT', 'GUEST'].map(roleOption),
              ]}
              onChange={setUserRoleFilter}
            />
            <Dropdown
              label="가입 상태"
              value={userStatusFilter}
              options={[
                { value: 'ALL', label: '모든 가입 상태' },
                { value: 'REGISTERED', label: '가입 완료' },
                { value: 'PENDING', label: '가입 전' },
              ]}
              onChange={setUserStatusFilter}
            />
            <span className="list-count" aria-live="polite">
              {users.length === adminUsers.length
                ? `${adminUsers.length}명`
                : `${users.length}명 / 전체 ${adminUsers.length}명`}
            </span>
          </div>

          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  {columns.map(([key, label]) => (
                    <th
                      key={key}
                      aria-sort={
                        userSort.key === key
                          ? userSort.dir === 'asc'
                            ? 'ascending'
                            : 'descending'
                          : 'none'
                      }
                    >
                      <button type="button" className="sort-button" onClick={() => sortBy(key)}>
                        {label}
                        <svg className="sort-icon" viewBox="0 0 12 12" aria-hidden="true">
                          <path className="sort-up" d="M6 1.5 9 5H3Z" />
                          <path className="sort-down" d="M6 10.5 3 7h6Z" />
                        </svg>
                      </button>
                    </th>
                  ))}
                  {canEdit && <th>관리</th>}
                </tr>
              </thead>
              <tbody>
                {users.map((user) => {
                  const editing = editingUser?.id === user.id

                  return (
                    <Fragment key={user.id}>
                    <tr className={editing ? 'is-editing' : undefined}>
                      <td>{user.login}</td>
                      <td>
                        {editing ? (
                          <input
                            autoFocus
                            className="cell-input"
                            aria-label={`${user.login} 이름`}
                            maxLength={50}
                            value={editingUser.name}
                            onChange={editField('name')}
                          />
                        ) : (
                          user.name || '-'
                        )}
                      </td>
                      <td>
                        {editing ? (
                          <input
                            className="cell-input"
                            aria-label={`${user.login} 학번`}
                            inputMode="numeric"
                            maxLength={12}
                            value={editingUser.student_id}
                            onChange={editField('student_id')}
                          />
                        ) : (
                          user.student_id || '-'
                        )}
                      </td>
                      <td>
                        {editing ? (
                          <input
                            className="cell-input"
                            aria-label={`${user.login} 학과(소속)`}
                            maxLength={50}
                            value={editingUser.department}
                            onChange={editField('department')}
                          />
                        ) : (
                          user.department || '-'
                        )}
                      </td>
                      <td>
                        {(user.role_options || []).length > 0 ? (
                          <Dropdown
                            compact
                            label={`${user.login} 직위`}
                            value={user.role}
                            options={user.role_options.map(roleOption)}
                            disabled={busy || editing}
                            onChange={(next) =>
                              mutate(
                                'PATCH',
                                `/api/admin/users/${user.id}`,
                                { role: next },
                                `${user.login}의 직위를 ${ROLE_LABELS[next]}(으)로 바꿨습니다.`
                              )
                            }
                          />
                        ) : (
                          <RoleChip role={user.role} />
                        )}
                      </td>
                      <td>{user.repos ?? 0}</td>
                      <td>
                        {user.registered_at ? (
                          formatDate(user.registered_at)
                        ) : (
                          <span className="muted">가입 전</span>
                        )}
                      </td>
                      {canEdit && (
                        <td>
                          {!user.profile_editable ? (
                            '-'
                          ) : editing ? (
                            <div className="button-group">
                              <button
                                type="button"
                                className="primary-button small-button"
                                disabled={busy}
                                onClick={() => saveUser(user)}
                              >
                                저장
                              </button>
                              <button
                                type="button"
                                className="secondary-button small-button"
                                onClick={() => closeUserEdit(user)}
                              >
                                취소
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="secondary-button small-button"
                              data-focus={`edit-${user.id}`}
                              disabled={busy}
                              onClick={() => openUserEdit(user)}
                            >
                              수정
                            </button>
                          )}
                        </td>
                      )}
                    </tr>
                    {editing && editError && (
                      <tr className="row-error">
                        <td colSpan={columns.length + (canEdit ? 1 : 0)}>
                          <p role="alert">{editError}</p>
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>

          {users.length === 0 && (
            <Empty>
              {adminUsers.length ? '조건에 맞는 참여자가 없습니다.' : '아직 참여자가 없습니다.'}
            </Empty>
          )}
        </Panel>
      </>
    )
  }

  function renderMyRepos() {
    const items = myRepos?.items || []
    const open = programs.filter((program) => program.is_open)

    return (
      <>
        <h1 className="page-title">내 저장소</h1>

        <Panel
          title="사업·프로그램 지정"
          description="저장소마다 참여하는 사업·프로그램을 고르세요."
          action={
            <button
              className="secondary-button"
              onClick={() => githubLogin('/my/repos')}
            >
              GitHub에서 다시 불러오기
            </button>
          }
        >
          {myRepos === null ? (
            <Empty>불러오는 중...</Empty>
          ) : items.length === 0 ? (
            <Empty>
              App이 설치된 내 저장소가 없습니다. 설치 가이드대로 팀 저장소에 App을 설치한 뒤
              'GitHub에서 다시 불러오기'를 누르세요.
            </Empty>
          ) : (
            <DataTable
              headers={['저장소', '사업·프로그램', 'Commit', 'PR', 'Issue', '최근 활동']}
              rows={items.map((repo) => [
                repo.full_name,
                <select
                  key="program"
                  value={repo.program_id ?? ''}
                  disabled={busy}
                  onChange={async (event) => {
                    const value = event.target.value
                    const saved = await mutate(
                      'PATCH',
                      `/api/my/repos/${encodeURIComponent(repo.repo_id)}`,
                      { program_id: value ? Number(value) : null },
                      value
                        ? `${repo.full_name}을(를) 프로그램에 지정했습니다.`
                        : `${repo.full_name}의 프로그램 지정을 해제했습니다.`
                    )

                    if (saved) {
                      refreshMyRepos().catch((err) => setError(err.message))
                    }
                  }}
                >
                  <option value="">지정 안 함</option>

                  {repo.program_id &&
                    !open.some((program) => program.id === repo.program_id) && (
                      <option value={repo.program_id}>
                        {repo.program_name} (모집 종료)
                      </option>
                    )}

                  {open.map((program) => (
                    <option key={program.id} value={program.id}>
                      {program.year} · {program.business} / {program.name}
                    </option>
                  ))}
                </select>,
                numberOf(repo, 'commits'),
                numberOf(repo, 'prs'),
                numberOf(repo, 'issues'),
                formatDate(repo.last_activity_at),
              ])}
            />
          )}

          {myRepos?.checked_at && (
            <p className="muted">
              GitHub에서 확인한 시각: {formatDate(myRepos.checked_at)}. 새로 설치한 저장소가 보이지 않으면
              'GitHub에서 다시 불러오기'를 누르세요.
            </p>
          )}
        </Panel>
      </>
    )
  }

  function renderLoginNeeded() {
    return (
      <Panel title="GitHub로 로그인하세요.">
        <p>
          내 저장소를 보고 사업·프로그램을 지정하려면 GitHub 계정으로 로그인해야 합니다.
        </p>
        <button
          className="primary-button"
          onClick={() => githubLogin('/my/repos')}
        >
          GitHub 로그인
        </button>
      </Panel>
    )
  }

  // 가입 정보나 동의가 빠진 계정은 공개 화면 말고는 가입 화면을 본다
  const signupActive =
    Boolean(session?.profile_required || session?.consent_required) &&
    !PUBLIC_PATHS.includes(path)

  function renderPage() {
    if (!loginChecked) {
      return (
        <div className="loading">
          로그인 상태 확인 중...
        </div>
      )
    }

    // 동의 안내는 학생 화면에만. 공개 화면(설치 가이드, 설치 완료 등)은 그대로 보여 준다
    if (signupActive) {
      return renderSignup()
    }

    if (path === '/') return renderHome()

    if (path === ADMIN_ENTRY) return renderAdminEntry()

    if (path === '/my/repos') {
      if (!session?.user) return renderLoginNeeded()
      if (role === 'GUEST') {
        return (
          <Panel title="일반 계정입니다.">
            일반 계정은 저장소를 프로그램에 지정할 수 없습니다. 사업에 참여하는 학생이라면 운영자에게 학생 계정으로 바꿔 달라고 요청하세요.
          </Panel>
        )
      }
      return renderMyRepos()
    }

    if (path === '/guide/install') {
      return renderGuide()
    }

    if (path === '/teams/public') {
      return renderPublicTeams()
    }

    const adminOnly = path.startsWith('/admin')

    const studentOnly =
      path.startsWith('/student') ||
      /^\/teams\/\d+$/.test(path) ||
      /^\/projects\/\d+$/.test(path)

    const allowed = (ADMIN_PAGE_ROLES[path] || MANAGER_ROLES).includes(role)

    // 운영자가 아니면 관리자 화면이 있다는 것도 드러내지 않는다 (운영자에게는 '권한 없음')
    if (adminOnly && !allowed) {
      return STATS_ROLES.includes(role) ? (
        <Panel title="권한 없음">
          이 화면을 쓸 권한이 없습니다.
        </Panel>
      ) : (
        renderNotFound()
      )
    }

    if (studentOnly && role !== 'STUDENT') {
      return role === 'PUBLIC' ? (
        renderNotFound()
      ) : (
        <Panel title="권한 없음">
          학생 계정으로 로그인해야 이용할 수 있습니다.
        </Panel>
      )
    }

    if (path === '/student') return renderStudent()

    if (path === '/student/register') {
      return renderRegister()
    }

    if (path === '/install/complete') {
      return role === 'STUDENT' && installations.length > 0
        ? renderInstallComplete()
        : renderInstallDone()
    }

    if (/^\/teams\/\d+$/.test(path)) {
      return renderTeamDetail()
    }

    if (/^\/projects\/\d+$/.test(path)) {
      return renderProjectDetail()
    }

    if (path === '/admin') return renderAdminHome()

    if (path === '/admin/users') return renderAdminUsers()

    if (path === '/admin/operators') return renderOperators()

    if (path === '/admin/programs') {
      return renderPrograms()
    }

    if (path === '/admin/approvals') {
      return renderApprovals()
    }

    if (path === '/admin/banners') {
      return renderBanners()
    }

    if (path === '/admin/audit') {
      return renderAudit()
    }

    return renderNotFound()
  }

  return (
    <div className="app">
      <header className="header">
        <div className="header-inner">
          <button
            className="brand"
            aria-label="홈으로 이동"
            onClick={() => navigate('/')}
          >
            <img
              src="/dju.png"
              alt="대전대학교"
            />
            <img
              src="/sw.png"
              alt="SW중심대학"
            />
          </button>

          <nav className="navigation">
            {(MENUS[role] || MENUS.PUBLIC).map(([url, label]) => (
              <button
                key={url}
                className={
                  path === url ? 'active' : ''
                }
                onClick={() => navigate(url)}
              >
                {label}
              </button>
            ))}
          </nav>

          <div className="login-area">
            {role !== 'PUBLIC' && (
              <span className="role-badge">
                {session?.user
                  ? `${session.user.name || session.user.login} · ${
                      signupRoleChoice(session) ? '가입 전' : ROLE_LABELS[role] || role
                    }`
                  : ROLE_LABELS[role] || role}
                {isPreview ? ' 미리보기' : ''}
              </span>
            )}

            {role === 'PUBLIC' ? (
              <button
                className="primary-button"
                onClick={() => githubLogin('/my/repos')}
              >
                GitHub 로그인
              </button>
            ) : (
              <button
                className="secondary-button"
                onClick={logout}
              >
                로그아웃
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="main-content">
        {message && (
          <div className="notice">
            <span>{message}</span>
            <button
              onClick={() => setMessage('')}
            >
              닫기
            </button>
          </div>
        )}

        {error && !signupActive && (
          <div
            className="error"
            role="alert"
          >
            <span>{error}</span>
            <button
              onClick={() => setError('')}
            >
              닫기
            </button>
          </div>
        )}

        {renderPage()}

        {import.meta.env.DEV && !session?.user && (
          <div className="preview-box">
            <div>
              <strong>개발용 역할별 화면 확인</strong>
              <p>
                실제 로그인이나 관리자 권한이 아닙니다.
              </p>
            </div>

            <div className="button-group">
              <button
                onClick={() => {
                  setPreviewRole('STUDENT')
                  navigate('/student')
                }}
              >
                STUDENT 보기
              </button>

              <button
                onClick={() => {
                  setPreviewRole('ADMIN')
                  navigate('/admin')
                }}
              >
                ADMIN 보기
              </button>

              <button
                onClick={() => {
                  setPreviewRole('')
                  navigate('/')
                }}
              >
                미리보기 종료
              </button>
            </div>
          </div>
        )}
      </main>

      <footer className="footer">
        <img
          src="/dju.png"
          alt="대전대학교"
        />
        <img
          src="/sw.png"
          alt="SW중심대학"
        />
        <span>
          SW중심대학 프로젝트 활동 관리 플랫폼
        </span>
      </footer>
    </div>
  )
}
