"""Bench labels: the right answers for one public database, in one JSON file.

A label file says what a careful person knows to be true about a database: its keys,
the links between its tables, what each column is, its master tables and hierarchies.
The harness (task 0.4) scores Binggio's rules against these files.

Every label item says who it comes from, in "by":
  dataset    the public dataset's own annotators (for example Spider's primary and foreign keys)
  person     a reviewer on the Binggio team, with their name in "who"
  suggested  a guess made while importing, to speed up review; never scored as truth

File layout (format "binggio-bench-labels/1"):
{
  "format": "binggio-bench-labels/1",
  "id": "spider/world_1",
  "source": "spider", "database": "world_1",
  "license": "CC BY-SA 4.0", "attribution": "...",
  "db_file": "spider_data/database/world_1/world_1.sqlite",   relative to the downloads folder
  "status": "draft" | "reviewed",
  "tables": {"city": ["ID", "Name", "CountryCode", ...], ...},
  "labels": [ items, see KINDS ]
}
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FORMAT = 'binggio-bench-labels/1'
BY = ('dataset', 'person', 'suggested')
STATUSES = ('draft', 'reviewed')
# The library's own role names (binggio/registry/store.py ROLES), so scores compare like with like.
ROLES = ('PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY_CANDIDATE', 'IDENTIFIER', 'MEASURE', 'DATE',
         'CLASSIFICATION', 'STATUS', 'TEXT', 'UNKNOWN')
CARDINALITIES = ('one_to_one', 'one_to_many', 'many_to_one', 'many_to_many', 'unknown')
# kind -> required fields (besides "kind" and "by")
KINDS = {
    'primary_key': ('table', 'columns'),
    'link': ('child', 'parent', 'cardinality'),
    'not_link': ('child', 'parent'),
    'role': ('table', 'column', 'role'),
    'meaning': ('table', 'column', 'text'),
    'master': ('table', 'entity'),
    'not_master': ('table',),
    'hierarchy': ('table', 'levels'),
    'not_hierarchy': ('table', 'levels'),
}


class LabelError(ValueError):
    pass


def home() -> Path:
    """Where downloads and labels live; outside the repository, because the data is large."""
    return Path(os.environ.get('BINGGIO_BENCH_HOME') or Path.home() / '.binggio-bench')


def labels_dir() -> Path:
    return home() / 'labels'


def downloads_dir() -> Path:
    return home() / 'downloads'


def path_for(label_id: str) -> Path:
    source, _, database = label_id.partition('/')
    if not source or not database or '/' in database or '..' in label_id:
        raise LabelError('a label id is source/database, for example spider/world_1')
    return labels_dir() / source / (database + '.json')


def _ref_ok(ref, tables):
    return (isinstance(ref, dict) and ref.get('table') in tables
            and ref.get('column') in tables[ref['table']])


def validate(doc: dict) -> list[str]:
    """Every problem with a label file, as plain sentences; an empty list means it is valid."""
    errs = []
    if doc.get('format') != FORMAT:
        errs.append('format must be %s' % FORMAT)
    for key in ('id', 'source', 'database', 'license', 'tables', 'labels'):
        if key not in doc:
            errs.append('missing %s' % key)
    if errs:
        return errs
    if doc['id'] != '%s/%s' % (doc['source'], doc['database']):
        errs.append('id must be source/database')
    if doc.get('status', 'draft') not in STATUSES:
        errs.append('status must be one of %s' % ', '.join(STATUSES))
    tables = doc['tables']
    if not isinstance(tables, dict) or not all(isinstance(v, list) for v in tables.values()):
        return errs + ['tables must map each table to its list of columns']
    for n, item in enumerate(doc['labels'], 1):
        where = 'label %d' % n
        kind = item.get('kind')
        if kind not in KINDS:
            errs.append('%s: unknown kind %r' % (where, kind))
            continue
        if item.get('by') not in BY:
            errs.append('%s: by must be one of %s' % (where, ', '.join(BY)))
        if item.get('by') == 'person' and not item.get('who'):
            errs.append('%s: a person label needs "who"' % where)
        missing = [f for f in KINDS[kind] if f not in item]
        if missing:
            errs.append('%s: %s needs %s' % (where, kind, ', '.join(missing)))
            continue
        if kind in ('link', 'not_link'):
            for end in ('child', 'parent'):
                if not _ref_ok(item[end], tables):
                    errs.append('%s: %s %r is not a known table and column' % (where, end, item[end]))
            if kind == 'link' and item['cardinality'] not in CARDINALITIES:
                errs.append('%s: cardinality must be one of %s' % (where, ', '.join(CARDINALITIES)))
            continue
        table = item['table']
        if table not in tables:
            errs.append('%s: unknown table %r' % (where, table))
            continue
        cols = item.get('columns') or item.get('levels') or [item.get('column')]
        if kind in ('role', 'meaning'):
            cols = [item['column']]
        if kind in ('master', 'not_master'):
            cols = []
        for c in cols:
            if c not in tables[table]:
                errs.append('%s: unknown column %s.%s' % (where, table, c))
        if kind in ('hierarchy', 'not_hierarchy') and len(item['levels']) < 2:
            errs.append('%s: a hierarchy needs at least two levels, coarsest first' % where)
        if kind == 'role' and item['role'] not in ROLES:
            errs.append('%s: role must be one of %s' % (where, ', '.join(ROLES)))
    return errs


def load(label_id: str) -> dict:
    p = path_for(label_id)
    if not p.exists():
        raise LabelError('no labels for %s (run import first)' % label_id)
    return json.loads(p.read_text(encoding='utf-8'))


def save(doc: dict) -> Path:
    errs = validate(doc)
    if errs:
        raise LabelError('not saved: ' + '; '.join(errs[:5]))
    p = path_for(doc['id'])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(p)
    return p


def all_ids() -> list[str]:
    d = labels_dir()
    if not d.exists():
        return []
    return sorted('%s/%s' % (f.parent.name, f.stem) for f in d.glob('*/*.json'))


def merge_refresh(old: dict | None, new: dict) -> dict:
    """A fresh import replaces dataset and suggested labels but keeps every person's label."""
    if not old:
        return new
    probe = dict(new, labels=[])
    kept = [i for i in old.get('labels', []) if i.get('by') == 'person'
            and not validate(dict(probe, labels=[i]))]  # still points at a real table and column
    new['labels'] = [i for i in new['labels'] if i.get('by') != 'person'] + kept
    new['status'] = old.get('status', 'draft')
    if old.get('hierarchies_reviewed'):
        new['hierarchies_reviewed'] = True
    return new


def only_who(doc: dict, who: str) -> dict:
    """A copy of doc keeping only the person labels made by `who`; other people's labels are dropped,
    dataset and suggested labels stay. Lets a score be reported on one person's own labels."""
    out = dict(doc)
    out['labels'] = [i for i in doc['labels'] if i.get('by') != 'person' or i.get('who') == who]
    return out


def truths(doc: dict, kind: str) -> list[dict]:
    """Labels that count as the right answer: from the dataset or a person, never suggested.
    A person's label wins over the dataset's for the same column."""
    items = [i for i in doc['labels'] if i['kind'] == kind and i['by'] in ('dataset', 'person')]
    if kind in ('role', 'meaning'):
        best = {}
        for i in items:
            k = (i['table'], i['column'])
            if k not in best or i['by'] == 'person':
                best[k] = i
        items = list(best.values())
    return items


def counts(doc: dict) -> dict:
    cols = sum(len(v) for v in doc['tables'].values())
    roles = {(i['table'], i['column']) for i in truths(doc, 'role')}
    return {
        'tables': len(doc['tables']), 'columns': cols,
        'primary_keys': len(truths(doc, 'primary_key')), 'links': len(truths(doc, 'link')),
        'meanings': len(truths(doc, 'meaning')), 'roles_labelled': len(roles),
        'masters': len(truths(doc, 'master')), 'hierarchies': len(truths(doc, 'hierarchy')),
        'status': doc.get('status', 'draft'),
    }
