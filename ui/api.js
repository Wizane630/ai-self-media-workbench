let session = ''

export async function api(path, { method = 'GET', body } = {}) {
  const headers = { 'X-Workbench-Session': session }
  const options = { method, headers }
  if (body instanceof FormData) {
    options.body = body
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }
  const response = await fetch('/api' + path, options)
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请求无效，请检查输入。')
  if (data.session) session = data.session
  return data
}

export const number = value => value === null || value === undefined ? '—' : Intl.NumberFormat('zh-CN').format(value)
export const platformNames = {douyin: '抖音', xiaohongshu: '小红书', local: '本地素材'}
export const sourceNames = {browser: '平台网页', justone: 'JustOneAPI', demo: '演示', local: '本机'}
export const time = seconds => new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
}).format(seconds * 1000)
export const duration = seconds => Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0')
