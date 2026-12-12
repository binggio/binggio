# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""0.2.0: charts and drilling. Every click becomes a plan the engine checks; shares are shown only
when the parts add up to the checked total; drill paths are proposed, checked on every row and
approved by a person."""
import csv
import sys
from collections import Counter
from pathlib import Path

import pytest

import binggio
from binggio import drill_paths, masters, viz
from binggio.registry import store
from conftest import full_plan

sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))
import retail_schema  # noqa: E402

ROLES = {'reportingmonth': 'DATE', 'identifierid': 'IDENTIFIER', 'storestatus': 'STATUS', 'districtname': 'CLASSIFICATION',
         'formatname': 'CLASSIFICATION', 'storename': 'TEXT'}


@pytest.fixture(scope='module')
def shop(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('viz')
    src = tmp / 'src'; retail_schema.generate(src, scale=1)
    ws = binggio.Workspace.create(tmp / 'ws')
    cid = ws.add_csv_folder('Store exports', src)['id']; ws.profile(); ws.discover()
    for r in store.list_roles(ws.root, connection_id=cid, table='STORES-2026', limit=1000)['items']:
        if r['column'] in ROLES:
            store.decide_column(ws.root, cid, 'STORES-2026', r['column'], action='approve', actor='Asha', note='checked', expected_revision=0,
                                role=ROLES[r['column']])
    masters.decide_snapshot(ws.root, cid, 'STORES-2026', 'reportingmonth', 'approve', 'Asha', 'one copy per month')
    rows = list(csv.DictReader(open(src / 'STORES-2026.csv', encoding='utf-8')))
    return ws, cid, 'STORES-2026', rows


def F(cid, t, c): return '%s::%s::%s' % (cid, t, c)


def _june_by_district(cid, t, fn='count_distinct'):
    T = cid + '::' + t
    return full_plan({'entity': T, 'filters': [{'field': F(cid, t, 'storestatus'), 'op': 'eq', 'value': 'Active'},
                                               {'field': F(cid, t, 'reportingmonth'), 'op': 'eq', 'value': '2026-06-30'}],
                      'aggregate': [{'fn': fn, 'field': F(cid, t, 'identifierid'), 'alias': 'stores'}],
                      'group_by': [F(cid, t, 'districtname')], 'sort': [{'field': 'stores', 'direction': 'desc'}]})


def _app(ws):
    from binggio.ui.server import App, api
    app = App(ws)
    return lambda m, p, b=None: api(app, m, p, {}, b or {})


def test_answer_says_what_each_column_is_and_shares_are_checked(shop):
    ws, cid, t, rows = shop
    call = _app(ws)
    r = call('POST', '/api/ask', {'question': 'active stores per district in June', 'plan': _june_by_district(cid, t)})
    a = r['answer']
    assert a['status'] == 'answered'
    kinds = {c['name']: c['kind'] for c in a['viz']['columns']}
    assert kinds == {'districtname': 'category', 'stores': 'measure'}
    want = Counter(x['districtname'] for x in rows if x['reportingmonth'] == '2026-06-30' and x['storestatus'].strip() == 'Active')
    assert {k: v for k, v in a['rows']} == dict(want)
    p = a['parts']
    assert p['ok'] and p['total'] == sum(want.values()), p          # each store is in one district: shares are exact
    assert any(b['name'] == 'formatname' for b in a['viz']['drill']['breakdowns']) and a['viz']['drill']['rows']


def test_shares_are_refused_when_the_parts_do_not_add_up(shop):
    ws, cid, t, rows = shop
    T = cid + '::' + t
    # stores per status over all months: a store counted in each status it had, so the parts exceed the total
    plan = full_plan({'entity': T, 'filters': [{'field': F(cid, t, 'reportingmonth'), 'op': 'eq', 'value': '2026-06-30'}],
                      'aggregate': [{'fn': 'count_distinct', 'field': F(cid, t, 'formatname'), 'alias': 'formats'}],
                      'group_by': [F(cid, t, 'districtname')]})
    a = _app(ws)('POST', '/api/ask', {'question': 'formats per district', 'plan': plan})['answer']
    assert a['parts'] and not a['parts']['ok'] and 'more than one group' in a['parts']['detail']


def test_break_down_by_and_rows_behind_a_bar_are_checked_plans(shop):
    ws, cid, t, rows = shop
    call = _app(ws)
    base = call('POST', '/api/ask', {'question': 'q', 'plan': _june_by_district(cid, t)})['answer']
    top = base['rows'][0][0]
    r = call('POST', '/api/drill', {'plan': base['plan'], 'action': 'by', 'values': {F(cid, t, 'districtname'): top}, 'by': F(cid, t, 'formatname')})
    a = r['answer']
    assert a['status'] == 'answered' and r['label'].startswith('districtname = '), a.get('message')
    want = Counter(x['formatname'] for x in rows if x['reportingmonth'] == '2026-06-30' and x['storestatus'].strip() == 'Active'
                   and x['districtname'] == top)
    assert {k: v for k, v in a['rows']} == dict(want)
    r = call('POST', '/api/drill', {'plan': base['plan'], 'action': 'rows', 'values': {F(cid, t, 'districtname'): top}})
    a = r['answer']
    ids = {x['identifierid'] for x in rows if x['reportingmonth'] == '2026-06-30' and x['storestatus'].strip() == 'Active' and x['districtname'] == top}
    assert a['status'] == 'answered' and a['row_count'] == len(ids)
    assert a['fields'][0] == F(cid, t, 'identifierid') and {str(x[0]) for x in a['rows']} == ids


def test_a_snapshot_table_is_not_added_up_across_months_when_drilling(shop):
    ws, cid, t, rows = shop
    plan = _june_by_district(cid, t, fn='count')
    plan['filters'] = [f for f in plan['filters'] if not f['field'].endswith('reportingmonth')]
    a = _app(ws)('POST', '/api/ask', {'question': 'q', 'plan': plan})['answer']
    assert a['status'] != 'answered' and 'snapshot' in str(a).lower()


def test_drill_paths_are_proposed_checked_and_approved_by_a_person(shop):
    ws, cid, t, rows = shop
    call = _app(ws)
    d = call('GET', '/api/drill-paths')
    prop = [p for p in d['proposals'] if p['table'] == t]
    # nothing down to the row identifier (true of every column), nothing under a status
    assert all(p['levels'][-1] != 'identifierid' and p['levels'][0] != 'storestatus' for p in prop), prop
    for p in prop:
        assert p['evidence']['within'] == 'reportingmonth' and 'on all' in p['evidence']['detail']
    ev = call('POST', '/api/drill-paths/check', {'connection': cid, 'table': t, 'levels': ['districtname', 'identifierid']})
    assert 'every identifierid has one districtname' in ev['detail']
    with pytest.raises(Exception):
        call('POST', '/api/drill-paths', {'action': 'approve', 'by': 'Asha', 'note': '', 'connection': cid, 'table': t, 'levels': ['districtname', 'identifierid']})
    with pytest.raises(Exception) as e:                                # formats are not inside districts
        call('POST', '/api/drill-paths', {'action': 'approve', 'by': 'Asha', 'note': 'x', 'connection': cid, 'table': t,
                                          'levels': ['districtname', 'formatname']})
    assert 'not inside' in str(e.value)
    p = call('POST', '/api/drill-paths', {'action': 'approve', 'by': 'Asha', 'note': 'each store sits in one district',
                                          'connection': cid, 'table': t, 'levels': ['districtname', 'identifierid']})
    assert p['status'] == 'approved'
    base = call('POST', '/api/ask', {'question': 'q', 'plan': _june_by_district(cid, t)})['answer']
    nxt = base['viz']['drill']['next'][F(cid, t, 'districtname')]
    assert nxt['name'] == 'identifierid'
    top = base['rows'][0][0]
    a = call('POST', '/api/drill', {'plan': base['plan'], 'action': 'down', 'values': {F(cid, t, 'districtname'): top}})['answer']
    assert a['status'] == 'answered' and a['row_count'] == base['rows'][0][1]      # one row per store of that district
    assert any(x['levels'] == ['districtname', 'identifierid'] and x['status'] == 'approved' for x in call('GET', '/api/drill-paths')['paths'])


def test_drill_down_without_an_approved_path_says_what_to_do(shop):
    ws, cid, t, rows = shop
    with pytest.raises(viz.DrillError) as e:
        viz.drill_plan(ws.root, _june_by_district(cid, t), 'down', {F(cid, t, 'formatname'): 'x'})
    assert 'approve a path in Review' in str(e.value)
    with pytest.raises(viz.DrillError):
        viz.drill_plan(ws.root, {**_june_by_district(cid, t), 'cohort': 'active'}, 'rows', {})


def test_a_clicked_value_must_really_be_in_the_column(shop):
    ws, cid, t, rows = shop
    with pytest.raises(viz.DrillError) as e:
        _app(ws)('POST', '/api/drill', {'plan': _june_by_district(cid, t), 'action': 'rows', 'values': {F(cid, t, 'districtname'): 'DIST-NOWHERE-99'}})
    assert 'is not a value of districtname' in str(e.value)


# ---------------------------------------------------------------- 0.2.1: stories, spread, hierarchy
def test_a_story_keeps_questions_and_shows_current_numbers(shop):
    ws, cid, t, rows = shop
    call = _app(ws)
    base = call('POST', '/api/ask', {'question': 'active stores per district in June', 'plan': _june_by_district(cid, t)})['answer']
    top = base['rows'][0][0]
    drilled = call('POST', '/api/drill', {'plan': base['plan'], 'action': 'by', 'values': {F(cid, t, 'districtname'): top}, 'by': F(cid, t, 'formatname')})
    with pytest.raises(Exception):
        call('POST', '/api/stories/card', {'action': 'add', 'new_title': '', 'plan': base['plan'], 'by': 'Asha'})
    s = call('POST', '/api/stories/card', {'action': 'add', 'new_title': 'Store estate', 'title': 'Stores per district', 'plan': base['plan'],
                                           'view': 'bar', 'by': 'Asha', 'question': 'active stores per district in June'})
    s = call('POST', '/api/stories/card', {'action': 'add', 'story': s['id'], 'title': 'Formats in the largest district', 'note': 'why it leads',
                                           'plan': drilled['answer']['plan'], 'values': {F(cid, t, 'districtname'): top}, 'by': 'Asha'})
    assert [c['title'] for c in s['cards']] == ['Stores per district', 'Formats in the largest district']
    s = call('POST', '/api/stories/card', {'action': 'update', 'story': s['id'], 'card': s['cards'][1]['id'], 'move': 'up'})
    assert s['cards'][0]['title'] == 'Formats in the largest district'
    r = call('GET', '/api/story', None) if False else None
    from binggio.ui.server import App, api
    app = App(ws)
    run = api(app, 'GET', '/api/stories/run', {'id': s['id']}, {})
    a0, a1 = run['cards'][0]['answer'], run['cards'][1]['answer']
    assert a0['status'] == 'answered' and a1['status'] == 'answered'
    assert {k: v for k, v in a1['rows']} == {k: v for k, v in base['rows']}
    assert {k: v for k, v in a0['rows']} == {k: v for k, v in drilled['answer']['rows']}
    html = api(app, 'GET', '/api/stories/export', {'id': s['id']}, {})
    assert html['filename'] == 'binggio-Store-estate.html' and 'echarts' in html['html'] and 'Formats in the largest district' in html['html']
    assert '<script src=' not in html['html']                       # nothing loaded from elsewhere: it opens offline


def test_a_story_chart_whose_approval_went_says_so(shop):
    ws, cid, t, rows = shop
    from binggio.ui.server import App, api
    app = App(ws)
    plan = _june_by_district(cid, t)
    plan = {**plan, 'group_by': [F(cid, t, 'operatedbyname')]}       # operatedbyname is not approved in this workspace
    s = api(app, 'POST', '/api/stories', {}, {'action': 'create', 'title': 'Check', 'by': 'Asha'})
    s = api(app, 'POST', '/api/stories/card', {}, {'action': 'add', 'story': s['id'], 'title': 'By operator', 'plan': plan, 'by': 'Asha'})
    c = api(app, 'GET', '/api/stories/run', {'id': s['id']}, {})['cards'][0]['answer']
    assert c['status'] == 'refused' and c['message'].startswith('This chart needs checking')


def test_spread_is_from_every_row_and_respects_snapshots(tmp_path):
    from binggio.ui.server import App, api
    ws = binggio.Workspace.demo(tmp_path / 'bank'); app = App(ws)
    st = api(app, 'GET', '/api/samples', {}, {})['items'][3]['steps'][0]
    a = api(app, 'POST', '/api/ask', {}, {'question': st['question'], 'plan': st['plan']})['answer']
    assert a['viz']['drill']['spread']
    sp = api(app, 'POST', '/api/viz/spread', {}, {'plan': a['plan']})
    assert sp['status'] == 'answered' and sp['columns'] == ['loan_product', 'lowest', 'quarter', 'median', 'three_quarters', 'highest']
    rows = api(app, 'POST', '/api/drill', {}, {'plan': a['plan'], 'action': 'rows', 'values': {a['fields'][0]: 'BUSINESS_LOAN'}})['answer']
    i = rows['fields'].index(next(f for f in rows['fields'] if f.endswith('outstanding_balance')))
    vals = sorted(r[i] for r in rows['rows'])
    biz = next(r for r in sp['rows'] if r[0] == 'BUSINESS_LOAN')
    assert biz[1] == vals[0] and biz[5] == vals[-1] and biz[3] == vals[len(vals) // 2]          # 25 loans: the 13th is the median


def test_spread_refuses_a_snapshot_table_across_periods(shop):
    ws, cid, t, rows = shop
    plan = full_plan({'entity': cid + '::' + t, 'aggregate': [{'fn': 'max', 'field': F(cid, t, 'identifierversion'), 'alias': 'v'}],
                      'group_by': [F(cid, t, 'districtname')]})
    with pytest.raises(viz.DrillError):
        viz.spread_plan(ws.root, plan)


def test_treemap_only_for_an_approved_path(shop):
    ws, cid, t, rows = shop
    call = _app(ws)
    plan = {**_june_by_district(cid, t), 'group_by': [F(cid, t, 'districtname'), F(cid, t, 'identifierid')], 'sort': []}
    a = call('POST', '/api/ask', {'question': 'q', 'plan': plan})['answer']
    approved = any(p['levels'] == ['districtname', 'identifierid'] and p['status'] == 'approved' for p in drill_paths.list_paths(ws.root))
    assert a['viz']['drill']['hierarchy'] == approved
    plan2 = {**plan, 'group_by': [F(cid, t, 'districtname'), F(cid, t, 'formatname')]}
    assert call('POST', '/api/ask', {'question': 'q', 'plan': plan2})['answer']['viz']['drill']['hierarchy'] is False


def test_no_running_total_over_snapshot_months(shop):
    ws, cid, t, rows = shop
    plan = full_plan({'entity': cid + '::' + t, 'aggregate': [{'fn': 'count', 'field': None, 'alias': 'rows'}], 'group_by': [F(cid, t, 'reportingmonth')]})
    a = _app(ws)('POST', '/api/ask', {'question': 'q', 'plan': plan})['answer']
    assert a['status'] == 'answered' and a['viz']['drill']['running_total'] is False
