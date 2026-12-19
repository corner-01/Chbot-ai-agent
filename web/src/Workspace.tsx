import { useEffect, useState, useRef } from 'react'
import { LoaderCircle, Upload, Trash2, RefreshCw, CheckCircle2, FileText } from 'lucide-react'
import { api, uploadDocument } from './api'
import { message, Confirm } from './ui'

type Source = 'local' | 'ollama' | 'openai'
type Config = { provider: Source; model: string; base: string; bases: string[] }
const labels = { local: '本地摘录', ollama: 'Ollama', openai: '云端 API' }

export function ModelSettings({ changed }: { changed: (source: string) => void }) {
  const [current, setCurrent] = useState<Config>()
  const [provider, setProvider] = useState<Source>('local')
  const [base, setBase] = useState('')
  const [model, setModel] = useState('')
  const [key, setKey] = useState('')
  const [consent, setConsent] = useState(false)
  const [models, setModels] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  function clear() {
    setNote('')
    setError('')
  }
  async function discover() {
    clear()
    setBusy(true)
    try {
      const data = await api<{ models: string[] }>('model/ollama')
      setModels(data.models)
      setModel((old) => (data.models.includes(old) ? old : data.models[0] || ''))
      if (!data.models.length) setError('尚无本地模型，请在 Ollama 中下载后刷新。')
    } catch (e) {
      setError(message(e) + ' 请确认后端能访问 Ollama。')
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    api<Config>('model')
      .then((c) => {
        setCurrent(c)
        setProvider(c.provider)
        setModel(c.model)
        setBase(c.base || c.bases[0] || '')
        changed(c.provider)
        if (c.provider === 'ollama') void discover()
      })
      .catch((e) => setError(message(e)))
  }, [])
  async function submit(save: boolean) {
    clear()
    setBusy(true)
    try {
      const options = {
        provider,
        model,
        base: provider === 'openai' ? base : '',
        key: provider === 'openai' ? key.trim() : '',
        consent,
      }
      const result = await api<Config>(save ? 'model' : 'model/test', save ? 'PUT' : 'POST', options)
      if (save) {
        setCurrent(result)
        changed(result.provider)
        setKey('')
        setConsent(false)
      }
      setNote(save ? '已应用，下一次提问生效。' : '连接成功，模型已返回回答。')
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  const invalid =
    provider !== 'local' &&
    (!model.trim() || (provider === 'openai' && (!key.trim() || !consent || !base)))
  return (
    <section className="workspace-options">
      <div className="workspace-title">
        <strong>回答模型</strong>
        {current && <small>当前 · {current.model || labels[current.provider]}</small>}
      </div>
      {current && (
        <fieldset disabled={busy} onChange={clear}>
          <div className="provider-tabs">
            {(['local', 'ollama', 'openai'] as const).map((p) => (
              <button
                key={p}
                type="button"
                aria-pressed={provider === p}
                onClick={() => {
                  clear()
                  setProvider(p)
                  setKey('')
                  setConsent(false)
                  setModel(current.provider === p ? current.model : '')
                  if (p === 'ollama') void discover()
                }}
              >
                {labels[p]}
              </button>
            ))}
          </div>
          {provider === 'local' ? (
            <p className="help-text">直接引用本地资料，无需模型或密钥。</p>
          ) : provider === 'ollama' ? (
            <>
              <label>
                已安装的本地模型
                <div className="workspace-line">
                  <select
                    className="field"
                    aria-label="已安装的本地模型"
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                  >
                    {!models.length && <option value="">请刷新模型列表</option>}
                    {models.map((m) => (
                      <option key={m}>{m}</option>
                    ))}
                  </select>
                  <button className="button" aria-label="刷新模型列表" onClick={discover}>
                    <RefreshCw size={16} />
                  </button>
                </div>
              </label>
              <p className="help-text">
                使用后端连接的 Ollama。先下载模型，例如 ollama pull qwen2.5:7b。
              </p>
            </>
          ) : (
            <>
              <label>
                兼容接口地址
                <select
                  className="field"
                  value={base}
                  onChange={(e) => {
                    setBase(e.target.value)
                    setKey('')
                    setConsent(false)
                    setModel('')
                  }}
                >
                  {current.bases.map((b) => (
                    <option key={b}>{b}</option>
                  ))}
                </select>
              </label>
              <label>
                模型名称
                <input
                  className="field"
                  placeholder="填写服务商提供的模型 ID"
                  value={model}
                  maxLength={128}
                  onChange={(e) => setModel(e.target.value)}
                />
              </label>
              <label>
                API Key
                <input
                  type="password"
                  className="field"
                  autoComplete="off"
                  placeholder="仅在服务进程内存中保留"
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                />
              </label>
              <label className="consent">
                <input
                  type="checkbox"
                  checked={consent}
                  onChange={(e) => setConsent(e.target.checked)}
                />
                同意将问题、命中资料和回答指令发送至所选服务。测试仅发送固定短句，可能产生费用。
              </label>
            </>
          )}
          <div className="workspace-line end">
            {busy && <LoaderCircle className="spin" size={18} />}
            {provider !== 'local' && (
              <button className="button" disabled={invalid} onClick={() => submit(false)}>
                测试连接
              </button>
            )}
            <button className="button primary" disabled={invalid} onClick={() => submit(true)}>
              {provider === 'local' ? '使用本地摘录' : '测试并启用'}
            </button>
          </div>
        </fieldset>
      )}
      {note && (
        <div role="status" className="success-line">
          <CheckCircle2 size={16} />
          {note}
        </div>
      )}
      {error && (
        <p className="red" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}

export function Uploads({ refresh }: { refresh: () => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<string[]>([])
  const [remove, setRemove] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  useEffect(() => {
    api<{ files: string[] }>('documents')
      .then((r) => setFiles(r.files))
      .catch((e) => setError(message(e)))
  }, [])
  async function update(file?: File) {
    setBusy(true)
    setError('')
    setNote('')
    setRemove('')
    try {
      if (file && file.size > 131072) throw new Error('单个文件不能超过 128 KiB。')
      const result = file
        ? await uploadDocument(file)
        : await api<{ files: string[] }>('documents?name=' + encodeURIComponent(remove), 'DELETE')
      setFiles(result.files)
      refresh()
      setNote(file ? '已建立索引，现在可以提问。' : '已从知识库移除。')
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="upload-panel">
      <div className="workspace-line">
        <div>
          <strong>我的资料</strong>
          <p>UTF-8 · MD / TXT / JSON 问答 · 单个 ≤ 128 KiB</p>
        </div>
        <input
          type="file"
          hidden
          ref={input}
          accept=".md,.txt,.json"
          onChange={(e) => {
            const f = e.target.files?.[0]
            e.target.value = ''
            if (f) void update(f)
          }}
        />
        <button className="button primary" disabled={busy} onClick={() => input.current?.click()}>
          {busy ? <LoaderCircle className="spin" size={16} /> : <Upload size={16} />}上传资料
        </button>
      </div>
      <p>上传后只检索本工作区的文件。删除全部后恢复默认资料。</p>
      {files.map((name) => (
        <div className="workspace-file" key={name}>
          <FileText size={16} />
          <span>{name}</span>
          <button
            className="icon-button"
            disabled={busy}
            aria-label={'删除 ' + name}
            onClick={() => setRemove(name)}
          >
            <Trash2 size={16} />
          </button>
        </div>
      ))}
      {error && (
        <div className="red" role="alert">
          {error}
        </div>
      )}
      {note && (
        <div role="status" className="success-line">
          <CheckCircle2 size={16} />
          {note}
        </div>
      )}
      {remove && (
        <Confirm
          title="删除资料？"
          text={remove + ' 将从本工作区移除，已有对话仍会保留。'}
          close={() => setRemove('')}
          action={() => update()}
        />
      )}
    </section>
  )
}
