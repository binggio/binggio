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
HELP = ('  p primary key   f foreign key   i identifier   m measure   d date\n'
        '  c classification   s status   t text   u unknown\n'
        '  Enter = accept the shown role   n = next without answering   q = save and stop')


def db_path(doc: dict) -> Path | None:
    ref = doc.get('db_file')
    if not ref:
        return None
    p = Path(ref)
    return p if p.is_absolute() else L.downloads_dir() / p


def pending(doc: dict, *, all_columns: bool = False) -> list[tuple[str, str]]:
    """Columns still needing a person's role (all of them with all_columns)."""
    done = {(i['table'], i['column']) for i in doc['labels'] if i['kind'] == 'role' and i['by'] == 'person'}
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
    if not pending(doc):
        doc['status'] = 'reviewed'
        L.save(doc)
    say('Done. %d answered; status %s.' % (answered, doc['status']))
    return {'answered': answered, 'stopped': False, 'status': doc['status']}
