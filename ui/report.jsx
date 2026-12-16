import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowDown, ArrowLeft, ArrowSquareOut, Check, FileText,
  NotePencil, Plus, Sparkle, UploadSimple, VideoCamera,
} from '@phosphor-icons/react'
import { api, duration, number, platformNames, sourceNames } from './api'
import { Button, Dialog, Empty, Platform } from './main'

const LABEL_CLASS = {
  '钩子': 'lbl-hook',
  '承诺': 'lbl-promise',
  '论点': 'lbl-point',
  '案例': 'lbl-case',
  '跑题': 'lbl-tangent',
  '收束': 'lbl-wrap',
  '引导': 'lbl-cta',
}
const ALL_LABELS = ['钩子', '承诺', '论点', '案例', '跑题', '收束', '引导']

function HighlightTimestamps({ text }) {
  const parts = String(text || '').split(/(\b\d{1,2}:\d{2}\b)/g)
  return <>{parts.map((part, i) => /^\d{1,2}:\d{2}$/.test(part)
    ? <span key={i} className="ts-pill">{part}</span>
    : <React.Fragment key={i}>{part}</React.Fragment>)}</>
}

export function ReportView({ ident, data, close, change, notify, saveTopic, fullPage = false, jobNames, jobStatuses, ImportForm }) {
  const [work, setWork] = useState(null)
  const [attach, setAttach] = useState(false)
  const [editing, setEditing] = useState(false)
  const [content, setContent] = useState('')
  const ref = useRef(null)

  const reload = useCallback(() => api('/works/' + ident).then(setWork).catch(e => notify(e.message, true)), [ident, notify])
  const jobState = (data?.jobs || []).filter(job => job.target === String(ident)).map(job => [job.id, job.status].join('.')).join(',')
  useEffect(() => { reload() }, [reload, jobState])

  async function patch(body) {
    if (await change('/works/' + ident, { method: 'PATCH', body }, '已保存。')) {
      setEditing(false)
      reload()
    }
  }

  const process = action => change('/works/' + ident + '/process', { method: 'POST', body: { action, permission: true } }, '任务已加入队列。')

  if (!work) {
    return fullPage ? <Empty title="正在打开作品详情" /> : <Dialog title="正在打开作品" wide close={close} />
  }

  const hasText = work.transcript.length > 0
  const actions = data?.jobs.filter(job => job.target === String(ident) && ['media', 'asr', 'report'].includes(job.kind)) || []
  const segById = Object.fromEntries(work.transcript.map(seg => [seg.id, seg]))

  // Compute proportional widths for the structural timeline bar
  const reportSegments = (work.report?.segments || []).map((group, idx) => {
    const segs = group.ids.map(id => segById[id]).filter(Boolean)
    const start = group.start ?? segs[0]?.start ?? null
    const end = group.end ?? segs[segs.length - 1]?.end ?? null
    const span = start !== null && end !== null && end > start
      ? end - start
      : Math.max(10, segs.reduce((sum, s) => sum + (s.text?.length || 15), 0))
    return { ...group, idx, start, end, span, segs }
  })
  const totalSpan = reportSegments.reduce((sum, g) => sum + g.span, 0) || 1
  const totalSeconds = reportSegments.reduce((max, g) => Math.max(max, g.end || 0), work.duration || 0)

  const inner = (
    <div className="work-detail report-shell">
      {fullPage && (
        <div className="back-row">
          <Button icon={ArrowLeft} variant="subtle" onClick={close}>返回列表</Button>
          <div className="inline wrap">
            {work.report && <a className="button" href={'/api/works/' + work.id + '/report.md'}><ArrowDown size={15} />导出拆解 MD</a>}
            {work.kind === 'video' && hasText && <a className="button" href={'/api/works/' + work.id + '/srt'}><ArrowDown size={15} />导出 SRT</a>}
            <Button icon={Plus} variant="primary" onClick={() => saveTopic(work.id)}>放进选题池</Button>
          </div>
        </div>
      )}

      <div className="report-header card">
        <div className="work-meta">
          <Platform value={work.platform} />
          {work.author && <span>{work.author}</span>}
          <span>{sourceNames[work.source] || work.source}</span>
          {work.duration ? <span>时长 {duration(work.duration)}</span> : null}
          {work.report?.analysis_mode && <span className="tag">{work.report.analysis_mode}</span>}
        </div>
        <h2>{work.title}</h2>
        <div className="detail-metrics">
          {[['点赞', work.likes], ['收藏', work.saves], ['评论', work.comments], ['分享', work.shares], ['播放', work.plays]].map(([label, val]) => (
            <div key={label}>{label}<strong>{number(val)}</strong></div>
          ))}
          {work.report?.ratios?.saves !== undefined && <div>藏赞比<strong>{work.report.ratios.saves}%</strong></div>}
          {work.report?.ratios?.shares !== undefined && <div>转赞比<strong>{work.report.ratios.shares}%</strong></div>}
        </div>
        <div className="inline wrap">
          {!fullPage && <Button icon={Plus} variant="primary" onClick={() => saveTopic(work.id)}>放进选题池</Button>}
          {work.url && <a href={work.url} target="_blank" rel="noreferrer" className="button"><ArrowSquareOut size={16} />打开原作品</a>}
          {work.kind === 'video' && work.url && !work.media && (
            <Button icon={ArrowDown} onClick={() => process('download')}>从平台下载并转写</Button>
          )}
          {work.kind === 'video' && <Button icon={UploadSimple} onClick={() => setAttach(!attach)}>绑定本地媒体</Button>}
          {work.media && <Button onClick={() => process('transcribe')}>重新转写音轨</Button>}
          {hasText && <Button icon={Sparkle} variant={work.report ? '' : 'primary'} onClick={() => process('report')}>{work.report ? '重新结构拆解' : '生成结构拆解'}</Button>}
          {!fullPage && work.kind === 'video' && hasText && <a className="button" href={'/api/works/' + work.id + '/srt'}>导出 SRT</a>}
          {!fullPage && work.report && <a className="button" href={'/api/works/' + work.id + '/report.md'}>导出拆解 MD</a>}
        </div>
        {attach && ImportForm && <ImportForm workId={work.id} change={change} complete={() => { setAttach(false); reload() }} />}
        {actions.length > 0 && <p className="muted">{jobNames[actions[0].kind]} · {jobStatuses[actions[0].status]} {actions[0].message}</p>}
      </div>

      {work.media && <video ref={ref} controls preload="metadata" className="report-video" src={'/api/works/' + work.id + '/media'} />}
      {!!work.pictures.length && (
        <div className="pictures">
          {work.pictures.map((url, i) => (
            <a key={i} id={'picture-' + (i + 1)} href={url} target="_blank" rel="noreferrer">
              <img src={url} alt={'原笔记图片 ' + (i + 1)} loading="lazy" />
            </a>
          ))}
        </div>
      )}

      {work.report && (
        <section className="card timeline-card">
          <div className="timeline-bar" role="navigation" aria-label="视频结构时间轴">
            {reportSegments.map(group => (
              <a
                key={group.idx}
                href={'#report-group-' + group.idx}
                className={'tl-seg ' + (LABEL_CLASS[group.label] || 'lbl-point')}
                style={{ width: (100 * group.span / totalSpan).toFixed(2) + '%' }}
                title={`${group.label}${group.start !== null ? ' · ' + duration(group.start) : ''}`}
                onClick={event => {
                  event.preventDefault()
                  document.getElementById('report-group-' + group.idx)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
                }}
              >
                <span>{group.label}</span>
              </a>
            ))}
          </div>
          {totalSeconds > 0 && (
            <div className="timeline-axis">
              <span>00:00</span>
              <span>{duration(Math.round(totalSeconds / 2))}</span>
              <span>{duration(totalSeconds)}</span>
            </div>
          )}
          <div className="timeline-legend">
            {ALL_LABELS.map(label => (
              <span key={label} className={'legend-item ' + (LABEL_CLASS[label] || '')}>
                <i />{label}
              </span>
            ))}
            <span className="muted">斜体 = 不服务主线</span>
          </div>
        </section>
      )}

      <div className={work.report ? 'report-layout' : 'stack'}>
        <div className="report-main stack">
          <div className="section-title article-title">
            <h3>{work.report ? '逐段结构拆解' : (work.kind === 'video' ? '逐字稿' : '笔记正文')}</h3>
            {(hasText || work.kind === 'image') && (
              <Button icon={NotePencil} variant="subtle" onClick={() => {
                setContent(work.kind === 'image' ? work.body || '' : work.transcript.map(s => s.text.replaceAll('\n', ' ')).join('\n'))
                setEditing(!editing)
              }}>
                {editing ? '取消校对' : '校对原文'}
              </Button>
            )}
          </div>

          {editing ? (
            <form className="card form-card stack" onSubmit={e => {
              e.preventDefault()
              if (work.kind === 'image') {
                patch({ body: content })
              } else {
                const lines = content.split('\n')
                if (lines.length !== work.transcript.length) {
                  notify('校对时请保留原段落数量（' + work.transcript.length + ' 段）。', true)
                  return
                }
                patch({ transcript: work.transcript.map((s, i) => ({ id: s.id, text: lines[i] })) })
              }
            }}>
              <textarea aria-label="校对文本" rows="10" value={content} onChange={e => setContent(e.target.value)} />
              <button className="button primary" type="submit"><Check size={15} />保存校对</button>
            </form>
          ) : work.report ? (
            <div className="segment-list">
              {reportSegments.map(group => (
                <article key={group.idx} id={'report-group-' + group.idx} className={'card segment-card ' + (group.label === '跑题' ? 'is-tangent' : '')}>
                  <div className="segment-head">
                    {group.start !== null && (
                      <button
                        type="button"
                        className="timecode"
                        disabled={!work.media}
                        onClick={() => { if (ref.current) ref.current.currentTime = group.start }}
                        title={work.media ? '跳到此处播放' : '本地无视频时仅展示时间点'}
                      >
                        {duration(group.start)}
                      </button>
                    )}
                    <span className={'seg-badge ' + (LABEL_CLASS[group.label] || '')}><i>▪</i>{group.label}</span>
                  </div>
                  {group.summary && <p className="segment-summary">{group.summary}</p>}
                  {group.comment && <p className="segment-comment">{group.comment}</p>}
                  <details className="segment-raw">
                    <summary>
                      展开这段原文
                      {group.start !== null && group.end !== null ? ` (${duration(group.start)}–${duration(group.end)})` : ''}
                    </summary>
                    <div className="transcript compact">
                      {group.segs.map(seg => (
                        <div key={seg.id} id={'segment-' + seg.id} className="raw-line">
                          {seg.start !== undefined && (
                            <button
                              type="button"
                              className="timecode"
                              disabled={!work.media}
                              onClick={() => { if (ref.current) ref.current.currentTime = seg.start }}
                            >
                              {duration(seg.start)}
                            </button>
                          )}
                          {seg.picture ? (
                            <button type="button" className="text-button" onClick={() => document.getElementById(seg.id)?.scrollIntoView({ block: 'nearest', inline: 'center' })}>
                              {seg.text}
                            </button>
                          ) : <p>{seg.text}</p>}
                          <Button
                            variant="subtle"
                            onClick={() => change('/entries', { method: 'POST', body: { kind: 'knowledge', title: work.title, content: seg.text, work_id: work.id, segment_id: seg.id } }, '片段已收藏到知识库。')}
                          >
                            收藏片段
                          </Button>
                        </div>
                      ))}
                    </div>
                  </details>
                </article>
              ))}
            </div>
          ) : hasText ? (
            <div className="transcript">
              {work.transcript.map(seg => (
                <article key={seg.id} id={'segment-' + seg.id}>
                  <div>
                    <span className="tag">原文</span>
                    {seg.start !== undefined && (
                      <button className="timecode" disabled={!work.media} onClick={() => { if (ref.current) ref.current.currentTime = seg.start }}>
                        {duration(seg.start)}
                      </button>
                    )}
                  </div>
                  {seg.picture ? (
                    <button type="button" className="text-button" onClick={() => document.getElementById(seg.id)?.scrollIntoView({ block: 'nearest', inline: 'center' })}>{seg.text}</button>
                  ) : <p>{seg.text}</p>}
                  <Button onClick={() => change('/entries', { method: 'POST', body: { kind: 'knowledge', title: work.title, content: seg.text, work_id: work.id, segment_id: seg.id } }, '片段已收藏到知识库。')}>收藏片段</Button>
                </article>
              ))}
            </div>
          ) : (
            <div className="card">
              <Empty icon={work.kind === 'video' ? VideoCamera : FileText} title={work.kind === 'video' ? '还没有逐字稿' : '正文尚未读取'}>
                {work.kind === 'video' && work.url && !work.media && (
                  <Button icon={ArrowDown} variant="primary" onClick={() => process('download')}>立即下载并转文字</Button>
                )}
              </Empty>
            </div>
          )}
        </div>

        {work.report && (
          <aside className="report-side card stack">
            <div className="side-block">
              <h3>整体评价</h3>
              <p>{work.report.summary}</p>
            </div>
            {work.report.strengths?.length > 0 && (
              <div className="side-block">
                <h3 className="hot-title">为什么爆</h3>
                <ul className="insight-list">
                  {work.report.strengths.map((line, i) => <li key={i}><HighlightTimestamps text={line} /></li>)}
                </ul>
              </div>
            )}
            {work.report.dropoff?.length > 0 && (
              <div className="side-block">
                <h3 className="warn-title">为什么吓散</h3>
                <ul className="insight-list">
                  {work.report.dropoff.map((line, i) => <li key={i}><HighlightTimestamps text={line} /></li>)}
                </ul>
              </div>
            )}
          </aside>
        )}
      </div>
    </div>
  )

  return fullPage ? inner : <Dialog title="作品与结构拆解" wide close={close}>{inner}</Dialog>
}
