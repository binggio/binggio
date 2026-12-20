# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""A team's own glossary, loaded from a file (0.3.0).

A glossary is a CSV with a header row `word,means` (and an optional `note` column). Each row says
what a word in the team's questions means, in one of three ways:

    borrower,customer                 another word for a word in the names (a synonym)
    punters,customer_master           an approved table
    arriving,flights.DestAirport      an approved column

Several synonyms can be given in one row, separated by `;` (`client,customer;account holder`).
Binggio first shows what it read and which rows it cannot use, and why. A named person then
approves the whole glossary in one step. It is a registry approval like any other: versioned,
audited and revocable. A row whose table or column is not approved simply does not apply until
it is. Words taught one at a time win over a glossary, and a glossary wins over the built-in words.
"""
from __future__ import annotations
import csv
import io
import json
from binggio.registry import store, words as taught

KIND = 'glossary'
MAX_ROWS = 5000


def _read(text):
    text = (text or '').lstrip('\ufeff')
    if text.strip().startswith('['):
        rows = json.loads(text)
        return [{'word': str(r.get('word', '')), 'means': str(r.get('means', '')), 'note': str(r.get('note', '') or '')} for r in rows]
    reader = csv.reader(io.StringIO(text))
    out, header = [], None
    for row in reader:
        if not row or not any(c.strip() for c in row) or row[0].strip().startswith('#'):
            continue
        cells = [c.strip() for c in row]
        if header is None and cells[0].lower() in ('word', 'term') and len(cells) > 1 and cells[1].lower() in ('means', 'meaning', 'definition'):
            header = cells
            continue
        out.append({'word': cells[0], 'means': cells[1] if len(cells) > 1 else '', 'note': cells[2] if len(cells) > 2 else ''})
        if len(out) > MAX_ROWS:
            raise store.ReviewValidation('A glossary holds at most %d rows' % MAX_ROWS)
    return out


def _approved_names(project):
    """Approved tables and columns, by lower-case name: {'tables': {name: [(cid, table)]}, 'columns': {t.c: [(cid,t,c)]}}."""
    tables, columns = {}, {}
    for r in store._rows(project, 'column_role'):
        if r['effective_status'] != 'approved':
            continue
        a = r['approved'] or {}
        cid, t, c = a.get('connection_id'), a.get('table'), a.get('column')
        tables.setdefault(t.lower(), set()).add((cid, t))
        columns.setdefault('%s.%s' % (t.lower(), c.lower()), set()).add((cid, t, c))
    return tables, columns


def read(project, text):
    """What Binggio reads from a glossary file, before anything is saved: rows it can use, and rows it
    cannot, each with the reason."""
    rows = _read(text)
    tables, columns = _approved_names(project)
    accepted, rejected, seen = [], [], {}
    for n, r in enumerate(rows, 1):
        raw_word, means = r['word'], r['means'].strip()
        try:
            word = taught.normalize(raw_word)
        except store.ReviewValidation as e:
            rejected.append({'row': n, 'word': raw_word, 'means': means, 'why': str(e)}); continue
        if not means:
            rejected.append({'row': n, 'word': word, 'means': means, 'why': 'nothing after the word: say what it means'}); continue
        entry = {'row': n, 'word': word, 'note': r.get('note') or ''}
        if '.' in means and ';' not in means:
            hit = columns.get(means.lower())
            if not hit:
                rejected.append({'row': n, 'word': word, 'means': means, 'why': 'no approved column %s' % means}); continue
            if len(hit) > 1:
                rejected.append({'row': n, 'word': word, 'means': means, 'why': '%s is in several sources' % means}); continue
            cid, t, c = sorted(hit)[0]
            entry.update(kind='column', means='%s.%s' % (t, c), target={'connection_id': cid, 'table': t, 'column': c})
        elif means.lower() in tables and ';' not in means:
            hit = tables[means.lower()]
            if len(hit) > 1:
                rejected.append({'row': n, 'word': word, 'means': means, 'why': 'table %s is in several sources' % means}); continue
            cid, t = sorted(hit)[0]
            entry.update(kind='table', means=t, target={'connection_id': cid, 'table': t})
        else:
            syn = []
            for s in means.split(';'):
                try:
                    syn.append(taught.normalize(s))
                except store.ReviewValidation as e:
                    rejected.append({'row': n, 'word': word, 'means': s, 'why': str(e)}); syn = None; break
            if syn is None:
                continue
            syn = [s for s in syn if s != word]
            if not syn:
                rejected.append({'row': n, 'word': word, 'means': means, 'why': 'a word cannot only mean itself'}); continue
            entry.update(kind='synonym', means='; '.join(syn), synonyms=syn)
        key = entry['means'].lower()
        if word in seen and seen[word] != key:
            rejected.append({'row': n, 'word': word, 'means': entry['means'],
                             'why': '"%s" already means %s in row %d' % (word, seen[word], next(a['row'] for a in accepted if a['word'] == word))}); continue
        if word in seen:
            continue
        seen[word] = key
        accepted.append(entry)
    return {'accepted': accepted, 'rejected': rejected, 'rows': len(rows)}


def _approved_glossaries(db, project, exclude=''):
    rows = db.execute('SELECT * FROM artifacts WHERE kind=? AND status=? AND id<>?', (KIND, 'approved', exclude)).fetchall()
    return [store._get_row(r) for r in rows]


def approve(project, name, text, *, actor, note):
    """Save and approve a glossary in one step, by the person who read the preview."""
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    name = store._require_text(name, 'Glossary name', 80)
    result = read(project, text)
    if not result['accepted']:
        raise store.ReviewValidation('Nothing in this file can be used: %s' % '; '.join(r['why'] for r in result['rejected'][:3]))
    entries = [{k: v for k, v in e.items() if k != 'row'} for e in result['accepted']]
    proposed = {'kind': KIND, 'name': name, 'entries': entries, 'rejected': len(result['rejected']), 'sources': [],
                'scope': 'local_demo_semantic_metadata'}
    aid = 'glossary:' + store._sha([name.lower()])[:24]

    def op(db):
        mine = {e['word']: e['means'] for e in entries}
        for other in _approved_glossaries(db, project, aid):
            for e in other['approved']['entries']:
                if e['word'] in mine and mine[e['word']].lower() != e['means'].lower():
                    raise store.ReviewConflict('"%s" means %s in the approved glossary "%s"; change one of them first'
                                               % (e['word'], e['means'], other['approved']['name']))
        current = store._get(db, aid)
        rev = current['revision'] if current else 0
        store._save(db, artifact_id=aid, kind=KIND, subject=name, action='draft' if not current else 'revise', actor=actor,
                    note=note, expected_revision=rev, proposed=proposed, approved=None, signature=None)
        return store._public(store._save(db, artifact_id=aid, kind=KIND, subject=name, action='approve', actor=actor, note=note,
                                         expected_revision=rev + 1, proposed=proposed, approved=proposed,
                                         signature=store._definition_signature(project, proposed)))
    return store._transact(project, op)


def revoke(project, name, *, actor, note):
    actor = store._require_text(actor, 'Your name', 80)
    note = store._require_text(note, 'Why', 600)
    aid = 'glossary:' + store._sha([str(name).lower()])[:24]

    def op(db):
        current = store._get(db, aid)
        if current is None or current['status'] != 'approved':
            raise store.ReviewConflict('No approved glossary called "%s"' % name)
        return store._public(store._save(db, artifact_id=aid, kind=KIND, subject=current['subject_key'], action='revoke', actor=actor,
                                         note=note, expected_revision=current['revision'], proposed=current['proposed'],
                                         approved=None, signature=None))
    return store._transact(project, op)


def list_glossaries(project):
    return store._rows(project, KIND)
