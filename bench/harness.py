"""The scoring harness (task 0.4): run Binggio's onboarding on every labelled database and
score it against the right answers.

For each database it makes a throw-away workspace, adds the SQLite file, profiles it and runs
relationship discovery, exactly as a user's first session does, then reads what Binggio found:

  links       every candidate link from discovery, at three score levels (all, 0.85, 0.90),
              and the links automatic approval would approve on its own
  key roles   the profiler's role for every column the labels give a role
  auto roles  the roles automatic approval would approve on its own

Scores use only labels from the dataset or a person, never suggestions. Names are compared
without regard to case, since datasets and SQLite files differ in capitals. Nothing is approved:
automatic approval is evaluated as a dry run (its _build), so the harness never changes a
workspace's decisions. Only names and counts go into reports, never data values.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import sys

from . import labels as L
from .review import db_path

# Score the engine in this repository, not an installed copy of binggio.
_SRC = Path(__file__).resolve().parents[1] / 'src'
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

KEY_ROLES = {'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY_CANDIDATE', 'IDENTIFIER'}
LEVELS = (('all', 0.0), ('score>=0.85', 0.85), ('score>=0.90', 0.90))
# The product rule: approve automatically only what is proved; ask the user about every doubt.
SECONDS_PER_QUESTION = 20
SECONDS_PER_TABLE_CARD = 60   # one card confirming the suggested roles of a table's columns


def _low(*parts):
    return tuple(str(p).lower() for p in parts)


def _run_binggio(sqlite_file: Path, work: Path):
    """Onboard one SQLite file into a fresh workspace; return edges, profiles and the auto plan."""
    from binggio.workspace import Workspace
    from binggio.discovery import store as graph
    from binggio.profiling import store as profiles
    from binggio.registry import autonomy
    ws = Workspace.create(work / 'ws')
    ws.add_sqlite('bench', sqlite_file)
    ws.profile()
    ws.discover()
    edges = graph.all_edges(ws.root)
    cols = {}
    for t in profiles.list_profiles(ws.root):
        p = profiles.get_table(ws.root, t['connection_id'], t['table'], include_stale=True)
        if not p:
            continue
        for c in p['columns']:
            cols[_low(t['table'], c['name'])] = {'role': c.get('semantic_role_candidate'),
                                                 'confidence': c.get('role_confidence_label')}
    plan = autonomy._build(ws.root)  # dry run: evaluates, approves nothing
    return edges, cols, plan, ws.root


def _has_person(doc, kinds):
    return any(i['kind'] in kinds and i['by'] == 'person' for i in doc['labels'])


def _score_masters(doc: dict, root) -> dict:
    """Binggio's proposed masters against the person's: a proposal is right when its system of record
    is a table the person marked as a master and its key column is that table's primary key."""
    from binggio import masters
    yes = {i['table'].lower() for i in doc['labels'] if i['kind'] == 'master' and i['by'] == 'person'}
    no = {i['table'].lower() for i in doc['labels'] if i['kind'] == 'not_master' and i['by'] == 'person'}
    keys = {i['table'].lower(): [c.lower() for c in i['columns']] for i in L.truths(doc, 'primary_key')}
    props = [m for m in masters.recommend(root).get('masters', []) if m.get('kind') == 'entity']
    right, wrong, examples, found = 0, 0, [], set()
    for m in props:
        sor = (m.get('spec') or {}).get('system_of_record') or {}
        t, c = str(sor.get('table', '')).lower(), str(sor.get('column', '')).lower()
        if t in yes and keys.get(t) == [c]:
            right += 1
            found.add(t)
        elif t in yes or t in no or t:
            wrong += 1
            examples.append('%s from %s.%s' % (m.get('name'), sor.get('table'), sor.get('column')))
    return {'proposed': len(props), 'right': right, 'wrong': wrong, 'labelled_masters': len(yes),
            'found': len(found), 'missed': sorted(yes - found)[:20], 'wrong_examples': examples[:20]}


def binggio_hierarchy_pairs(doc: dict) -> list[tuple[str, list[str]]]:
    """Every (table, [coarse, fine]) pair Binggio's drill-path detector proposes for a labelled
    database, with the labels' roles approved first. Used by the review tool so a person answers
    each pair Binggio proposes, not only the ones the review tool finds itself."""
    src = db_path(doc)
    work = Path(tempfile.mkdtemp(prefix='bench_'))
    try:
        _, _, _, root = _run_binggio(src, work)
        _approve_label_roles(doc, root)
        from binggio import drill_paths
        names = {t.lower(): t for t in doc['tables']}
        cols = {(t.lower(), c.lower()): c for t, cs in doc['tables'].items() for c in cs}
        out = []
        for p in drill_paths.propose(root):
            t = names.get(p['table'].lower())
            lv = [cols.get((p['table'].lower(), x.lower())) for x in p['levels']]
            if not t or None in lv:
                continue
            for a in range(len(lv)):
                for b in range(a + 1, len(lv)):
                    out.append((t, [lv[a], lv[b]]))
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _approve_label_roles(doc: dict, root) -> None:
    from binggio.registry.store import decide_column
    from binggio.profiling import store as profiles
    roles = {(i['table'].lower(), i['column'].lower()): i['role'] for i in L.truths(doc, 'role')}
    for t in profiles.list_profiles(root):
        p = profiles.get_table(root, t['connection_id'], t['table'], include_stale=True) or {}
        for c in p.get('columns', []):
            r = roles.get((t['table'].lower(), c['name'].lower()))
            if r:
                try:
                    decide_column(root, t['connection_id'], t['table'], c['name'], action='approve', actor='bench',
                                  note='bench: role from the labels', expected_revision=0, role=r)
                except Exception:
                    pass


def _score_hierarchies(doc: dict, root) -> dict:
    """Binggio's proposed drill paths against the person's hierarchies. Drill paths use only
    approved columns, so the labels' roles are approved first in this throw-away workspace: the
    score isolates the hierarchy detector from role mistakes."""
    from binggio import drill_paths
    _approve_label_roles(doc, root)
    yes = {(i['table'].lower(), tuple(x.lower() for x in i['levels'])) for i in doc['labels']
           if i['kind'] == 'hierarchy' and i['by'] == 'person'}
    no = {(i['table'].lower(), tuple(x.lower() for x in i['levels'])) for i in doc['labels']
          if i['kind'] == 'not_hierarchy' and i['by'] == 'person'}
    pairs = set()
    for p in drill_paths.propose(root):
        lv = [x.lower() for x in p['levels']]
        for a in range(len(lv)):
            for b in range(a + 1, len(lv)):
                pairs.add((p['table'].lower(), (lv[a], lv[b])))
    right = pairs & yes
    wrong = pairs & no
    return {'proposed_pairs': len(pairs), 'right': len(right), 'wrong': len(wrong),
            'unlabelled': len(pairs - yes - no), 'labelled_hierarchies': len(yes), 'missed': len(yes - pairs),
            'wrong_examples': sorted('%s: %s > %s' % (t, a, b) for t, (a, b) in wrong)[:20],
            'missed_examples': sorted('%s: %s > %s' % (t, a, b) for t, (a, b) in yes - pairs)[:20]}


def score_database(doc: dict, *, keep=False) -> dict:
    """Score one labelled database. Returns counts and the names behind each miss."""
    src = db_path(doc)
    out = {'id': doc['id'], 'ok': False}
    if not src or not src.exists():
        out['error'] = 'database file not found: %s' % src
        return out
    work = Path(tempfile.mkdtemp(prefix='bench_'))
    t0 = time.time()
    try:
        edges, cols, plan, root = _run_binggio(src, work)
        if _has_person(doc, ('master', 'not_master')):
            out['masters'] = _score_masters(doc, root)
        if _has_person(doc, ('hierarchy', 'not_hierarchy')):
            out['hierarchies'] = _score_hierarchies(doc, root)
    except Exception as e:  # one broken database must not stop the run
        out['error'] = '%s: %s' % (type(e).__name__, str(e)[:300])
        out['trace'] = traceback.format_exc()[-1500:]
        return out
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
    out['seconds'] = round(time.time() - t0, 2)

    truth_links = {_low(i['child']['table'], i['child']['column'], i['parent']['table'], i['parent']['column'])
                   for i in L.truths(doc, 'link')}
    found = {}
    for e in edges:
        k = _low(e['child_table'], e['child_column'], e['parent_table'], e['parent_column'])
        found[k] = max(found.get(k, 0.0), float(e.get('score') or 0.0))
    links = {}
    for name, cut in LEVELS:
        pred = {k for k, s in found.items() if s >= cut}
        tp = pred & truth_links
        reversed_ = {k for k in pred - truth_links if (k[2], k[3], k[0], k[1]) in truth_links}
        links[name] = {'predicted': len(pred), 'right': len(tp), 'wrong': len(pred - truth_links),
                       'wrong_reversed': len(reversed_), 'missed': len(truth_links - pred)}
    auto_joins = set()
    auto_roles = {}
    for item in plan['items']:
        if item['kind'] == 'relationship':
            e = next((x for x in edges if x['id'] == item['edge_id']), None)
            if e:
                auto_joins.add(_low(e['child_table'], e['child_column'], e['parent_table'], e['parent_column']))
        elif item['kind'] == 'column_role':
            _, t, c = item['_key']
            auto_roles[_low(t, c)] = item['role']
    links['automatic'] = {'predicted': len(auto_joins), 'right': len(auto_joins & truth_links),
                          'wrong': len(auto_joins - truth_links), 'missed': len(truth_links - auto_joins),
                          'wrong_reversed': len({k for k in auto_joins - truth_links if (k[2], k[3], k[0], k[1]) in truth_links})}
    out['links'] = links
    out['links_total'] = len(truth_links)
    out['link_misses'] = sorted('%s.%s -> %s.%s' % k for k in truth_links - set(found))[:40]
    out['link_wrong_automatic'] = sorted('%s.%s -> %s.%s' % k for k in auto_joins - truth_links)[:40]

    truth_roles = {_low(i['table'], i['column']): i['role'] for i in L.truths(doc, 'role')}
    prof = Counter()
    confusion = Counter()
    for k, truth in truth_roles.items():
        got = cols.get(k, {}).get('role') or 'NOT_PROFILED'
        prof['labelled'] += 1
        prof['exact'] += got == truth
        prof['key_family'] += (got in KEY_ROLES) == (truth in KEY_ROLES)
        if got != truth:
            confusion['%s -> %s' % (truth, got)] += 1
    out['profiler_roles'] = dict(prof)
    out['profiler_confusion'] = dict(confusion)
    auto = Counter()
    for k, role in auto_roles.items():
        auto['approved'] += 1
        truth = truth_roles.get(k)
        if truth is None:
            auto['unscored'] += 1
        elif role == truth or (role == 'IDENTIFIER' and truth in KEY_ROLES):
            auto['right'] += 1
        else:
            auto['wrong'] += 1
            confusion_key = 'auto %s, truth %s' % (role, truth)
            out.setdefault('auto_role_wrong', Counter())[confusion_key] += 1
    out['automatic_roles'] = dict(auto)
    if 'auto_role_wrong' in out:
        out['auto_role_wrong'] = dict(out['auto_role_wrong'])
    out['columns_seen'] = len(cols)
    from binggio.registry.autonomy import link_questions
    key = lambda e: _low(e['child_table'], e['child_column'], e['parent_table'], e['parent_column'])
    auto_ids = {item['edge_id'] for item in plan['items'] if item['kind'] == 'relationship'}
    asked = [('yes_no', [key(q['edge'])]) if q['kind'] == 'yes_no' else ('pick_one', [key(e) for e in q['options']])
             for q in link_questions(edges, auto_ids)]
    out['decisions'] = _decisions(asked, truth_links, auto_joins, cols, truth_roles, auto_roles, out)
    out['ok'] = True
    return out


def _decisions(asked, truth_links, auto_joins, cols, truth_roles, auto_roles, out) -> dict:
    """Every decision is approved automatically (right or wrong) or asked. Wrong automatic must be 0;
    the asked count is the user's effort, which should fit in about 15 minutes per source.
    asked: link questions as ('yes_no', [link]) or ('pick_one', [links offered])."""
    d = Counter()
    d['links_auto_right'] = len(auto_joins & truth_links)
    d['links_auto_wrong'] = len(auto_joins - truth_links)
    offered = set()
    for kind, keys in asked:
        offered |= set(keys)
        right = bool(set(keys) & truth_links)
        if kind == 'yes_no':
            d['links_yes_no'] += 1
            d['links_yes_no_yes'] += right
        else:
            d['links_pick_one'] += 1
            d['links_pick_one_has_answer'] += right
    d['links_asked'] = d['links_yes_no'] + d['links_pick_one']
    d['links_asked_yes'] = d['links_yes_no_yes'] + d['links_pick_one_has_answer']
    d['links_not_asked_lost'] = len(truth_links - auto_joins - offered)
    role_tables = Counter()
    for k, c in cols.items():
        if k in auto_roles:
            truth = truth_roles.get(k)
            if truth is None:
                d['roles_auto_unscored'] += 1
            elif auto_roles[k] == truth or (auto_roles[k] == 'IDENTIFIER' and truth in KEY_ROLES):
                d['roles_auto_right'] += 1
            else:
                d['roles_auto_wrong'] += 1
        else:
            d['roles_asked'] += 1
            role_tables[k[0]] += 1
            if truth_roles.get(k) is not None and c.get('role') == truth_roles[k]:
                d['roles_asked_suggestion_right'] += 1
    d['role_table_cards'] = len(role_tables)
    d['masters_asked'] = (out.get('masters') or {}).get('proposed', 0)
    d['hierarchies_asked'] = (out.get('hierarchies') or {}).get('proposed_pairs', 0)
    d['auto_wrong'] = d['links_auto_wrong'] + d['roles_auto_wrong']
    d['questions'] = d['links_asked'] + d['roles_asked'] + d['masters_asked'] + d['hierarchies_asked']
    d['minutes_one_by_one'] = round(d['questions'] * SECONDS_PER_QUESTION / 60, 1)
    grouped = d['links_asked'] + d['masters_asked'] + d['hierarchies_asked']
    cards = sum(min(n * SECONDS_PER_QUESTION, SECONDS_PER_TABLE_CARD) for n in role_tables.values())
    d['minutes_grouped'] = round((grouped * SECONDS_PER_QUESTION + cards) / 60, 1)
    return dict(d)


def _ratio(a, b):
    return round(100.0 * a / b, 1) if b else None


def summarise(results: list[dict]) -> dict:
    ok = [r for r in results if r.get('ok')]
    s = {'databases': len(results), 'scored': len(ok), 'failed': len(results) - len(ok),
         'links_labelled': sum(r['links_total'] for r in ok), 'links': {}}
    for level in [n for n, _ in LEVELS] + ['automatic']:
        tot = Counter()
        for r in ok:
            tot.update(r['links'][level])
        s['links'][level] = dict(tot, precision_pct=_ratio(tot['right'], tot['predicted']),
                                 recall_pct=_ratio(tot['right'], s['links_labelled']))
    pr = Counter()
    conf = Counter()
    ar = Counter()
    for r in ok:
        pr.update(r['profiler_roles'])
        conf.update(r['profiler_confusion'])
        ar.update(r['automatic_roles'])
    s['profiler_roles'] = dict(pr, exact_pct=_ratio(pr['exact'], pr['labelled']),
                               key_family_pct=_ratio(pr['key_family'], pr['labelled']))
    s['profiler_confusion_top'] = conf.most_common(12)
    scored = ar['right'] + ar['wrong']
    s['automatic_roles'] = dict(ar, precision_pct=_ratio(ar['right'], scored))
    for part in ('masters', 'hierarchies'):
        tot = Counter()
        n = 0
        for r in ok:
            if part in r:
                n += 1
                tot.update({k: v for k, v in r[part].items() if isinstance(v, int)})
        if n:
            right, wrong = tot['right'], tot['wrong']
            labelled = tot['labelled_masters' if part == 'masters' else 'labelled_hierarchies']
            found = tot['found'] if part == 'masters' else right
            s[part] = dict(tot, databases=n, precision_pct=_ratio(right, right + wrong), recall_pct=_ratio(found, labelled))
    dec = Counter()
    for r in ok:
        dec.update({k: v for k, v in r.get('decisions', {}).items() if isinstance(v, int)})
    s['decisions'] = dict(dec)
    s['decisions_per_db'] = [dict(id=r['id'], **r['decisions']) for r in ok if 'decisions' in r]
    s['seconds'] = round(sum(r.get('seconds', 0) for r in ok), 1)
    s['failures'] = [{'id': r['id'], 'error': r.get('error')} for r in results if not r.get('ok')][:30]
    return s


def _pct(v):
    return '–' if v is None else '%s%%' % v


def report_markdown(s: dict, when: str, ids_note: str) -> str:
    lines = ['# Bench report, %s' % when, '', ids_note, '',
             '%d databases scored (%d failed), %d labelled links, %.0f s.' % (s['scored'], s['failed'], s['links_labelled'], s['seconds']), '',
             '## Links between tables', '',
             '| Level | Predicted | Right | Wrong (of which reversed) | Missed | Precision | Recall |',
             '|---|---|---|---|---|---|---|']
    for level, v in s['links'].items():
        lines.append('| %s | %d | %d | %d (%d) | %d | %s | %s |' % (
            level, v.get('predicted', 0), v.get('right', 0), v.get('wrong', 0), v.get('wrong_reversed', 0),
            v.get('missed', 0), _pct(v['precision_pct']), _pct(v['recall_pct'])))
    pr = s['profiler_roles']
    lines += ['', '## Column roles from the profiler', '',
              '%d labelled columns: exact role %s, key or not-key right %s.' % (
                  pr.get('labelled', 0), _pct(pr['exact_pct']), _pct(pr['key_family_pct'])), '',
              'Most common differences (truth -> profiler):', '']
    lines += ['- %s: %d' % (k, v) for k, v in s['profiler_confusion_top']]
    ar = s['automatic_roles']
    lines += ['', '## Roles automatic approval would approve', '',
              '%d approved, %d scored: %d right, %d wrong (precision %s); %d have no label yet.' % (
                  ar.get('approved', 0), ar.get('right', 0) + ar.get('wrong', 0), ar.get('right', 0),
                  ar.get('wrong', 0), _pct(ar['precision_pct']), ar.get('unscored', 0))]
    if 'masters' in s:
        m = s['masters']
        lines += ['', '## Master tables (databases with a person\'s labels)', '',
                  '%d databases: Binggio proposed %d masters, %d right and %d wrong (precision %s); it found %d of the %d '
                  'masters people marked (recall %s).' % (m['databases'], m.get('proposed', 0), m.get('right', 0), m.get('wrong', 0),
                                                         _pct(m['precision_pct']), m.get('found', 0), m.get('labelled_masters', 0), _pct(m['recall_pct']))]
    if 'hierarchies' in s:
        h = s['hierarchies']
        lines += ['', '## Hierarchies (databases with a person\'s labels; roles approved from the labels first)', '',
                  '%d databases: %d level pairs proposed, %d right, %d wrong, %d not labelled (precision %s); %d of %d '
                  'labelled hierarchies found (recall %s).' % (h['databases'], h.get('proposed_pairs', 0), h.get('right', 0), h.get('wrong', 0),
                                                               h.get('unlabelled', 0), _pct(h['precision_pct']), h.get('right', 0),
                                                               h.get('labelled_hierarchies', 0), _pct(h['recall_pct']))]
    if s.get('decisions_per_db'):
        d = s['decisions']
        per = s['decisions_per_db']
        mins = sorted(x['minutes_grouped'] for x in per)
        lines += ['', '## Decisions: approved automatically or asked', '',
                  'Rule: approve automatically only what is proved; ask the user about every doubt. '
                  'Wrong automatic approvals must be 0; questions should fit in about 15 minutes per source.', '',
                  '| | Approved automatically, right | Approved automatically, wrong | Asked |',
                  '|---|---|---|---|',
                  '| Links | %d | %d | %d: %d yes/no (%d answered yes), %d "which table?" (%d with the right table offered) |' % (
                      d.get('links_auto_right', 0), d.get('links_auto_wrong', 0), d.get('links_asked', 0),
                      d.get('links_yes_no', 0), d.get('links_yes_no_yes', 0), d.get('links_pick_one', 0), d.get('links_pick_one_has_answer', 0)),
                  '| Column roles | %d | %d | %d (Binggio\'s suggestion right for %d) |' % (
                      d.get('roles_auto_right', 0), d.get('roles_auto_wrong', 0), d.get('roles_asked', 0), d.get('roles_asked_suggestion_right', 0)),
                  '| Master tables | 0 | 0 | %d |' % d.get('masters_asked', 0),
                  '| Hierarchies | 0 | 0 | %d |' % d.get('hierarchies_asked', 0), '',
                  'Right links never asked about (lost): %d. Time per database at %d s a question: median %s min with '
                  'columns grouped one card per table (%d s a card), %d of %d databases within 15 min.' % (
                      d.get('links_not_asked_lost', 0), SECONDS_PER_QUESTION, mins[len(mins) // 2], SECONDS_PER_TABLE_CARD,
                      sum(m <= 15 for m in mins), len(mins)), '',
                  '| Database | Auto right | Auto wrong | Questions | Minutes, one by one | Minutes, grouped |',
                  '|---|---|---|---|---|---|']
        for x in sorted(per, key=lambda x: -x['minutes_grouped']):
            lines.append('| %s | %d | %d | %d | %s | %s |' % (
                x['id'], x.get('links_auto_right', 0) + x.get('roles_auto_right', 0), x.get('auto_wrong', 0),
                x.get('questions', 0), x.get('minutes_one_by_one', 0), x.get('minutes_grouped', 0)))
    if s['failures']:
        lines += ['', '## Failed databases', ''] + ['- %s: %s' % (f['id'], f['error']) for f in s['failures']]
    return '\n'.join(lines) + '\n'


def run(ids: list[str], *, progress=print, who: str | None = None) -> tuple[dict, Path]:
    results = []
    for n, i in enumerate(ids, 1):
        doc = L.load(i)
        r = score_database(L.only_who(doc, who) if who else doc)
        results.append(r)
        if progress:
            progress('[%d/%d] %s %s' % (n, len(ids), i, ('%.1fs' % r['seconds']) if r.get('ok') else 'FAILED: ' + r.get('error', '')))
    s = summarise(results)
    when = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    folder = L.home() / 'reports' / when
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'results.json').write_text(json.dumps(results, indent=1, default=str), encoding='utf-8')
    (folder / 'summary.json').write_text(json.dumps(s, indent=1, default=str), encoding='utf-8')
    note = 'Databases: %s' % (', '.join(sorted({i.split('/')[0] for i in ids})) or 'none')
    note += '. Person labels: %s' % (('only those by ' + who) if who else 'everyone\'s')
    (folder / 'report.md').write_text(report_markdown(s, when, note), encoding='utf-8')
    return s, folder
