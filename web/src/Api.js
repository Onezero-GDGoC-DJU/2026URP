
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
  { method = 'GET', body, csrf = '' } = {}
) {
  const requestMethod = method.toUpperCase()

  const changing = [
    'POST',
    'PATCH',
    'DELETE',
    'PUT',
  ].includes(requestMethod)

  if (changing && !csrf) {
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
      'API 서버에 연결할 수 없습니다. 서버 연동 상태를 확인해 주세요.'
    )
  }

  const data = await response.json().catch(() => ({}))

  if (!response.ok) {
    const message =
      response.status === 401
        ? 'GitHub 로그인이 필요합니다.'
        : response.status === 403
          ? '권한 없음'
          : data.message ||
            data.error ||
            `API 오류 (${response.status})`

    const error = new Error(message)
    error.status = response.status

    throw error
  }

  return data
}
