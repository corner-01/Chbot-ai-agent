export type Thread = { id: string; title: string; updated_at: string }
export type Suggestion = { label: string; query: string }
export type Boot = {
  threads: Thread[]
  answerSource?: string
  mode: 'demo' | 'production'
  feedback: boolean
  vision: boolean
  image_max_mib: number
  suggestions: Suggestion[]
}
export type Citation = {
  source?: string
  chapter?: string
  page?: number | string
  url?: string
  row?: number
  record_id?: string
}
export type Rating = 'up' | 'down'
export type Turn = {
  request_id: string
  query: string
  response: string
  citations: Citation[]
  sources: string[]
  error_code?: string | null
  skill?: string | null
  skill_title?: string | null
  has_image?: boolean
  handoff?: boolean
  memory_warning?: boolean
  rating?: Rating
  state?: 'loading' | 'failed' | 'stopped'
}
export type Prefs = { language?: string; style?: string }
export type Memories = {
  preferences: Prefs
  summaries: Array<{ id: string; model: string; fault_codes: string[]; topic: string; updated: number }>
}
export type Article = {
  title: string
  category: string
  content: string
  source: string
  page?: number
  url?: string
  query?: string
}
export type Status = {
  provider: string
  backend: string | null
  memory: { short_term: string; long_term: string }
  turns: number
  ttl: number
}
type Frame = Partial<Turn> & { type: string; session_id?: string; delta?: string }

const headers = { 'X-Chbot-Client': 'web' }
export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function checked(path: string, init?: RequestInit) {
  const response = await fetch('/api/' + path, { ...init, headers: { ...headers, ...init?.headers } })
  if (!response.ok) {
    const detail = await response
      .json()
      .then((data) => data.detail)
      .catch(() => null)
    const reason = typeof detail === 'string' ? detail : '暂时无法处理请求，请稍后再试。'
    const message = response.status === 422 ? '请检查输入内容和文件格式。' : reason
    if (response.status === 401 && path !== 'bootstrap') window.dispatchEvent(new Event('chbot:expired'))
    throw new ApiError(response.status, message)
  }
  return response
}

export async function api<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await checked(path, {
    method,
    signal,
    ...(body === undefined
      ? {}
      : { body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } }),
  })
  return response.json()
}

export async function uploadDocument(file: File): Promise<{ files: string[] }> {
  const data = new FormData()
  data.append('file', file)
  return (await checked('documents', { method: 'POST', body: data })).json()
}

export function safeLink(link?: string) {
  if (!link) return
  try {
    const url = new URL(link)
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href
  } catch {
    return
  }
}

export async function consumeStream(
  stream: ReadableStream<Uint8Array>,
  onFrame: (event: Frame) => void,
) {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let requestId = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() || ''
      for (const block of blocks) {
        const type = /^event:\s*(\w+)/m.exec(block)?.[1]
        const payload = /^data: *(.*)$/m.exec(block)?.[1]
        if (!type || !payload || type === 'heartbeat') continue
        const data = JSON.parse(payload)
        if (type === 'error') throw new Error('这次回答未能完成，请重试。')
        if (type === 'meta' && !requestId) requestId = data.request_id
        if (!requestId || data.request_id !== requestId) throw new Error('回答编号不一致，请重试。')
        onFrame({ ...data, type })
        if (type === 'done') return
      }
      if (done) throw new Error('连接中断，回答未完成。')
    }
  } finally {
    reader.releaseLock()
  }
}

export async function chat(
  query: string,
  thread: string | null,
  image: File | null,
  signal: AbortSignal,
  onFrame: (frame: Frame) => void,
) {
  const data = new FormData()
  data.append('query', query)
  if (thread) data.append('thread_id', thread)
  if (image) data.append('image', image)
  const response = await checked('chat', { method: 'POST', body: data, signal })
  if (!response.body) throw new Error('未收到回答，请稍后再试。')
  return consumeStream(response.body, onFrame)
}

export const repoUrl = 'https://github.com/corner-01/Chbot-ai-agent'
