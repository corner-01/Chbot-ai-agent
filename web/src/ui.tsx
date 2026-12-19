import { useEffect, useId, useRef } from 'react'
import type { ReactNode } from 'react'
import { ArrowUpRight, X } from 'lucide-react'
import { repoUrl } from './api'
import mark from './mark.svg'

export function Brand({ compact = false }: { compact?: boolean }) {
  return (
    <span className="brand">
      <img src={mark} width="35" height="35" alt="" />
      {!compact && 'chbot'}
    </span>
  )
}

export function GitHub({ text = false }: { text?: boolean }) {
  return (
    <a
      className={text ? 'external-link' : 'icon-button github'}
      href={repoUrl}
      title="在 GitHub 查看源码"
      aria-label="GitHub 源码"
      target="_blank"
      rel="noopener noreferrer"
    >
      <svg viewBox="0 0 24 24" width="21" height="21" fill="currentColor" aria-hidden="true">
        <path d="M12 .7A11.55 11.55 0 0 0 8.35 23.2c.58.1.79-.25.79-.56v-2.2c-3.2.7-3.88-1.36-3.88-1.36-.52-1.33-1.28-1.69-1.28-1.69-1.05-.71.08-.7.08-.7 1.16.09 1.76 1.2 1.76 1.2 1.03 1.74 2.7 1.24 3.35.94.1-.73.4-1.24.73-1.52-2.56-.3-5.26-1.29-5.26-5.73 0-1.27.46-2.3 1.2-3.12-.11-.3-.52-1.48.12-3.07 0 0 .98-.31 3.18 1.2a11.19 11.19 0 0 1 5.77 0c2.2-1.51 3.17-1.2 3.17-1.2.64 1.59.24 2.77.12 3.07.75.82 1.2 1.85 1.2 3.12 0 4.45-2.71 5.43-5.28 5.72.42.35.78 1.05.78 2.14v3.2c0 .32.21.67.8.56A11.55 11.55 0 0 0 12 .7Z" />
      </svg>
      {text && (
        <>
          GitHub <ArrowUpRight size={15} />
        </>
      )}
    </a>
  )
}

export function Modal({
  title,
  close,
  children,
  wide = false,
}: {
  title: string
  close: () => void
  children: ReactNode
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    dialog.querySelector<HTMLElement>('[data-focus]')?.focus()
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={ref}
      className={wide ? 'modal wide' : 'modal'}
      aria-labelledby={id}
      onCancel={close}
      onClick={(event) => {
        if (event.target === ref.current) close()
      }}
    >
      <div className="modal-content">
        <header>
          <h2 id={id}>{title}</h2>
          <button className="icon-button" aria-label="关闭" onClick={close}>
            <X size={20} />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  )
}

export function Confirm({
  title,
  text,
  close,
  action,
}: {
  title: string
  text: string
  close: () => void
  action: () => void
}) {
  return (
    <Modal title={title} close={close}>
      <p className="confirm-copy">{text}</p>
      <div className="actions">
        <button className="button" onClick={close}>
          取消
        </button>
        <button className="button danger" onClick={action}>
          确认删除
        </button>
      </div>
    </Modal>
  )
}

export function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="notice" role="status">
      {children}
    </div>
  )
}

export function message(error: unknown) {
  return error instanceof Error && !(error instanceof TypeError)
    ? error.message
    : '无法连接服务，请检查连接后重试。'
}
