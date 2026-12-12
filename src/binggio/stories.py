# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""Stories (0.2.1): charts pinned in order, with titles and notes.

A story keeps the checked plan behind each chart, never its numbers. Opening a story runs every
plan again on the current approved data, so the numbers are always current; a card whose plan no
longer passes (an approval was withdrawn, a value no longer exists) shows why instead of an old
number. Values clicked while drilling are checked again against the data each time.

An export is one HTML file with the charts, the numbers as they are at that moment and the steps
behind them; it opens in any browser without Binggio or the internet.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

_LOCK = threading.RLock()
MAX_CARDS = 60


class StoryError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _db(root):
    p = Path(root).resolve() / 'data' / 'stories' / 'stories.sqlite3'
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(p, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS stories (id TEXT PRIMARY KEY, title TEXT NOT NULL, intro TEXT, created_by TEXT,
                  created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS cards (id TEXT PRIMARY KEY, story_id TEXT NOT NULL, position REAL NOT NULL, title TEXT NOT NULL,
                  note TEXT, question TEXT, plan_json TEXT NOT NULL, view TEXT, values_json TEXT, created_by TEXT, created_at TEXT NOT NULL)''')
    return db


def _clean(text, n, what):
    t = str(text or '').strip()
    if len(t) > n: raise StoryError('%s is too long (at most %d characters)' % (what, n))
    return t


def list_stories(root):
    with _LOCK, _db(root) as db:
        rows = db.execute('SELECT s.*, (SELECT COUNT(*) FROM cards c WHERE c.story_id=s.id) AS cards FROM stories s ORDER BY updated_at DESC').fetchall()
    return [dict(r) for r in rows]


def create(root, title, by, intro=''):
    title = _clean(title, 120, 'The title')
    if not title: raise StoryError('Give the story a title')
    sid = 'story:' + uuid.uuid4().hex[:12]
    with _LOCK, _db(root) as db:
        db.execute('INSERT INTO stories VALUES (?,?,?,?,?,?)', (sid, title, _clean(intro, 2000, 'The introduction'), str(by or '')[:80], _now(), _now()))
    return get(root, sid)


def get(root, sid):
    with _LOCK, _db(root) as db:
        s = db.execute('SELECT * FROM stories WHERE id=?', (sid,)).fetchone()
        if s is None: raise StoryError('Unknown story')
        cards = db.execute('SELECT * FROM cards WHERE story_id=? ORDER BY position', (sid,)).fetchall()
    out = dict(s)
    out['cards'] = [{'id': c['id'], 'title': c['title'], 'note': c['note'] or '', 'question': c['question'] or '', 'plan': json.loads(c['plan_json']),
                     'view': c['view'], 'values': json.loads(c['values_json'] or '{}'), 'created_by': c['created_by'], 'created_at': c['created_at']}
                    for c in cards]
    return out


def update(root, sid, title=None, intro=None):
    get(root, sid)
    with _LOCK, _db(root) as db:
        if title is not None:
            t = _clean(title, 120, 'The title')
            if not t: raise StoryError('Give the story a title')
            db.execute('UPDATE stories SET title=? WHERE id=?', (t, sid))
        if intro is not None: db.execute('UPDATE stories SET intro=? WHERE id=?', (_clean(intro, 2000, 'The introduction'), sid))
        db.execute('UPDATE stories SET updated_at=? WHERE id=?', (_now(), sid))
    return get(root, sid)


def delete(root, sid):
    get(root, sid)
    with _LOCK, _db(root) as db:
        db.execute('DELETE FROM cards WHERE story_id=?', (sid,)); db.execute('DELETE FROM stories WHERE id=?', (sid,))
    return {'deleted': sid}


def add_card(root, sid, title, plan, by, note='', question='', view=None, values=None):
    s = get(root, sid)
    if len(s['cards']) >= MAX_CARDS: raise StoryError('A story holds at most %d charts' % MAX_CARDS)
    if not isinstance(plan, dict) or not plan.get('entity'): raise StoryError('Only an answered question can be pinned')
    if plan.get('cohort') == 'active': raise StoryError('A follow-up answer ("which of these") cannot be pinned yet: it depends on the answer before it')
    title = _clean(title, 160, 'The chart title') or _clean(question, 160, 'The question') or 'Chart'
    pos = (max([c_pos for c_pos in _positions(root, sid)] or [0]) + 1)
    cid = 'card:' + uuid.uuid4().hex[:12]
    with _LOCK, _db(root) as db:
        db.execute('INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?,?,?)', (cid, sid, pos, title, _clean(note, 4000, 'The note'), _clean(question, 1200, 'The question'),
                                                                        json.dumps(plan), (view or '')[:20], json.dumps(values or {}), str(by or '')[:80], _now()))
        db.execute('UPDATE stories SET updated_at=? WHERE id=?', (_now(), sid))
    return get(root, sid)


def _positions(root, sid):
    with _LOCK, _db(root) as db:
        return [r[0] for r in db.execute('SELECT position FROM cards WHERE story_id=?', (sid,))]


def update_card(root, sid, card_id, title=None, note=None, view=None, move=None):
    s = get(root, sid)
    ids = [c['id'] for c in s['cards']]
    if card_id not in ids: raise StoryError('Unknown chart in this story')
    with _LOCK, _db(root) as db:
        if title is not None:
            t = _clean(title, 160, 'The chart title')
            if not t: raise StoryError('Give the chart a title')
            db.execute('UPDATE cards SET title=? WHERE id=?', (t, card_id))
        if note is not None: db.execute('UPDATE cards SET note=? WHERE id=?', (_clean(note, 4000, 'The note'), card_id))
        if view is not None: db.execute('UPDATE cards SET view=? WHERE id=?', (str(view)[:20], card_id))
        if move in ('up', 'down'):
            i = ids.index(card_id); j = i - 1 if move == 'up' else i + 1
            if 0 <= j < len(ids):
                ids[i], ids[j] = ids[j], ids[i]
                for k, x in enumerate(ids): db.execute('UPDATE cards SET position=? WHERE id=?', (k + 1, x))
        db.execute('UPDATE stories SET updated_at=? WHERE id=?', (_now(), sid))
    return get(root, sid)


def remove_card(root, sid, card_id):
    get(root, sid)
    with _LOCK, _db(root) as db:
        db.execute('DELETE FROM cards WHERE id=? AND story_id=?', (card_id, sid))
        db.execute('UPDATE stories SET updated_at=? WHERE id=?', (_now(), sid))
    return get(root, sid)


def run(ws, sid, public):
    """The story with every card's plan run again now. `public(answer)` turns an engine answer into
    the app's answer (with charts). A card that no longer passes says why."""
    from binggio import viz
    from binggio.engine.runtime import execute_question, PipelineFailure
    s = get(ws.root, sid)
    u = None
    for c in s['cards']:
        try:
            u = u or viz._universe(ws.root)
            lits = viz.verify_literals(ws.root, u, c['values'])
            a, plan, _ = execute_question(ws.root, ws.new_conversation(), c['question'] or c['title'], canonical_plan=c['plan'],
                                          verified_literals=lits)
            c['answer'] = public({**a, 'status': a.get('status') or 'answered', 'plan': plan})
        except (PipelineFailure, viz.DrillError, ValueError) as e:
            c['answer'] = {'status': 'refused', 'code': getattr(e, 'code', 'NEEDS_CHECKING'),
                           'message': 'This chart needs checking: ' + str(e)[:400]}
    s['run_at'] = _now()
    return s


def export_html(ws, sid, public, version):
    """One self-contained HTML file: the charts, the numbers now, and the steps behind each."""
    s = run(ws, sid, public)
    static = Path(__file__).resolve().parent / 'ui' / 'static'
    echarts = (static / 'vendor' / 'echarts.min.js').read_text(encoding='utf-8')
    charts = (static / 'charts.js').read_text(encoding='utf-8')
    cards = []
    for c in s['cards']:
        a = c['answer']
        keep = {k: a.get(k) for k in ('status', 'message', 'columns', 'fields', 'rows', 'row_count', 'truncated', 'viz', 'parts', 'explanation', 'sources',
                                      'business_terms', 'as_of', 'plan')}
        cards.append({'title': c['title'], 'note': c['note'], 'view': c['view'], 'answer': keep})
    data = {'title': s['title'], 'intro': s.get('intro') or '', 'run_at': s['run_at'], 'version': version, 'cards': cards}
    blob = json.dumps(data, default=str, ensure_ascii=False).replace('</', '<\\/')
    return _TEMPLATE.replace('__TITLE__', _html(s['title'])).replace('__ECHARTS__', echarts.replace('</script', '<\\/script')) \
                    .replace('__CHARTS__', charts.replace('</script', '<\\/script')).replace('__DATA__', blob)


def _html(t):
    return str(t).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


_TEMPLATE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--paper:#f4f6f9;--panel:#fff;--line:#dfe4ec;--line2:#eef1f5;--ink:#14233a;--muted:#5f6f84;--faint:#8a97a8;--blue:#4b3fd8;--blue2:#eeedfc;--amber:#ae6910;--red2:#fbe7e9}
*{box-sizing:border-box} body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.55 "Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,Roboto,Arial,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:980px;margin:0 auto;padding:32px 20px 60px} h1{font-size:28px;margin:0 0 6px} .meta{color:var(--muted);font-size:13px;margin-bottom:18px}
.intro{white-space:pre-wrap;margin:0 0 20px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin:0 0 22px;overflow:hidden}
.card h2{font-size:18px;margin:0;padding:16px 18px 4px} .note{padding:0 18px 8px;color:var(--ink);white-space:pre-wrap}
.bar{display:flex;gap:8px;align-items:center;padding:4px 18px 8px;flex-wrap:wrap} .sp{flex:1}
.vtabs{display:flex;flex-wrap:wrap;gap:2px;background:var(--line2);border-radius:8px;padding:2px}
.vtabs button{border:0;background:transparent;padding:3px 9px;border-radius:6px;font-size:12.5px;color:var(--muted);cursor:pointer}
.vtabs button.on{background:#fff;color:var(--ink);box-shadow:0 1px 2px rgba(16,31,54,.12);font-weight:600}
.chart{padding:0 10px} .hint{color:var(--faint);font-size:12.5px;padding:2px 18px 8px}
table{border-collapse:collapse;width:100%;font-size:13.5px} th,td{padding:6px 12px;border-top:1px solid var(--line2);text-align:left} td.num{text-align:right}
details{border-top:1px solid var(--line2)} summary{padding:8px 18px;cursor:pointer;color:var(--muted);font-size:13px}
.prov{background:#f8f9fb;border-top:1px solid var(--line2);padding:10px 18px;font-size:13px;color:var(--muted)} .prov b{color:var(--ink)}
.refused{background:var(--red2);padding:12px 18px}
.kpis-a{display:flex;flex-wrap:wrap;gap:12px;padding:6px 8px 10px} .kpi-a{background:var(--blue2);border-radius:10px;padding:14px 18px;min-width:180px}
.kpi-v{font-size:30px;font-weight:700;line-height:1.1} .kpi-l{color:var(--muted);font-size:13px;margin-top:4px}
footer{color:var(--faint);font-size:12.5px;margin-top:28px}
</style>
<script>__ECHARTS__</script>
<script>__CHARTS__</script>
</head><body><main id="m"></main>
<script id="story" type="application/json">__DATA__</script>
<script>
'use strict';
const S = JSON.parse(document.getElementById('story').textContent), m = document.getElementById('m');
const fmtTable = a => '<div style="overflow:auto;max-height:360px"><table><tr>' + a.columns.map(c => '<th>' + _esc(c) + '</th>').join('') + '</tr>' +
  a.rows.map(r => '<tr>' + r.map(v => '<td class="' + (typeof v === 'number' ? 'num' : '') + '">' + _esc(typeof v === 'number' ? v.toLocaleString() : v) + '</td>').join('') + '</tr>').join('') + '</table></div>';
m.innerHTML = '<h1>' + _esc(S.title) + '</h1><div class="meta">Numbers as of ' + _esc(new Date(S.run_at).toLocaleString()) +
  ' · made with Binggio ' + _esc(S.version) + ' from approved data only</div>' + (S.intro ? '<p class="intro">' + _esc(S.intro) + '</p>' : '');
S.cards.forEach((c, i) => {
  const a = c.answer, el = document.createElement('section'); el.className = 'card'; m.appendChild(el);
  const draw = view => {
    if (a.status !== 'answered') { el.innerHTML = '<h2>' + _esc(c.title) + '</h2>' + (c.note ? '<div class="note">' + _esc(c.note) + '</div>' : '') + '<div class="refused">' + _esc(a.message) + '</div>'; return; }
    const kinds = chartKinds(a).filter(k => k !== 'box');
    view = kinds.includes(view) ? view : kinds[0];
    el.innerHTML = '<h2>' + _esc(c.title) + '</h2>' + (c.note ? '<div class="note">' + _esc(c.note) + '</div>' : '') +
      '<div class="bar"><span class="sp"></span>' + (kinds.length > 1 ? '<div class="vtabs">' + kinds.map(k => '<button data-v="' + k + '" class="' + (k === view ? 'on' : '') + '">' + VIEWS[k].label + '</button>').join('') + '</div>' : '') + '</div>' +
      (view !== 'table' ? '<div class="chart" style="height:' + (view === 'kpi' ? 'auto' : chartHeight(view, a) + 'px') + '"></div>' : '') +
      (['donut', 'pareto'].includes(view) && a.parts ? '<div class="hint">' + _esc(a.parts.detail) + '</div>' : '') +
      (view !== 'table' ? '<details><summary>The numbers</summary>' + fmtTable(a) + '</details>' : fmtTable(a)) +
      '<div class="prov"><b>From</b> ' + (a.sources || []).map(s => _esc(s.table)).join(', ') + (a.as_of ? ' · <b>as of</b> ' + _esc(a.as_of) : '') +
      '<br><b>Steps</b> ' + (a.explanation || []).map(s => _esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')).join('; ') + '</div>';
    el.querySelectorAll('[data-v]').forEach(b => b.onclick = () => draw(b.dataset.v));
    const box = el.querySelector('.chart');
    if (box) { if (view === 'kpi') box.innerHTML = kpiHtml(a); else drawChart(box, view, {...a, viz: a.viz ? {...a.viz, drill: {...a.viz.drill, allowed: false}} : a.viz}, () => {}); }
  };
  draw(c.view);
});
m.insertAdjacentHTML('beforeend', '<footer>Exported from Binggio. The charts show the numbers at the time of export; open the story in Binggio to drill into them and to see them on current data.</footer>');
</script></body></html>'''
