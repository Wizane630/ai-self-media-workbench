import React, { useEffect, useState } from 'react'
import {
  ArrowCounterClockwise, ArrowDown, ArrowLeft, ArrowRight, BookOpen,
  ChatCircleText, Clock, Copy, FileText, MagnifyingGlass, PaperPlaneTilt,
  Plus, Sparkle, Trash, X,
} from '@phosphor-icons/react'
import { api, number, time } from './api'
import { Button, Dialog, Empty, Heading } from './main'

const entryNames = {
  profile: ['关于我', '保存自己的经历、语气和常用案例。新建选题生成初稿时会自动引用。', '创作者素材'],
  idea: ['灵感簿', '随手记一句话想法，想拍时一键转为写稿选题。', '灵感'],
  knowledge: ['收藏片段', '从爆款拆解中收藏的金句、结构或原文片段。', '收藏条目'],
}

export function Materials({ initialTab = 'profile', setRouteTab, rows, change, navigate, openWork }) {
  const [kind, setKind] = useState(initialTab)
  const [selected, setSelected] = useState(null)
  const [search, setSearch] = useState('')
  const [deleting, setDeleting] = useState(null)

  useEffect(() => {
    setKind(initialTab)
  }, [initialTab])

  const [, description, label] = entryNames[kind]
  const found = rows.filter(row => row.kind === kind && (row.title + ' ' + row.content).toLowerCase().includes(search.toLowerCase()))

  async function save(event) {
    event.preventDefault()
    const body = { kind, ...Object.fromEntries(new FormData(event.currentTarget)) }
    if (await change('/entries' + (selected.id ? '/' + selected.id : ''), { method: selected.id ? 'PATCH' : 'POST', body }, '已保存。')) {
      setSelected(null)
    }
  }

  return <>
    <Heading title="素材库" detail={description}>
      <Button icon={Plus} variant="primary" onClick={() => setSelected({})}>添加{label}</Button>
    </Heading>

    <div className="tab-bar">
      <div className="segments">
        {[['profile', '关于我'], ['idea', '灵感'], ['knowledge', '收藏片段']].map(([id, text]) => (
          <button
            key={id}
            type="button"
            className={kind === id ? 'chosen' : ''}
            onClick={() => { setKind(id); if (setRouteTab) setRouteTab(id) }}
          >
            {text} ({rows.filter(r => r.kind === id).length})
          </button>
        ))}
      </div>
      <label className="search archive-search">
        <MagnifyingGlass size={16} />
        <input placeholder={'搜索' + label} value={search} onChange={e => setSearch(e.target.value)} />
      </label>
    </div>

    {found.length ? (
      <div className="entry-grid">
        {found.map(row => (
          <article className="card entry" key={row.id}>
            <h2>{row.title}</h2>
            <p>{row.content}</p>
            <small>{time(row.updated)}</small>
            <div className="inline wrap">
              <Button onClick={() => setSelected(row)}>编辑</Button>
              {row.work_id && <Button onClick={() => openWork(row.work_id)}>查看原作品{row.segment_id ? ' · 片段 ' + row.segment_id : ''}</Button>}
              {kind === 'idea' && (
                <Button
                  icon={ArrowRight}
                  onClick={async () => {
                    const result = await change('/topics', { method: 'POST', body: { idea_id: row.id } }, '已转为写稿选题。')
                    if (result) navigate(result.id)
                  }}
                >
                  转为写稿
                </Button>
              )}
              <Button icon={Trash} variant="subtle" onClick={() => setDeleting(row)}>删除</Button>
            </div>
          </article>
        ))}
      </div>
    ) : <div className="card"><Empty icon={BookOpen} title={'还没有' + label} /></div>}

    {selected && (
      <Dialog title={(selected.id ? '编辑' : '添加') + label} close={() => setSelected(null)}>
        <form className="stack" onSubmit={save}>
          <label>标题<input name="title" autoFocus required defaultValue={selected.title || ''} /></label>
          <label>内容<textarea name="content" rows="6" required defaultValue={selected.content || ''} /></label>
          <button className="button primary" type="submit">保存</button>
        </form>
      </Dialog>
    )}
    {deleting && (
      <Dialog title="删除素材" close={() => setDeleting(null)}>
        <div className="stack">
          <p>删除《{deleting.title}》？</p>
          <Button variant="primary" onClick={async () => { if (await change('/entries/' + deleting.id, { method: 'DELETE' }, '已删除。')) setDeleting(null) }}>确认删除</Button>
        </div>
      </Dialog>
    )}
  </>
}

function blocksToText(blocks) {
  return (blocks || []).map(b => b.text).join('\n\n')
}

function textToBlocks(text, previous = []) {
  const parts = String(text || '').split(/\n\s*\n/).map(s => s.trim()).filter(Boolean)
  if (!parts.length) return []
  return parts.map((part, i) => ({
    id: previous[i]?.id || crypto.randomUUID(),
    text: part,
  }))
}

function speakingEstimate(text) {
  const count = String(text || '').replace(/\s+/g, '').length
  if (!count) return '0 字'
  const secs = Math.max(1, Math.round(count / 4))
  const m = Math.floor(secs / 60)
  const s = secs % 60
  return `${count} 字 · 约 ${m ? m + ' 分 ' : ''}${s} 秒`
}

export function Draft({ id, topics, entries, jobs = [], change, notify, navigate, openWork }) {
  const [form, setForm] = useState(false)
  const [deletingTopic, setDeletingTopic] = useState(null)
  const [doc, setDoc] = useState(null)
  const [draftText, setDraftText] = useState('')
  const [title, setTitle] = useState('')
  const [brief, setBrief] = useState('')
  const [selected, setSelected] = useState([])
  const [autoHumanize, setAutoHumanize] = useState(true)
  const [chatOpen, setChatOpen] = useState(false)
  const [chatInput, setChatInput] = useState('')
  const [suggestedBrief, setSuggestedBrief] = useState('')
  const [reviseNote, setReviseNote] = useState('')
  const [answers, setAnswers] = useState({})
  const [busy, setBusy] = useState('')
  const [history, setHistory] = useState(false)
  const [filter, setFilter] = useState('')

  async function reload() {
    if (!id) return
    try {
      const value = await api('/topics/' + id)
      setDoc(value)
      setTitle(value.topic.title)
      setBrief(value.topic.brief)
      setDraftText(blocksToText(value.versions[0]?.blocks))
      if (value.versions.length > 0) {
        setSelected((value.versions[0]?.references_json || []).filter(row => row.entry_id).map(row => row.entry_id))
      } else {
        setSelected(entries.filter(row => row.kind === 'profile').map(row => row.id))
      }
      const ans = {}
      ;(value.versions[0]?.unknowns || []).forEach(u => { ans[u.id] = u.answer || '' })
      setAnswers(ans)
      if ((value.topic.chat || []).length > 0) setChatOpen(true)
      const lastBot = [...(value.topic.chat || [])].reverse().find(m => m.role === 'assistant' && m.suggested_brief)
      if (lastBot) setSuggestedBrief(lastBot.suggested_brief)
    } catch (error) {
      notify(error.message, true)
    }
  }

  useEffect(() => { reload() }, [id])

  const sourceId = doc?.source?.id
  const sourceJobState = sourceId
    ? jobs.filter(j => j.target === String(sourceId) && ['media', 'asr'].includes(j.kind)).map(j => `${j.id}:${j.status}`).join(',')
    : ''
  const sourceExtracting = !!(sourceId && jobs.some(j => j.target === String(sourceId) && ['media', 'asr'].includes(j.kind) && ['queued', 'running'].includes(j.status)))
  useEffect(() => {
    if (sourceJobState) reload()
  }, [sourceJobState])

  if (!id) {
    return <>
      <Heading title="写稿" detail="挑一个对标爆款或灵感，先定角度再洗成自己的口播稿。">
        <Button icon={Plus} variant="primary" onClick={() => setForm(true)}>新建选题</Button>
      </Heading>
      <div className="card topic-list">
        {topics.map(topic => (
          <div className="topic-item" key={topic.id}>
            <button className="topic-row" onClick={() => navigate(topic.id)}>
              <span className="work-icon"><FileText size={21} /></span>
              <span><strong>{topic.title}</strong><small>{topic.brief || time(topic.created)}</small></span>
              <ArrowRight size={19} />
            </button>
            <button type="button" className="icon-button topic-close" aria-label={'删除' + topic.title} title="删除选题" onClick={() => setDeletingTopic(topic)}>
              <X size={16} />
            </button>
          </div>
        ))}
        {!topics.length && (
          <Empty icon={FileText} title="写稿池还是空的">
            <Button icon={Plus} onClick={() => setForm(true)}>新建第一个选题</Button>
          </Empty>
        )}
      </div>
      {deletingTopic && (
        <Dialog title="删除选题" close={() => setDeletingTopic(null)}>
          <div className="stack">
            <p>确认删除选题《{deletingTopic.title}》及其草稿版本？</p>
            <Button variant="primary" onClick={async () => { if (await change('/topics/' + deletingTopic.id, { method: 'DELETE' }, '已删除选题。')) setDeletingTopic(null) }}>确认删除</Button>
          </div>
        </Dialog>
      )}
      {form && (
        <Dialog title="新建选题" close={() => setForm(false)}>
          <form className="stack" onSubmit={async e => {
            e.preventDefault()
            const result = await change('/topics', { method: 'POST', body: Object.fromEntries(new FormData(e.currentTarget)) }, '已建立选题。')
            if (result) navigate(result.id)
          }}>
            <label>选题标题<input autoFocus name="title" required /></label>
            <label>创作意图与真实素材<textarea name="brief" rows="5" placeholder="想讲给谁听？手里有哪些亲身例子或测试数据？" /></label>
            <button className="button primary" type="submit">建立选题</button>
          </form>
        </Dialog>
      )}
    </>
  }

  if (!doc) return <Empty title="正在读取选题" />

  const version = doc.versions[0]
  const changed = draftText.trim() !== blocksToText(version?.blocks).trim()
  const ideas = entries.filter(row => row.kind !== 'idea' && (row.title + ' ' + row.content).toLowerCase().includes(filter.toLowerCase()))
  const saveBrief = () => change('/topics/' + id, { method: 'PATCH', body: { title, brief } }, '创作意图已保存。')

  async function perform(path, body, message, status) {
    setBusy(status)
    const result = await change('/topics/' + id + path, { method: 'POST', body }, message)
    if (result) await reload()
    setBusy('')
    return result
  }

  const save = () => perform('/versions', { blocks: textToBlocks(draftText, version?.blocks), version_id: version?.id || null }, '已保存新版本。', '保存中…')
  const generate = async overrideIds => {
    setBusy('生成中…')
    if (await saveBrief()) {
      await perform('/versions', {
        action: 'generate',
        entry_ids: overrideIds || selected,
        auto_humanize: autoHumanize,
        version_id: version?.id || null,
      }, '已生成初稿。', '生成中…')
    }
    setBusy('')
  }
  const historical = old => perform('/versions', { action: 'restore', restore_id: old.id, version_id: version.id }, '已恢复为新版本。', '恢复中…')

  async function sendChat(msg = '') {
    setBusy('对话中…')
    const res = await change('/topics/' + id + '/chat', { method: 'POST', body: { message: msg } }, '')
    if (res) {
      setChatInput('')
      setChatOpen(true)
      if (res.suggested_brief) setSuggestedBrief(res.suggested_brief)
      await reload()
    }
    setBusy('')
  }

  async function submitUnknowns(andRegenerate = false) {
    const list = Object.entries(answers).map(([uid, answer]) => ({ id: uid, answer })).filter(x => x.answer.trim())
    if (!list.length) {
      notify('请至少回答一条【待补】问题。', true)
      return
    }
    setBusy('保存素材…')
    const res = await change('/topics/' + id + '/unknowns', { method: 'POST', body: { answers: list } }, '已保存到「关于我」。')
    if (res) {
      const nextIds = Array.from(new Set([...selected, ...(res.references || []).filter(r => r.entry_id).map(r => r.entry_id)]))
      setSelected(nextIds)
      await reload()
      if (andRegenerate) {
        await generate(nextIds)
        return
      }
    }
    setBusy('')
  }

  return <>
    <div className="back-row">
      <Button icon={ArrowLeft} variant="subtle" onClick={() => navigate()}>返回写稿列表</Button>
      <div className="inline wrap">
        {doc.source && <Button onClick={() => openWork(doc.source.id)}>查看拆解报告</Button>}
        {version && <Button icon={Clock} onClick={() => setHistory(true)}>版本历史 · {doc.versions.length}</Button>}
      </div>
    </div>

    <Heading title={doc.topic.title} detail={version ? '最近保存于 ' + time(version.created) : '先写创作意图（或让 AI 问几个问题定角度），再生成初稿'} />

    <div className="draft-grid-2">
      <section className="card form-card stack">
        <div className="heading-mini">
          <h2>定方向</h2>
          <Button icon={ChatCircleText} variant="subtle" onClick={() => setChatOpen(!chatOpen)}>
            {chatOpen ? '收起采访' : 'AI 先问我'}
          </Button>
        </div>

        {chatOpen && (
          <div className="chat-panel stack">
            {!doc.topic.chat?.length && (
              <Button disabled={!!busy} onClick={() => sendChat('')}>开始 2–3 轮提问定角度</Button>
            )}
            {!!doc.topic.chat?.length && (
              <div className="chat-box stack">
                {doc.topic.chat.map((msg, i) => (
                  <div key={i} className={'chat-msg ' + (msg.role === 'user' ? 'user' : 'bot')}>
                    <p>{msg.content}</p>
                    {!!msg.questions?.length && <ul>{msg.questions.map((q, qi) => <li key={qi}>{q}</li>)}</ul>}
                  </div>
                ))}
              </div>
            )}
            <form className="chat-input-row" onSubmit={e => { e.preventDefault(); if (chatInput.trim()) sendChat(chatInput) }}>
              <input value={chatInput} onChange={e => setChatInput(e.target.value)} placeholder="回答问题或补充你的经历…" />
              <Button icon={PaperPlaneTilt} disabled={!!busy || !chatInput.trim()} onClick={() => sendChat(chatInput)}>发送</Button>
            </form>
            {suggestedBrief && (
              <div className="suggested-brief">
                <p className="muted">AI 整理的角度摘要：</p>
                <p>{suggestedBrief}</p>
                <Button onClick={() => setBrief(suggestedBrief)}>填入创作意图</Button>
              </div>
            )}
          </div>
        )}

        <label>选题标题<input value={title} onChange={e => setTitle(e.target.value)} /></label>
        <label>想讲给谁，手上有哪些真实素材<textarea rows="5" value={brief} onChange={e => setBrief(e.target.value)} placeholder="例如：讲给想用 AI 写稿的自媒体人，我实测了三款工具……" /></label>
        <div className="inline wrap"><Button disabled={!!busy} onClick={saveBrief}>保存意图</Button></div>

        {doc.source && doc.source.kind === 'video' && !doc.source.has_transcript ? (
          <div className="chat-panel stack">
            <strong>参考原片逐字稿（尚未提取）</strong>
            <p className="muted">
              {sourceExtracting ? '正在后台下载视频并转写口播逐字稿，完成后会自动显示…' : '当前仅同步了视频标题/简介，尚未提取口播逐字稿。'}
            </p>
            <Button
              variant="primary"
              disabled={sourceExtracting || !!busy}
              onClick={() => change('/works/' + doc.source.id + '/process', {
                method: 'POST',
                body: { action: doc.source.has_media ? 'transcribe' : 'download', permission: true },
              }, '逐字稿提取任务已加入队列。')}
            >
              {sourceExtracting ? '正在提取逐字稿…' : '先提取逐字稿'}
            </Button>
          </div>
        ) : doc.reference ? (
          <details>
            <summary>{doc.source?.kind === 'image' ? '参考图文正文' : '参考原片逐字稿'}</summary>
            <p className="reference">{doc.reference}</p>
          </details>
        ) : null}

        {doc.source_caption && (
          <details>
            <summary>原视频标题 / 简介文案</summary>
            <p className="reference">{doc.source_caption}</p>
          </details>
        )}

        <details>
          <summary>引用素材（已选 {selected.length} 条{!doc.used_profile && version ? ' · 未含关于我' : ''}）</summary>
          <div className="stack" style={{ marginTop: 8 }}>
            <label className="search"><MagnifyingGlass size={16} /><input placeholder="搜关于我和收藏片段" value={filter} onChange={e => setFilter(e.target.value)} /></label>
            <div className="entry-check-list">
              {ideas.map(row => (
                <label className="checkbox" key={row.id}>
                  <input type="checkbox" checked={selected.includes(row.id)} onChange={e => setSelected(e.target.checked ? [...selected, row.id] : selected.filter(item => item !== row.id))} />
                  <span>{row.kind === 'profile' ? '[关于我] ' : '[片段] '}{row.title}</span>
                </label>
              ))}
              {!ideas.length && <p className="muted">还没有「关于我」或收藏片段。</p>}
            </div>
          </div>
        </details>
      </section>

      <section className="card form-card stack">
        <div className="heading-mini">
          <h2>口播稿</h2>
          <div className="inline wrap">
            <Button icon={Sparkle} variant="primary" disabled={!!busy || !brief.trim()} onClick={() => generate()}>
              {busy === '生成中…' ? '生成中…' : '生成初稿'}
            </Button>
            {version && (
              <Button disabled={!!busy || changed} onClick={() => perform('/versions', { action: 'humanize', version_id: version.id }, '已完成去 AI 味改写。', '去 AI 味…')}>
                去 AI 味
              </Button>
            )}
          </div>
        </div>

        <div className="script-meta">
          <label className="checkbox">
            <input type="checkbox" checked={autoHumanize} onChange={e => setAutoHumanize(e.target.checked)} />
            出稿和改稿后自动过一遍「去 AI 味（Humanizer）」
          </label>
          <span>{speakingEstimate(draftText)}</span>
        </div>

        <textarea
          aria-label="口播稿正文"
          className="script-editor"
          rows="16"
          value={draftText}
          onChange={e => setDraftText(e.target.value)}
          placeholder="点击右上角「生成初稿」，或者直接在这里整段撰写口播稿（空一行分段）"
        />

        <div className="inline wrap">
          <Button variant="primary" disabled={!changed || !draftText.trim() || !!busy} onClick={save}>保存修改</Button>
          <Button icon={Copy} disabled={!draftText.trim()} onClick={() => navigator.clipboard.writeText(draftText).then(() => notify('已复制全文到剪贴板。')).catch(() => notify('请手动选中复制。', true))}>复制全文</Button>
          {version && <>
            <a className="button" href={'/api/topics/' + id + '/export?format=md'}><ArrowDown size={16} />导出 Markdown</a>
            <a className="button" href={'/api/topics/' + id + '/export?format=txt'}>TXT</a>
          </>}
        </div>

        {!!version?.humanizer_note && (
          <div className="humanizer-banner"><strong>已过 Humanizer：</strong><span>{version.humanizer_note}</span></div>
        )}

        {doc.similarity.value !== null && (
          <div className={'similarity-banner ' + doc.similarity.level}>
            <div>和原视频逐句比对：<strong>重合 {doc.similarity.value}%</strong>{doc.similarity.verdict ? '（' + doc.similarity.verdict + '）' : ''}</div>
            {!!doc.similarity.matches.length && (
              <details>
                <summary>展开像原视频的 {doc.similarity.matches.length} 句</summary>
                {doc.similarity.matches.map((item, i) => (
                  <div className="sim-match" key={i}>
                    <p>稿件：「{item.text}」</p>
                    {item.source_excerpt && <small>原片：「{item.source_excerpt}」</small>}
                  </div>
                ))}
              </details>
            )}
          </div>
        )}

        {version && (
          <div className="quick-revise stack">
            <h3>在这版基础上改</h3>
            <textarea rows="3" value={reviseNote} onChange={e => setReviseNote(e.target.value)} placeholder="想改哪就说哪，其他地方不动。比如：「开头换成健身房私信那个画面」「第二段太长，砍一半」" />
            <div className="inline wrap">
              <Button
                variant="primary"
                disabled={!!busy || changed || !reviseNote.trim()}
                onClick={async () => {
                  if (await perform('/versions', {
                    action: 'revise',
                    request: reviseNote,
                    auto_humanize: autoHumanize,
                    version_id: version.id,
                  }, '已按意见改写稿件。', '改稿中…')) {
                    setReviseNote('')
                  }
                }}
              >
                {busy === '改稿中…' ? '改稿中…' : '按意见改这版稿子'}
              </Button>
              <Button icon={ArrowCounterClockwise} disabled={!!busy || changed || doc.versions.length < 2} onClick={() => perform('/versions', { action: 'undo', version_id: version.id }, '已撤销上次修改。', '撤销中…')}>
                撤销上次
              </Button>
              {doc.edit_count > 0 && <span className="muted">已改 {doc.edit_count} 次</span>}
            </div>
            {changed && <small className="muted">你手动改过文字，请先点「保存修改」再使用 AI 改稿或撤销。</small>}
          </div>
        )}

        {!!version?.missing.length && (
          <div className="missing-box">
            <h3>需要你补的画面（实拍 / 录屏 / 截图）</h3>
            <ul>{version.missing.map((text, i) => <li key={i}>{text}</li>)}</ul>
          </div>
        )}

        {!!version?.unknowns?.length && (
          <div className="unknowns-card stack">
            <h3>AI 不知道的事（稿子里的【待补】）</h3>
            <p className="muted">填好后会自动沉淀进「关于我」，点「保存并重新出稿」立刻把占位符换成你的真实经历。</p>
            {version.unknowns.map((u, i) => (
              <label key={u.id}>
                <span>{i + 1}. {u.question}</span>
                <textarea rows="2" value={answers[u.id] || ''} onChange={e => setAnswers({ ...answers, [u.id]: e.target.value })} placeholder="写下真实经历或具体细节（留空跳过）" />
              </label>
            ))}
            <div className="inline wrap">
              <Button disabled={!!busy} onClick={() => submitUnknowns(false)}>保存到「关于我」</Button>
              <Button variant="primary" disabled={!!busy} onClick={() => submitUnknowns(true)}>保存并重新出稿</Button>
            </div>
          </div>
        )}
      </section>
    </div>

    {history && (
      <Dialog title="稿件版本历史" close={() => setHistory(false)}>
        <div className="job-list">
          {doc.versions.map((old, i) => (
            <article key={old.id}>
              <div><strong>{old.reason}</strong><small>{time(old.created)}</small></div>
              <p>{old.blocks[0]?.text}</p>
              {i > 0 && <Button onClick={async () => { await historical(old); setHistory(false) }} disabled={!!busy || changed}>恢复这一版</Button>}
            </article>
          ))}
        </div>
      </Dialog>
    )}
  </>
}

export function Settings({ change, notify, jobs }) {
  const [settings, setSettings] = useState(null)
  const [tab, setTab] = useState('model')
  const [includeMedia, setMedia] = useState(false)
  const [provider, setProvider] = useState('local')
  const [busy, setBusy] = useState(false)
  const [testFeedback, setTestFeedback] = useState(null)

  const load = () => api('/settings').then(val => { setSettings(val); setProvider(val.asr_provider || 'local') }).catch(e => notify(e.message, true))
  useEffect(() => { load() }, [])

  if (!settings) return <Empty title="正在读取设置" />

  function buildPayload(formEl, section) {
    const fields = new FormData(formEl)
    const body = Object.fromEntries(fields)
    if (section === 'monitor') {
      body.daily_sync = fields.has('daily_sync')
      body.auto_media = fields.has('auto_media')
      body.asr_provider = provider
      if (!body.asr_key) delete body.asr_key
    } else {
      body.vision = fields.has('vision')
      for (const key of ['vendor_key', 'model_key']) if (!body[key]) delete body[key]
    }
    return body
  }

  async function update(event, section) {
    event.preventDefault()
    const body = buildPayload(event.currentTarget, section)
    setBusy(true)
    if (await change('/settings', { method: 'PATCH', body }, '设置已保存。')) {
      event.target.reset()
      await load()
    }
    setBusy(false)
  }

  async function saveAndTest(event) {
    event.preventDefault()
    const form = event.currentTarget.form
    if (!form) return
    const body = buildPayload(form, 'connection')
    setBusy(true)
    setTestFeedback({ state: 'pending', text: '正在保存并测试模型连通性…' })
    try {
      await api('/settings', { method: 'PATCH', body })
      await load()
      const res = await api('/settings/test-model', { method: 'POST' })
      setTestFeedback({ state: 'ok', text: `已连通（${res.latency_ms}ms · ${res.model || '当前模型'}）` })
      notify('模型连接测试成功。')
    } catch (error) {
      setTestFeedback({ state: 'err', text: error.message })
      notify(error.message, true)
    } finally {
      setBusy(false)
    }
  }

  async function license(event) {
    const file = event.target.files[0]
    if (!file) return
    try {
      if (await change('/license', { method: 'POST', body: JSON.parse(await file.text()) }, '许可证已导入。')) await load()
    } catch {
      notify('请选择有效的许可证 JSON。', true)
    }
  }

  const state = settings.license

  return <>
    <Heading title="设置" detail="配置大模型连接、平台登录、语音转写与本地数据。" />
    <div className="tab-bar">
      <div className="segments">
        <button type="button" className={tab === 'model' ? 'chosen' : ''} onClick={() => setTab('model')}>模型与平台</button>
        <button type="button" className={tab === 'asr' ? 'chosen' : ''} onClick={() => setTab('asr')}>采集与转写</button>
        <button type="button" className={tab === 'data' ? 'chosen' : ''} onClick={() => setTab('data')}>数据与高级</button>
      </div>
    </div>

    {tab === 'model' && (
      <div className="settings-grid">
        <section className="card form-card stack">
          <h2>大模型连接（兼容 OpenAI / 第三方中转站）</h2>
          <form className="stack" key={settings.model + settings.model_url + settings.model_key + settings.vendor_key + settings.vision} onSubmit={e => update(e, 'connection')}>
            <label>API 基址（填到 /v1 即可）<input name="model_url" defaultValue={settings.model_url} required placeholder="例如 https://api.deepseek.com 或 https://中转站/v1" /></label>
            <label>模型 ID（填模型名称，不要填 sk- 密钥）<input name="model" defaultValue={settings.model} placeholder="例如 deepseek-chat、gpt-4o、claude-sonnet-4-5" /></label>
            <label>模型 API Key<input name="model_key" type="password" autoComplete="off" placeholder={settings.model_key ? '已加密保存（留空沿用）' : '填入 sk-... 密钥'} /></label>
            <label>JustOneAPI 令牌（选填）<input name="vendor_key" type="password" autoComplete="off" placeholder={settings.vendor_key ? '已加密保存（留空沿用）' : '使用平台网页读取时可留空'} /></label>
            <label className="checkbox"><input name="vision" type="checkbox" defaultChecked={settings.vision} />用视觉模型分析小红书图片</label>
            <div className="inline wrap">
              <button type="button" disabled={busy} className="button primary" onClick={saveAndTest}>保存并测试连接</button>
              <button type="submit" disabled={busy} className="button">仅保存</button>
              <Button onClick={async () => { if (await change('/settings', { method: 'PATCH', body: { model_key: '', vendor_key: '', asr_key: '' } }, '已清除服务凭据。')) { setTestFeedback(null); load() } }}>清除凭据</Button>
            </div>
          </form>
          {testFeedback && <div className={'inline-status ' + testFeedback.state}>{testFeedback.text}</div>}
          <p className="muted">支持 OneAPI / NewAPI 等第三方中转站；若通道不支持 json_object 参数会自动降级兼容。</p>
        </section>

        <section className="card form-card stack">
          <h2>平台登录（独立 Edge 会话）</h2>
          <p className="muted">登录态只保存在本机工作台独立 Edge 目录中。弹窗后请完成扫码登录，再直接关闭窗口即可。</p>
          <div className="inline wrap">
            {[['douyin', '抖音'], ['xiaohongshu', '小红书']].map(([key, label]) => (
              <Button key={key} onClick={() => change('/login/' + key, { method: 'POST' }, '登录窗口已排队，请留意 Edge。')}>打开{label}登录</Button>
            ))}
          </div>
          <div className="inline wrap"><Button icon={Clock} onClick={jobs}>查看同步与任务记录</Button></div>
        </section>
      </div>
    )}

    {tab === 'asr' && (
      <div className="settings-grid">
        <section className="card form-card stack">
          <h2>监控与转写引擎</h2>
          <form className="stack" key={String(settings.threshold) + settings.asr_model + settings.asr_provider + settings.asr_device + settings.asr_key + settings.daily_sync + settings.auto_media} onSubmit={e => update(e, 'monitor')}>
            <label>默认爆款门槛（倍数）<input type="number" name="threshold" min="1" max="100" step="0.1" required defaultValue={settings.threshold} /></label>
            <label className="checkbox"><input type="checkbox" name="daily_sync" defaultChecked={settings.daily_sync} />每天 18:00 自动同步（北京时间）</label>
            <label className="checkbox"><input type="checkbox" name="auto_media" defaultChecked={settings.auto_media} />自动下载监控新视频并转写</label>
            <label>转写引擎<select value={provider} onChange={e => setProvider(e.target.value)}><option value="local">本机 Whisper（免费离线）</option><option value="cloud">云端 ASR（如硅基流动 SenseVoiceSmall）</option></select></label>
            {provider === 'local' ? <>
              <label>Whisper 模型<select name="asr_model" defaultValue={settings.asr_model}><option value="tiny">tiny（最快）</option><option value="base">base（默认均衡）</option><option value="small">small（推荐中文）</option><option value="medium">medium（高精度）</option><option value="large-v3-turbo">large-v3-turbo（高精加速）</option></select></label>
              <label>计算设备<select name="asr_device" defaultValue={settings.asr_device || 'auto'}><option value="auto">自动检测（有 NVIDIA 显卡自动启用 GPU）</option><option value="cpu">仅使用 CPU</option><option value="cuda">强制 CUDA GPU</option></select></label>
            </> : <>
              <label>云端 ASR 接口基址<input name="asr_url" defaultValue={settings.asr_url || 'https://api.siliconflow.cn/v1'} required /></label>
              <label>云端 ASR 模型名<input name="asr_cloud_model" defaultValue={settings.asr_cloud_model || 'FunAudioLLM/SenseVoiceSmall'} required /></label>
              <label>云端 ASR API Key<input name="asr_key" type="password" autoComplete="off" placeholder={settings.asr_key ? '已加密保存（留空沿用）' : '填入对应服务 API Key'} /></label>
            </>}
            <div className="inline wrap">
              <button type="submit" disabled={busy} className="button primary">保存采集与转写设置</button>
              <Button onClick={async () => { if (await change('/settings/prepare', { method: 'POST' }, '转写检查任务已排队。')) jobs() }}>检查/准备转写环境</Button>
            </div>
          </form>
        </section>
      </div>
    )}

    {tab === 'data' && (
      <div className="settings-grid">
        <section className="card form-card stack">
          <h2>数据与备份</h2>
          <p>本机媒体占用 {number(Math.round(settings.media_size / 1024 / 1024))} MB</p>
          <label className="checkbox"><input type="checkbox" checked={includeMedia} onChange={e => setMedia(e.target.checked)} />备份中包含下载的视频文件</label>
          <a className="button" href={'/api/backup?with_media=' + includeMedia}><ArrowDown size={17} />下载备份 ZIP</a>
          <p className="muted">恢复时先退出工作台，再将备份 ZIP 拖给启动目录中的 restore.cmd。</p>
        </section>

        <section className="card form-card stack">
          <h2>许可与安装标识</h2>
          <p>{({ development: '开发试用构建', trial: '个人试用', personal: '个人许可', institution: '机构席位', invalid: '许可证无效' })[state.kind]}{state.expires ? ' · 到期 ' + time(state.expires) : ''}</p>
          <label>安装标识<input readOnly value={settings.install_id} /></label>
          <Button icon={Copy} onClick={() => navigator.clipboard.writeText(settings.install_id).then(() => notify('已复制安装标识。')).catch(() => notify('可手动选中安装标识复制。', true))}>复制标识</Button>
          <label>导入许可证<input type="file" accept=".json,application/json" onChange={license} disabled={state.kind === 'development'} /></label>
        </section>

        <section className="card form-card stack usage">
          <h2>近期模型用量</h2>
          {settings.usage.length ? (
            <div className="table-scroll">
              <table>
                <thead><tr><th>任务</th><th>模型</th><th>输入</th><th>输出</th><th>时间</th></tr></thead>
                <tbody>{settings.usage.map((row, index) => <tr key={index}><td>{row.task}</td><td>{row.model}</td><td>{number(row.input_tokens)}</td><td>{number(row.output_tokens)}</td><td>{time(row.created)}</td></tr>)}</tbody>
              </table>
            </div>
          ) : <p className="muted">暂无模型调用记录。</p>}
        </section>
      </div>
    )}
  </>
}
