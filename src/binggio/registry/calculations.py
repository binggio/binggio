# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""Calculations a person approves (0.3.0).

"What is our total revenue?" has no revenue column: revenue is worked out from others
(UnitPrice * Quantity * (1 - Discount)). Binggio never makes up a formula. A person writes it once,
with a name and the words people use for it, and approves it. From then on the calculation is used
like an approved number column of its table: totals, averages, rankings, conditions.

The formula may use only approved number columns of one table, numbers, + - * / and brackets. It is a
registry approval like any other: made by a named person, versioned, audited, revocable, and bound to
the columns it reads; if one of them changes or its own approval is revoked, the calculation stops
being used.
"""
from __future__ import annotations
import re
from binggio.registry import store, words as taught

CALC = 'calculation'
TOKEN = re.compile(r'\s*(?:(\[[^\]]{1,120}\])|([A-Za-z_][A-Za-z0-9_]{0,119})|(\d+(?:\.\d+)?)|([-+*/()]))')


def tokens(expression):
    """[(kind, text)] with kind col / num / op; raises on anything else."""
    out, pos, text = [], 0, str(expression or '')
    while pos < len(text):
        if text[pos:].strip() == '':
            break
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise store.ReviewValidation('The formula can use column names, numbers, + - * / and brackets only (at "%s")'
                                         % text[pos:pos + 12].strip())
        bracket, name, num, op = m.groups()
        if bracket: out.append(('col', bracket[1:-1].strip()))
        elif name: out.append(('col', name))
        elif num: out.append(('num', num))
        else: out.append(('op', op))
        pos = m.end()
    if not out:
        raise store.ReviewValidation('Write the formula, for example UnitPrice * Quantity')
    depth, prev = 0, 'op'
    for kind, t in out:
        if t == '(':
            depth += 1
        elif t == ')':
            depth -= 1
            if depth < 0: raise store.ReviewValidation('A closing bracket has no opening one')
        value = kind in ('col', 'num') or t == ')'
        if value and prev == 'value' and t != ')':
            raise store.ReviewValidation('Two values follow each other without + - * / between them')
        prev = 'value' if value else ('op' if t != '(' else 'op')
    if depth != 0: raise store.ReviewValidation('The brackets do not match')
    if not any(k == 'col' for k, _ in out): raise store.ReviewValidation('The formula must use at least one column')
    return out


def validate(project, item):
    if not isinstance(item, dict): raise store.ReviewValidation('Calculation must be an object')
    cid = store._require_text(item.get('connection_id'), 'Connection', 100)
    table = store._require_text(item.get('table'), 'Table', 120)
    name = taught.normalize(item.get('name'))
    expression = store._require_text(item.get('expression'), 'Formula', 400)
    toks = tokens(expression)
    roles = {(r['approved'] or {}).get('column'): (r['approved'] or {}).get('role') for r in store._rows(project, 'column_role')
             if r['effective_status'] == 'approved' and (r['approved'] or {}).get('connection_id') == cid
             and (r['approved'] or {}).get('table') == table}
    cols = []
    for kind, t in toks:
        if kind != 'col': continue
        store._column(project, cid, table, t)
        if t not in roles:
            raise store.ReviewConflict('%s.%s is not approved yet; approve the column first' % (table, t))
        if str(roles[t]).upper() != 'MEASURE':
            raise store.ReviewValidation('%s.%s is approved as %s; a formula uses number columns only' % (table, t, roles[t]))
        if t not in cols: cols.append(t)
    extra = []
    for w in item.get('words') or []:
        w = taught.normalize(w)
        if w != name and w not in extra: extra.append(w)
    return {'kind': CALC, 'name': name, 'connection_id': cid, 'table': table, 'expression': expression.strip(),
            'tokens': toks, 'words': extra, 'unit': store._require_text(item.get('unit') or '', 'Unit', 40, 0),
            'sources': [{'connection_id': cid, 'table': table, 'column': c} for c in cols],
            'scope': 'local_demo_semantic_metadata'}


def _aid(cid, table, name):
    return 'calculation:' + store._sha([cid, table, name])[:24]


def approve(project, item, *, actor, note):
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    proposed = validate(project, item)
    aid = _aid(proposed['connection_id'], proposed['table'], proposed['name'])

    def op(db):
        current = store._get(db, aid)
        if current and current['status'] == 'approved':
            raise store.ReviewConflict('"%s" is already approved for %s; revoke it first' % (proposed['name'], proposed['table']))
        rev = current['revision'] if current else 0
        store._save(db, artifact_id=aid, kind=CALC, subject=proposed['name'], action='draft' if not current else 'revise',
                    actor=actor, note=note, expected_revision=rev, proposed=proposed, approved=None, signature=None)
        return store._public(store._save(db, artifact_id=aid, kind=CALC, subject=proposed['name'], action='approve', actor=actor,
                                         note=note, expected_revision=rev + 1, proposed=proposed, approved=proposed,
                                         signature=store._definition_signature(project, proposed)))
    return store._transact(project, op)


def revoke(project, connection_id, table, name, *, actor, note):
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    aid = _aid(connection_id, table, taught.normalize(name))

    def op(db):
        current = store._get(db, aid)
        if current is None or current['status'] != 'approved':
            raise store.ReviewConflict('"%s" has no approved calculation' % name)
        return store._public(store._save(db, artifact_id=aid, kind=CALC, subject=current['subject_key'], action='revoke',
                                         actor=actor, note=note, expected_revision=current['revision'],
                                         proposed=current['proposed'], approved=None, signature=None))
    return store._transact(project, op)


def list_calculations(project):
    return store._rows(project, CALC)
