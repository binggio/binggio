# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""Words a person has taught Binggio (0.3.0).

When a question uses a word the approved names do not contain ("flights arriving at APG", where
the column is DestAirport), Binggio does not guess. It asks, and the person can say what the word
means: one approved column, or one approved table. That answer is a registry approval like any
other: made by a named person, versioned, audited, revocable, and bound to the column it names.
If that column changes or its approval is revoked, the word stops being used.

A taught word only names a column or table. It never carries a condition (that is a business
term) and it cannot be one of the words that shape how a question is read ("not", "per", "last").
"""
from __future__ import annotations
import re
from binggio.registry import store

WORD = 'word'
MAX_WORDS = 3


def _protected():
    from binggio.engine import planner
    return (set(planner.STOP) | set(planner.SHAPE_WORDS) | set(planner.NUMBER_WORDS) | set(planner.NEVER_RESPELL)
            | set(planner.MUST_APPLY) | {'and', 'or', 'not', 'no', 'never', 'per', 'by', 'each', 'every'})


def normalize(word):
    w = re.sub(r'\s+', ' ', str(word or '').strip().lower())
    if not re.fullmatch(r"[a-z][a-z'-]*(?: [a-z][a-z'-]*){0,%d}" % (MAX_WORDS - 1), w) or len(w) > 40:
        raise store.ReviewValidation('A word to teach is 1-%d plain words (letters only), for example "arriving"' % MAX_WORDS)
    if w in _protected():
        raise store.ReviewValidation('"%s" already has a fixed meaning in how questions are read, so it cannot be taught' % w)
    return w


def validate(project, item):
    if not isinstance(item, dict): raise store.ReviewValidation('Word must be an object')
    word = normalize(item.get('word'))
    t = item.get('target')
    if not isinstance(t, dict): raise store.ReviewValidation('Say which column or table the word means')
    cid = store._require_text(t.get('connection_id'), 'Connection', 100)
    table = store._require_text(t.get('table'), 'Table', 120)
    target = {'connection_id': cid, 'table': table}
    if t.get('column'):
        target['column'] = store._require_text(t.get('column'), 'Column', 120)
        store._column(project, cid, table, target['column'])
        sources = [dict(target)]
    else:
        store._profile(project, cid, table)
        sources = []
    return {'kind': WORD, 'name': word, 'word': word, 'target': target, 'sources': sources,
            'example': store._require_text(item.get('example') or word, 'Example question', 300),
            'scope': 'local_demo_semantic_metadata'}


def _approved_with(db, project, word, exclude=''):
    rows = db.execute('SELECT * FROM artifacts WHERE kind=? AND status=? AND id<>?', (WORD, 'approved', exclude)).fetchall()
    return [store._get_row(r) for r in rows if store._get_row(r)['approved']['word'] == word
            and store._status(project, store._get_row(r)) == 'approved']


def teach(project, item, *, actor, note):
    """Record and approve what a word means, in one step, by the person who said so.

    The column it names must already be approved: a word cannot make an unapproved column usable."""
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    proposed = validate(project, item)
    t = proposed['target']
    if 'column' in t:
        approved = {(r['approved'] or {}).get('column') for r in store._rows(project, 'column_role')
                    if r['effective_status'] == 'approved' and (r['approved'] or {}).get('connection_id') == t['connection_id']
                    and (r['approved'] or {}).get('table') == t['table']}
        if t['column'] not in approved:
            raise store.ReviewConflict('%s.%s is not approved yet; approve the column first' % (t['table'], t['column']))
    aid = 'word:' + store._sha([proposed['word']])[:24]

    def op(db):
        if _approved_with(db, project, proposed['word'], aid):
            raise store.ReviewConflict('"%s" already has an approved meaning; revoke it first' % proposed['word'])
        current = store._get(db, aid)
        rev = current['revision'] if current else 0
        if current and current['status'] == 'approved':
            raise store.ReviewConflict('"%s" already has an approved meaning; revoke it first' % proposed['word'])
        store._save(db, artifact_id=aid, kind=WORD, subject=proposed['word'], action='draft' if not current else 'revise',
                    actor=actor, note=note, expected_revision=rev, proposed=proposed, approved=None, signature=None)
        return store._public(store._save(db, artifact_id=aid, kind=WORD, subject=proposed['word'], action='approve', actor=actor,
                                         note=note, expected_revision=rev + 1, proposed=proposed, approved=proposed,
                                         signature=store._definition_signature(project, proposed)))
    return store._transact(project, op)


def revoke(project, word, *, actor, note):
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    aid = 'word:' + store._sha([normalize(word)])[:24]

    def op(db):
        current = store._get(db, aid)
        if current is None or current['status'] != 'approved':
            raise store.ReviewConflict('"%s" has no approved meaning' % word)
        return store._public(store._save(db, artifact_id=aid, kind=WORD, subject=current['subject_key'], action='revoke',
                                         actor=actor, note=note, expected_revision=current['revision'],
                                         proposed=current['proposed'], approved=None, signature=None))
    return store._transact(project, op)


def list_words(project):
    return store._rows(project, WORD)
