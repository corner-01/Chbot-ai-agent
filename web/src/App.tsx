import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronDown, LoaderCircle, Menu } from 'lucide-react'
import { ApiError, api, chat } from './api'
import type { Boot, Rating, Thread, Turn } from './api'
import { Conversation } from './Conversation'
import { Knowledge, Memory } from './Library'
import { Navigation, ThreadSearch } from './Navigation'
import type { Screen } from './Navigation'
import { Settings, StatusView } from './Settings'
import type { Theme } from './Settings'
import { Brand, GitHub, message, Notice } from './ui'
import './app.css'

type Popup = null | 'search' | 'settings' | 'status'
const pages = { chat: '智能问答', knowledge: '知识库', memory: '记忆管理' }

function readRoute(): { screen: Screen; id: string | null } {
  const hash = location.hash.slice(1)
  if (hash === 'memory' || hash === 'knowledge') return { screen: hash, id: null }
  return { screen: 'chat', id: /^chat\/([0-9a-f]{32})$/.exec(hash)?.[1] || null }
}

function writeRoute(screen: Screen, id: string | null, replace = false) {
  const url = '#' + screen + (id ? '/' + id : '')
  if (location.hash !== url) history[replace ? 'replaceState' : 'pushState'](null, '', url)
}

export default function App() {
  const [boot, setBoot] = useState<Boot | null>(null)
  const [problem, setProblem] = useState('')
  const [locked, setLocked] = useState(false)
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [page, setPage] = useState<Screen>('chat')
  const [thread, setThread] = useState<string | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const [focusId, setFocusId] = useState(0)
  const [popup, setPopup] = useState<Popup>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [collapsed, setCollapsed] = useState(localStorage.getItem('chbot:fold') === 'yes')
  const [theme, setTheme] = useState<Theme>((localStorage.getItem('chbot:theme') as Theme) || 'light')
  const [useCtrl, setCtrl] = useState(localStorage.getItem('chbot:send') === 'ctrl')
  const [toast, setToast] = useState('')
  const controller = useRef<AbortController | null>(null)
  const revision = useRef(0)
  const timer = useRef(0)
  const active = boot?.threads.find((t) => t.id === thread)
  const title = active?.title || pages[page]
  const notify = useCallback((s: string) => {
    setToast(s)
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setToast(''), 2900)
  }, [])

  useEffect(() => {
    localStorage.setItem('chbot:theme', theme)
    localStorage.setItem('chbot:fold', collapsed ? 'yes' : 'no')
    localStorage.setItem('chbot:send', useCtrl ? 'ctrl' : 'enter')
    document.documentElement.dataset.theme = theme
  }, [theme, useCtrl, collapsed])
  useEffect(() => {
    document.title = title + ' · chbot'
  }, [title])

  useEffect(() => {
    const desktop = matchMedia('(min-width:761px)')
    function closeDrawer() {
      if (desktop.matches) setOpen(false)
    }
    desktop.addEventListener('change', closeDrawer)
    return () => desktop.removeEventListener('change', closeDrawer)
  }, [])

  const go = useCallback(
    async (screen: Screen, id?: string, question = '', fromHistory = false) => {
      if (controller.current && !fromHistory) {
        notify('请先停止当前回答。')
        return
      }
      const version = ++revision.current
      controller.current?.abort()
      controller.current = null
      setBusy(false)
      setOpen(false)
      setPopup(null)
      setPage(screen)
      setThread(id || null)
      setDraft(question)
      setTurns([])
      if (!fromHistory) writeRoute(screen, id || null)
      setLoading(!!id)
      if (id) {
        try {
          const result = await api<{ turns: Turn[] }>('threads/' + id)
          if (version === revision.current) setTurns(result.turns)
        } catch (e) {
          if (version !== revision.current) return
          setThread(null)
          writeRoute('chat', null, true)
          notify(message(e))
        } finally {
          if (version === revision.current) setLoading(false)
        }
      }
      if (!fromHistory) setFocusId((x) => x + 1)
    },
    [notify],
  )

  const connect = useCallback(
    async (passphrase = '') => {
      setProblem('')
      try {
        const result = await api<Boot>('bootstrap', 'POST', { password: passphrase })
        const { screen, id } = readRoute()
        const exists = result.threads.some((t) => t.id === id)
        if (id && !exists) writeRoute('chat', null, true)
        setBoot(result)
        setPassword('')
        setLocked(false)
        await go(screen, exists ? id! : undefined, '', true)
      } catch (e) {
        const needsPassword = e instanceof ApiError && e.status === 401
        setLocked(needsPassword)
        setProblem(needsPassword && !passphrase ? '' : message(e))
      }
    },
    [go],
  )

  useEffect(() => {
    void connect()
    function pop() {
      const { screen, id } = readRoute()
      void go(screen, id || undefined, '', true)
    }
    function expired() {
      setBoot(null)
      setPopup(null)
      setTurns([])
      setThread(null)
      setProblem('工作区已过期，请重新连接。')
    }
    window.addEventListener('popstate', pop)
    window.addEventListener('chbot:expired', expired)
    return () => {
      window.removeEventListener('popstate', pop)
      window.removeEventListener('chbot:expired', expired)
      controller.current?.abort()
      window.clearTimeout(timer.current)
    }
  }, [connect, go])

  useEffect(() => {
    if (!boot) return
    function shortcuts(e: KeyboardEvent) {
      if (e.isComposing || document.querySelector('dialog[open]')) return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen(false)
        setPopup('search')
      }
      if (e.altKey && e.key.toLowerCase() === 'n') {
        e.preventDefault()
        void go('chat')
      }
    }
    window.addEventListener('keydown', shortcuts)
    return () => window.removeEventListener('keydown', shortcuts)
  }, [go, boot])

  function updateLast(change: Partial<Turn>) {
    setTurns((old) => old.map((t, i) => (i === old.length - 1 ? { ...t, ...change } : t)))
  }

  async function send(text: string, image: File | null) {
    if (controller.current) return
    const operation = new AbortController()
    const current = revision.current
    controller.current = operation
    setBusy(true)
    setDraft('')
    const question: Turn = {
      request_id: '',
      query: text,
      response: '',
      citations: [],
      sources: [],
      has_image: !!image,
      state: 'loading',
    }
    setTurns((old) => [...old, question])
    let session = thread
    let answer = ''
    let displayedQuery = text
    try {
      await chat(text, thread, image, operation.signal, (frame) => {
        if (revision.current !== current) return
        if (frame.type === 'meta') {
          session = frame.session_id!
          updateLast({ request_id: frame.request_id })
        } else if (frame.type === 'delta') {
          answer += frame.delta || ''
          updateLast({ response: answer })
        } else if (frame.type === 'sources') {
          updateLast({ sources: frame.sources || [], citations: frame.citations || [] })
        } else if (frame.type === 'done') {
          if (frame.error_code === 'REQUEST_BLOCKED' || frame.error_code === 'POLICY_UNAVAILABLE') {
            displayedQuery = '[受限请求已隐藏]'
          }
          updateLast({
            query: displayedQuery,
            state: undefined,
            skill: frame.skill,
            skill_title: frame.skill_title,
            handoff: frame.handoff,
            memory_warning: frame.memory_warning,
          })
        }
      })
      if (current !== revision.current || !session) return
      setThread(session)
      if (!thread) writeRoute('chat', session, true)
      const saved: Thread = {
        id: session,
        title: active?.title || displayedQuery.trim().replace(/\s+/g, ' ').slice(0, 48),
        updated_at: new Date().toISOString(),
      }
      setBoot(
        (old) => old && { ...old, threads: [saved, ...old.threads.filter((t) => t.id !== session)] },
      )
    } catch (e) {
      if (current !== revision.current) return
      if (!operation.signal.aborted) notify(message(e))
      updateLast({ state: operation.signal.aborted ? 'stopped' : 'failed' })
    } finally {
      if (current === revision.current) {
        controller.current = null
        setBusy(false)
      }
    }
  }

  async function vote(rid: string, rating: Rating, comment = '') {
    try {
      await api('feedback', 'POST', { request_id: rid, rating, comment })
      setTurns((old) => old.map((t) => (t.request_id === rid ? { ...t, rating } : t)))
      notify('感谢你的反馈')
    } catch (e) {
      notify(message(e))
    }
  }
  async function rename(t: Thread, name: string) {
    try {
      await api('threads/' + t.id, 'PATCH', { title: name })
      setBoot(
        (old) =>
          old && {
            ...old,
            threads: old.threads.map((x) => (x.id === t.id ? { ...x, title: name } : x)),
          },
      )
      notify('对话已重命名')
    } catch (e) {
      notify(message(e))
    }
  }
  async function remove(t: Thread) {
    if (busy && t.id === thread) {
      notify('请先停止当前回答。')
      return
    }
    try {
      const result = await api<{ short_term_cleared: boolean }>('threads/' + t.id, 'DELETE')
      setBoot((old) => old && { ...old, threads: old.threads.filter((x) => x.id !== t.id) })
      if (t.id === thread) void go('chat')
      notify(result.short_term_cleared ? '对话已删除' : '对话已删除，短期缓存将在到期后清理。')
    } catch (e) {
      notify(message(e))
    }
  }
  if (!boot)
    return (
      <main className="login">
        <form
          className="login-card"
          onSubmit={(e) => {
            e.preventDefault()
            void connect(password)
          }}
        >
          <Brand />
          {locked && (
            <>
              <h1>连接工作区</h1>
              <input
                className="field"
                placeholder="网页访问口令"
                type="password"
                aria-label="网页访问口令"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </>
          )}
          {problem && <p role="alert">{problem}</p>}
          {locked || problem ? (
            <button className="button primary" type="submit">
              {locked ? '进入工作区' : '重新连接'}
            </button>
          ) : (
            <LoaderCircle size={21} className="spin" />
          )}
        </form>
      </main>
    )

  return (
    <div className={'workspace' + (collapsed ? ' folded' : '')}>
      <Navigation
        page={page}
        threads={boot.threads}
        active={thread}
        collapsed={collapsed}
        open={open}
        setOpen={setOpen}
        toggle={() => setCollapsed(!collapsed)}
        go={go}
        search={() => {
          setOpen(false)
          setPopup('search')
        }}
        settings={() => {
          setOpen(false)
          setPopup('settings')
        }}
        rename={rename}
        remove={remove}
      />
      <main className="main" inert={open}>
        <header className="topbar">
          <button className="icon-button open-side" aria-label="打开侧栏" onClick={() => setOpen(true)}>
            <Menu />
          </button>
          <div className="topbar-title" title={title}>
            {title}
          </div>
          <div className="topbar-tools">
            <button className="status-trigger" onClick={() => setPopup('status')} title="查看服务状态">
              <span className="status-dot" />
              {boot.mode !== 'demo'
                ? '服务状态'
                : boot.answerSource === 'openai'
                  ? '云端 API'
                  : boot.answerSource === 'ollama'
                    ? 'Ollama'
                    : '本地模式'}
              <ChevronDown size={14} />
            </button>
            <span className="separator" />
            <GitHub />
          </div>
        </header>
        {page === 'knowledge' ? (
          <Knowledge demo={boot.mode === 'demo'} ask={(s) => go('chat', undefined, s)} />
        ) : page === 'memory' ? (
          <Memory notify={notify} />
        ) : loading ? (
          <div className="page-loading">
            <LoaderCircle className="spin" />
          </div>
        ) : (
          <Conversation
            boot={boot}
            turns={turns}
            busy={busy}
            send={send}
            draft={draft}
            setDraft={setDraft}
            useCtrl={useCtrl}
            stop={() => controller.current?.abort()}
            vote={vote}
            notify={notify}
            memory={() => go('memory')}
            focusId={focusId}
          />
        )}
      </main>
      {popup === 'search' && (
        <ThreadSearch
          threads={boot.threads}
          close={() => setPopup(null)}
          pick={(id) => go('chat', id)}
        />
      )}
      {popup === 'settings' && (
        <Settings
          demo={boot.mode === 'demo'}
          changed={(answerSource) => setBoot((old) => old && { ...old, answerSource })}
          close={() => setPopup(null)}
          theme={theme}
          setTheme={setTheme}
          useCtrl={useCtrl}
          setCtrl={setCtrl}
        />
      )}
      {popup === 'status' && <StatusView close={() => setPopup(null)} demo={boot.mode === 'demo'} />}
      {toast && <Notice>{toast}</Notice>}
    </div>
  )
}
