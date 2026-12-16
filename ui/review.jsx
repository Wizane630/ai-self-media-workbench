import React, { useCallback, useEffect, useState } from 'react'
import { ArrowDown, ArrowRight, Fire, Plus, Sparkle, TrendDown } from '@phosphor-icons/react'
import { api, number, time } from './api'
import { Button, Empty } from './main'

const VERDICT_CLASS = {
  '主攻爆款': 'verdict-hot',
  '稳定基本盘': 'verdict-base',
  '谨慎/少发': 'verdict-cold',
}

function BucketList({ title, rows }) {
  if (!rows?.length) return null
  const bestMedian = Math.max(...rows.map(r => r.median_likes || 0), 1)
  return (
    <div className="card form-card stack">
      <h3>{title}</h3>
      <div className="stack">
        {rows.map(row => (
          <div className="bucket-row" key={row.label}>
            <div className="bucket-head">
              <strong>{row.label}</strong>
              <span className="muted">{row.count} 条 · 中位 {number(row.median_likes)} 赞{row.breakouts ? ` · ${row.breakouts} 爆款` : ''}</span>
            </div>
            <div className="bucket-bar">
              <span style={{ width: Math.max(6, Math.round(100 * (row.median_likes || 0) / bestMedian)) + '%' }} />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

export function AccountReviewPanel({ accounts, selectedId, setSelectedId, change, notify, open, openReport, navigateTopic }) {
  const [payload, setPayload] = useState(null)
  const [selectedReviewId, setSelectedReviewId] = useState(0)
  const [busy, setBusy] = useState(false)

  const currentAccount = accounts.find(a => a.id === selectedId) || accounts[0]
  const activeId = currentAccount?.id || 0

  const loadReview = useCallback(() => {
    if (!activeId) return
    api(`/accounts/${activeId}/review`).then(res => {
      setPayload(res)
      setSelectedReviewId(res.latest?.id || 0)
    }).catch(e => notify(e.message, true))
  }, [activeId, notify])

  useEffect(() => {
    loadReview()
  }, [loadReview, currentAccount?.last_sync, currentAccount?.total])

  async function runAIReview() {
    if (!activeId) return
    setBusy(true)
    try {
      const res = await api(`/accounts/${activeId}/review`, { method: 'POST' })
      notify('已完成账号整体复盘。')
      setSelectedReviewId(res.id)
      loadReview()
    } catch (e) {
      notify(e.message, true)
    } finally {
      setBusy(false)
    }
  }

  async function draftFromTopic(item) {
    const brief = [item.angle, item.basis ? '复盘依据：' + item.basis : ''].filter(Boolean).join('\n\n')
    const result = await change('/topics', { method: 'POST', body: { title: item.title, brief } }, '已加入写稿池。')
    if (result) navigateTopic(result.id)
  }

  if (!activeId || !payload) {
    return (
      <section id="my-review-section" className="card form-card">
        <Empty title="正在计算账号整体复盘数据" />
      </section>
    )
  }

  const stats = payload.stats || {}
  const history = payload.history || []
  const activeReview = history.find(item => item.id === selectedReviewId) || payload.latest
  const report = activeReview?.report

  const ratioStr = [
    stats.avg_save_ratio !== null && stats.avg_save_ratio !== undefined ? `藏赞 ${stats.avg_save_ratio}%` : null,
    stats.avg_share_ratio !== null && stats.avg_share_ratio !== undefined ? `转赞 ${stats.avg_share_ratio}%` : null,
  ].filter(Boolean).join(' · ') || '—'

  return (
    <section id="my-review-section" className="review-panel stack">
      <div className="card form-card review-header">
        <div className="heading-mini" style={{ marginBottom: 0 }}>
          <div>
            <h2>账号整体复盘 · {payload.account?.name}</h2>
            <p className="muted">自动盘点全部历史作品的爆款规律、话题矩阵与下期可直接拍的选题</p>
          </div>
          <div className="inline wrap">
            {accounts.length > 1 && (
              <select aria-label="选择复盘账号" value={activeId} onChange={e => setSelectedId(Number(e.target.value))}>
                {accounts.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            )}
            {history.length > 1 && (
              <select aria-label="历史复盘版本" value={activeReview?.id || 0} onChange={e => setSelectedReviewId(Number(e.target.value))}>
                {history.map(h => <option key={h.id} value={h.id}>{time(h.created)}（{h.work_count} 条）</option>)}
              </select>
            )}
            {activeReview && (
              <a className="button" href={`/api/accounts/${activeId}/review.md`}><ArrowDown size={15} />导出复盘 MD</a>
            )}
            <Button icon={Sparkle} variant="primary" disabled={busy || stats.total < 2} onClick={runAIReview}>
              {busy ? '正在分析全部作品…' : activeReview ? '重新生成 AI 复盘' : '生成 AI 整体复盘'}
            </Button>
          </div>
        </div>

        <div className="review-kpis">
          <div className="kpi-box"><span>已同步作品</span><strong>{number(stats.total)}</strong></div>
          <div className="kpi-box"><span>爆款数 / 爆款率</span><strong>{number(stats.breakouts)} 条 · {stats.breakout_rate ?? 0}%</strong></div>
          <div className="kpi-box"><span>中位点赞</span><strong>{number(stats.median_likes)}</strong></div>
          <div className="kpi-box"><span>平均互动转化</span><strong>{ratioStr}</strong></div>
        </div>
      </div>

      {stats.total > 0 && (
        <div className="review-split">
          <div className="card form-card stack">
            <h3 className="inline"><Fire size={17} />红榜 · 表现最好的作品</h3>
            <div className="rb-list">
              {(stats.top_works || []).map(w => (
                <div className="rb-row" key={w.id}>
                  <button type="button" className="text-button" onClick={() => open(w.id)}>{w.title}</button>
                  <span className="rb-meta">
                    <b>{number(w.likes)} 赞</b>
                    {w.multiplier !== null && <span className={'factor ' + (w.breakout ? 'hot' : '')}>{w.multiplier.toFixed(2)}×</span>}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="card form-card stack">
            <h3 className="inline"><TrendDown size={17} />黑榜 · 流量偏低的作品</h3>
            <div className="rb-list">
              {(stats.bottom_works || []).map(w => (
                <div className="rb-row" key={w.id}>
                  <button type="button" className="text-button" onClick={() => open(w.id)}>{w.title}</button>
                  <span className="rb-meta">
                    <b>{number(w.likes)} 赞</b>
                    {w.multiplier !== null && <span className="factor">{w.multiplier.toFixed(2)}×</span>}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {(stats.duration_buckets?.length > 0 || stats.time_buckets?.length > 0) && (
        <div className="review-split">
          <BucketList title="视频时长带表现" rows={stats.duration_buckets} />
          <BucketList title="发布时段表现（北京时间）" rows={stats.time_buckets} />
        </div>
      )}

      {report ? (
        <div className="stack">
          <div className="card form-card stack formula-box">
            <div className="heading-mini" style={{ marginBottom: 0 }}>
              <h3>AI 核心诊断</h3>
              <span className="muted">复盘于 {time(activeReview.created)} · 基于 {activeReview.work_count} 条作品</span>
            </div>
            <p className="review-headline">{report.headline}</p>
            {report.positioning && <p className="muted">{report.positioning}</p>}
          </div>

          {report.pillars?.length > 0 && (
            <div className="card form-card stack">
              <h3>话题支柱爆款矩阵（什么话题能出爆款）</h3>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>话题方向</th>
                      <th>建议</th>
                      <th>作品数</th>
                      <th>中位赞</th>
                      <th>爆款率</th>
                      <th>归因与代表作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.pillars.map((p, idx) => (
                      <tr key={idx}>
                        <td><strong>{p.topic}</strong></td>
                        <td><span className={'verdict-pill ' + (VERDICT_CLASS[p.verdict] || 'verdict-base')}>{p.verdict}</span></td>
                        <td className="table-num">{p.count}</td>
                        <td className="table-num">{number(p.median_likes)}</td>
                        <td className="table-num">{p.breakout_rate}%</td>
                        <td>
                          <div className="stack" style={{ gap: 4 }}>
                            {p.reason && <span>{p.reason}</span>}
                            {p.samples?.length > 0 && (
                              <div className="inline wrap">
                                {p.samples.map(s => (
                                  <button key={s.id} type="button" className="sample-chip" onClick={() => open(s.id)}>
                                    {s.title.slice(0, 22)}{s.title.length > 22 ? '…' : ''} ({number(s.likes)}赞)
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div className="review-split">
            <div className="card form-card stack">
              <h3>专属爆款公式</h3>
              {report.viral_formula?.formula && <p className="formula-quote">{report.viral_formula.formula}</p>}
              {report.viral_formula?.patterns?.length > 0 && (
                <ul className="insight-list">
                  {report.viral_formula.patterns.map((line, i) => <li key={i}>{line}</li>)}
                </ul>
              )}
            </div>

            <div className="card form-card stack">
              <h3>哑火避坑清单 & 下一步动作</h3>
              {report.pitfalls?.length > 0 && (
                <ul className="insight-list">
                  {report.pitfalls.map((line, i) => <li key={i}>{line}</li>)}
                </ul>
              )}
              {report.action_plan?.length > 0 && (
                <>
                  <h4>下阶段调整建议</h4>
                  <ul className="insight-list">
                    {report.action_plan.map((line, i) => <li key={i}>{line}</li>)}
                  </ul>
                </>
              )}
            </div>
          </div>

          {report.next_topics?.length > 0 && (
            <div className="card form-card stack">
              <h3>下期可以直接拍的选题</h3>
              <div className="next-topic-grid">
                {report.next_topics.map((item, idx) => (
                  <article className="next-topic-card" key={idx}>
                    <strong>{item.title}</strong>
                    {item.angle && <p>{item.angle}</p>}
                    {item.basis && <small className="muted">依据：{item.basis}</small>}
                    <Button icon={Plus} variant="primary" onClick={() => draftFromTopic(item)}>一键加入写稿</Button>
                  </article>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="card form-card">
          <Empty icon={Sparkle} title={stats.total < 2 ? '至少需要同步 2 条作品才能做整体复盘' : '还没有生成 AI 整体复盘报告'}>
            {stats.total >= 2 && (
              <Button icon={Sparkle} variant="primary" disabled={busy} onClick={runAIReview}>
                {busy ? '正在分析全部作品…' : '立即分析什么话题最出爆款'}
              </Button>
            )}
          </Empty>
        </div>
      )}
    </section>
  )
}
