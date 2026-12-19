import { useEffect, useState } from 'react'
import { LoaderCircle } from 'lucide-react'
import { ModelSettings } from './Workspace'
import { api } from './api'
import type { Status } from './api'
import { GitHub, message, Modal } from './ui'

export function StatusView({ demo, close }: { demo: boolean; close: () => void }) {
  const [status, setStatus] = useState<Status>()
  const [error, setError] = useState('')
  useEffect(() => {
    api<Status>('status')
      .then(setStatus)
      .catch((e) => setError(message(e)))
  }, [])
  return (
    <Modal title="服务状态" close={close}>
      {error ? (
        <p className="red">{error}</p>
      ) : !status ? (
        <LoaderCircle className="spin" />
      ) : (
        <>
          <dl className="status-grid">
            <dt>运行模式</dt>
            <dd>{demo ? '本地模式' : '已配置服务'}</dd>
            <dt>回答来源</dt>
            <dd>{status.provider}</dd>
            <dt>知识检索</dt>
            <dd>
              {status.backend === 'local-hybrid'
                ? '本地混合检索'
                : status.backend?.toUpperCase() || '暂未就绪'}
            </dd>
            <dt>当前任务</dt>
            <dd>LangGraph State</dd>
            <dt>短期记忆</dt>
            <dd>
              {status.memory.short_term === 'redis'
                ? 'Redis'
                : status.memory.short_term === 'local'
                  ? '本地内存'
                  : '尚未加载'}{' '}
              · 最近 {status.turns} 轮
            </dd>
            <dt>会话有效期</dt>
            <dd>{status.ttl % 3600 === 0 ? status.ttl / 3600 + ' 小时' : status.ttl + ' 秒'}</dd>
            <dt>长期记忆</dt>
            <dd>{status.memory.long_term === 'sqlite' ? 'SQLite' : '暂未就绪'}</dd>
          </dl>
          <p className="help-text">
            {demo
              ? '知识库采用本地混合检索。在「设置」切换回答模型，在「知识库」上传资料。'
              : '回答可能由已配置的模型服务生成，请勿输入敏感信息。'}
          </p>
        </>
      )}
    </Modal>
  )
}

export type Theme = 'light' | 'dark' | 'system'

export function Settings({
  demo,
  changed,
  theme,
  setTheme,
  useCtrl,
  setCtrl,
  close,
}: {
  demo: boolean
  changed: (source: string) => void
  theme: Theme
  setTheme: (theme: Theme) => void
  useCtrl: boolean
  setCtrl: (b: boolean) => void
  close: () => void
}) {
  return (
    <Modal title="设置" close={close} wide>
      {demo && <ModelSettings changed={changed} />}
      <div className="settings-lines">
        <label>
          外观
          <select value={theme} onChange={(e) => setTheme(e.target.value as Theme)}>
            <option value="light">浅色</option>
            <option value="dark">深色</option>
            <option value="system">跟随系统</option>
          </select>
        </label>
        <label>
          发送快捷键
          <select
            value={useCtrl ? 'ctrl' : 'enter'}
            onChange={(e) => setCtrl(e.target.value === 'ctrl')}
          >
            <option value="enter">Enter</option>
            <option value="ctrl">Ctrl + Enter</option>
          </select>
        </label>
        <div className="row">
          <span>项目源码</span>
          <GitHub text />
        </div>
      </div>
      <p className="help-text">
        当前浏览器通过 Cookie 识别工作区。清理 Cookie
        后将无法从此浏览器访问原对话。原始图片不会保存在对话记录中。
      </p>
    </Modal>
  )
}
