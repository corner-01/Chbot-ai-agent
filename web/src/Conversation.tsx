import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  ArrowUpRight,
  BookMarked,
  BrainCircuit,
  Check,
  ChevronDown,
  Copy,
  FileText,
  ImagePlus,
  LoaderCircle,
  RotateCcw,
  Square,
  Blocks,
  ThumbsDown,
  ThumbsUp,
  X,
} from 'lucide-react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { Boot, Rating, Turn } from './api'
import { safeLink } from './api'
import { Brand, Modal } from './ui'
import { Skills } from './Skills'

type Props = {
  boot: Boot
  turns: Turn[]
  draft: string
  setDraft: (value: string) => void
  send: (text: string, image: File | null) => void
  busy: boolean
  stop: () => void
  notify: (text: string) => void
  vote: (rid: string, rating: Rating, comment?: string) => void
  useCtrl: boolean
  memory: () => void
  focusId: number
}

function SourceList({ turn }: { turn: Turn }) {
  const [open, setOpen] = useState(false)
  const records = turn.citations
  const remaining = turn.sources.filter((link) => safeLink(link) && !records.some((c) => c.url === link))
  if (!records.length && !remaining.length) return null
  return (
    <div className="references">
      <button aria-expanded={open} onClick={() => setOpen(!open)}>
        <BookMarked size={15} />
        参考资料 <span>{records.length + remaining.length}</span>
        <ChevronDown size={14} />
      </button>
      {open && (
        <div className="source-list">
          {records.map((c, i) => {
            const link = safeLink(c.url)
            return (
              <div className="source" key={i}>
                <FileText size={18} />
                <div>
                  <strong>{c.chapter || c.source || '来源文档'}</strong>
                  <small>
                    {c.chapter ? c.source : ''}
                    {c.page != null ? ' · 第 ' + c.page + ' 页' : ''}
                    {c.row != null ? ' · 第 ' + c.row + ' 行' : ''}
                  </small>
                </div>
                {link && (
                  <a aria-label="打开来源" href={link} target="_blank" rel="noreferrer">
                    <ArrowUpRight size={18} />
                  </a>
                )}
              </div>
            )
          })}
          {remaining.map((link) => (
            <a
              key={link}
              className="source external-link"
              href={safeLink(link)}
              target="_blank"
              rel="noreferrer"
            >
              <ArrowUpRight size={16} />
              {link}
            </a>
          ))}
        </div>
      )}
    </div>
  )
}

function Answer({ turn, props }: { turn: Turn; props: Props }) {
  const [copied, setCopied] = useState(false)
  const [feedback, setFeedback] = useState(false)
  const [comment, setComment] = useState('')
  useEffect(() => {
    if (copied) {
      const id = setTimeout(() => setCopied(false), 1800)
      return () => clearTimeout(id)
    }
  }, [copied])
  async function copy() {
    try {
      await navigator.clipboard.writeText(turn.response)
      setCopied(true)
    } catch {
      props.notify('浏览器未允许复制，请选中回答手动复制。')
    }
  }
  return (
    <article className="exchange">
      <div className="question">
        <div>
          {turn.has_image && (
            <small>
              <ImagePlus size={15} />
              已附图片
            </small>
          )}
          {turn.query}
        </div>
      </div>
      <div className="answer">
        <div className="answer-head">
          <Brand compact />
          <strong>chbot</strong>
          {turn.skill && (
            <small className="answer-skill" title={'/' + turn.skill}>
              {turn.skill_title || turn.skill}
            </small>
          )}
          {turn.handoff && <small>建议人工确认</small>}
        </div>
        {turn.response && (
          <div className="assistant-text">
            <Markdown
              remarkPlugins={[remarkGfm]}
              components={{
                a: ({ children, href }) =>
                  safeLink(href) ? (
                    <a href={safeLink(href)} target="_blank" rel="noreferrer">
                      {children}
                    </a>
                  ) : (
                    <>{children}</>
                  ),
                img: ({ alt }) => <>{alt}</>,
                table: ({ children }) => (
                  <div className="table-wrap">
                    <table>{children}</table>
                  </div>
                ),
              }}
            >
              {turn.response}
            </Markdown>
          </div>
        )}
        {turn.state === 'loading' && !turn.response && (
          <div className="thinking">
            <LoaderCircle className="spin" size={16} />
            正在查询…
          </div>
        )}
        {turn.state === 'loading' && turn.response && <span className="cursor" />}
        {turn.state === 'failed' || turn.state === 'stopped' ? (
          <div className="interrupted">
            {turn.state === 'failed' ? '回答未完成' : '已停止生成'}
            <button className="mini-button" onClick={() => props.setDraft(turn.query)}>
              <RotateCcw size={14} />
              重新编辑
            </button>
          </div>
        ) : (
          !turn.state && (
            <>
              <SourceList turn={turn} />
              {turn.memory_warning && (
                <small className="warning">记忆服务暂时不可用，部分上下文可能无法保留。</small>
              )}
              <div className="answer-actions">
                <button
                  className="icon-button"
                  title={copied ? '已复制' : '复制回答'}
                  aria-label="复制回答"
                  onClick={copy}
                >
                  {copied ? <Check /> : <Copy />}
                </button>
                {props.boot.feedback && (
                  <>
                    <button
                      className="icon-button"
                      aria-pressed={turn.rating === 'up'}
                      aria-label="有帮助"
                      title="有帮助"
                      onClick={() => props.vote(turn.request_id, 'up')}
                    >
                      <ThumbsUp />
                    </button>
                    <button
                      className="icon-button"
                      aria-pressed={turn.rating === 'down'}
                      aria-label="没帮助"
                      title="没帮助"
                      onClick={() => setFeedback(true)}
                    >
                      <ThumbsDown />
                    </button>
                  </>
                )}
              </div>
            </>
          )
        )}
      </div>
      {feedback && (
        <Modal title="这次回答有什么问题？" close={() => setFeedback(false)}>
          <textarea
            className="field"
            data-focus
            maxLength={1000}
            value={comment}
            aria-label="反馈内容"
            placeholder="补充说明（选填）"
            rows={3}
            onChange={(e) => setComment(e.target.value)}
          />
          <div className="actions">
            <button className="button" onClick={() => setFeedback(false)}>
              取消
            </button>
            <button
              className="button primary"
              onClick={() => {
                props.vote(turn.request_id, 'down', comment)
                setFeedback(false)
              }}
            >
              提交反馈
            </button>
          </div>
        </Modal>
      )}
    </article>
  )
}

function Composer(props: Props) {
  const textarea = useRef<HTMLTextAreaElement>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const [image, setImage] = useState<File | null>(null)
  const [guide, setGuide] = useState(false)
  const [showSkills, setShowSkills] = useState(false)
  const { draft, setDraft, busy } = props
  useLayoutEffect(() => {
    const el = textarea.current
    if (el) {
      el.style.height = 'auto'
      el.style.height = Math.min(el.scrollHeight, 170) + 'px'
    }
  }, [draft, props.turns.length])
  useEffect(() => {
    setImage(null)
    if (props.focusId > 0 && !matchMedia('(max-width: 760px)').matches) textarea.current?.focus()
  }, [props.focusId])
  function submit() {
    if (!(draft.trim() || image) || busy) return
    props.send(draft.trim() || '请提取图中的可见信息。', image)
    setImage(null)
  }
  function attach(file: File | undefined) {
    if (!file) return
    if (!props.boot.vision) {
      setGuide(true)
      return
    }
    if (!['image/png', 'image/jpeg', 'image/webp', 'image/bmp', 'image/tiff'].includes(file.type))
      return props.notify('请上传 JPG、PNG、WebP、BMP 或 TIFF 图片。')
    const maxMiB = props.boot.image_max_mib
    if (file.size > maxMiB * 1024 * 1024 || !file.size)
      return props.notify(`图片不能为空，最大支持 ${maxMiB} MiB。`)
    setImage(file)
    textarea.current?.focus()
  }
  return (
    <>
      <div
        className="composer"
        onDrop={(e) => {
          e.preventDefault()
          attach(e.dataTransfer.files[0])
        }}
        onDragOver={(e) => e.preventDefault()}
      >
        {image && (
          <div className="attachment">
            <ImagePlus size={16} />
            <span>{image.name}</span>
            <button aria-label="移除图片" onClick={() => setImage(null)}>
              <X size={16} />
            </button>
          </div>
        )}
        <textarea
          aria-label="输入问题"
          ref={textarea}
          value={draft}
          rows={1}
          maxLength={8000}
          placeholder="输入问题，或用 / 调用技能…"
          onChange={(e) => setDraft(e.currentTarget.value)}
          onPaste={(e) => {
            const file = e.clipboardData.files[0]
            if (file) {
              e.preventDefault()
              attach(file)
            }
          }}
          onKeyDown={(e) => {
            if (
              e.key === 'Enter' &&
              !e.nativeEvent.isComposing &&
              !e.shiftKey &&
              (!props.useCtrl || e.ctrlKey || e.metaKey)
            ) {
              e.preventDefault()
              submit()
            }
          }}
        />
        <div className="composer-bar">
          <input
            type="file"
            hidden
            ref={fileInput}
            accept="image/png,image/jpeg,image/webp,image/bmp,image/tiff"
            onChange={(e) => {
              attach(e.target.files?.[0])
              e.target.value = ''
            }}
          />
          <button
            className="attach-button"
            onClick={() => (props.boot.vision ? fileInput.current?.click() : setGuide(true))}
          >
            <ImagePlus size={17} />
            图片分析
          </button>
          <button
            className="memory-link"
            disabled={busy || !!image}
            onClick={() => setShowSkills(true)}
            aria-label="选择技能"
            title="选择技能"
          >
            <Blocks size={17} />
            技能
          </button>
          <button
            className="memory-link memory-button"
            aria-label="记忆管理"
            onClick={props.memory}
            title="查看记忆和回答偏好"
          >
            <BrainCircuit size={17} />
            <span>记忆管理</span>
          </button>
          <span className="flex-gap" />
          {draft.length > 7600 && <small className="muted">{draft.length} / 8000</small>}
          {busy ? (
            <button className="send stop" onClick={props.stop} aria-label="停止生成">
              <Square size={14} fill="currentColor" />
            </button>
          ) : (
            <button
              className="send"
              title="发送问题"
              aria-label="发送问题"
              onClick={submit}
              disabled={!draft.trim() && !image}
            >
              <ArrowUp size={22} strokeWidth={2.3} />
            </button>
          )}
        </div>
      </div>
      {showSkills && (
        <Skills
          close={() => setShowSkills(false)}
          pick={(name, wantsImage) => {
            const next = '/' + name + ' ' + draft.trimStart().replace(/^\/[\p{L}\p{N}-]+(?:\s+|$)/u, '')
            if (next.length > 8000) {
              setShowSkills(false)
              props.notify('输入内容过长，请缩短后再选择技能。')
              return
            }
            setDraft(next)
            setShowSkills(false)
            if (wantsImage) fileInput.current?.click()
            requestAnimationFrame(() => textarea.current?.focus())
          }}
        />
      )}
      {guide && (
        <Modal title="图片分析" close={() => setGuide(false)}>
          <p className="confirm-copy">当前环境未启用视觉服务，图片不会上传。</p>
          <details className="guide">
            <summary>如何启用图片识别？</summary>
            <p>
              部署独立的 OCR 和视觉模型服务，设置 CHBOT_VISION_ENABLED=true 与 VISION_API_BASE_URL
              后，重新启动 chbot。
            </p>
          </details>
          <div className="actions">
            <button
              className="button primary"
              onClick={() => {
                setGuide(false)
                textarea.current?.focus()
              }}
            >
              继续输入
            </button>
          </div>
        </Modal>
      )}
    </>
  )
}

export function Conversation(props: Props) {
  const scroll = useRef<HTMLDivElement>(null)
  const stick = useRef(true)
  const turns = props.turns
  const empty = !turns.length
  useLayoutEffect(() => {
    const el = scroll.current
    if (el && stick.current) el.scrollTop = el.scrollHeight
  }, [turns])
  useLayoutEffect(() => {
    stick.current = true
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight
  }, [props.focusId, turns.length])

  return (
    <div className={'conversation ' + (empty ? 'welcome' : 'ongoing')}>
      {!empty && (
        <div
          className="transcript"
          ref={scroll}
          onScroll={(e) => {
            const t = e.currentTarget
            stick.current = t.scrollHeight - t.scrollTop - t.clientHeight < 110
          }}
        >
          <div className="content-width" aria-live="polite" aria-busy={props.busy}>
            {turns.map((turn, i) => (
              <Answer key={turn.request_id || 'pending' + i} turn={turn} props={props} />
            ))}
          </div>
        </div>
      )}
      <div className="compose-area content-width">
        {empty && (
          <div className="intro">
            <div className="intro-text">
              <h1>
                <Brand compact /> <strong>chbot</strong>
              </h1>
              <p>今天想了解什么？</p>
            </div>
          </div>
        )}
        <Composer {...props} />
      </div>
      <footer className="disclaimer">请核对重要信息，避免提交敏感内容。</footer>
    </div>
  )
}
