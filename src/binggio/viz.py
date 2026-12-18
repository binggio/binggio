# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""Charts and drilling for answers (0.2.0).

Nothing here asks a model. Every chart is drawn from the rows of a checked answer, and every click
(drill down, break down by, show the rows behind a number) becomes a new canonical plan that the
engine validates and runs exactly like a question's plan.

* describe(): what each column of an answer is (a category, a date, a number and how it was
  computed), and the ways it may be drilled. The app picks the chart from this; nothing is guessed.
* parts_check(): before a donut or a Pareto line shows shares, Binggio runs the same question
  without the breakdown and compares: the shares are shown only when the parts add up to that total.
* drill_plan(): the plan for a click.
"""
from __future__ import annotations

import copy

NUMERIC_TYPES = ('integer', 'decimal', 'number', 'float', 'real')
DATE_ROLES = ('DATE',)
MEASURE_ROLES = ('MEASURE',)
BREAKDOWN_ROLES = ('CLASSIFICATION', 'STATUS', 'DATE', 'TEXT', 'IDENTIFIER', 'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY_CANDIDATE')
ADDITIVE = ('count', 'sum')
MAX_PARTS = 200


class DrillError(ValueError):
    pass


def _universe(root):
    from binggio.context.context import approved_context
    from binggio.engine import core
    return core.Universe(approved_context(root))


def _name(fid):
    return str(fid).rsplit('::', 1)[-1]


def describe(root, answer, u=None):
    """Column kinds and drill options for an answered question (added to the app's answer)."""
    plan = answer.get('plan') or {}
    cols = answer.get('columns') or answer.get('fields') or []
    u = u or _universe(root)
    aggs = {a.get('alias'): a for a in plan.get('aggregate') or []}
    group = list(plan.get('group_by') or [])
    out = []
    for i, c in enumerate(cols):
        f = u.fields.get(c)
        period = next((t for t in plan.get('periods') or [] if t.get('alias') == c), None)
        if period:
            out.append({'index': i, 'id': c, 'name': '%s of %s' % (period['grain'], _name(period['field'])), 'kind': 'date',
                        'grain': period['grain'], 'grouped': True, 'table': (u.fields.get(period['field']) or {}).get('table_id')})
        elif c in aggs:
            a = aggs[c]
            out.append({'index': i, 'id': c, 'name': c, 'kind': 'measure', 'fn': a.get('fn'), 'of': _name(a.get('field')) if a.get('field') else None,
                        'additive': a.get('fn') in ADDITIVE})
        elif f:
            role = str(f.get('role') or '').upper(); typ = str(f.get('observed_type') or '').lower()
            if role in DATE_ROLES or typ in ('date', 'datetime'): kind = 'date'
            elif role in MEASURE_ROLES or (typ in NUMERIC_TYPES and role not in BREAKDOWN_ROLES): kind = 'number'
            else: kind = 'category'
            out.append({'index': i, 'id': c, 'name': f.get('name') or _name(c), 'kind': kind, 'role': role,
                        'grouped': c in group, 'table': f.get('table_id')})
        else:
            out.append({'index': i, 'id': c, 'name': _name(c), 'kind': 'number' if _numeric_column(answer, i) else 'category'})
    entity = plan.get('entity')
    drill = {'allowed': bool(entity) and plan.get('cohort') != 'active', 'entity': entity,
             'reason': None if plan.get('cohort') != 'active' else 'Drilling into a follow-up answer ("which of these") comes in a later version'}
    if drill['allowed']:
        drill['breakdowns'] = [{'id': fid, 'name': u.fields[fid].get('name') or _name(fid), 'role': str(u.fields[fid].get('role') or '').upper()}
                               for fid in u.by_table.get(entity, []) if str(u.fields[fid].get('role') or '').upper() in BREAKDOWN_ROLES]
        from binggio import drill_paths
        nxt = {}
        for g in group:
            f = u.fields.get(g)
            if not f: continue
            cid, table, col = g.split('::', 2)
            lvl, path = drill_paths.next_level(root, cid, table, col)
            if lvl and '%s::%s::%s' % (cid, table, lvl) in u.fields:
                nxt[g] = {'id': '%s::%s::%s' % (cid, table, lvl), 'name': lvl, 'path': path['levels']}
        drill['next'] = nxt
        drill['rows'] = bool(plan.get('aggregate'))
        # treemap / sunburst: two breakdowns that are consecutive levels of an approved drill path
        drill['hierarchy'] = len(group) == 2 and nxt.get(group[0], {}).get('id') == group[1]
        agg = (plan.get('aggregate') or [{}])[0]
        f = u.fields.get(agg.get('field')) if agg.get('field') else None
        # running total (S-curve): one date breakdown, one count or sum, and the date is not the period of
        # an approved snapshot table (adding up periods would count the same records again)
        snap = set()
        try:
            from binggio import masters
            snap = {'%s::%s::%s' % (x['connection_id'], x['table_name'], x['period_column']) for x in masters.snapshot_tables(root)}
        except Exception: pass
        drill['running_total'] = bool(len(group) == 1 and len(plan.get('aggregate') or []) == 1 and plan['aggregate'][0].get('fn') in ADDITIVE
                                      and str((u.fields.get(group[0]) or {}).get('role') or '').upper() == 'DATE' and group[0] not in snap)
        drill['spread'] = bool(len(group) == 1 and len(plan.get('aggregate') or []) == 1 and f
                               and agg.get('fn') in ('sum', 'avg', 'min', 'max', 'median') and str(f.get('role') or '').upper() == 'MEASURE')
    return {'columns': out, 'drill': drill}


def _numeric_column(answer, i):
    vals = [r[i] for r in (answer.get('rows') or [])[:50] if r[i] is not None]
    return bool(vals) and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals)


def parts_check(ws, answer):
    """{'ok', 'total', 'parts', 'detail'} for a one-breakdown answer with an additive total, else None."""
    plan = answer.get('plan') or {}
    group, aggs = plan.get('group_by') or [], plan.get('aggregate') or []
    if len(group) != 1 or len(aggs) != 1 or aggs[0].get('fn') not in ADDITIVE + ('count_distinct',) or plan.get('cohort') == 'active':
        return None
    rows = answer.get('rows') or []
    if (answer.get('row_count') or len(rows)) > len(rows) or len(rows) > MAX_PARTS:
        return {'ok': False, 'detail': 'Only the first %d groups are in the answer, so their shares cannot be checked' % len(rows)}
    alias = aggs[0].get('alias'); cols = answer.get('columns') or []
    if alias not in cols: return None
    i = cols.index(alias)
    parts = sum(r[i] or 0 for r in rows)
    total_plan = copy.deepcopy(plan)
    total_plan.update({'group_by': [], 'sort': [], 'limit': 200})
    try:
        from binggio.engine.runtime import execute_question
        a, _, _ = execute_question(ws.root, ws.new_conversation(), 'Total for the share check', canonical_plan=total_plan)
        total = (a.get('rows') or [[None]])[0][0]
    except Exception as e:
        return {'ok': False, 'detail': 'The total could not be checked: %s' % str(e)[:160]}
    ok = total is not None and abs(float(parts) - float(total)) <= 1e-9 * max(1.0, abs(float(total)))
    detail = ('The %d groups add up to the total (%s), so their shares are exact' % (len(rows), _fmt(total)) if ok else
              'The groups add up to %s but the total is %s (%s), so shares are not shown'
              % (_fmt(parts), _fmt(total), 'some items are in more than one group' if aggs[0].get('fn') == 'count_distinct' and parts > (total or 0)
                 else 'some rows have no value for the breakdown'))
    return {'ok': ok, 'total': total, 'parts': parts, 'detail': detail}


def _fmt(v):
    if isinstance(v, float) and v.is_integer(): v = int(v)
    return format(v, ',') if isinstance(v, (int, float)) else str(v)


def _filter(field, value):
    if value is None: return {'field': field, 'op': 'is_null', 'value': None}
    return {'field': field, 'op': 'eq', 'value': value}


def drill_plan(root, plan, action, values, by=None, u=None):
    """The checked-plan-to-be for a click. `values` maps the clicked columns (field IDs) to the
    value clicked; `action` is 'down' (next approved level), 'by' (a breakdown the person chose)
    or 'rows' (the records behind the number)."""
    u = u or _universe(root)
    p = copy.deepcopy(plan or {})
    if not p.get('entity'): raise DrillError('This answer has no table to drill into')
    if p.get('cohort') == 'active': raise DrillError('Drilling into a follow-up answer ("which of these") comes in a later version')
    values = values or {}
    for f in values:
        if f not in u.fields: raise DrillError('Not an approved column: %s' % _name(f))
    p['filters'] = list(p.get('filters') or []) + [_filter(f, v) for f, v in values.items()]
    entity = p['entity']
    if action in ('down', 'by'):
        if action == 'down':
            if len(values) != 1: raise DrillError('Click one bar or slice to drill down')
            (g, _), = values.items()
            cid, table, col = g.split('::', 2)
            from binggio import drill_paths
            lvl, _p = drill_paths.next_level(root, cid, table, col)
            if not lvl: raise DrillError('No approved drill path goes below %s. Choose a breakdown, or approve a path in Review' % col)
            by = '%s::%s::%s' % (cid, table, lvl)
        if not by or by not in u.fields: raise DrillError('Choose an approved column to break down by')
        if str(u.fields[by].get('role') or '').upper() not in BREAKDOWN_ROLES: raise DrillError('%s cannot be used as a breakdown' % _name(by))
        if not p.get('aggregate'): raise DrillError('Only a total or a count can be broken down')
        p['group_by'] = [g for g in (p.get('group_by') or []) if g not in values and g != by] + [by]
        aliases = {a['alias'] for a in p['aggregate']}
        p['sort'] = [s for s in (p.get('sort') or []) if s.get('field') in aliases] or [{'field': p['aggregate'][0]['alias'], 'direction': 'desc'}]
        p['select'] = []; p['limit'] = 200
    elif action == 'rows':
        measures = [a.get('field') for a in p.get('aggregate') or [] if a.get('field')]
        own = u.by_table.get(entity, [])
        def role(fid): return str(u.fields[fid].get('role') or '').upper()
        keys = [f for f in own if role(f) in ('PRIMARY_KEY_CANDIDATE', 'IDENTIFIER')][:1]
        clicked = [f for f in values if f in own]
        rest = [f for f in own if role(f) in ('CLASSIFICATION', 'STATUS', 'DATE', 'TEXT') and f not in clicked]
        cols = []
        for f in keys + clicked + [m for m in measures if m in own] + rest:
            if f not in cols: cols.append(f)
        p['select'] = cols[:10]
        if not p['select']: raise DrillError('No approved columns of this table to list')
        p['sort'] = [{'field': m, 'direction': 'desc'} for m in measures if m in own][:1]
        p['aggregate'] = []; p['group_by'] = []; p['limit'] = 200
    else:
        raise DrillError('Unknown drill action')
    for k in ('percentile',):
        for a in p.get('aggregate') or []:
            if a.get('fn') != 'percentile': a.pop(k, None)
    return p


def spread_plan(root, plan, u=None):
    """Box plot: the spread (min, quartiles, median, max) of the measure behind a one-breakdown
    answer, per group, from the same rows the answer used."""
    u = u or _universe(root)
    p = copy.deepcopy(plan or {})
    group, aggs = p.get('group_by') or [], p.get('aggregate') or []
    if len(group) != 1 or len(aggs) != 1 or not aggs[0].get('field'): raise DrillError('A spread needs one breakdown and one measure')
    field = aggs[0]['field']
    if field not in u.fields or str(u.fields[field].get('role') or '').upper() != 'MEASURE': raise DrillError('%s is not an approved measure' % _name(field))
    if p.get('cohort') == 'active': raise DrillError('A spread of a follow-up answer comes in a later version')
    # a snapshot table repeats every record once per period: the spread needs one period (or one per group)
    from binggio import masters
    cid, table, _ = field.split('::', 2)
    snap = next((x['period_column'] for x in masters.snapshot_tables(root) if x['connection_id'] == cid and x['table_name'] == table), None)
    if snap:
        pf = '%s::%s::%s' % (cid, table, snap)
        if pf not in group and not any(f.get('field') == pf and f.get('op') == 'eq' for f in p.get('filters') or []):
            raise DrillError('%s is a snapshot table: choose one %s first, or the same records would be counted once per period' % (table, snap))
    p['aggregate'] = [{'fn': 'min', 'field': field, 'alias': 'lowest'},
                      {'fn': 'percentile', 'field': field, 'alias': 'quarter', 'percentile': 25},
                      {'fn': 'median', 'field': field, 'alias': 'median'},
                      {'fn': 'percentile', 'field': field, 'alias': 'three_quarters', 'percentile': 75},
                      {'fn': 'max', 'field': field, 'alias': 'highest'}]
    p['sort'] = [{'field': 'median', 'direction': 'desc'}]
    p['select'] = []; p['limit'] = 200
    return p


def verify_literals(root, u, values):
    """{field: [value]} for clicked values of category fields, each found exactly in that column on
    the table's copy (the engine accepts a category value only when it is an observed literal)."""
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    from binggio import prepared
    from binggio.catalog import catalog
    from binggio.engine import core
    out = {}
    conns = {c['id']: c for c in catalog.list_connections(root)}
    for fid, v in (values or {}).items():
        if v is None or fid not in u.fields or not core._status_field(u, fid): continue
        cid, table, col = fid.split('::', 2)
        if cid not in conns: raise DrillError('Unknown source for %s' % col)
        path = prepared.ensure(root, conns[cid], table)
        with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
            found = db.execute('SELECT 1 FROM t WHERE %s = ? LIMIT 1' % ('"' + col.replace('"', '""') + '"'), (str(v),)).fetchone()
        if not found: raise DrillError('"%s" is not a value of %s' % (v, col))
        out[fid] = [str(v)]
    return out


def label(u, plan, action, values, by=None):
    vals = ', '.join('%s = %s' % (_name(f), v) for f, v in (values or {}).items())
    if action == 'rows': return 'Rows behind %s' % (vals or 'this answer')
    return '%s by %s' % (vals or 'All', _name(by) if by else 'next level')
