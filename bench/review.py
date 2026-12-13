"""The labelling tool (task 0.2): a reviewer gives every column its role, one keypress each.

For each column it shows the table and column, the dataset's own description if any, its
key status, row and distinct counts and a few values read from the SQLite file, and Binggio's
suggestion. The reviewer presses one key; the answer is saved as a person label with their name.
Saved after every answer, so stopping half way loses nothing.
"""
from __future__ import annotations

from pathlib import Path

from . import labels as L
from .importer import sample

KEYS = {
    'p': 'PRIMARY_KEY_CANDIDATE', 'f': 'FOREIGN_KEY_CANDIDATE', 'i': 'IDENTIFIER', 'm': 'MEASURE',
    'd': 'DATE', 'c': 'CLASSIFICATION', 's': 'STATUS', 't': 'TEXT', 'u': 'UNKNOWN',
}
HELP = """  What each role means (press the letter):
  p  primary key      the column that names each row uniquely in THIS table (customer_id in customers)
  f  foreign key      points at another table's key (customer_id in orders, Capital = a city's ID)
  i  identifier       a code or ID you look things up by but never add up (Code2, PAN, phone number)
  m  measure          a number you add up or average (amount, population, quantity, price)
  d  date             a date, time or year (order_date, IndepYear)
  c  classification   a small set of categories you group by (Continent, Region, product type, city)
  s  status           a state or yes/no flag (IsOfficial T/F, order status PAID/DUE, active)
  t  text             free text, names and descriptions you read but rarely group by (Name, Address)
  u  unknown          you cannot tell
  Enter = accept the shown role   n = next without answering   ? = this guide   q = save and stop"""


def db_path(doc: dict) -> Path | None:
    ref = doc.get('db_file')
    if not ref:
        return None
    p = Path(ref)
    return p if p.is_absolute() else L.downloads_dir() / p


def pending(doc: dict, *, all_columns: bool = False) -> list[tuple[str, str]]:
    """Columns still needing a role from a person; columns whose role the dataset already gives
    (its keys) are skipped unless all_columns."""
    done = {(i['table'], i['column']) for i in doc['labels'] if i['kind'] == 'role' and i['by'] in ('person', 'dataset')}
    out = []
    for t, cols in doc['tables'].items():
        for c in cols:
            if all_columns or (t, c) not in done:
                out.append((t, c))
    return out


def _current(doc, t, c):
    best = None
    for i in doc['labels']:
        if i['kind'] == 'role' and i['table'] == t and i['column'] == c:
            if best is None or ('person', 'dataset', 'suggested').index(i['by']) < ('person', 'dataset', 'suggested').index(best['by']):
                best = i
    return best


def _meaning(doc, t, c):
    for i in doc['labels']:
        if i['kind'] == 'meaning' and i['table'] == t and i['column'] == c:
            return i['text']
    return ''


def set_role(doc: dict, table: str, column: str, role: str, who: str, note: str = '') -> None:
    doc['labels'] = [i for i in doc['labels']
                     if not (i['kind'] == 'role' and i['by'] == 'person' and i['table'] == table and i['column'] == column)]
    item = {'kind': 'role', 'table': table, 'column': column, 'role': role, 'by': 'person', 'who': who}
    if note:
        item['note'] = note
    doc['labels'].append(item)


def run(label_id: str, who: str, *, all_columns: bool = False, ask=input, say=print) -> dict:
    if not who.strip():
        raise L.LabelError('give your name with --who, so each label says who made it')
    doc = L.load(label_id)
    todo = pending(doc, all_columns=all_columns)
    dbp = db_path(doc)
    keys = {(t, c) for i in L.truths(doc, 'primary_key') for t in [i['table']] for c in i['columns']}
    links = {(i['child']['table'], i['child']['column']): '%s.%s' % (i['parent']['table'], i['parent']['column'])
             for i in L.truths(doc, 'link')}
    say('%s: %d columns to review. %s' % (label_id, len(todo), 'Values from ' + str(dbp) if dbp and dbp.exists() else 'Database file not found; showing names only.'))
    say(HELP)
    answered = 0
    for n, (t, c) in enumerate(todo, 1):
        cur = _current(doc, t, c)
        say('')
        say('[%d/%d] %s.%s' % (n, len(todo), t, c))
        m = _meaning(doc, t, c)
        if m:
            say('  described as: %s' % m[:200])
        tags = []
        if (t, c) in keys:
            tags.append('part of the primary key')
        if (t, c) in links:
            tags.append('links to ' + links[(t, c)])
        if tags:
            say('  ' + '; '.join(tags))
        if dbp and dbp.exists():
            try:
                s = sample(dbp, t, c)
                say('  %d rows, %d distinct, %d empty; e.g. %s' % (s['rows'], s['distinct'], s['empty'],
                                                                 ', '.join(repr(v)[:30] for v in s['values'])))
            except Exception as e:  # a damaged table should not stop the review
                say('  (could not read values: %s)' % e)
        shown = cur['role'] if cur else 'UNKNOWN'
        say('  %s: %s' % ({'person': 'your earlier answer', 'dataset': 'from the dataset',
                           'suggested': 'suggestion'}.get(cur['by'] if cur else '', 'no suggestion'), shown))
        while True:
            k = ask('  role> ').strip().lower()
            if k == 'q':
                L.save(doc)
                say('Saved. %d answered this time.' % answered)
                return {'answered': answered, 'stopped': True}
            if k == 'n':
                break
            if k == '?':
                say(HELP)
                continue
            if k == '':
                role = shown
            elif k in KEYS:
                role = KEYS[k]
            else:
                say(HELP)
                continue
            set_role(doc, t, c, role, who)
            answered += 1
            L.save(doc)
            break
    _update_status(doc)
    say('Done. %d answered; status %s.' % (answered, doc['status']))
    return {'answered': answered, 'stopped': False, 'status': doc['status']}


# ---------------------------------------------------------------- masters and hierarchies

def _parts_done(doc: dict) -> dict:
    tables = set(doc['tables'])
    mastered = {i['table'] for i in doc['labels'] if i['kind'] in ('master', 'not_master') and i['by'] == 'person'}
    return {'roles': not pending(doc), 'masters': tables <= mastered,
            'hierarchies': bool(doc.get('hierarchies_reviewed'))}


def _update_status(doc: dict) -> None:
    parts = _parts_done(doc)
    doc['status'] = 'reviewed' if all(parts.values()) else 'draft'
    L.save(doc)


def _parents(doc):
    n = {}
    for i in L.truths(doc, 'link'):
        n[i['parent']['table']] = n.get(i['parent']['table'], 0) + 1
    return n


def suggest_master(doc: dict, table: str) -> bool:
    """A table is likely a master list when it has a one-column key and other tables link to it."""
    keys = [i for i in L.truths(doc, 'primary_key') if i['table'] == table]
    return bool(keys and len(keys[0]['columns']) == 1 and _parents(doc).get(table, 0) >= 1)


def hierarchy_candidates(db: Path, table: str, columns: list[str], limit: int = 8) -> list[list[str]]:
    """Pairs (coarse, fine) of category-like columns where each fine value sits under exactly one
    coarse value on every row, for example country > city. Read-only."""
    import sqlite3
    q = lambda x: '"%s"' % x.replace('"', '""')
    con = sqlite3.connect('file:%s?mode=ro' % db.as_posix(), uri=True)
    con.text_factory = lambda b: b.decode('utf-8', errors='replace')
    try:
        rows = con.execute('SELECT COUNT(*) FROM %s' % q(table)).fetchone()[0]
        if rows < 4:
            return []
        cats = []
        for c in columns:
            d = con.execute('SELECT COUNT(DISTINCT %s) FROM %s' % (q(c), q(table))).fetchone()[0]
            if 2 <= d <= max(3, rows * 0.6):
                cats.append((c, d))
        out = []
        for a, da in cats:
            for b, db_ in cats:
                if a == b or da >= db_:
                    continue
                bad = con.execute('SELECT COUNT(*) FROM (SELECT %s FROM %s WHERE %s IS NOT NULL AND %s IS NOT NULL '
                                  'GROUP BY %s HAVING COUNT(DISTINCT %s) > 1)' % (q(b), q(table), q(a), q(b), q(b), q(a))).fetchone()[0]
                if bad == 0:
                    out.append([a, b])
                if len(out) >= limit:
                    return out
        return out
    finally:
        con.close()


def run_masters(label_id: str, who: str, *, redo: bool = False, ask=input, say=print) -> dict:
    if not who.strip():
        raise L.LabelError('give your name with --who, so each label says who made it')
    doc = L.load(label_id)
    done = {i['table'] for i in doc['labels'] if i['kind'] in ('master', 'not_master') and i['by'] == 'person'}
    todo = [t for t in doc['tables'] if redo or t not in done]
    parents = _parents(doc)
    say('%s: %d tables to review.' % (label_id, len(todo)))
    say('  A master table is the one list of some kind of thing, one row per thing: customers, products,\n'
        '  stores, cities. Not a master: tables of events or transactions (orders, payments) and link tables\n'
        '  that pair two other things (country-language, student-course).\n'
        '  y = master   n = not a master   Enter = accept the suggestion   s = skip   q = save and stop')
    answered = 0
    for n, t in enumerate(todo, 1):
        sug = suggest_master(doc, t)
        say('')
        say('[%d/%d] %s: %s' % (n, len(todo), t, ', '.join(doc['tables'][t][:12]) + (' ...' if len(doc['tables'][t]) > 12 else '')))
        say('  %d other tables link to it; suggestion: %s' % (parents.get(t, 0), 'master' if sug else 'not a master'))
        while True:
            k = ask('  master> ').strip()
            if k.lower() == 'q':
                L.save(doc)
                say('Saved. %d answered this time.' % answered)
                return {'answered': answered, 'stopped': True}
            if k.lower() == 's':
                break
            if k == '':
                yes = sug
            elif k.lower() in ('y', 'n'):
                yes = k.lower() == 'y'
            else:
                say('  y, n, Enter, s or q')
                continue
            item = {'kind': 'master' if yes else 'not_master', 'table': t, 'by': 'person', 'who': who}
            if yes:
                ent = ask('  what is each row? one word such as customer, product, city (Enter for %s)> ' % t).strip()
                item['entity'] = ent or t
            doc['labels'] = [i for i in doc['labels'] if not (i['kind'] in ('master', 'not_master') and i['table'] == t and i['by'] == 'person')]
            doc['labels'].append(item)
            answered += 1
            L.save(doc)
            break
    _update_status(doc)
    say('Done. %d answered; status %s.' % (answered, doc['status']))
    return {'answered': answered, 'stopped': False, 'status': doc['status']}


def run_hierarchies(label_id: str, who: str, *, redo: bool = False, ask=input, say=print) -> dict:
    if not who.strip():
        raise L.LabelError('give your name with --who, so each label says who made it')
    doc = L.load(label_id)
    dbp = db_path(doc)
    if not dbp or not dbp.exists():
        raise L.LabelError('database file not found, so hierarchies cannot be checked: %s' % dbp)
    if redo:
        doc['labels'] = [i for i in doc['labels'] if not (i['kind'] in ('hierarchy', 'not_hierarchy') and i['by'] == 'person')]
    decided = {(i['table'], tuple(i['levels'])) for i in doc['labels']
               if i['kind'] in ('hierarchy', 'not_hierarchy') and i['by'] == 'person'}
    cands = []
    try:  # every pair Binggio's own detector proposes, so each gets a person's answer
        from .harness import binggio_hierarchy_pairs
        theirs = binggio_hierarchy_pairs(doc)
    except Exception as e:
        say('  (could not get Binggio\'s own proposals: %s)' % e)
        theirs = []
    for t, pair in theirs:
        if (t, tuple(pair)) not in decided and (t, pair) not in cands:
            cands.append((t, pair))
    for t, cols in doc['tables'].items():
        # Levels are categories: leave out keys, identifiers, measures and dates.
        cats = [c for c in cols if (_current(doc, t, c) or {}).get('role') in (None, 'CLASSIFICATION', 'TEXT', 'STATUS', 'UNKNOWN')]
        for pair in hierarchy_candidates(dbp, t, cats):
            if (t, tuple(pair)) not in decided and (t, pair) not in cands:
                cands.append((t, pair))
    say('%s: %d possible hierarchies, each holding on every row. Is each a real business hierarchy '
        '(you would drill from the first level into the second)?' % (label_id, len(cands)))
    say('  y = yes   n = no (it only happens to hold here)   s = skip   q = save and stop')
    answered = 0
    for n, (t, pair) in enumerate(cands, 1):
        say('')
        say('[%d/%d] %s: %s > %s' % (n, len(cands), t, pair[0], pair[1]))
        try:
            s1, s2 = sample(dbp, t, pair[0], 4), sample(dbp, t, pair[1], 4)
            say('  %s: %d values, e.g. %s' % (pair[0], s1['distinct'], ', '.join(repr(v)[:24] for v in s1['values'])))
            say('  %s: %d values, e.g. %s' % (pair[1], s2['distinct'], ', '.join(repr(v)[:24] for v in s2['values'])))
        except Exception as e:
            say('  (could not read values: %s)' % e)
        while True:
            k = ask('  hierarchy> ').strip().lower()
            if k == 'q':
                L.save(doc)
                say('Saved. %d answered this time.' % answered)
                return {'answered': answered, 'stopped': True}
            if k == 's':
                break
            if k in ('y', 'n'):
                doc['labels'].append({'kind': 'hierarchy' if k == 'y' else 'not_hierarchy', 'table': t,
                                      'levels': pair, 'by': 'person', 'who': who})
                answered += 1
                L.save(doc)
                break
            say('  y, n, s or q')
    doc['hierarchies_reviewed'] = True
    _update_status(doc)
    say('Done. %d answered; status %s.' % (answered, doc['status']))
    return {'answered': answered, 'stopped': False, 'status': doc['status']}
