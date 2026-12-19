// Skill Library — 统计图表（2026-07 图表增量，配套 GET /api/skills/stats）
//
// 全部手写 SVG/JSX，零图表库依赖。四个图形组件 + 一个库级概览区：
//   ScHeatmap     GitHub 风每日事件热力图（库级 daily_total / 单 skill series 复用）
//   ScBarRanking  Skill 用量横向条形排行（totals.events 降序 TOP 8）
//   ScSparkline   卡片 28 天迷你面积线
//   ScTimeline    单 skill 构建历程时间线（stats.events，六种 kind 色语义）
//   SkillStatsOverview  库级概览（热力图卡 + 排行卡，可折叠 details）
//
// 数据诚实红线（与后端 mapping_note 同一口径）：series 只包含映射可观测的
// skill；demo / mermaid-lite 没有 series —— 图上画空态（"暂无使用事件"）或
// 干脆不渲染（卡片 sparkline），绝不编数字。每张图右上角带口径脚注
// （mapping_note 截断 + title 悬浮全文）。
//
// 加载顺序契约：本文件在 index.html 里排在 skill-library.jsx 之前（与
// components.jsx 同理——无模块系统，靠 <script> 顺序共享 window 全局）。

const { useMemo: useMemoSC } = React;

// ─── 小工具：'YYYY-MM-DD' 字符串日期运算（全部走本地时区 Date，避免
// Date.parse('YYYY-MM-DD') 按 UTC 解析导致的 ±1 天漂移）────────────────────
function scParseDate(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
  if (!m) return null;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}
function scAddDays(d, n) {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  x.setDate(x.getDate() + n);
  return x;
}
function scFmtCN(d) { return `${d.getMonth() + 1}月${d.getDate()}日`; }
function scFmtTick(d, withYear) {
  return withYear ? `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    : `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

// ─── 图卡外壳：标题小字 + 右侧口径脚注（截断 + title 悬浮全文）──────────────
function ScChartCard({ title, foot, children }) {
  return (
    <div className="slc slc-card">
      <div className="slc-card-head">
        <span className="slc-card-title">{title}</span>
        {foot && <span className="slc-card-foot" title={foot}>{foot}</span>}
      </div>
      {children}
    </div>
  );
}

function ScEmpty({ text }) {
  return <div className="slc-empty">{text}</div>;
}

// ─── 84 天使用热力图（GitHub 风）───────────────────────────────────────────
// 列=自然周（周一起始，GitHub 惯例的中文变体），行=周一..周日；首/尾列按起止
// 日的星期数留空（84 天窗口不对齐周一时最多出现 13 列，其中首尾为残列——
// 数据仍严格 84 天，多出的格子是空位不是数据）。五档强度为相对刻度
// （0 档=无事件底色，1-4 档按当期最大值分档），右下图例 少→多。
function ScHeatmap({ series, start, days, emptyText, hoverUnit }) {
  const data = Array.isArray(series) ? series : null;
  const startDate = scParseDate(start);
  const grid = useMemoSC(() => {
    if (!data || !startDate) return null;
    const offset = (startDate.getDay() + 6) % 7; // Monday=0
    const cols = Math.ceil((offset + days) / 7);
    const max = data.reduce((m, v) => (v > m ? v : m), 0);
    const cells = [];
    for (let i = 0; i < days; i++) {
      const v = data[i] || 0;
      const ci = offset + i;
      cells.push({
        col: Math.floor(ci / 7), row: ci % 7, v,
        lvl: v === 0 ? 0 : Math.max(1, Math.min(4, Math.ceil((v * 4) / max))),
        date: scAddDays(startDate, i),
      });
    }
    // 月份刻度：每列取列内第一个在窗格子的日期，月份相对前一列变化才落标签
    const months = [];
    let lastMonth = -1;
    for (let c = 0; c < cols; c++) {
      const first = cells.find((x) => x.col === c);
      if (!first) continue;
      const m = first.date.getMonth();
      if (m !== lastMonth) { months.push({ col: c, label: `${m + 1}月` }); lastMonth = m; }
    }
    return { cells, cols, max, months };
  }, [data, start, days]);

  if (!data || !startDate || days <= 0) return <ScEmpty text={emptyText || '暂无使用事件（口径见脚注）'} />;

  const CELL = 11, GAP = 3, PITCH = CELL + GAP, GUTTER = 24, TOP = 3;
  const w = GUTTER + grid.cols * PITCH + 2;
  const h = TOP + 7 * PITCH + 16;
  const weekdayLabels = [[0, '一'], [2, '三'], [4, '五']];
  const unit = hoverUnit || '次';
  return (
    <div className="slc-hm-wrap">
      <svg className="slc-hm" viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', maxWidth: w * 1.6, height: 'auto' }}
           role="img" aria-label="每日使用热力图" preserveAspectRatio="xMinYMin meet">
        {weekdayLabels.map(([row, label]) => (
          <text key={row} x={GUTTER - 7} y={TOP + row * PITCH + CELL - 2.5} className="slc-hm-axis" textAnchor="end">{label}</text>
        ))}
        {grid.cells.map((c, i) => (
          <rect key={i} x={GUTTER + c.col * PITCH} y={TOP + c.row * PITCH} width={CELL} height={CELL} rx="2.5"
                className={`slc-hm-cell slc-hm-l${c.lvl}`} style={{ animationDelay: `${i * 4}ms` }}>
            <title>{`${scFmtCN(c.date)} · ${c.v} ${unit}`}</title>
          </rect>
        ))}
        {grid.months.map((m) => (
          <text key={m.col} x={GUTTER + m.col * PITCH} y={h - 3} className="slc-hm-axis">{m.label}</text>
        ))}
      </svg>
      <div className="slc-hm-legend">
        <span>少</span>
        {[0, 1, 2, 3, 4].map((l) => <i key={l} className={`slc-hm-l${l}`} />)}
        <span>多</span>
      </div>
    </div>
  );
}

// ─── Skill 用量排行（横向条形，TOP 8，无事件的不入榜）───────────────────────
function ScBarRanking({ totals, skills }) {
  const rows = useMemoSC(() => {
    const nameBySlug = {};
    (skills || []).forEach((s) => { nameBySlug[s.slug] = s.name; });
    return Object.entries(totals || {})
      .map(([slug, t]) => {
        const rawName = nameBySlug[slug] || slug;
        const code = t && t.bound_agent && t.bound_agent.code ? String(t.bound_agent.code) : '';
        const alreadyPrefixed = code && rawName.startsWith(`[${code}]`);
        const displayName = code && !alreadyPrefixed ? `[${code}] ${rawName}` : rawName;
        return {
          slug,
          code,
          rawName,
          alreadyPrefixed,
          name: displayName,
          events: (t && t.events) || 0,
          todayCalls: t && t.today_calls != null ? t.today_calls : null,
          weekCalls: t && t.week_calls != null ? t.week_calls : null,
        };
      })
      .filter((r) => r.events > 0)
      .sort((a, b) => b.events - a.events)
      .slice(0, 8);
  }, [totals, skills]);

  if (rows.length === 0) return <ScEmpty text="窗口内暂无使用事件（口径见脚注）" />;
  const max = rows[0].events;
  return (
    <div className="slc-rank">
      {rows.map((r, i) => (
        <div
          className="slc-rank-row"
          key={r.slug}
          title={`${r.name} · ${r.events} 次事件${r.todayCalls != null ? `（今日 ${r.todayCalls} 次 / 本周 ${r.weekCalls || 0} 次）` : ''}`}
        >
          <span className="slc-rank-idx">{i + 1}</span>
          <span className="slc-rank-name" style={{ width: '184px' }}>
            {r.code && !r.alreadyPrefixed ? (
              <><strong style={{ fontFamily: 'var(--font-mono)', color: 'var(--blue)', fontWeight: 700 }}>{`[${r.code}]`}</strong>{` ${r.rawName}`}</>
            ) : r.name}
          </span>
          <span className="slc-rank-track">
            <i
              className="slc-rank-fill"
              style={{
                width: `${Math.max(2, (r.events / max) * 100)}%`,
                animationDelay: `${i * 60}ms`,
                transition: 'width 0.35s ease',
              }}
            />
          </span>
          <span className="slc-rank-num">{r.events}</span>
        </div>
      ))}
    </div>
  );
}

// ─── 卡片 28 天迷你面积线 ────────────────────────────────────────────────────
// series 缺失（demo / 不可观测）→ 返回 null（调用方不渲染该区域省空间）；
// 全 0 → 一条 faint 基线 + title 说明，不画假曲线。
function ScSparkline({ series }) {
  if (!Array.isArray(series)) return null;
  const data = series.slice(-28);
  const total = data.reduce((a, b) => a + (b || 0), 0);
  const W = 120, H = 28;
  if (total === 0) {
    return (
      <svg className="slc-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label="近 28 天无事件">
        <title>近 28 天无事件</title>
        <line x1="0" y1={H - 3} x2={W} y2={H - 3} className="slc-spark-flat" vectorEffect="non-scaling-stroke" />
      </svg>
    );
  }
  const max = data.reduce((m, v) => (v > m ? v : m), 1);
  const step = W / Math.max(1, data.length - 1);
  const pts = data.map((v, i) => [i * step, H - 3 - ((v || 0) / max) * (H - 8)]);
  const line = pts.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const area = `${line} L${W},${H - 1} L0,${H - 1} Z`;
  return (
    <svg className="slc-spark" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={`近 28 天 ${total} 次事件`}>
      <title>{`近 28 天 · 共 ${total} 次事件`}</title>
      <path d={area} className="slc-spark-area" />
      <path d={line} className="slc-spark-line" fill="none" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

// ─── 构建历程时间线（单 skill）──────────────────────────────────────────────
// 横轴=时间（首事件 → 今天，最少跨 30 天）；事件点垂直抖动防重叠；色语义：
// seeded=faint · version_published=绿 · version_draft=灰 · evolution_triggered=
// accent · evolution_published=紫(--fable) · evolution_discarded=灰叉。
const SC_TL_KIND_META = {
  seeded: { label: '种子登记', cls: 'seeded' },
  version_draft: { label: '候选起草', cls: 'draft' },
  version_published: { label: '版本发布', cls: 'published' },
  evolution_triggered: { label: '进化触发', cls: 'triggered' },
  evolution_published: { label: '进化发布', cls: 'evopub' },
  evolution_discarded: { label: '进化放弃', cls: 'discarded' },
};

function ScTimeline({ events }) {
  const model = useMemoSC(() => {
    const evs = (events || [])
      .map((e) => ({ ...e, d: scParseDate(e.date) }))
      .filter((e) => e.d)
      .sort((a, b) => a.d - b.d);
    if (evs.length === 0) return null;
    // 轴域＝[min(首事件, 今-30 天), 今]：右端锚定"今天"（不留成片的空白未来），
    // 事件都很新时向过去补足 30 天跨度。
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const t0 = Math.min(evs[0].d.getTime(), today.getTime() - 30 * 86400000);
    const spanMs = Math.max(today.getTime() - t0, 86400000);
    const W = 640, H = 96, X0 = 14, X1 = W - 14, BASE = 46;
    const xOf = (d) => X0 + ((d.getTime() - t0) / spanMs) * (X1 - X0);
    // 垂直抖动：与前一点横向过近（<16px）则轮换到上下备用车道（7 道，覆盖
    // 同一天 seeded+双进化链的 6-7 事件密集簇不叠点）
    const lanes = [0, -14, 14, -26, 26, -37, 37];
    let laneIdx = 0, lastX = -Infinity;
    const pts = evs.map((e) => {
      const x = xOf(e.d);
      laneIdx = (x - lastX < 16) ? (laneIdx + 1) % lanes.length : 0;
      lastX = x;
      return { ...e, x, y: BASE + lanes[laneIdx] };
    });
    // 时间刻度 4 个（首/今 + 两等分）；轴域起点（含 30 天回补）跨年才带年份
    const withYear = new Date(t0).getFullYear() !== today.getFullYear();
    const ticks = [0, 1 / 3, 2 / 3, 1].map((f) => {
      const d = new Date(t0 + spanMs * f);
      return { x: X0 + f * (X1 - X0), label: scFmtTick(d, withYear) };
    });
    return { pts, ticks, W, H, X0, X1, BASE };
  }, [events]);

  if (!model) return <ScEmpty text="暂无构建事件" />;
  const kinds = Array.from(new Set(model.pts.map((p) => p.kind))).filter((k) => SC_TL_KIND_META[k]);
  return (
    <div className="slc slc-tl-wrap">
      <svg className="slc-tl" viewBox={`0 0 ${model.W} ${model.H}`} style={{ width: '100%', height: 'auto' }}
           role="img" aria-label="构建历程时间线" preserveAspectRatio="xMidYMid meet">
        <line x1={model.X0} y1={model.BASE} x2={model.X1} y2={model.BASE} className="slc-tl-axis" />
        {model.ticks.map((t, i) => (
          <g key={i}>
            <line x1={t.x} y1={model.BASE - 3} x2={t.x} y2={model.BASE + 3} className="slc-tl-tick" />
            <text x={t.x} y={model.H - 6} className="slc-tl-ticklabel"
                  textAnchor={i === 0 ? 'start' : i === model.ticks.length - 1 ? 'end' : 'middle'}>{t.label}</text>
          </g>
        ))}
        {model.pts.map((p, i) => {
          const meta = SC_TL_KIND_META[p.kind] || { label: p.kind, cls: 'draft' };
          return (
            <g key={i} className={`slc-tl-pt ${meta.cls}`} style={{ animationDelay: `${i * 30}ms` }}>
              <title>{`${p.label || meta.label} · ${p.date}`}</title>
              {p.y !== model.BASE && <line x1={p.x} y1={model.BASE} x2={p.x} y2={p.y} className="slc-tl-drop" />}
              {p.kind === 'evolution_discarded' ? (
                <g className="slc-tl-cross">
                  <line x1={p.x - 4} y1={p.y - 4} x2={p.x + 4} y2={p.y + 4} />
                  <line x1={p.x - 4} y1={p.y + 4} x2={p.x + 4} y2={p.y - 4} />
                </g>
              ) : (
                <circle cx={p.x} cy={p.y} r="5" className="slc-tl-dot" />
              )}
            </g>
          );
        })}
      </svg>
      <div className="slc-tl-legend">
        {kinds.map((k) => (
          <span key={k} className={`slc-tl-lg ${SC_TL_KIND_META[k].cls}`}>
            <i>{k === 'evolution_discarded' ? '✕' : '●'}</i>{SC_TL_KIND_META[k].label}
          </span>
        ))}
      </div>
    </div>
  );
}

// ─── 库级概览区（热力图卡 + 排行卡，可折叠，默认展开）───────────────────────
function SkillStatsOverview({ stats, error, loading }) {
  const dsh = stats?.dsh_counts_status === "snapshot" ? stats.dsh_summary : null;
  return (
    <details className="slc-overview" open>
      <summary>
        使用统计
        <span className="slc-overview-hint">
          {stats ? `${stats.days} 天 · 起 ${stats.start} · 映射估算` : loading ? '加载中…' : ''}
        </span>
      </summary>
      {error ? (
        <div className="av-fetch-warn slc-overview-warn">加载统计数据失败：{error}（其余功能不受影响，可点击"刷新"重试）</div>
      ) : !stats ? (
        <div className="slc slc-card"><ScEmpty text={loading ? '统计加载中…' : '暂无统计数据'} /></div>
      ) : (
        <>
          {stats.dsh_counts_status === "unavailable" && <div className="av-fetch-warn">五岗调用统计待同步 · 当前调用数未知</div>}
          {dsh && (
            <div
              className="slc"
              style={{
                marginBottom: '12px',
                padding: '11px 14px',
                borderRadius: '10px',
                border: '1px solid var(--accent-line)',
                background: 'linear-gradient(135deg, var(--panel) 0%, color-mix(in srgb, var(--blue-soft) 45%, var(--panel)) 55%, color-mix(in srgb, var(--accent-soft) 50%, var(--panel)) 100%)',
                boxShadow: 'var(--shadow-sm)',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: '10px',
                  flexWrap: 'wrap',
                  marginBottom: '9px',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '7px',
                    fontSize: '12px',
                    fontWeight: 700,
                    color: 'var(--ink)',
                    letterSpacing: '0.02em',
                  }}
                >
                  <span
                    style={{
                      width: '7px',
                      height: '7px',
                      borderRadius: '50%',
                      background: 'var(--green)',
                      boxShadow: '0 0 0 3px var(--green-soft)',
                      flex: 'none',
                    }}
                  />
                  <span>DeepSeek Harness · 五岗今日{dshSourceText(stats.dsh_sources?.today)}</span>
                </div>
                <span
                  style={{
                    fontFamily: 'var(--font-mono)',
                    fontSize: '10px',
                    fontWeight: 600,
                    color: 'var(--green)',
                    background: 'var(--green-soft)',
                    border: '1px solid color-mix(in srgb, var(--green) 35%, transparent)',
                    borderRadius: '999px',
                    padding: '1px 8px',
                    whiteSpace: 'nowrap',
                  }}
                >
                  ● 定时读取快照 (3.5s)
                </span>
              </div>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
                  gap: '10px',
                }}
              >
                <div
                  style={{
                    background: 'var(--panel-2)',
                    border: '1px solid var(--line)',
                    borderRadius: '8px',
                    padding: '8px 11px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '3px',
                    minWidth: 0,
                  }}
                >
                  <span style={{ fontSize: '10.5px', color: 'var(--muted)', fontWeight: 500 }}>绑定数字员工 / 专属 Skill</span>
                  <span style={{ fontSize: '13px', fontWeight: 700, color: 'var(--blue)' }}>已登记 {Object.values(stats.totals || {}).filter(t => t.bound_agent).length} 个数字员工定义</span>
                </div>
                <div
                  style={{
                    background: 'var(--panel-2)',
                    border: '1px solid var(--line)',
                    borderRadius: '8px',
                    padding: '8px 11px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '3px',
                    minWidth: 0,
                  }}
                >
                  <span style={{ fontSize: '10.5px', color: 'var(--muted)', fontWeight: 500 }}>本周调用（含预置）</span>
                  <span style={{ fontSize: '13.5px', fontWeight: 700, color: 'var(--ink)', fontFamily: 'var(--font-mono)' }}>
                    {`${dsh.week_total ?? 0} 次`}
                  </span>
                </div>
                <div
                  style={{
                    background: 'color-mix(in srgb, var(--accent-soft) 50%, var(--panel-2))',
                    border: '1px solid var(--accent-line)',
                    borderRadius: '8px',
                    padding: '8px 11px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '3px',
                    minWidth: 0,
                  }}
                >
                  <span style={{ fontSize: '10.5px', color: 'var(--ink-3)', fontWeight: 600 }}>今日调用（含预置）</span>
                  <span
                    style={{
                      fontSize: '13px',
                      fontWeight: 700,
                      color: 'var(--accent)',
                      fontFamily: 'var(--font-mono)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                    title={`🔥 ${dsh.today_total ?? 0} 次（含演示预置，按快照更新）`}
                  >
                    {`🔥 ${dsh.today_total ?? 0} 次`}
                    <span style={{ fontSize: '10.5px', fontWeight: 500, color: 'var(--ink-3)', fontFamily: 'var(--font-sans)' }}>（含演示预置，按快照更新）</span>
                  </span>
                </div>
                <div
                  style={{
                    background: 'var(--panel-2)',
                    border: '1px solid var(--line)',
                    borderRadius: '8px',
                    padding: '8px 11px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '3px',
                    minWidth: 0,
                  }}
                >
                  <span style={{ fontSize: '10.5px', color: 'var(--muted)', fontWeight: 500 }}>今日调用最多（含预置）</span>
                  <span
                    style={{
                      fontSize: '12.5px',
                      fontWeight: 700,
                      color: 'var(--ink)',
                      fontFamily: 'var(--font-mono)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                    title={`${dsh.hotspot_skill || '—'}（今日 ${dsh.hotspot_today || 0} 次）`}
                  >
                    {`${dsh.hotspot_skill || '—'}（今日 ${dsh.hotspot_today || 0} 次）`}
                  </span>
                </div>
              </div>
            </div>
          )}
          <div className="slc-cards">
            <ScChartCard title={`${stats.days} 天使用热力图`} foot={stats.mapping_note}>
              <ScHeatmap series={stats.daily_total} start={stats.start} days={stats.days} hoverUnit="次" />
            </ScChartCard>
            <ScChartCard title="Skill 用量排行 · TOP 8" foot={stats.mapping_note}>
              <ScBarRanking totals={stats.totals} skills={stats.skills} />
            </ScChartCard>
          </div>
        </>
      )}
    </details>
  );
}

Object.assign(window, { ScChartCard, ScHeatmap, ScBarRanking, ScSparkline, ScTimeline, SkillStatsOverview });

// dsh-metrics-v1
