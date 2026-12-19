import { useEffect, useRef, useState } from 'react'
import {
  BookOpen,
  BrainCircuit,
  Ellipsis,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  PencilLine,
  Plus,
  Search,
  Settings2,
  Trash2,
  UserRound,
  X,
} from 'lucide-react'
import type { Thread } from './api'
import { Brand, Modal, Confirm } from './ui'

export type Screen = 'chat' | 'memory' | 'knowledge'
type Props = {
  page: Screen
  active: string | null
  threads: Thread[]
  collapsed: boolean
  open: boolean
  setOpen: (show: boolean) => void
  toggle: () => void
  go: (screen: Screen, thread?: string) => void
  search: () => void
  settings: () => void
  rename: (thread: Thread, title: string) => void
  remove: (thread: Thread) => void
}

export function Navigation(props: Props) {
  const { threads, active, collapsed, open, setOpen, toggle, go, page } = props
  const [edit, setEdit] = useState<{ type: 'menu' | 'rename' | 'delete'; thread: Thread } | null>(null)
  const [title, setTitle] = useState('')
  const sidebar = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !document.querySelector('dialog[open]')) setOpen(false)
    }
    sidebar.current?.querySelector<HTMLElement>('.close-side')?.focus()
    document.addEventListener('keydown', close)
    return () => document.removeEventListener('keydown', close)
  }, [open, setOpen])
  return (
    <>
      {open && <button className="scrim" aria-label="收起导航" onClick={() => setOpen(false)} />}
      <aside
        ref={sidebar}
        className={'sidebar' + (open ? ' open' : '') + (collapsed ? ' collapsed' : '')}
      >
        <div className="side-top">
          <button className="brand-button" aria-label="chbot 首页" onClick={() => go('chat')}>
            <Brand />
          </button>
          <button
            className="icon-button collapse"
            title={collapsed ? '展开侧栏' : '收起侧栏'}
            aria-label={collapsed ? '展开侧栏' : '收起侧栏'}
            onClick={toggle}
          >
            {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
          </button>
          <button
            className="icon-button close-side"
            aria-label="关闭侧栏"
            onClick={() => setOpen(false)}
          >
            <X />
          </button>
        </div>
        <nav aria-label="工作区">
          <button className="new-chat" onClick={() => go('chat')} title="新建对话" aria-label="新建对话">
            <Plus />
            <span>新建对话</span>
            <kbd>Alt N</kbd>
          </button>
          <button onClick={props.search} title="搜索对话" aria-label="搜索对话">
            <Search />
            <span>搜索对话</span>
            <kbd>Ctrl K</kbd>
          </button>
          <button
            className={page === 'knowledge' ? 'selected' : ''}
            onClick={() => go('knowledge')}
            title="知识库"
            aria-label="知识库"
          >
            <BookOpen />
            <span>知识库</span>
          </button>
          <button
            className={page === 'memory' ? 'selected' : ''}
            onClick={() => go('memory')}
            title="记忆管理"
            aria-label="记忆管理"
          >
            <BrainCircuit />
            <span>记忆管理</span>
          </button>
        </nav>
        <div className="history">
          <h2>最近对话</h2>
          {threads.length === 0 ? (
            <p>暂无对话记录</p>
          ) : (
            <div className="thread-list">
              {threads.map((thread) => (
                <div key={thread.id} className={'thread' + (thread.id === active ? ' current' : '')}>
                  <button
                    className="thread-link"
                    onClick={() => go('chat', thread.id)}
                    title={thread.title}
                  >
                    <MessageSquare size={15} />
                    <span>{thread.title}</span>
                  </button>
                  <button
                    className="thread-more"
                    aria-label={'管理对话 ' + thread.title}
                    onClick={() => setEdit({ type: 'menu', thread })}
                  >
                    <Ellipsis size={17} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="side-bottom">
          <button className="profile" title="设置" aria-label="设置" onClick={props.settings}>
            <span className="profile-icon">
              <UserRound size={19} />
            </span>
            <span className="profile-text">
              访客用户<small>当前浏览器</small>
            </span>
            <Settings2 className="settings-icon" size={19} />
          </button>
        </div>
      </aside>
      {edit?.type === 'menu' && (
        <Modal title="管理对话" close={() => setEdit(null)}>
          <p className="confirm-copy">{edit.thread.title}</p>
          <div className="menu-options">
            <button
              onClick={() => {
                setTitle(edit.thread.title)
                setEdit({ ...edit, type: 'rename' })
              }}
            >
              <PencilLine />
              重命名
            </button>
            <button className="red" onClick={() => setEdit({ ...edit, type: 'delete' })}>
              <Trash2 />
              删除对话
            </button>
          </div>
        </Modal>
      )}
      {edit?.type === 'rename' && (
        <Modal title="重命名对话" close={() => setEdit(null)}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (title.trim()) {
                props.rename(edit.thread, title.trim())
                setEdit(null)
              }
            }}
          >
            <input
              className="field"
              data-focus
              maxLength={80}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              aria-label="对话标题"
            />
            <div className="actions">
              <button className="button primary" disabled={!title.trim()}>
                保存
              </button>
            </div>
          </form>
        </Modal>
      )}
      {edit?.type === 'delete' && (
        <Confirm
          title="删除对话？"
          text="对话记录和反馈将被删除，已保存的长期记忆可在记忆管理中单独删除。"
          close={() => setEdit(null)}
          action={() => {
            props.remove(edit.thread)
            setEdit(null)
          }}
        />
      )}
    </>
  )
}

export function ThreadSearch({
  threads,
  pick,
  close,
}: {
  threads: Thread[]
  pick: (id: string) => void
  close: () => void
}) {
  const [query, setQuery] = useState('')
  const found = threads.filter((t) => t.title.toLowerCase().includes(query.trim().toLowerCase()))
  return (
    <Modal title="搜索对话" close={close} wide>
      <div className="search-wrap">
        <Search size={18} />
        <input
          data-focus
          placeholder="搜索对话标题"
          aria-label="搜索对话标题"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing && found[0]) pick(found[0].id)
          }}
        />
      </div>
      <div className="search-results">
        {found.length ? (
          found.map((t) => (
            <button key={t.id} onClick={() => pick(t.id)}>
              <MessageSquare size={17} />
              <span>{t.title}</span>
              <time>{new Date(t.updated_at).toLocaleDateString('zh-CN')}</time>
            </button>
          ))
        ) : (
          <p className="muted">{query ? '没有匹配的对话' : '还没有对话记录'}</p>
        )}
      </div>
    </Modal>
  )
}
