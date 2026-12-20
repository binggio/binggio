# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""What a table's rows are called (0.3.0).

An answer that lists suppliers should show their names, not SupplierID 4 and 6. Binggio finds the
name column by itself when there is one plain choice (ProductName, CategoryName). When a table has
several (Suppliers: CompanyName and ContactName; Employees: FirstName and LastName), it does not
guess: it shows the key, and a person can say which column (or two columns, such as first and last
name) a row is called by. That answer is a registry approval like any other: made by a named person,
versioned, audited, revocable, and bound to the columns it names. If one of them changes or its own
approval is revoked, the row name stops being used.
"""
from __future__ import annotations
from binggio.registry import store

ROW_NAME = 'row_name'
MAX_COLUMNS = 2
NOT_NAMES = {'PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY', 'FOREIGN_KEY_CANDIDATE', 'MEASURE', 'DATE'}


def _approved_roles(project, cid, table):
    return {(r['approved'] or {}).get('column'): (r['approved'] or {}).get('role') for r in store._rows(project, 'column_role')
            if r['effective_status'] == 'approved' and (r['approved'] or {}).get('connection_id') == cid
            and (r['approved'] or {}).get('table') == table}


def validate(project, item):
    if not isinstance(item, dict): raise store.ReviewValidation('Row name must be an object')
    cid = store._require_text(item.get('connection_id'), 'Connection', 100)
    table = store._require_text(item.get('table'), 'Table', 120)
    cols = item.get('columns')
    if isinstance(cols, str): cols = [cols]
    if not isinstance(cols, list) or not 1 <= len(cols) <= MAX_COLUMNS or len(set(cols)) != len(cols):
        raise store.ReviewValidation('Choose one column, or two (such as first and last name)')
    cols = [store._require_text(c, 'Column', 120) for c in cols]
    roles = _approved_roles(project, cid, table)
    for c in cols:
        store._column(project, cid, table, c)
        if c not in roles:
            raise store.ReviewConflict('%s.%s is not approved yet; approve the column first' % (table, c))
        if str(roles[c]).upper() in NOT_NAMES:
            raise store.ReviewValidation('%s.%s is approved as %s, so it cannot be what a row is called' % (table, c, roles[c]))
    return {'kind': ROW_NAME, 'name': table, 'connection_id': cid, 'table': table, 'columns': cols,
            'sources': [{'connection_id': cid, 'table': table, 'column': c} for c in cols],
            'scope': 'local_demo_semantic_metadata'}


def _aid(cid, table):
    return 'row_name:' + store._sha([cid, table])[:24]


def approve(project, item, *, actor, note):
    """Record and approve what a table's rows are called, in one step, by the person who said so."""
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    proposed = validate(project, item)
    aid = _aid(proposed['connection_id'], proposed['table'])

    def op(db):
        current = store._get(db, aid)
        if current and current['status'] == 'approved':
            raise store.ReviewConflict('%s already has an approved row name; revoke it first' % proposed['table'])
        rev = current['revision'] if current else 0
        store._save(db, artifact_id=aid, kind=ROW_NAME, subject=proposed['table'], action='draft' if not current else 'revise',
                    actor=actor, note=note, expected_revision=rev, proposed=proposed, approved=None, signature=None)
        return store._public(store._save(db, artifact_id=aid, kind=ROW_NAME, subject=proposed['table'], action='approve',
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
            raise store.ReviewConflict('%s has no approved row name' % table)
        return store._public(store._save(db, artifact_id=aid, kind=ROW_NAME, subject=current['subject_key'], action='revoke',
                                         actor=actor, note=note, expected_revision=current['revision'],
                                         proposed=current['proposed'], approved=None, signature=None))
    return store._transact(project, op)


def list_row_names(project):
    return store._rows(project, ROW_NAME)
