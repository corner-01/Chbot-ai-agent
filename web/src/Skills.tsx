import { useEffect, useState } from 'react'
import {
  ArrowUpLeft,
  BookMarked,
  Calculator,
  Camera,
  ClipboardList,
  Clock3,
  CloudSun,
  Globe,
  Search,
} from 'lucide-react'
import { api } from './api'
import { Modal } from './ui'

const icons = {
  knowledge: BookMarked,
  guide: ClipboardList,
  calculator: Calculator,
  image: Camera,
  time: Clock3,
  weather: CloudSun,
  search: Globe,
}
type Skill = { name: string; title: string; description: string; handler: keyof typeof icons }

export function Skills({
  pick,
  close,
}: {
  pick: (name: string, image: boolean) => void
  close: () => void
}) {
  const [filter, setFilter] = useState('')
  const [catalog, setCatalog] = useState<Skill[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const request = new AbortController()
    api<{ skills: Skill[] }>('skills', 'GET', undefined, request.signal)
      .then(({ skills }) => setCatalog(skills))
      .catch((e: Error) => {
        if (!request.signal.aborted) setError(e.message)
      })
    return () => request.abort()
  }, [])
  const keyword = filter.trim().replace(/^\/+/, '').toLowerCase()
  const matches = catalog?.filter((s) =>
    [s.title, s.name, s.description].some((t) => t.toLowerCase().includes(keyword)),
  )
  return (
    <Modal title="选择技能" close={close} wide>
      <label className="search-wrap">
        <Search size={18} aria-hidden="true" />
        <input
          type="search"
          aria-label="搜索技能"
          data-focus
          placeholder="搜索名称、用途或 /命令"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
      </label>
      <div className="skill-results">
        {error ? (
          <p role="alert">{error}</p>
        ) : !matches ? (
          <p role="status">正在读取可用技能…</p>
        ) : !matches.length ? (
          <p role="status">{keyword ? '没有匹配的技能' : '暂无可用技能'}</p>
        ) : (
          matches.map((s) => {
            const Icon = icons[s.handler] ?? BookMarked
            return (
              <button key={s.name} onClick={() => pick(s.name, s.handler === 'image')}>
                <span className="skill-icon">
                  <Icon size={19} aria-hidden="true" />
                </span>
                <span className="skill-copy">
                  <span>
                    <strong>{s.title}</strong>
                    <code>/{s.name}</code>
                  </span>
                  <span>{s.description}</span>
                </span>
                <ArrowUpLeft size={17} aria-hidden="true" />
              </button>
            )
          })
        )}
      </div>
      <p className="skill-hint">选中后会在输入框里加入命令。也可以直接提问，让 chbot 自动选择。</p>
    </Modal>
  )
}
