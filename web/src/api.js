
export const API_BASE = (
  import.meta.env.VITE_API_BASE_URL ?? ''
)
  .trim()
  .replace(/\/+$/, '')

export const INSTALL_URL =
  'https://github.com/apps/student-github-dashboard/installations/new'

export function safeLink(value) {
  if (typeof value !== 'string') return ''

  if (
    value.startsWith('/') &&
    !value.startsWith('//') &&
    !value.includes('\\')
  ) {
    return value
  }

  try {
    const url = new URL(value)

    if (url.protocol === 'https:') {
      return url.href
    }
  } catch {
    return ''
  }

  return ''
}

export function safeBanner(value) {
  if (typeof value !== 'string') return ''

  const pattern =
    /^\/banners\/[a-zA-Z0-9._-]+\.(png|jpg|jpeg|webp|svg)$/i

  return pattern.test(value) ? value : ''
}

export async function api(
  path,
  { method = 'GET', body, csrf = '', anonymous = false } = {}
) {
  const requestMethod = method.toUpperCase()

  const changing = [
    'POST',
    'PATCH',
    'DELETE',
    'PUT',
  ].includes(requestMethod)

  // anonymous: 세션이 생기기 전 요청 (운영자 로그인). 서버도 CSRF를 보지 않는다
  if (changing && !csrf && !anonymous) {
    throw new Error(
      '로그인 정보가 만료되었습니다. 다시 로그인해 주세요.'
    )
  }

  let response

  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: requestMethod,
      credentials: 'same-origin',
      headers: {
        ...(body !== undefined
          ? { 'Content-Type': 'application/json' }
          : {}),
        ...(changing
          ? { 'X-CSRF-Token': csrf }
          : {}),
      },
      ...(body !== undefined
        ? { body: JSON.stringify(body) }
        : {}),
    })
  } catch {
    throw new Error(
      '서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.'
    )
  }

  const data = await response.json().catch(() => ({}))

  if (!response.ok) {
    // 서버가 준 안내 문구를 먼저 보여 준다 (잠김, 비밀번호 조건 등)
    const message =
      data.message ||
      (response.status === 401
        ? '로그인이 필요합니다.'
        : response.status === 403
          ? '권한이 없습니다.'
          : response.status === 404
            ? '찾을 수 없습니다.'
            : response.status >= 500
              ? '일시적인 문제로 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.'
              : '입력한 내용을 확인해 주세요.')

    const error = new Error(message)
    error.status = response.status

    throw error
  }

  return data
}
