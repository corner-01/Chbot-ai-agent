import { useEffect, useState } from 'react'
import {
  ArrowUpRight,
  Bookmark,
  BookOpen,
  FileText,
  HardDrive,
  LoaderCircle,
  MessageSquarePlus,
  Search,
  Trash2,
} from 'lucide-react'
import { Uploads } from './Workspace'
import { api, safeLink } from './api'
import type { Article, Memories, Prefs } from './api'
import { Confirm, message, Modal } from './ui'

type Notify = { notify: (s: string) => void }

export function Knowledge({ demo, ask }: { demo: boolean; ask: (query: string) => void }) {
  const [query, setQuery] = useState('')

  const [search, setSearch] = useState({ q: '' })
  const [data, setData] = useState<Article[] | null>(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<Article | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    setData(null)
    setError('')
    api<{ items: Article[] }>('knowledge', 'POST', search, controller.signal)
      .then((payload) => setData(payload.items))
      .catch((e) => {
        if (!controller.signal.aborted) setError(message(e))
      })
    return () => controller.abort()
  }, [search])
  const items = data
  return (
    <div className="page-scroll">
      <section className="library content-width">
        <h1>知识库</h1>
        <p className="subtitle">
          {demo ? '上传资料后即可搜索，并在对话中提问。' : '输入关键词检索已接入的知识库。'}
        </p>
        {demo && (
          <Uploads
            refresh={() => {
              setQuery('')
              setSearch({ q: '' })
              setSelected(null)
            }}
          />
        )}
        <form
          className="library-search search-wrap"
          onSubmit={(e) => {
            e.preventDefault()
            setSearch({ q: query.trim() })
          }}
        >
          <Search size={19} />
          <input
            type="search"
            value={query}
            maxLength={500}
            aria-label="检索知识库"
            placeholder="搜索资料"
            onChange={(e) => {
              setQuery(e.target.value)
              if (!e.target.value) setSearch({ q: '' })
            }}
          />
          <button className="button primary">搜索</button>
        </form>
        <div className="filter-bar">
          <span>{items ? items.length + ' 条资料' : ''}</span>
        </div>
        {error ? (
          <p role="alert" className="red">
            {error}
          </p>
        ) : !items ? (
          <LoaderCircle className="spin" />
        ) : items.length === 0 ? (
          <div className="empty-panel">
            <BookOpen />
            <h3>{!search.q ? (demo ? '尚未接入资料' : '输入关键词开始检索') : '没有匹配的资料'}</h3>
            {search.q && (
              <button
                className="mini-button"
                onClick={() => {
                  setSearch({ q: '' })
                  setQuery('')
                }}
              >
                清除筛选
              </button>
            )}
          </div>
        ) : (
          <div className="document-grid">
            {items.map((a, i) => (
              <button key={a.title + i} className="document-card" onClick={() => setSelected(a)}>
                <span className="doc-type">
                  <FileText size={16} />
                  {a.category}
                  <ArrowUpRight size={17} />
                </span>
                <strong>{a.title}</strong>
                <span className="excerpt">{a.content}</span>
                <span className="page-ref">
                  {a.source}
                  {a.page != null && ' · 第 ' + a.page + ' 页'}
                </span>
              </button>
            ))}
          </div>
        )}
        {selected && (
          <Modal title={selected.title} close={() => setSelected(null)} wide>
            <p className="page-ref">
              {selected.source}
              {selected.page != null && ' · 第 ' + selected.page + ' 页'}
            </p>
            <div className="article-body">{selected.content}</div>
            <div className="actions">
              {safeLink(selected.url) && (
                <a
                  className="external-link"
                  target="_blank"
                  rel="noreferrer"
                  href={safeLink(selected.url)}
                >
                  查看原文
                  <ArrowUpRight size={16} />
                </a>
              )}
              <button
                className="button primary"
                onClick={() => ask(selected.query || search.q || selected.title)}
              >
                <MessageSquarePlus size={16} />
                在新对话中提问
              </button>
            </div>
          </Modal>
        )}
      </section>
    </div>
  )
}

export function Memory({ notify }: Notify) {
  const [data, setData] = useState<Memories | null>(null)
  const [prefs, setPrefs] = useState<Prefs>({})
  const [error, setError] = useState('')
  const [removing, setRemoving] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    api<Memories>('memory', 'GET', undefined, controller.signal)
      .then((d) => {
        setData(d)
        setPrefs(d.preferences)
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(message(e))
      })
    return () => controller.abort()
  }, [])

  async function update(remove?: string) {
    setBusy(true)
    try {
      const result = remove
        ? await api<Memories>('memory/' + remove, 'DELETE')
        : await api<Memories>('memory/preferences', 'PUT', {
            language: prefs.language || '',
            style: prefs.style || '',
          })
      setData(result)
      notify(remove ? '记忆已删除' : '偏好已保存')
    } catch (e) {
      notify(message(e))
    } finally {
      setBusy(false)
      setRemoving(null)
    }
  }
  return (
    <div className="page-scroll">
      <div className="library content-width">
        <h1>记忆管理</h1>
        <p className="subtitle">管理当前浏览器在不同对话间保留的偏好和摘要。</p>
        {error ? (
          <p role="alert" className="red">
            {error}
          </p>
        ) : !data ? (
          <LoaderCircle className="spin" />
        ) : (
          <>
            <section className="settings-card">
              <div className="row">
                <h2>回答偏好</h2>
                <button className="button primary" disabled={busy} onClick={() => update()}>
                  保存偏好
                </button>
              </div>
              <div className="pref-grid">
                <label>
                  回答语言
                  <select
                    value={prefs.language || ''}
                    onChange={(e) => setPrefs({ ...prefs, language: e.target.value })}
                  >
                    <option value="">跟随问题</option>
                    <option>中文</option>
                    <option>英文</option>
                  </select>
                </label>
                <label>
                  回答风格
                  <select
                    value={prefs.style || ''}
                    onChange={(e) => setPrefs({ ...prefs, style: e.target.value })}
                  >
                    <option value="">默认</option>
                    <option>简洁</option>
                    <option>详细</option>
                    <option>分点</option>
                  </select>
                </label>
              </div>
            </section>
            <section className="settings-card">
              <div className="row">
                <h2>
                  长期记忆 <span className="number">{data.summaries.length}</span>
                </h2>
              </div>
              <p className="help-text">仅保存经来源核对的摘要。删除记忆不会删除已有对话。</p>
              {data.summaries.length === 0 ? (
                <div className="empty-panel">
                  <HardDrive />
                  <h3>暂无长期记忆</h3>
                  <p>已确认的摘要将显示在这里。</p>
                </div>
              ) : (
                <ul className="device-list">
                  {data.summaries.map((s) => (
                    <li key={s.id}>
                      <span className="device-icon">
                        <Bookmark size={21} />
                      </span>
                      <div>
                        <b>{s.model || '未命名'}</b>
                        {s.fault_codes.map((code) => (
                          <code key={code}>{code}</code>
                        ))}
                        <p>
                          {s.topic || '摘要'} · {new Date(s.updated * 1000).toLocaleDateString('zh-CN')}
                        </p>
                      </div>
                      <button
                        className="icon-button"
                        disabled={busy}
                        onClick={() => setRemoving(s.id)}
                        title="删除这条记忆"
                        aria-label="删除这条记忆"
                      >
                        <Trash2 size={17} />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
        {removing && (
          <Confirm
            title="删除这条长期记忆？"
            close={() => setRemoving(null)}
            action={() => update(removing)}
            text="新对话将不再召回这条记录。正在使用的对话仍会保留最近几轮的上下文。"
          />
        )}
      </div>
    </div>
  )
}
