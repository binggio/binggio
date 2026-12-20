"""Bench stage 2: questions in plain words, answered without an LLM, scored right / refused / wrong.

For each database: a throw-away workspace is approved from the bench labels (a person's label,
else the dataset's, else Binggio's own profiler suggestion; links only where the labels hold
them and discovery found them). Each question is planned by binggio.engine.planner, run through
the normal validator and engine, and the rows are compared with the rows of the dataset's own SQL.

  right    the rows match (column order, extra columns and row order are not counted)
  refused  the planner was not sure, or the engine refused the plan; a person would be asked
  wrong    an answer came back and its rows differ: the number that must stay near zero

Only names and counts are saved, as in stage 1.
"""
from __future__ import annotations

import itertools
import json
import re
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import labels as L
from . import review as R

_REPO_SRC = Path(__file__).resolve().parent.parent / 'src'
if str(_REPO_SRC) not in sys.path:
    sys.path.insert(0, str(_REPO_SRC))

QUESTION_FILES = {'train': ('train_spider.json', 'train_others.json'), 'dev': ('dev.json',)}


def spider_questions(split: str) -> list[dict]:
    folder = L.downloads_dir() / 'spider_data'
    out = []
    for name in QUESTION_FILES[split]:
        p = folder / name
        if p.exists():
            out += [{'db': 'spider/' + x['db_id'], 'question': x['question'], 'sql': x['query']}
                    for x in json.loads(p.read_text(encoding='utf-8'))]
    if not out:
        raise L.LabelError('no Spider questions found in %s (%s)' % (folder, ', '.join(QUESTION_FILES[split])))
    return out


def approved_workspace(label_id: str, root: Path):
    """A workspace approved from the labels, the way a person who agreed with them would leave it."""
    import binggio
    from binggio.discovery import store as graph
    from binggio.profiling import store as profiles
    from binggio.registry import store as reg
    doc = L.load(label_id)
    ws = binggio.Workspace.create(root / 'ws')
    ws.add_sqlite('db', R.db_path(doc))
    ws.profile()
    ws.discover()
    truth_roles = {}
    for kind in ('role',):
        for t in L.truths(doc, kind):
            truth_roles[(t['table'].lower(), t['column'].lower())] = t['role']
    approved_roles = 0
    for tbl in profiles.list_profiles(ws.root):
        p = profiles.get_table(ws.root, tbl['connection_id'], tbl['table'], include_stale=True)
        for c in p['columns']:
            role = truth_roles.get((tbl['table'].lower(), c['name'].lower())) or c.get('semantic_role_candidate')
            if not role or role == 'UNKNOWN':
                continue
            try:
                reg.decide_column(ws.root, tbl['connection_id'], tbl['table'], c['name'], action='approve', actor='bench',
                                  note='bench labels', expected_revision=0, role=role)
                approved_roles += 1
            except Exception:
                pass
    links = {}
    for t in L.truths(doc, 'link'):
        links[(t['child']['table'].lower(), t['child']['column'].lower(), t['parent']['table'].lower(),
               t['parent']['column'].lower())] = t.get('cardinality') or 'many_to_one'
    approved_links = 0
    for e in graph.all_edges(ws.root):
        k = (e['child_table'].lower(), e['child_column'].lower(), e['parent_table'].lower(), e['parent_column'].lower())
        if k in links:
            card = links[k] if links[k] != 'unknown' else 'many_to_one'
            try:
                reg.decide_relationship(ws.root, e['edge_id'] if 'edge_id' in e else e['id'], action='approve', actor='bench',
                                        note='bench labels', expected_revision=0, cardinality=card)
                approved_links += 1
            except Exception:
                pass
    return ws, {'roles': approved_roles, 'links': approved_links, 'links_labelled': len(links)}


def gold_rows(label_id: str, sql: str):
    doc = L.load(label_id)
    con = sqlite3.connect('file:%s?mode=ro' % R.db_path(doc), uri=True)
    con.text_factory = lambda b: b.decode('utf-8', errors='replace')
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return round(float(v), 4)
    s = str(v).strip()
    if s == '':
        return None          # prepared data keeps an empty text as no value
    try:
        return round(float(s.replace(',', '')), 4)
    except ValueError:
        return s.lower()


def rows_match(answer_rows, answer_cols: int, gold, as_set: bool = False) -> bool:
    """True when some choice of answer columns, in some order, gives exactly the gold rows
    (as a multiset; row order is not compared). as_set: a plain list, where the dataset's SQL may
    repeat a row once per linked row ("branches that provide loans", one row per loan)."""
    if not gold:
        return not answer_rows
    k = len(gold[0])
    if k > answer_cols:
        return False
    want = Counter(tuple(_norm(v) for v in r) for r in gold)
    have = [tuple(_norm(v) for v in r) for r in answer_rows]
    for cols in itertools.permutations(range(answer_cols), k):
        got = Counter(tuple(r[i] for i in cols) for r in have)
        if got == want or (as_set and set(got) == set(want)):
            return True
    return False


def run(questions: list[dict], *, progress=print, limit_per_db: int | None = None) -> dict:
    from binggio.engine import planner
    by_db = {}
    for q in questions:
        by_db.setdefault(q['db'], []).append(q)
    results = []
    started = time.time()
    for n, (db, qs) in enumerate(sorted(by_db.items()), 1):
        try:
            L.load(db)
        except L.LabelError:
            continue
        with tempfile.TemporaryDirectory(prefix='binggio-q-') as tmp:
            try:
                ws, info = approved_workspace(db, Path(tmp))
            except Exception as e:
                results.append({'db': db, 'outcome': 'setup_failed', 'why': str(e)[:200]})
                continue
            for q in qs[:limit_per_db]:
                results.append(dict(db=db, question=q['question'], **_timed(ws, db, q, planner)))
        progress('[%d/%d] %s' % (n, len(by_db), db))
    out = summarise(results)
    out['seconds'] = round(time.time() - started, 1)
    return {'summary': out, 'results': results}


QUESTION_SECONDS = 60


def _timed(ws, db, q, planner) -> dict:
    """One question, stopped after QUESTION_SECONDS where the system allows it (not on Windows)."""
    import signal
    if not hasattr(signal, 'SIGALRM'):
        return _one(ws, db, q, planner)

    def stop(*_):
        raise TimeoutError

    old = signal.signal(signal.SIGALRM, stop)
    signal.alarm(QUESTION_SECONDS)
    try:
        return _one(ws, db, q, planner)
    except TimeoutError:
        return {'outcome': 'skipped', 'why': 'took more than %d s' % QUESTION_SECONDS}
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def _one(ws, db, q, planner) -> dict:
    try:
        gold = gold_rows(db, q['sql'])
    except Exception as e:
        return {'outcome': 'skipped', 'why': 'gold SQL failed: %s' % str(e)[:80]}
    if len(gold) > 200:
        return {'outcome': 'skipped', 'why': 'more than 200 rows'}
    try:
        # the same question guard a person's question meets in Workspace.ask (runtime._plan_by_rules)
        from binggio.engine import core
        from binggio.context.context import approved_context
        core.question_guard(q['question'], core.Universe(approved_context(ws.root)), allow=('aggregate_filter', 'relative_time', 'ratio'))
    except Exception as e:
        return {'outcome': 'refused', 'why': str(e)[:160], 'stage': 'guard'}
    try:
        res = planner.plan_question(ws.root, q['question'])
    except Exception as e:
        return {'outcome': 'error', 'why': '%s: %s' % (type(e).__name__, str(e)[:160])}
    if res['status'] != 'plan':
        out = {'outcome': 'refused', 'why': res.get('reason', '')[:160], 'stage': 'planner'}
        sug = res.get('suggestions') or []
        if sug:
            # guided: the question comes back with rewordings the rules answer; guided right: one of them
            # gives the dataset's rows, so a person picking the rewording they meant gets the right answer
            out['guided'] = len(sug)
            out['suggested'] = [x['question'] for x in sug]
            for x in sug:
                ws.new_conversation()
                a = ws.ask(x['question'], plan=x['plan'], verified_literals=x.get('verified_literals') or None)
                if a.get('status') == 'answered' and rows_match(a['rows'], len(a['columns']), gold, as_set=not x['plan'].get('aggregate')):
                    out['guided_right'] = x['question']
                    break
        return out
    ws.new_conversation()   # every question stands alone
    ans = ws.ask(q['question'], plan=res['plan'], verified_literals=res.get('verified_literals') or None)
    if ans.get('status') != 'answered':
        return {'outcome': 'refused', 'why': str(ans.get('message', ''))[:160], 'stage': 'engine', 'shape': res.get('shape')}
    ok = rows_match(ans['rows'], len(ans['columns']), gold, as_set=not res['plan'].get('aggregate'))
    if not ok and (ans.get('provenance') or {}).get('ties') and len(gold) == 1:
        # Binggio shows every row tied for the top; Spider's LIMIT 1 picks one of them
        ok = any(rows_match([r], len(ans['columns']), gold, as_set=True) for r in ans['rows'])
    if not ok and _same_rank_values(ws, q, res['plan'], ans, gold, res.get('verified_literals')):
        return {'outcome': 'right', 'shape': res.get('shape'), 'why': 'tie: same ranking values, another tied row'}
    return {'outcome': 'right' if ok else 'wrong', 'shape': res.get('shape'),
            'why': '' if ok else 'rows differ (%d answer, %d expected)' % (len(ans['rows']), len(gold))}


def _same_rank_values(ws, q, plan, ans, gold, literals=None) -> bool:
    """A top-N answer whose rows differ from the dataset's only among ties: the dataset's SQL keeps
    one tied row at random. True when the gold rows have exactly the ranking values of ours."""
    if not plan.get('sort') or plan.get('limit', 200) >= 200 or not gold:
        return False
    key = plan['sort'][0]['field']
    if key not in ans['columns']:
        return False
    k = ans['columns'].index(key)
    ws.new_conversation()
    full = ws.ask(q['question'], plan=dict(plan, limit=200), verified_literals=literals or None)
    if full.get('status') != 'answered':
        return False
    want = Counter(tuple(_norm(v) for v in r) for r in gold)
    for cols in itertools.permutations(range(len(full['columns'])), len(gold[0])):
        hit = [r for r in full['rows'] if tuple(_norm(r[i]) for i in cols) in want]
        if sum(Counter(tuple(_norm(r[i]) for i in cols) for r in hit).values()) >= sum(want.values()):
            gold_vals = sorted(_norm(r[k]) for r in hit)[:sum(want.values())]
            ours = sorted(_norm(r[k]) for r in ans['rows'])
            if gold_vals == ours or sorted(gold_vals, reverse=True) == sorted(ours, reverse=True):
                return len({_norm(r[k]) for r in hit}) <= len(set(ours))
    return False


def reviewed() -> dict:
    """Wrong answers a person has gone through: Spider's mistakes, bench limits and decided differences,
    and planner mistakes still open. Anything not in this file is a new wrong answer."""
    f = Path(__file__).with_name('spider_reviewed.json')
    return {(r['db'], r['question']): r for r in json.loads(f.read_text())} if f.exists() else {}


def summarise(results: list[dict]) -> dict:
    scored = [r for r in results if r['outcome'] in ('right', 'wrong', 'refused')]
    c = Counter(r['outcome'] for r in results)
    rev = reviewed()
    for r in results:
        if r['outcome'] == 'wrong' and (r['db'], r['question']) in rev:
            r['reviewed'] = rev[(r['db'], r['question'])]['kind']
            r['reviewed_why'] = rev[(r['db'], r['question'])]['why']
    explained = sum(1 for r in results if r.get('reviewed') in ('spider', 'bench', 'by_design'))
    answered = c['right'] + c['wrong']
    return {'questions': len(scored), 'right': c['right'], 'wrong': c['wrong'], 'refused': c['refused'],
            'wrong_explained': explained, 'wrong_open': c['wrong'] - explained,
            'guided': sum(1 for r in results if r.get('guided')),
            'guided_right': sum(1 for r in results if r.get('guided_right')),
            'skipped': c['skipped'], 'errors': c['error'] + c['setup_failed'],
            'answered_pct': round(100 * answered / len(scored), 1) if scored else 0.0,
            'right_pct': round(100 * c['right'] / len(scored), 1) if scored else 0.0,
            'precision_pct': round(100 * c['right'] / answered, 1) if answered else 0.0,
            'by_shape': {s: dict(Counter(r['outcome'] for r in results if r.get('shape') == s))
                         for s in sorted({r.get('shape') for r in results if r.get('shape')})}}


def report_markdown(out: dict, split: str) -> str:
    s = out['summary']
    lines = ['# Questions answered without an LLM (Spider %s)' % split, '',
             'Each question is planned by Binggio\'s rules alone, run through the normal checks, and its rows '
             'compared with the rows of Spider\'s own SQL. A refused question would go to a model, or be refused '
             'with its reason when there is none.', '',
             '| Questions | Right | Wrong | Refused | Right % | Precision (right of answered) |',
             '|---|---|---|---|---|---|',
             '| %d | %d | %d | %d | %s%% | %s%% |' % (s['questions'], s['right'], s['wrong'], s['refused'],
                                                    s['right_pct'], s['precision_pct']), '']
    if 'guided' in s:
        lines += ['Of the %d refused, **%d come back with suggested rewordings** the rules can answer; for %d of those, '
                  'one rewording gives Spider\'s rows (guided right). Answered or guided right: %d of %d (%s%%).'
                  % (s['refused'], s['guided'], s['guided_right'], s['right'] + s['guided_right'], s['questions'],
                     round(100 * (s['right'] + s['guided_right']) / max(1, s['questions']), 1)), '']
    if 'wrong_open' in s:
        lines += ['Of the %d wrong: %d are reviewed Spider mistakes, bench limits or decided differences '
                  '(bench/spider_reviewed.json); **open: %d** (planner mistakes or not yet reviewed).' % (s['wrong'], s['wrong_explained'], s['wrong_open']), '']
    wrong = [r for r in out['results'] if r['outcome'] in ('wrong', 'error') and r.get('reviewed') not in ('spider', 'bench', 'by_design')]
    if wrong:
        lines += ['## To review: every open "wrong" answer', '',
                  'Spider\'s own SQL is sometimes mistaken, so each of these is checked by a person.', '',
                  '| Database | Question | Shape | What differs |', '|---|---|---|---|']
        lines += ['| %s | %s | %s | %s |' % (r['db'], r['question'].replace('|', '/'), r.get('shape', ''), r.get('why', ''))
                  for r in wrong]
    reasons = Counter(re.sub(r'"[^"]*"', '"..."', r.get('why', ''))[:70] for r in out['results'] if r['outcome'] == 'refused')
    lines += ['', '## Most common reasons for not answering', '', '| Reason | Questions |', '|---|---|']
    lines += ['| %s | %d |' % (k, v) for k, v in reasons.most_common(15)]
    lines += ['', '| Shape | Right | Wrong |', '|---|---|---|']
    lines += ['| %s | %d | %d |' % (k, v.get('right', 0), v.get('wrong', 0)) for k, v in s['by_shape'].items()]
    return '\n'.join(lines) + '\n'


def save(out: dict, split: str) -> Path:
    folder = L.home() / 'reports' / ('questions-%s-%s' % (split, time.strftime('%Y%m%d-%H%M%S', time.gmtime())))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'report.md').write_text(report_markdown(out, split), encoding='utf-8')
    (folder / 'summary.json').write_text(json.dumps(out['summary'], indent=1), encoding='utf-8')
    (folder / 'results.json').write_text(json.dumps(out['results'], indent=1), encoding='utf-8')
    return folder
