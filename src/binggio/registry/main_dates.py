# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""The main date of a table (0.3.0).

"How many orders in 1997?" names no date, and Orders has three (OrderDate, RequiredDate, ShippedDate).
Binggio does not guess which one: it asks. A person can say which date a table's rows are dated by when
a question does not say (the date an order was placed, a trip was taken). That answer is a registry
approval like any other: made by a named person, versioned, audited, revocable, and bound to the
column it names. It is used only when the question names no date of its own (a date column, or a
word for one such as "shipped"), and every answer that used it says so.
"""
from __future__ import annotations
from binggio.registry import store

MAIN_DATE = 'main_date'


def validate(project, item):
    if not isinstance(item, dict): raise store.ReviewValidation('Main date must be an object')
    cid = store._require_text(item.get('connection_id'), 'Connection', 100)
    table = store._require_text(item.get('table'), 'Table', 120)
    col = store._require_text(item.get('column'), 'Column', 120)
    store._column(project, cid, table, col)
    roles = {(r['approved'] or {}).get('column'): (r['approved'] or {}).get('role') for r in store._rows(project, 'column_role')
             if r['effective_status'] == 'approved' and (r['approved'] or {}).get('connection_id') == cid
             and (r['approved'] or {}).get('table') == table}
    if col not in roles:
        raise store.ReviewConflict('%s.%s is not approved yet; approve the column first' % (table, col))
    if str(roles[col]).upper() != 'DATE':
        raise store.ReviewValidation('%s.%s is approved as %s, not as a date' % (table, col, roles[col]))
    return {'kind': MAIN_DATE, 'name': table, 'connection_id': cid, 'table': table, 'column': col,
            'sources': [{'connection_id': cid, 'table': table, 'column': col}], 'scope': 'local_demo_semantic_metadata'}


def _aid(cid, table):
    return 'main_date:' + store._sha([cid, table])[:24]


def approve(project, item, *, actor, note):
    """Record and approve a table's main date, in one step, by the person who said so."""
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    proposed = validate(project, item)
    aid = _aid(proposed['connection_id'], proposed['table'])

    def op(db):
        current = store._get(db, aid)
        if current and current['status'] == 'approved':
            raise store.ReviewConflict('%s already has an approved main date; revoke it first' % proposed['table'])
        rev = current['revision'] if current else 0
        store._save(db, artifact_id=aid, kind=MAIN_DATE, subject=proposed['table'], action='draft' if not current else 'revise',
                    actor=actor, note=note, expected_revision=rev, proposed=proposed, approved=None, signature=None)
        return store._public(store._save(db, artifact_id=aid, kind=MAIN_DATE, subject=proposed['table'], action='approve',
                                         actor=actor, note=note, expected_revision=rev + 1, proposed=proposed, approved=proposed,
                                         signature=store._definition_signature(project, proposed)))
    return store._transact(project, op)


def revoke(project, connection_id, table, *, actor, note):
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    aid = _aid(connection_id, table)

    def op(db):
        current = store._get(db, aid)
        if current is None or current['status'] != 'approved':
            raise store.ReviewConflict('%s has no approved main date' % table)
        return store._public(store._save(db, artifact_id=aid, kind=MAIN_DATE, subject=current['subject_key'], action='revoke',
                                         actor=actor, note=note, expected_revision=current['revision'],
                                         proposed=current['proposed'], approved=None, signature=None))
    return store._transact(project, op)


def list_main_dates(project):
    return store._rows(project, MAIN_DATE)
