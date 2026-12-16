import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  ArrowDown, ArrowSquareOut, BookOpen, ChartBar, Clock, FileText,
  Fingerprint, Image, Tray, List, MagnifyingGlass, Moon, NotePencil, Plus,
  Radio, Sparkle, Sun, UploadSimple, User, Users, VideoCamera, X,
} from '@phosphor-icons/react'
import { api, duration, number, platformNames, sourceNames, time } from './api'
import { ReportView } from './report'
import { AccountReviewPanel } from './review'
import { Draft, Materials, Settings } from './screens'
import './style.css'

const nav = [
  ['radar', '雷达', Radio],
  ['mine', '我的账号', User],
  ['accounts', '对标', Users],
  ['topics', '写稿', NotePencil],
  ['materials', '素材', BookOpen],
]
const names = {
  radar: '雷达',
  mine: '我的账号',
  accounts: '对标',
  topics: '写稿',
  materials: '素材',
  archive: '拆解报告',
  settings: '设置',
}
const jobNames = { sync: '同步', link: '导入作品', asr: '转写', model: '下载模型', media: '下载媒体', report: '结构拆解', 'login-window': '账号登录' }
const jobStatuses = { queued: '排队', running: '正在处理', done: '完成', failed: '失败', login: '待登录', unavailable: '来源不可用' }

export function Button({ children, icon: Icon, variant = '', className = '', ...props }) {
  return <button type="button" className={'button ' + variant + ' ' + className} {...props}>{Icon && <Icon size={17} />}<span>{children}</span></button>
}
export function Empty({ icon: Icon = Tray, title, children }) {
  return <div className="empty"><Icon size={30} /><strong>{title}</strong>{children && <div>{children}</div>}</div>
}
export function Platform({ value }) {
  return <span className={'platform ' + value}><i />{platformNames[value] || value}</span>
}

function readRoute() {
  const [rawPage = 'radar', rawSub] = decodeURI(window.location.hash.slice(1)).split('/')
  if (rawPage === 'inbox') return ['radar', null, 'inbox']
  if (rawPage === 'archive') {
    const id = rawSub ? Number(rawSub) : null
    return id ? ['archive', id, 'analyzed'] : ['radar', null, 'analyzed']
  }
  if (['profile', 'idea', 'knowledge'].includes(rawPage)) return ['materials', null, rawPage]
  if (rawPage === 'materials') return ['materials', null, ['profile', 'idea', 'knowledge'].includes(rawSub) ? rawSub : 'profile']
  if (rawPage === 'radar') return ['radar', null, ['hot', 'inbox', 'analyzed', 'all'].includes(rawSub) ? rawSub : 'hot']
  const page = names[rawPage] ? rawPage : 'radar'
  return [page, rawSub ? Number(rawSub) || null : null, null]
}

function navigate(page, id) {
  window.location.hash = page + (id ? '/' + id : '')
}

function App() {
  const [route, setRoute] = useState(readRoute)
  const [current, ident, subTab] = route
  const [data, setData] = useState(null)
  const [notice, setNotice] = useState(null)
  const [panel, setPanel] = useState('')
  const [selected, setSelected] = useState(null)
  const [mobile, setMobile] = useState(false)
  const [reportBack, setReportBack] = useState(['radar', 'analyzed'])
  const [theme, setTheme] = useState(() => localStorage.getItem('gaojian-theme') || 'dark')
  const [query, setQuery] = useState({ days: 7, platform: 'all', category: 'all', order: 'score', account: 0 })

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('gaojian-theme', theme)
  }, [theme])

  useEffect(() => {
    const handle = () => { setRoute(readRoute()); setMobile(false); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', handle)
    return () => window.removeEventListener('hashchange', handle)
  }, [])

  const notify = useCallback((text, error = false) => setNotice({ text, error, id: Date.now() }), [])
  useEffect(() => {
    if (!notice) return
    const timeout = setTimeout(() => setNotice(null), 5000)
    return () => clearTimeout(timeout)
  }, [notice])

  const readState = useCallback(() => api('/state?' + new URLSearchParams(query)), [query])
  const refresh = useCallback(async () => { setData(await readState()) }, [readState])
  useEffect(() => {
    let active = true
    const load = () => readState().then(value => { if (active) setData(value) }).catch(error => { if (active) notify(error.message, true) })
    load()
    const timer = setInterval(load, 3200)
    return () => { active = false; clearInterval(timer) }
  }, [readState, notify])

  async function change(path, options, message) {
    try {
      const result = await api(path, options)
      await refresh()
      if (message || result.message) notify(message || result.message)
      return result
    } catch (error) {
      notify(error.message, true)
      return null
    }
  }

  const saveTopic = async workId => {
    const result = await change('/topics', { method: 'POST', body: { work_id: workId } }, '已加入写稿池。')
    if (result) { setSelected(null); navigate('topics', result.id) }
  }

  const createIdeaTopic = async ({ title, brief }) => {
    const result = await change('/topics', { method: 'POST', body: { title, brief } }, '已生成新选题，进入写稿。')
    if (result) { setSelected(null); navigate('topics', result.id) }
  }

  const loading = !data
  const running = data?.jobs.filter(job => ['queued', 'running'].includes(job.status)).length || 0
  const errors = data?.jobs.filter(job => ['login', 'failed', 'unavailable'].includes(job.status)).length || 0
  const today = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: 'long', day: 'numeric', weekday: 'long' }).format(new Date())
  const sync = () => change('/sync', { method: 'POST', body: {} })

  const openFullReport = (id, back = ['radar', 'analyzed']) => {
    setReportBack(back)
    navigate('archive', id)
  }

  return <div className="shell">
    <aside className={'sidebar ' + (mobile ? 'visible' : '')}>
      <a className="brand" href="#radar"><span className="brand-mark"><NotePencil size={23} weight="bold" /></span><span>稿间<small>自媒体工作台</small></span></a>
      <nav aria-label="主导航">
        {nav.map(([id, label, Icon]) => (
          <a key={id} href={'#' + id} className={id === current || (id === 'radar' && current === 'archive') ? 'active' : ''} aria-current={id === current ? 'page' : undefined}>
            <Icon size={18} />
            <span>{label}</span>
            {id === 'radar' && !!data?.stats.new && <small>{data.stats.new}</small>}
          </a>
        ))}
      </nav>
      <div className="sidebar-footer">
        <button type="button" className="theme-toggle" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
          {theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}
          <span>{theme === 'dark' ? '切换清爽浅色' : '切换火种暗色'}</span>
        </button>
        <a href="#settings" className={current === 'settings' ? 'active' : ''}><ChartBar size={18} /><span>设置</span></a>
        <div className="instance"><span className="instance-icon"><Fingerprint size={18} /></span><span>本地工作区<small>{data?.demo ? '含演示数据' : '保存在此电脑'}</small></span></div>
      </div>
    </aside>

    <div className="workspace">
      <header className="toolbar">
        <div className="breadcrumbs">
          <button type="button" className="icon-button mobile-toggle" aria-label="打开菜单" onClick={() => setMobile(!mobile)}><List size={22} /></button>
          <span>工作台</span><b>/</b><strong>{names[current]}</strong>
        </div>
        <div className="toolbar-actions">
          <Button icon={Clock} variant="subtle" onClick={() => setPanel('jobs')}>
            {running ? running + ' 项任务中' : '任务记录'}{!running && !!errors && <i className="attention" />}
          </Button>
          <Button icon={UploadSimple} variant="subtle" onClick={() => setPanel('import')}>导入素材</Button>
          <Button icon={Plus} variant="primary" onClick={() => setPanel('account')}>添加对标</Button>
        </div>
      </header>

      <main className="content">
        {loading && <Empty title="正在打开工作区" />}
        {!loading && <>
          {current === 'radar' && (
            <Radar
              data={data}
              tab={subTab || 'hot'}
              setTab={next => navigate('radar', next === 'hot' ? null : next)}
              query={query}
              setQuery={setQuery}
              today={today}
              sync={sync}
              change={change}
              open={id => { setSelected(id); change('/works/' + id, { method: 'PATCH', body: { seen: true } }) }}
              openReport={id => openFullReport(id, ['radar', 'analyzed'])}
              saveTopic={saveTopic}
              createTopic={createIdeaTopic}
              openImport={() => setPanel('import')}
              addAccount={() => setPanel('account')}
            />
          )}
          {current === 'mine' && (
            <MyAccounts
              data={data}
              addSelf={() => setPanel('my-account')}
              change={change}
              notify={notify}
              open={id => { setSelected(id); change('/works/' + id, { method: 'PATCH', body: { seen: true } }) }}
              openReport={id => openFullReport(id, ['mine'])}
              saveTopic={saveTopic}
              navigateTopic={id => navigate('topics', id)}
            />
          )}
          {current === 'accounts' && (
            <Accounts
              data={data}
              add={() => setPanel('account')}
              change={change}
              view={id => { setQuery(q => ({ ...q, account: id })); navigate('radar') }}
            />
          )}
          {current === 'archive' && (
            <ReportView
              ident={ident}
              data={data}
              fullPage
              close={() => navigate(...reportBack)}
              change={change}
              notify={notify}
              saveTopic={saveTopic}
              jobNames={jobNames}
              jobStatuses={jobStatuses}
              ImportForm={ImportForm}
            />
          )}
          {current === 'topics' && (
            <Draft
              key={ident || 'list'}
              id={ident}
              topics={data.topics}
              entries={data.entries}
              jobs={data.jobs}
              change={change}
              notify={notify}
              navigate={id => navigate('topics', id)}
              openWork={id => navigate('archive', id)}
            />
          )}
          {current === 'materials' && (
            <Materials
              initialTab={subTab || 'profile'}
              setRouteTab={next => navigate('materials', next)}
              rows={data.entries}
              change={change}
              navigate={id => navigate('topics', id)}
              openWork={id => navigate('archive', id)}
            />
          )}
          {current === 'settings' && <Settings change={change} notify={notify} jobs={() => setPanel('jobs')} />}
        </>}
      </main>
    </div>

    {panel && (
      <Dialog title={{ account: '添加对标账号', 'my-account': '添加我的账号', jobs: '同步与处理记录', import: '导入素材' }[panel]} close={() => setPanel('')}>
        {(panel === 'account' || panel === 'my-account') && (
          <AccountForm
            defaultCategory={panel === 'my-account' ? 'self' : 'benchmark'}
            submit={async body => { if (await change('/accounts', { method: 'POST', body }, '账号已加入同步队列。')) setPanel('') }}
          />
        )}
        {panel === 'import' && <ImportForm change={change} complete={workId => { setPanel(''); if (workId) setSelected(workId) }} />}
        {panel === 'jobs' && <Jobs jobs={data?.jobs || []} change={change} />}
      </Dialog>
    )}
    {selected && (
      <ReportView
        ident={selected}
        data={data}
        close={() => setSelected(null)}
        change={change}
        notify={notify}
        saveTopic={saveTopic}
        jobNames={jobNames}
        jobStatuses={jobStatuses}
        ImportForm={ImportForm}
      />
    )}
    {notice && (
      <div role={notice.error ? 'alert' : 'status'} className={'toast ' + (notice.error ? 'error' : '')}>
        <span>{notice.text}</span>
        <button type="button" aria-label="关闭提示" onClick={() => setNotice(null)}><X size={16} /></button>
      </div>
    )}
  </div>
}

export function Heading({ title, detail, children }) {
  return <section className="heading"><div><h1>{title}</h1>{detail && <p>{detail}</p>}</div>{children}</section>
}

function Radar({ data, tab, setTab, query, setQuery, today, sync, change, open, openReport, saveTopic, createTopic, openImport, addAccount }) {
  const [text, setText] = useState('')
  const [brainstorm, setBrainstorm] = useState(null)
  const [trends, setTrends] = useState(null)
  const [trendsOpen, setTrendsOpen] = useState(false)
  const [loadingTrends, setLoadingTrends] = useState(false)
  const [focus, setFocus] = useState('')
  const [useTrends, setUseTrends] = useState(true)
  const [picksOpen, setPicksOpen] = useState(false)
  const [loadingPicks, setLoadingPicks] = useState(false)
  const [allWorks, setAllWorks] = useState([])

  useEffect(() => {
    if (tab !== 'analyzed' && tab !== 'all') return
    let active = true
    api('/state?days=0&order=recent').then(r => { if (active) setAllWorks(r.works) }).catch(() => {})
    return () => { active = false }
  }, [tab, data])

  const filteredHot = data.works.filter(row => row.title.toLowerCase().includes(text.toLowerCase()))
  const filteredAll = allWorks.filter(row => (tab === 'all' || row.analyzed) && row.title.toLowerCase().includes(text.toLowerCase()))
  const filteredInbox = data.inbox.filter(row => row.title.toLowerCase().includes(text.toLowerCase()))
  const update = (key, value) => setQuery({ ...query, [key]: value })

  async function loadTrends(refresh = false) {
    if (!refresh && trendsOpen && trends?.items?.length) {
      setTrendsOpen(false)
      return
    }
    setLoadingTrends(true)
    try {
      const res = await api('/trends' + (refresh ? '?refresh=1' : ''))
      setTrends(res)
      setTrendsOpen(true)
    } catch {
      // Ignore transient trend preview errors; brainstorming handles fallback gracefully.
    } finally {
      setLoadingTrends(false)
    }
  }

  async function runBrainstorm() {
    setLoadingPicks(true)
    const result = await change('/brainstorm', {
      method: 'POST',
      body: { ids: filteredHot.map(row => row.id), focus: focus.trim(), use_trends: useTrends },
    })
    setLoadingPicks(false)
    if (result?.topics) {
      setBrainstorm({ summary: result.summary, topics: result.topics })
      if (Array.isArray(result.trends)) {
        setTrends({ items: result.trends, sources: result.trend_sources || [] })
      }
      setPicksOpen(true)
    }
  }

  function sendIdeaToDraft(item) {
    const lines = [
      `切入类型：${item.tag}`,
      item.trend_ref && `结合热点：${item.trend_ref}`,
      item.hook && `前3秒钩子：${item.hook}`,
      item.angle && `切入角度：${item.angle}`,
      item.why_now && `爆款/热点依据：${item.why_now}`,
      item.source_work && `参考爆款：${item.source_work.title}`,
    ].filter(Boolean)
    createTopic({ title: item.title, brief: lines.join('\n') })
  }

  const rows = tab === 'inbox' ? filteredInbox : tab === 'hot' ? filteredHot : filteredAll
  const analyzedCount = data.stats.reports || 0

  return <>
    <Heading title="内容雷达" detail={today}>
      <div className="inline wrap">
        <div className="compact-stats">
          <span>未读 <b>{number(data.stats.new)}</b></span>
          <span>爆款 <b>{number(data.stats.breakouts)}</b></span>
          <span>对标 <b>{number(data.stats.active)}</b></span>
          <span>已拆 <b>{number(analyzedCount)}</b></span>
        </div>
        <Button icon={UploadSimple} onClick={openImport}>导入素材</Button>
        <Button icon={ArrowDown} variant="primary" onClick={sync}>立即同步</Button>
      </div>
    </Heading>

    <div className="tab-bar">
      <div className="segments">
        <button type="button" className={tab === 'hot' ? 'chosen' : ''} onClick={() => setTab('hot')}>爆款榜</button>
        <button type="button" className={tab === 'inbox' ? 'chosen' : ''} onClick={() => setTab('inbox')}>新进 ({data.stats.new})</button>
        <button type="button" className={tab === 'analyzed' ? 'chosen' : ''} onClick={() => setTab('analyzed')}>已拆报告 ({analyzedCount})</button>
        <button type="button" className={tab === 'all' ? 'chosen' : ''} onClick={() => setTab('all')}>全部作品</button>
      </div>
      <label className="search archive-search">
        <MagnifyingGlass size={16} />
        <input placeholder="搜作品标题" value={text} onChange={e => setText(e.target.value)} />
      </label>
    </div>

    {tab === 'hot' && (
      <section className="card picks-strip">
        <div className="picks-strip-head">
          <div className="inline wrap">
            <span className="section-icon"><Sparkle size={16} weight="fill" /></span>
            <strong>今天值得做</strong>
            <span className="muted">结合近期爆款规律与全网实时热榜，让 AI 自由发散今天最值得拍的新选题</span>
          </div>
          <div className="inline wrap">
            <Button icon={Radio} variant="subtle" disabled={loadingTrends} onClick={() => loadTrends(false)}>
              {loadingTrends ? '拉取热榜…' : (trendsOpen ? '收起热榜' : '实时热榜')}
            </Button>
            {brainstorm?.topics?.length > 0 && (
              <Button variant="subtle" onClick={() => setPicksOpen(!picksOpen)}>
                {picksOpen ? '收起选题' : `展开选题 (${brainstorm.topics.length})`}
              </Button>
            )}
            <Button icon={Sparkle} variant="primary" disabled={loadingPicks} onClick={runBrainstorm}>
              {loadingPicks ? 'AI 策划中…' : 'AI 自由出选题'}
            </Button>
          </div>
        </div>

        <div className="brainstorm-bar">
          <input
            className="brainstorm-focus"
            placeholder="可选：输入想蹭的方向/关键词（或点下方实时热榜自动填入）；留空让 AI 自由发挥"
            value={focus}
            onChange={e => setFocus(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter' && !loadingPicks) runBrainstorm() }}
          />
          {focus && (
            <button type="button" className="icon-button" aria-label="清空方向" onClick={() => setFocus('')}><X size={15} /></button>
          )}
          <label className="checkbox">
            <input type="checkbox" checked={useTrends} onChange={e => setUseTrends(e.target.checked)} />
            <span>结合实时热榜</span>
          </label>
        </div>

        {trendsOpen && trends && (
          <div className="trends-drawer">
            <div className="trends-head">
              <small className="muted">
                {trends.sources?.length ? `已接入 ${trends.sources.join(' · ')}（点击热点填入策划方向）` : '暂未获取到热榜，可稍后刷新或直接让 AI 结合爆款发散'}
              </small>
              <Button variant="subtle" disabled={loadingTrends} onClick={() => loadTrends(true)}>刷新热榜</Button>
            </div>
            {trends.items?.length > 0 && (
              <div className="trend-chips">
                {trends.items.slice(0, 24).map((t, idx) => (
                  <div className="trend-chip" key={`${t.platform}-${idx}`}>
                    <button type="button" className="trend-chip-pick" onClick={() => setFocus(t.title)}>
                      <b>{t.platform}</b>
                      <span>{t.title}</span>
                      {t.hot && <small>{t.hot}</small>}
                    </button>
                    {t.url && (
                      <a className="trend-chip-link" href={t.url} target="_blank" rel="noreferrer" aria-label="查看热点来源">
                        <ArrowSquareOut size={12} />
                      </a>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {picksOpen && brainstorm?.topics?.length > 0 && (
          <div className="brainstorm-results">
            {brainstorm.summary && <div className="brainstorm-summary">{brainstorm.summary}</div>}
            <div className="picks-cards">
              {brainstorm.topics.map((item, idx) => (
                <article className="pick-card" key={`${item.title}-${idx}`}>
                  <div className="pick-card-top">
                    <span className="tag-pill">{item.tag}</span>
                    {item.trend_ref && <span className="trend-ref">{item.trend_ref}</span>}
                  </div>
                  <strong className="idea-title">{item.title}</strong>
                  {item.hook && <p className="idea-hook"><b>开头钩子：</b>{item.hook}</p>}
                  {item.angle && <p className="angle">{item.angle}</p>}
                  {item.why_now && <p>{item.why_now}</p>}
                  <div className="pick-card-actions">
                    <Button icon={NotePencil} onClick={() => sendIdeaToDraft(item)}>一键去写稿</Button>
                    {item.source_work && (
                      <button type="button" className="link" onClick={() => open(item.source_work.id)}>
                        参考原片：{item.source_work.title.slice(0, 14)}{item.source_work.title.length > 14 ? '…' : ''}
                      </button>
                    )}
                  </div>
                </article>
              ))}
            </div>
          </div>
        )}
      </section>
    )}

    <section className="card radar-board">
      {tab === 'hot' && (
        <div className="filter-row top-pad">
          <div className="segments" aria-label="时间范围">
            {[[3, '3 天'], [7, '7 天'], [14, '14 天'], [30, '30 天'], [0, '全部']].map(([value, label]) => (
              <button key={value} type="button" className={value === query.days ? 'chosen' : ''} onClick={() => update('days', value)}>{label}</button>
            ))}
          </div>
          <select aria-label="平台" value={query.platform} onChange={e => update('platform', e.target.value)}>
            <option value="all">全部平台</option>
            <option value="douyin">抖音</option>
            <option value="xiaohongshu">小红书</option>
            <option value="local">本地素材</option>
          </select>
          <select aria-label="排序" value={query.order} onChange={e => update('order', e.target.value)}>
            <option value="score">按倍数</option>
            <option value="likes">按点赞</option>
            <option value="recent">按时间</option>
          </select>
          <select aria-label="账号分组" value={query.category} onChange={e => update('category', e.target.value)}>
            <option value="all">全部分组</option>
            <option value="self">我的账号</option>
            <option value="benchmark">对标</option>
            <option value="teacher">老师</option>
          </select>
          <select aria-label="账号" value={query.account} onChange={e => update('account', Number(e.target.value))}>
            <option value={0}>全部账号</option>
            {data.accounts.map(a => <option value={a.id} key={a.id}>{a.name}</option>)}
          </select>
          <span className="threshold">≥ {data.threshold}× 标红</span>
        </div>
      )}

      <Works
        rows={rows}
        open={open}
        openReport={openReport}
        change={change}
        saveTopic={saveTopic}
        embedded
        empty={
          tab === 'inbox' ? '还没有新进作品'
            : tab === 'analyzed' ? '还没有已拆解报告，可在全部作品里一键拆解'
              : '当前筛选没有作品'
        }
      />

      {!data.accounts.length && tab === 'hot' && (
        <div className="card-actions inline wrap">
          <Button variant="primary" icon={Plus} onClick={addAccount}>添加第一个对标账号</Button>
          <Button onClick={() => change('/demo', { method: 'POST' }, '已加载演示数据。')}>加载演示数据</Button>
        </div>
      )}
    </section>
  </>
}

function Works({ rows, open, openReport, change, saveTopic, empty, embedded = false }) {
  const trigger = (row, action) => change && change('/works/' + row.id + '/process', { method: 'POST', body: { action, permission: true } }, '任务已加入队列。')
  return <div className={embedded ? 'works' : 'card works'}>
    {rows.length ? (
      <div className="table-scroll">
        <table>
          <thead><tr><th>作品</th><th>点赞</th><th>爆款倍数</th><th><span className="sr">操作</span></th></tr></thead>
          <tbody>
            {rows.map(row => (
              <tr key={row.id}>
                <td>
                  <div className="work-title">
                    <span className={'work-icon ' + row.platform}>{row.kind === 'image' ? <Image size={20} /> : <VideoCamera size={20} />}</span>
                    <div>
                      <button className="work-name" onClick={() => row.analyzed && openReport ? openReport(row.id) : open(row.id)}>{row.title}</button>
                      <div className="work-meta">
                        <Platform value={row.platform} />
                        {row.category === 'self' && <span className="pill self">我的</span>}
                        {row.author && <span>{row.author}</span>}
                        {row.duration ? <span>{duration(row.duration)}</span> : null}
                        <span>{row.published ? time(row.published) : '发布时间缺失'}</span>
                        {row.analyzed ? <span className="pill done">已拆</span> : row.transcribed ? <span className="pill">已转写</span> : null}
                        {row.source === 'demo' && <span>演示</span>}
                      </div>
                    </div>
                  </div>
                </td>
                <td className="table-num">{row.approximate ? '≈ ' : ''}{number(row.likes)}</td>
                <td><span className={'factor ' + (row.breakout ? 'hot' : '')} title={row.baseline_size + ' 个基线样本'}>{row.multiplier !== null ? row.multiplier.toFixed(2) + '×' : '—'}</span></td>
                <td>
                  <div className="inline row-actions">
                    {row.analyzed ? <Button variant="subtle" onClick={() => openReport ? openReport(row.id) : open(row.id)}>看拆解</Button>
                      : (row.transcribed || row.kind === 'image') && change ? <Button variant="subtle" onClick={() => trigger(row, 'report')}>拆</Button>
                        : row.kind === 'video' && change ? <Button variant="subtle" onClick={() => trigger(row, row.has_media ? 'transcribe' : 'download')}>转写</Button> : null}
                    <button className="icon-button" type="button" title="加入写稿" aria-label={'将' + row.title + '加入写稿'} onClick={() => saveTopic(row.id)}><Plus size={18} /></button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    ) : <Empty title={empty} />}
  </div>
}

function AccountCard({ a, index, change, view }) {
  const [confirming, setConfirming] = useState(false)
  const catLabel = a.category === 'self' ? '我的账号' : a.category === 'teacher' ? '老师' : '对标'
  return (
    <article className="card account">
      <div className="account-title">
        <span className={'avatar avatar-' + index % 4}>{a.name.slice(0, 1)}</span>
        <div>
          <h2>{a.name}</h2>
          <div className="work-meta">
            <Platform value={a.platform} />
            <span className={a.category === 'self' ? 'pill self' : ''}>{catLabel}</span>
            <span>{sourceNames[a.source]}</span>
          </div>
        </div>
        {a.url && <a className="icon-button" href={a.url} target="_blank" rel="noreferrer" aria-label="打开作者主页"><ArrowSquareOut size={17} /></a>}
      </div>
      <div className="bar-graph" aria-label="近期作品点赞走势">{a.trend.map((value, i) => <span title={number(value) + ' 赞'} key={i} style={{ height: Math.max(4, 100 * Math.log10(value + 1) / Math.max(1, Math.log10(Math.max(...a.trend) + 1))) + '%' }} />)}</div>
      <dl className="account-metrics"><div><dt>粉丝</dt><dd>{number(a.followers)}</dd></div><div><dt>中位赞</dt><dd>{number(a.baseline)}</dd></div><div><dt>作品</dt><dd>{a.total}</dd></div><div><dt>爆款</dt><dd>{a.breakouts}</dd></div></dl>
      <p className="muted">{a.last_sync ? '更新于 ' + time(a.last_sync) : '尚未同步'}{!a.active ? ' · 已暂停' : ''}</p>
      {a.active_job && <p className="job-progress">{jobNames[a.active_job.kind] || a.active_job.kind}中{a.active_job.title ? ' · ' + a.active_job.title : ''} ({a.active_job.count} 项)</p>}
      <div className="inline wrap">
        <Button onClick={() => view(a.id)}>{a.category === 'self' ? '整体复盘' : '看榜单'}</Button>
        {a.source !== 'demo' && <>
          <Button onClick={() => change('/sync', { method: 'POST', body: { id: a.id } })} disabled={!a.active}>同步</Button>
          <Button onClick={() => change('/accounts/' + a.id, { method: 'PATCH', body: { active: !a.active } }, a.active ? '已暂停监控。' : '已启用监控。')}>{a.active ? '暂停' : '恢复'}</Button>
          <select aria-label="数据来源" value={a.source} onChange={e => change('/accounts/' + a.id, { method: 'PATCH', body: { source: e.target.value } }, '已更新来源。')}><option value="browser">网页</option><option value="justone">JustOneAPI</option></select>
          <select aria-label="账号分组" value={a.category} onChange={e => change('/accounts/' + a.id, { method: 'PATCH', body: { category: e.target.value } }, '已更新分组。')}><option value="self">我的账号</option><option value="benchmark">对标</option><option value="teacher">老师</option></select>
          {confirming ? <>
            <Button variant="primary" onClick={() => change('/accounts/' + a.id, { method: 'DELETE' }, '已移除账号。')}>确认移除</Button>
            <Button variant="subtle" onClick={() => setConfirming(false)}>取消</Button>
          </> : <Button variant="subtle" onClick={() => setConfirming(true)}>移除</Button>}
        </>}
      </div>
    </article>
  )
}

function MyAccounts({ data, addSelf, change, notify, open, openReport, saveTopic, navigateTopic }) {
  const [order, setOrder] = useState('recent')
  const [viewMode, setViewMode] = useState('all')
  const [acctId, setAcctId] = useState(0)
  const [reviewAcctId, setReviewAcctId] = useState(0)
  const [q, setQ] = useState('')
  const [works, setWorks] = useState([])
  const selfAccounts = data.accounts.filter(a => a.category === 'self')

  useEffect(() => {
    if (selfAccounts.length && !selfAccounts.some(a => a.id === reviewAcctId)) {
      setReviewAcctId(selfAccounts[0].id)
    }
  }, [selfAccounts, reviewAcctId])

  useEffect(() => {
    if (!selfAccounts.length) {
      setWorks([])
      return
    }
    let active = true
    const qs = new URLSearchParams({ days: 0, category: 'self', order, account: acctId })
    api('/state?' + qs).then(r => { if (active) setWorks(r.works) }).catch(() => {})
    return () => { active = false }
  }, [order, acctId, data, selfAccounts.length])

  const visibleWorks = works.filter(w =>
    (viewMode === 'all' || (viewMode === 'breakout' ? w.breakout : w.analyzed))
    && w.title.toLowerCase().includes(q.toLowerCase())
  )

  const focusAccount = id => {
    setReviewAcctId(id)
    setAcctId(id)
    document.getElementById('my-review-section')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const syncAllMine = async () => {
    const activeIds = selfAccounts.filter(a => a.active && a.source !== 'demo').map(a => a.id)
    for (const id of activeIds) {
      await change('/sync', { method: 'POST', body: { id } })
    }
  }

  return <>
    <Heading title="我的账号" detail="绑定并同步自己的抖音或小红书主页，整体复盘爆款话题规律与下期选题。">
      <div className="inline wrap">
        {selfAccounts.some(a => a.active && a.source !== 'demo') && (
          <Button icon={ArrowDown} onClick={syncAllMine}>同步我的账号</Button>
        )}
        <Button icon={Plus} variant="primary" onClick={addSelf}>添加我的账号</Button>
      </div>
    </Heading>

    {selfAccounts.length ? (
      <div className="stack" style={{ gap: 18 }}>
        <div className="account-grid">
          {selfAccounts.map((a, index) => <AccountCard key={a.id} a={a} index={index} change={change} view={focusAccount} />)}
        </div>

        <AccountReviewPanel
          accounts={selfAccounts}
          selectedId={reviewAcctId}
          setSelectedId={setReviewAcctId}
          change={change}
          notify={notify}
          open={open}
          openReport={openReport}
          navigateTopic={navigateTopic}
        />

        <section id="my-works-section" className="card radar-board">
          <div className="section-title">
            <div><h2>我的全部作品</h2><p>查看单条数据、提取逐字稿、单条结构拆解或加入写稿</p></div>
            <span className="threshold">共 {visibleWorks.length} 条</span>
          </div>
          <div className="filter-row">
            <div className="segments">
              {[['all', '全部'], ['breakout', '爆款'], ['analyzed', '已拆复盘']].map(([val, label]) => (
                <button key={val} type="button" className={viewMode === val ? 'chosen' : ''} onClick={() => setViewMode(val)}>{label}</button>
              ))}
            </div>
            <div className="segments">
              {[['recent', '按时间'], ['score', '按倍数'], ['likes', '按点赞']].map(([val, label]) => (
                <button key={val} type="button" className={order === val ? 'chosen' : ''} onClick={() => setOrder(val)}>{label}</button>
              ))}
            </div>
            {selfAccounts.length > 1 && (
              <select aria-label="筛选账号" value={acctId} onChange={e => setAcctId(Number(e.target.value))}>
                <option value={0}>全部我的账号</option>
                {selfAccounts.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            )}
            <label className="search"><MagnifyingGlass size={16} /><input placeholder="搜我的作品" value={q} onChange={e => setQ(e.target.value)} /></label>
          </div>
          <Works rows={visibleWorks} open={open} openReport={openReport} change={change} saveTopic={saveTopic} embedded empty="尚未同步到作品，可点上方「同步」" />
        </section>
      </div>
    ) : (
      <div className="card">
        <Empty icon={User} title="还没有添加我的账号">
          <p className="muted" style={{ marginBottom: 10 }}>粘贴你自己的抖音或小红书主页链接，即可同步历史作品、看中位点赞与爆款复盘。</p>
          <Button icon={Plus} variant="primary" onClick={addSelf}>添加我的账号</Button>
        </Empty>
      </div>
    )}
  </>
}

function Accounts({ data, add, change, view }) {
  const [q, setQ] = useState('')
  const [group, setGroup] = useState('all')
  const [sortBy, setSortBy] = useState('breakouts')
  const filtered = data.accounts
    .filter(a => a.category !== 'self' && (group === 'all' || a.category === group) && a.name.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) => sortBy === 'followers' ? (b.followers || 0) - (a.followers || 0)
      : sortBy === 'baseline' ? (b.baseline || 0) - (a.baseline || 0)
        : (b.breakouts || 0) - (a.breakouts || 0))
  return <>
    <Heading title="对标账号" detail="查看对标与老师账号的作品走势、中位点赞、爆款数和实时抓取进度。">
      <Button icon={Plus} variant="primary" onClick={add}>添加对标</Button>
    </Heading>
    <div className="filter-row account-controls card">
      <span className="muted">爆款门槛</span>
      <div className="segments">{[1.5, 2, 3, 5].map(val => <button key={val} type="button" className={Number(data.threshold) === val ? 'chosen' : ''} onClick={() => change('/settings', { method: 'PATCH', body: { threshold: val } }, '爆款门槛已调为 ' + val + '×。')}>{val}×</button>)}</div>
      <select aria-label="账号分组" value={group} onChange={e => setGroup(e.target.value)}><option value="all">全部分组</option><option value="benchmark">对标</option><option value="teacher">老师</option></select>
      <select aria-label="排序" value={sortBy} onChange={e => setSortBy(e.target.value)}><option value="breakouts">按爆款数</option><option value="baseline">按中位赞</option><option value="followers">按粉丝</option></select>
      <label className="search"><MagnifyingGlass size={16} /><input placeholder="搜账号名称" value={q} onChange={e => setQ(e.target.value)} /></label>
    </div>
    <div className="account-grid">
      {filtered.map((a, index) => <AccountCard key={a.id} a={a} index={index} change={change} view={view} />)}
    </div>
    {!filtered.length && <div className="card"><Empty icon={Users} title="暂无对标账号"><Button icon={Plus} onClick={add}>添加对标账号</Button></Empty></div>}
  </>
}

export function Dialog({ title, close, children, wide = false }) {
  const ref = useRef(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return (
    <dialog ref={ref} className={wide ? 'dialog wide' : 'dialog'} aria-label={title} onCancel={event => { event.preventDefault(); close() }}>
      <div className="dialog-top"><h2>{title}</h2><button className="icon-button" onClick={close} aria-label="关闭"><X size={21} /></button></div>
      <div className="dialog-body">{children}</div>
    </dialog>
  )
}

function AccountForm({ submit, defaultCategory = 'benchmark' }) {
  const [saving, setSaving] = useState(false)
  return (
    <form className="stack" onSubmit={async event => { event.preventDefault(); setSaving(true); await submit(Object.fromEntries(new FormData(event.currentTarget))); setSaving(false) }}>
      <label>作者主页地址<input name="url" required autoFocus placeholder="粘贴公开主页（/user/MS4w...）、/user/self 或分享短链" /></label>
      <small className="muted">支持公开主页、个人中心 /user/self（需已在设置中登录抖音）或手机抖音「分享主页」短链接。</small>
      <label>账号备注<input name="name" placeholder="可选，首次同步后填入平台昵称" /></label>
      <label>分组<select name="category" defaultValue={defaultCategory}><option value="self">我的账号</option><option value="benchmark">对标</option><option value="teacher">老师</option></select></label>
      <label>数据来源<select name="source"><option value="browser">平台网页</option><option value="justone">JustOneAPI</option></select></label>
      <button className="button primary" type="submit" disabled={saving}>添加并同步</button>
    </form>
  )
}

function ImportForm({ change, complete, workId }) {
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState('local')
  async function submit(event) {
    event.preventDefault(); setBusy(true)
    const body = new FormData(event.currentTarget)
    const result = tab === 'local'
      ? await change('/works/upload', { method: 'POST', body }, '媒体已导入，等待转写。')
      : await change('/works/link', { method: 'POST', body: { url: body.get('url'), fetch_media: body.get('fetch') === 'on' } }, '作品已加入导入队列。')
    setBusy(false)
    if (result) complete(result.work_id)
  }
  return (
    <form onSubmit={submit} className="stack">
      {!workId && <div className="segments">{[['local', '本地音视频'], ['link', '平台链接']].map(([id, label]) => <button key={id} type="button" className={id === tab ? 'chosen' : ''} onClick={() => setTab(id)}>{label}</button>)}</div>}
      {tab === 'local' ? <>
        <label>音视频文件<input name="file" type="file" accept="audio/*,video/*,.mkv" required /></label>
        {workId ? <input type="hidden" name="work_id" value={workId} /> : <label>标题<input name="title" placeholder="默认使用文件名" /></label>}
      </> : <>
        <label>作品链接<input name="url" required placeholder="粘贴抖音或小红书作品链接（支持精选 modal_id 与分享口令）" /></label>
        <label className="checkbox"><input name="fetch" type="checkbox" defaultChecked />同时下载并转写音频</label>
      </>}
      <button className="button primary" disabled={busy} type="submit">{busy ? '正在导入…' : '导入素材'}</button>
    </form>
  )
}

function Jobs({ jobs, change }) {
  return jobs.length ? (
    <div className="job-list">
      {jobs.map(job => (
        <article key={job.id}>
          <div><strong>{jobNames[job.kind] || job.kind}</strong><small>{time(job.updated)}</small></div>
          <span className={'status ' + job.status}>{jobStatuses[job.status]}</span>
          {job.message && <p>{job.message}</p>}
          {['failed', 'login', 'unavailable'].includes(job.status) && (
            <Button onClick={() => change('/jobs/' + job.id + '/retry', { method: 'POST' }, '任务已重新排队。')}>重试</Button>
          )}
          {['queued', 'running'].includes(job.status) && (
            <Button onClick={() => change('/jobs/' + job.id + '/cancel', { method: 'POST' }, '已终止任务。')}>
              {job.kind === 'login-window' ? '关闭登录窗' : '终止任务'}
            </Button>
          )}
        </article>
      ))}
    </div>
  ) : <Empty title="暂无任务记录" />
}

createRoot(document.getElementById('root')).render(<App />)
