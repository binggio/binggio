// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Ashish Kumar
// Binggio charts (0.2.1): shared by the app and by exported stories, so a story looks the same offline.
const _esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
/* ------------------------------------------------------------------ charts (0.2.0)
   The view is picked from what each column is (Binggio says so; nothing is guessed). Shares (donut,
   Pareto) are offered only when Binggio checked that the parts add up to the total. A click becomes
   a new plan that the engine checks and runs: no model call. */
const VIEWS = {
  kpi: {label: 'Number', help: 'The number on its own'},
  bar: {label: 'Bar', help: 'One bar per value, longest first'},
  column: {label: 'Column', help: 'Upright bars'},
  line: {label: 'Line', help: 'A line through time'},
  area: {label: 'Area', help: 'A filled line through time'},
  combo: {label: 'Bar + line', help: 'Two measures: bars for the first, a line for the second'},
  donut: {label: 'Donut', help: 'Each part as a share of the whole (the parts were checked against the total)'},
  pareto: {label: 'Pareto', help: 'Biggest first, with the running share of the total'},
  stacked: {label: 'Stacked', help: 'Bars split by the second category'},
  grouped: {label: 'Grouped', help: 'Bars side by side for the second category'},
  heat: {label: 'Heat grid', help: 'Two categories, darker for more'},
  scatter: {label: 'Scatter', help: 'One dot per row, by two numbers'},
  scurve: {label: 'Running total', help: 'The total so far at each date (an S-curve shows growth levelling off)'},
  treemap: {label: 'Treemap', help: 'Blocks inside blocks, sized by the number (the levels are an approved drill path)'},
  sunburst: {label: 'Sunburst', help: 'Rings from the top level outwards (the levels are an approved drill path)'},
  box: {label: 'Spread', help: 'Lowest, quarter, median, three quarters and highest value in each group'},
  table: {label: 'Table', help: 'The rows as they are'},
};
const PALETTE = ['#4b3fd8', '#13846e', '#ae6910', '#2d7ff9', '#b4232f', '#8b83f0', '#5f6f84', '#d9a21b', '#0f9fb5', '#7a4ad8'];
function vcols(a) {
  const C = (a.viz && a.viz.columns) || a.columns.map((c, i) => ({index: i, id: c, name: c, kind: a.rows.length && a.rows.every(r => typeof r[i] === 'number' || r[i] == null) ? 'number' : 'category'}));
  return {dims: C.filter(c => c.kind === 'category' || c.kind === 'date'), meas: C.filter(c => c.kind === 'measure' || c.kind === 'number')};
}
function chartKinds(a) {
  const {dims, meas} = vcols(a), n = a.rows.length, grouped = !!((a.plan || {}).aggregate || []).length, out = [];
  if (!n) return ['table'];
  if (grouped && !dims.length && meas.length && n === 1) out.push('kpi');
  if (grouped && dims.length === 1 && meas.length) {
    if (dims[0].kind === 'date') out.push('line', 'area', 'column'); else out.push(n > 12 ? 'bar' : 'column', n > 12 ? 'column' : 'bar');
    if (meas.length >= 2) out.push('combo');
    if (a.parts && a.parts.ok && meas.length === 1 && n >= 2 && n <= 8) out.push('donut');
    if (a.parts && a.parts.ok && meas.length === 1 && n >= 3 && dims[0].kind !== 'date') out.push('pareto');
    if (dims[0].kind === 'date' && meas.length === 1 && a.viz && a.viz.drill && a.viz.drill.running_total && !a.truncated && n >= 2) out.push('scurve');
    if (a.viz && a.viz.drill && a.viz.drill.spread && dims[0].kind !== 'date') out.push('box');
  }
  if (grouped && dims.length === 2 && meas.length === 1 && a.viz && a.viz.drill && a.viz.drill.hierarchy && !a.truncated
      && (meas[0].additive || meas[0].fn === 'count_distinct') && a.rows.every(r => (r[meas[0].index] ?? 0) >= 0)) out.push('treemap', 'sunburst');
  if (grouped && dims.length === 2 && meas.length) out.push('stacked', 'grouped', 'heat');
  if (!grouped && meas.length >= 2) out.push('scatter');
  if (!grouped && dims.length && meas.length && n <= 60) out.push('bar');
  out.push('table');
  // bars of the same height say nothing (for example one row per store, each counted once): show the table first
  const same = meas.length && n > 1 && meas.every(m => a.rows.every(r => r[m.index] === a.rows[0][m.index]));
  return same ? ['table', ...new Set(out.filter(k => k !== 'table'))] : [...new Set(out)];
}
function drillable(a) { const v = a.viz && a.viz.drill; return !!(v && v.allowed && ((a.plan || {}).group_by || []).length); }
function chartHeight(view, a) {
  if (view === 'bar') return Math.min(900, Math.max(260, 26 * a.rows.length + 70));
  if (view === 'treemap' || view === 'sunburst') return 440;
  if (view === 'heat') return Math.min(900, Math.max(300, 22 * new Set(a.rows.map(r => r[vcols(a).dims[1].index])).size + 110));
  return 340;
}
function kpiHtml(a) {
  const {meas} = vcols(a);
  return `<div class="kpis-a">${meas.map(m => `<div class="kpi-a"><div class="kpi-v">${_esc(fmtNum(a.rows[0][m.index]))}</div><div class="kpi-l">${_esc(m.name)}${m.fn ? ` <span class="faint">(${_esc(m.fn.replace('_', ' '))}${m.of ? ' of ' + _esc(m.of) : ''})</span>` : ''}</div></div>`).join('')}</div>`;
}
function fmtNum(v) { return v == null ? '–' : typeof v === 'number' ? (Math.abs(v) >= 1e6 ? v.toLocaleString(undefined, {maximumFractionDigits: 0}) : v.toLocaleString(undefined, {maximumFractionDigits: 2})) : String(v); }
function shortNum(v) {
  if (typeof v !== 'number') return v; const a = Math.abs(v);
  return a >= 1e9 ? (v / 1e9).toFixed(a >= 1e10 ? 0 : 1) + 'B' : a >= 1e6 ? (v / 1e6).toFixed(a >= 1e7 ? 0 : 1) + 'M' : a >= 1e4 ? (v / 1e3).toFixed(0) + 'k' : v.toLocaleString();
}
const label0 = v => v == null ? '(empty)' : String(v);
let ECHARTS = null;
function loadCharts() {
  if (window.echarts) return Promise.resolve(window.echarts);
  if (!ECHARTS) ECHARTS = new Promise((res, rej) => {
    const s = document.createElement('script'); s.src = '/vendor/echarts.min.js';
    s.onload = () => res(window.echarts); s.onerror = () => { ECHARTS = null; rej(new Error('The chart library (vendor/echarts.min.js) is missing from this installation')); };
    document.head.appendChild(s);
  });
  return ECHARTS;
}
async function drawChart(box, view, a, onPick) {
  const echarts = await loadCharts();
  const {option, pick} = chartOption(view, a);
  const ch = echarts.init(box, null, {renderer: 'svg'});
  ch.setOption({color: PALETTE, textStyle: {fontFamily: getComputedStyle(document.body).fontFamily, color: '#14233a'}, animationDuration: 350, ...option});
  if (drillable(a) && pick) ch.on('click', p => { const v = pick(p); if (v) { ch.dispatchAction({type: 'hideTip'}); onPick(v, p.event && p.event.event); } });
  new ResizeObserver(() => ch.resize()).observe(box);
}
function chartOption(view, a) {
  const {dims, meas} = vcols(a), rows = a.rows;
  const grid = {left: 12, right: 24, top: 36, bottom: 12, containLabel: true};
  const tip = {trigger: 'axis', axisPointer: {type: 'shadow'}, valueFormatter: v => fmtNum(v)};
  const legend = names => names.length > 1 ? {legend: {top: 0, type: 'scroll'}} : {};
  const valueAxis = extra => ({type: 'value', axisLabel: {formatter: shortNum}, splitLine: {lineStyle: {color: '#eef1f5'}}, ...extra});
  const catAxis = (data, extra) => ({type: 'category', data: data.map(label0), axisLabel: {hideOverlap: true, width: 140, overflow: 'truncate'}, axisTick: {alignWithLabel: true}, ...extra});
  if (['bar', 'column', 'line', 'area', 'combo', 'pareto'].includes(view) && dims.length) {
    const dim = dims[0];
    let rs = rows.slice();
    if (dim.kind === 'date' && view !== 'pareto') rs.sort((x, y) => String(x[dim.index]).localeCompare(String(y[dim.index])));
    if (view === 'pareto' || (view === 'bar' && dim.kind !== 'date')) rs.sort((x, y) => (y[meas[0].index] ?? 0) - (x[meas[0].index] ?? 0));
    const cats = rs.map(r => r[dim.index]);
    const pick = p => (p.componentType === 'series' && p.dataIndex != null && cats[p.dataIndex] !== undefined) ? {[dim.id]: cats[p.dataIndex]} : null;
    const horiz = view === 'bar';
    const ms = view === 'pareto' ? meas.slice(0, 1) : meas.slice(0, view === 'combo' ? 2 : 6);
    const series = ms.map((m, i) => {
      const data = rs.map(r => r[m.index]);
      if (view === 'combo' && i === 1) return {name: m.name, type: 'line', yAxisIndex: 1, data, smooth: false, symbolSize: 6};
      if (view === 'line' || view === 'area') return {name: m.name, type: 'line', data, smooth: false, connectNulls: false, symbolSize: 6, ...(view === 'area' ? {areaStyle: {opacity: .18}} : {})};
      return {name: m.name, type: 'bar', data, barMaxWidth: 46, itemStyle: {borderRadius: horiz ? [0, 4, 4, 0] : [4, 4, 0, 0]}};
    });
    let yAxis = horiz ? catAxis(cats, {inverse: true}) : valueAxis({});
    if (view === 'combo') yAxis = [valueAxis({name: ms[0].name}), valueAxis({name: ms[1].name, splitLine: {show: false}})];
    if (view === 'pareto') {
      const total = a.parts.total; let run = 0;
      series.push({name: 'Running share of the total', type: 'line', yAxisIndex: 1, symbolSize: 5, data: rs.map(r => { run += r[ms[0].index] || 0; return +(100 * run / total).toFixed(2); }),
        tooltip: {valueFormatter: v => v + '%'}});
      yAxis = [valueAxis({}), {type: 'value', min: 0, max: 100, axisLabel: {formatter: '{value}%'}, splitLine: {show: false}}];
    }
    const zoom = !horiz && cats.length > 30 ? {dataZoom: [{type: 'slider', height: 18, bottom: 0}, {type: 'inside'}]} : {};
    return {pick, option: {grid: {...grid, bottom: zoom.dataZoom ? 36 : 12}, tooltip: tip, ...legend(series.map(s => s.name)), ...zoom,
      xAxis: horiz ? valueAxis({}) : catAxis(cats, {axisLabel: {hideOverlap: true, rotate: cats.length > 8 ? 30 : 0, width: 120, overflow: 'truncate'}}), yAxis, series}};
  }
  if (view === 'donut') {
    const dim = dims[0], m = meas[0], rs = rows.slice().sort((x, y) => (y[m.index] ?? 0) - (x[m.index] ?? 0)), cats = rs.map(r => r[dim.index]);
    return {pick: p => p.dataIndex != null ? {[dim.id]: cats[p.dataIndex]} : null, option: {
      tooltip: {trigger: 'item', formatter: p => `${_esc(p.name)}<br><b>${fmtNum(p.value)}</b> · ${p.percent}%`},
      legend: {orient: 'vertical', right: 8, top: 'middle', type: 'scroll'},
      title: {text: fmtNum(a.parts.total), subtext: m.name, left: '34%', top: '40%', textAlign: 'center', textStyle: {fontSize: 20, fontWeight: 650}, subtextStyle: {color: '#5f6f84'}},
      series: [{type: 'pie', radius: ['48%', '74%'], center: ['35%', '52%'], avoidLabelOverlap: true, itemStyle: {borderColor: '#fff', borderWidth: 2},
        label: {formatter: '{d}%'}, data: rs.map(r => ({name: label0(r[dim.index]), value: r[m.index]}))}]}};
  }
  if (['stacked', 'grouped', 'heat'].includes(view)) {
    const [d1, d2] = dims, m = meas[0];
    const xs = [...new Set(rows.map(r => r[d1.index]))], ys = [...new Set(rows.map(r => r[d2.index]))];
    if (d1.kind === 'date') xs.sort(); if (d2.kind === 'date') ys.sort();
    const cell = new Map(rows.map(r => [JSON.stringify([r[d1.index], r[d2.index]]), r[m.index]]));
    const at = (x, y) => cell.has(JSON.stringify([x, y])) ? cell.get(JSON.stringify([x, y])) : null;
    if (view === 'heat') {
      const data = []; let max = 0;
      xs.forEach((x, i) => ys.forEach((y, j) => { const v = at(x, y); if (v != null) { data.push([i, j, v]); max = Math.max(max, v); } }));
      return {pick: p => p.data ? {[d1.id]: xs[p.data[0]], [d2.id]: ys[p.data[1]]} : null, option: {
        tooltip: {position: 'top', formatter: p => `${_esc(label0(xs[p.data[0]]))} · ${_esc(label0(ys[p.data[1]]))}<br><b>${fmtNum(p.data[2])}</b>`},
        grid: {...grid, bottom: 56}, xAxis: catAxis(xs, {axisLabel: {rotate: xs.length > 8 ? 30 : 0, width: 110, overflow: 'truncate'}, splitArea: {show: true}}),
        yAxis: catAxis(ys, {splitArea: {show: true}}),
        visualMap: {min: 0, max: max || 1, calculable: true, orient: 'horizontal', left: 'center', bottom: 0, itemHeight: 120, inRange: {color: ['#eeedfc', '#4b3fd8']}, formatter: shortNum},
        series: [{type: 'heatmap', data, label: {show: xs.length * ys.length <= 120, formatter: p => shortNum(p.data[2])}, emphasis: {itemStyle: {borderColor: '#14233a', borderWidth: 1}}}]}};
    }
    const series = ys.slice(0, 12).map(y => ({name: label0(y), type: 'bar', ...(view === 'stacked' ? {stack: 'all'} : {}), barMaxWidth: 46, data: xs.map(x => at(x, y))}));
    return {pick: p => (p.dataIndex != null && p.seriesIndex != null) ? {[d1.id]: xs[p.dataIndex], [d2.id]: ys[p.seriesIndex]} : null, option: {
      grid, tooltip: tip, legend: {top: 0, type: 'scroll'}, xAxis: catAxis(xs, {axisLabel: {rotate: xs.length > 8 ? 30 : 0, width: 120, overflow: 'truncate'}}),
      yAxis: valueAxis({}), series}};
  }
  if (view === 'scurve') {
    const dim = dims[0], m = meas[0], rs = rows.slice().sort((x, y) => String(x[dim.index]).localeCompare(String(y[dim.index])));
    const cats = rs.map(r => r[dim.index]); let run = 0;
    return {pick: p => p.dataIndex != null ? {[dim.id]: cats[p.dataIndex]} : null, option: {grid: {...grid, left: 28}, tooltip: tip, legend: {top: 0},
      xAxis: catAxis(cats, {boundaryGap: true, axisLabel: {hideOverlap: true, rotate: cats.length > 8 ? 30 : 0}}),
      yAxis: [valueAxis({name: 'Running total'}), valueAxis({name: 'Each', splitLine: {show: false}})],
      series: [{name: 'Running total of ' + m.name, type: 'line', areaStyle: {opacity: .15}, symbolSize: 5, data: rs.map(r => (run += (r[m.index] || 0)))},
               {name: m.name + ' at each date', type: 'bar', yAxisIndex: 1, barMaxWidth: 14, itemStyle: {opacity: .5}, data: rs.map(r => r[m.index])}]}};
  }
  if (view === 'treemap' || view === 'sunburst') {
    const [d1, d2] = dims, m = meas[0], groups = new Map();
    rows.forEach(r => { const k = r[d1.index]; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(r); });
    const data = [...groups.entries()].map(([k, rs]) => ({name: label0(k), raw: k, children: rs.map(r => ({name: label0(r[d2.index]), raw: r[d2.index], parent: k, value: r[m.index]}))}));
    const byLabel = new Map(data.map(x => [x.name, x.raw]));
    const pick = p => {
      const d = p.data;
      if (d && d.raw !== undefined) return d.parent !== undefined ? {[d1.id]: d.parent, [d2.id]: d.raw} : {[d1.id]: d.raw};
      const path = (p.treePathInfo || []).map(x => x.name);          // a click on a group's header: the path names it
      return path.length === 2 && byLabel.has(path[1]) ? {[d1.id]: byLabel.get(path[1])} : null;
    };
    const many = rows.length > 30;
    const tipT = {formatter: p => `${_esc(p.treePathInfo ? p.treePathInfo.slice(1).map(x => x.name).join(' › ') : p.name)}<br><b>${fmtNum(p.value)}</b>`};
    if (view === 'treemap') return {pick, option: {tooltip: tipT, series: [{type: 'treemap', data, roam: false, nodeClick: false, breadcrumb: {show: false},
      leafDepth: 2, levels: [{}, {itemStyle: {borderColor: '#fff', borderWidth: 3, gapWidth: 3}, upperLabel: {show: true, height: 22, color: '#fff', fontWeight: 600}},
                             {itemStyle: {borderColor: 'rgba(255,255,255,.7)', borderWidth: 1, gapWidth: 1}, colorSaturation: [.35, .6], label: {show: !many}}],
      top: 4, bottom: 4, left: 4, right: 4, upperLabel: {show: true}, label: {formatter: p => p.name + '\n' + shortNum(p.value)}}]}};
    return {pick, option: {tooltip: tipT, series: [{type: 'sunburst', data, radius: ['12%', '92%'], nodeClick: false, sort: null,
      levels: [{}, {r0: '12%', r: '52%', label: {rotate: 'radial', fontSize: 11, minAngle: 10}},
               {r0: '52%', r: '92%', label: {show: !many, align: 'right', fontSize: 10, minAngle: 6}, itemStyle: {opacity: .85}}],
      itemStyle: {borderColor: '#fff', borderWidth: 1}}]}};
  }
  if (view === 'box') {
    const sp = a.spread, cats = sp.rows.map(r => r[0]), dim = dims[0];
    return {pick: p => p.dataIndex != null ? {[dim.id]: cats[p.dataIndex]} : null, option: {grid,
      tooltip: {trigger: 'item', formatter: p => `${_esc(label0(cats[p.dataIndex]))}<br>highest <b>${fmtNum(p.data[5])}</b><br>three quarters <b>${fmtNum(p.data[4])}</b><br>median <b>${fmtNum(p.data[3])}</b><br>quarter <b>${fmtNum(p.data[2])}</b><br>lowest <b>${fmtNum(p.data[1])}</b>`},
      xAxis: catAxis(cats, {axisLabel: {hideOverlap: true, rotate: cats.length > 8 ? 30 : 0, width: 120, overflow: 'truncate'}}),
      yAxis: valueAxis({name: (meas[0].of || meas[0].name) + ' (each row)', nameTextStyle: {align: 'left'}}),
      series: [{type: 'boxplot', data: sp.rows.map(r => r.slice(1, 6)), itemStyle: {color: '#eeedfc', borderColor: '#4b3fd8'}}]}};
  }
  if (view === 'scatter') {
    const [mx, my, ms] = meas, lab = dims[0];
    const big = ms ? Math.max(...rows.map(r => Math.abs(r[ms.index] || 0))) || 1 : 1;
    return {pick: null, option: {grid, tooltip: {trigger: 'item', formatter: p => `${lab ? _esc(label0(rows[p.dataIndex][lab.index])) + '<br>' : ''}${_esc(mx.name)}: <b>${fmtNum(p.data[0])}</b><br>${_esc(my.name)}: <b>${fmtNum(p.data[1])}</b>${ms ? `<br>${_esc(ms.name)}: <b>${fmtNum(p.data[2])}</b>` : ''}`},
      xAxis: valueAxis({name: mx.name, nameLocation: 'middle', nameGap: 26, scale: true}), yAxis: valueAxis({name: my.name, scale: true, nameTextStyle: {align: 'left'}}),
      series: [{type: 'scatter', data: rows.map(r => [r[mx.index], r[my.index], ms ? r[ms.index] : null]), symbolSize: v => ms ? 6 + 30 * Math.sqrt(Math.abs(v[2] || 0) / big) : 9, itemStyle: {opacity: .75}}]}};
  }
  return {pick: null, option: {}};
}

