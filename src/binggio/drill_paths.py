# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""Drill paths: the levels a chart drills through (district > store, level1 > level2 > level3).

Binggio proposes paths from what it found (hierarchy columns, and pairs of approved columns where
every value of the lower level has exactly one value of the higher level on all rows, within each
period for an approved snapshot table). A person approves a path with a reason; only approved paths
are followed by a click, and an approval is bound to the table's data, so changed data or fixes
send it back for checking.

Drilling itself is always correct whatever the path: a click filters the answer to the value
clicked and breaks it down by the next level, as a plan the engine checks like any other. The path
only decides which level comes next.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from binggio import prepared
from binggio.catalog import catalog

_LOCK = threading.RLock()
CATEGORY_ROLES = ('CLASSIFICATION', 'STATUS', 'TEXT', 'IDENTIFIER', 'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY_CANDIDATE')
MAX_CHECKS = 60            # pair checks per table (each one query on the prepared copy)
MAX_PARENT_VALUES = 5000


class DrillPathError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _db(root):
    p = Path(root).resolve() / 'data' / 'phase7_governance' / 'drill_paths.sqlite3'
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(p, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS paths (id TEXT PRIMARY KEY, connection_id TEXT NOT NULL, table_name TEXT NOT NULL,
                  levels_json TEXT NOT NULL, status TEXT NOT NULL, signature TEXT, evidence_json TEXT, actor TEXT, note TEXT,
                  decided_at TEXT, created_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS history (at TEXT NOT NULL, path_id TEXT, action TEXT NOT NULL, actor TEXT, note TEXT, detail_json TEXT)''')
    db.execute('''CREATE TABLE IF NOT EXISTS proposals (connection_id TEXT NOT NULL, table_name TEXT NOT NULL, signature TEXT NOT NULL,
                  paths_json TEXT NOT NULL, PRIMARY KEY(connection_id, table_name))''')
    return db


def _conn(root, cid):
    c = next((x for x in catalog.list_connections(root) if x['id'] == cid), None)
    if c is None: raise DrillPathError('Unknown source')
    return c


def _q(name):
    return '"' + str(name).replace('"', '""') + '"'


def _approved_columns(root):
    """{(connection, table): {column: role}} of approved fields (the only columns a drill may use)."""
    from binggio.context.context import approved_context
    try: ctx = approved_context(root)
    except Exception: return {}
    out = {}
    for fid, f in ctx.get('fields', {}).items():
        cid, table, col = fid.split('::', 2)
        out.setdefault((cid, table), {})[col] = str(f.get('role') or '').upper()
    return out


def _period(root, cid, table):
    from binggio import masters
    try:
        return next((s['period_column'] for s in masters.snapshot_tables(root) if s['connection_id'] == cid and s['table_name'] == table), None)
    except Exception:
        return None


def check(root, cid, table, levels):
    """Check a path on every row: each value of a lower level has one value of the level above
    (within each period for a snapshot table). Returns evidence; raises when the data disagrees."""
    if len(levels) < 2: raise DrillPathError('A drill path needs at least two levels')
    if len(set(levels)) != len(levels): raise DrillPathError('A level appears twice')
    conn = _conn(root, cid)
    header = set(prepared.header_with_fixes(root, conn, table))
    missing = [c for c in levels if c not in header]
    if missing: raise DrillPathError('Not a column of %s: %s' % (table, ', '.join(missing)))
    path = prepared.ensure(root, conn, table)
    period = _period(root, cid, table)
    steps = []
    with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT COUNT(*) FROM t').fetchone()[0]
        counts = db.execute('SELECT %s FROM t' % ', '.join('COUNT(DISTINCT %s)' % _q(c) for c in levels)).fetchone()
        for up, down in zip(levels, levels[1:]):
            keys = ([_q(period)] if period and period not in (up, down) else []) + [_q(down)]
            bad = db.execute('SELECT %s, COUNT(DISTINCT %s) FROM t WHERE %s IS NOT NULL GROUP BY %s HAVING COUNT(DISTINCT %s) > 1 LIMIT 1'
                             % (_q(down), _q(up), _q(down), ', '.join(keys), _q(up))).fetchone()
            if bad:
                raise DrillPathError('%s is not inside %s: %s "%s" has %d different %s values%s'
                                     % (down, up, down, bad[0], bad[1], up, ' in one %s' % period if period else ''))
            steps.append({'from': up, 'to': down})
    return {'rows': rows, 'distinct': dict(zip(levels, counts)), 'within': period, 'steps': steps,
            'detail': '; '.join('every %s has one %s' % (s['to'], s['from']) for s in steps)
                      + ' on all %s rows%s' % (format(rows, ','), ' (within each %s)' % period if period else '')}


def _signature(root, cid, table):
    return prepared.signature(root, cid, table)


def propose(root):
    """Paths Binggio suggests for tables with approved columns, each checked on every row. Cached
    per table until its data changes."""
    from binggio.profiling import shapes
    from binggio.profiling import store as profiles
    out = []
    taken = {(p['connection_id'], p['table'], tuple(p['levels'])) for p in list_paths(root)}
    for (cid, table), cols in sorted(_approved_columns(root).items()):
        if cid == 'binggio_masters': continue
        try: sig = _signature(root, cid, table)
        except Exception: continue
        with _LOCK, _db(root) as db:
            row = db.execute('SELECT * FROM proposals WHERE connection_id=? AND table_name=?', (cid, table)).fetchone()
        if row and row['signature'] == sig:
            found = json.loads(row['paths_json'])
        else:
            found = _find(root, cid, table, cols, shapes, profiles)
            with _LOCK, _db(root) as db:
                db.execute('INSERT OR REPLACE INTO proposals VALUES (?,?,?,?)', (cid, table, sig, json.dumps(found)))
        for f in found:
            if (cid, table, tuple(f['levels'])) in taken: continue
            out.append({'connection_id': cid, 'table': table, **f})
    return out


def _find(root, cid, table, cols, shapes, profiles):
    cats = [c for c, r in cols.items() if r in CATEGORY_ROLES]
    found = []
    # 1. hierarchy columns (level1 ... levelN) that are approved
    try: prof = profiles.get_table(root, cid, table)
    except Exception: prof = None
    for g in (prof or {}).get('groups') or []:
        if g.get('kind') != 'hierarchy': continue
        lv = [c for c in g['columns'] if c in cols][:6]
        if len(lv) >= 2:
            try: found.append({'levels': lv, 'evidence': check(root, cid, table, lv), 'why': 'hierarchy columns'})
            except DrillPathError: pass
    # 2. pairs: a lower level that sits inside a higher one on every row
    distinct = {}
    try:
        conn = _conn(root, cid); path = prepared.ensure(root, conn, table)
        with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
            if cats:
                vals = db.execute('SELECT %s FROM t' % ', '.join('COUNT(DISTINCT %s)' % _q(c) for c in cats)).fetchone()
                distinct = dict(zip(cats, vals))
    except Exception:
        return found
    cats = [c for c in cats if distinct.get(c, 0) >= 2]
    # every column trivially "contains" the table's own row identifier (one row per store per month),
    # so a path down to it says nothing: "Show the rows behind this" and "Break down by" cover that.
    # A status is a state, not a level above others.
    own = _row_identifiers(path, cats, _period(root, cid, table))
    pairs, checks = [], 0
    for down in sorted(cats, key=lambda c: distinct[c]):
        if down in own: continue
        for up in sorted(cats, key=lambda c: -distinct[c]):
            if up == down or cols.get(up) == 'STATUS' or not (2 <= distinct[up] <= MAX_PARENT_VALUES) or distinct[down] < 1.5 * distinct[up]: continue
            if checks >= MAX_CHECKS: break
            checks += 1
            try: check(root, cid, table, [up, down]); pairs.append((up, down))
            except DrillPathError: pass
    # join pairs into chains (district > store > shelf), longest first
    nxt = {}
    for up, down in pairs:
        nxt.setdefault(up, []).append(down)
    used = set()
    tops = [u for u in nxt if not any(u in v for v in nxt.values())] or list(nxt)
    for top in sorted(tops, key=lambda c: distinct[c]):
        chain = [top]
        while chain[-1] in nxt and len(chain) < 4:
            options = [d for d in nxt[chain[-1]] if d not in chain]
            if not options: break
            chain.append(min(options, key=lambda d: distinct[d]))      # the next finer level
        if len(chain) >= 2 and tuple(chain) not in used:
            used.add(tuple(chain))
            try: found.append({'levels': chain, 'evidence': check(root, cid, table, chain), 'why': 'each level sits inside the one above'})
            except DrillPathError: pass
        if len(found) >= 8: break
    return found


def _row_identifiers(path, cats, period):
    """Columns that identify a row (within each period for a snapshot table)."""
    out = set()
    with closing(sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True)) as db:
        for c in cats:
            keys = ([_q(period)] if period and period != c else []) + [_q(c)]
            if not db.execute('SELECT 1 FROM t GROUP BY %s HAVING COUNT(*) > 1 LIMIT 1' % ', '.join(keys)).fetchone(): out.add(c)
    return out


def list_paths(root, status=None):
    with _LOCK, _db(root) as db:
        rows = db.execute('SELECT * FROM paths' + (' WHERE status=?' if status else '') + ' ORDER BY created_at', (status,) if status else ()).fetchall()
    out = []
    for r in rows:
        p = {'id': r['id'], 'connection_id': r['connection_id'], 'table': r['table_name'], 'levels': json.loads(r['levels_json']),
             'status': r['status'], 'evidence': json.loads(r['evidence_json'] or '{}'), 'actor': r['actor'], 'note': r['note'],
             'decided_at': r['decided_at']}
        if p['status'] == 'approved':
            try: current = _signature(root, p['connection_id'], p['table'])
            except Exception: current = None
            if current != r['signature']: p['status'] = 'stale'          # the data or its fixes changed since approval
        out.append(p)
    return out


def decide(root, action, actor, note, connection=None, table=None, levels=None, path_id=None):
    """approve (a proposal, a path a person made, or a stale one again), reject, or withdraw."""
    actor, note = (actor or '').strip(), (note or '').strip()
    if not actor: raise DrillPathError('Set your name first: decisions are recorded with it')
    if not note: raise DrillPathError('Say why (kept with the decision)')
    with _LOCK:
        row = None
        if path_id:
            with _db(root) as db:
                row = db.execute('SELECT * FROM paths WHERE id=?', (path_id,)).fetchone()
            if row is None: raise DrillPathError('Unknown drill path')
            connection, table, levels = row['connection_id'], row['table_name'], json.loads(row['levels_json'])
        levels = [str(c) for c in (levels or [])]
        if not connection or not table: raise DrillPathError('Choose a table')
        evidence, sig, status = {}, None, None
        if action == 'approve':
            cols = _approved_columns(root).get((connection, table), {})
            unapproved = [c for c in levels if c not in cols]
            if unapproved: raise DrillPathError('Approve the column role first: ' + ', '.join(unapproved))
            evidence = check(root, connection, table, levels)            # on every row, now
            sig, status = _signature(root, connection, table), 'approved'
            with _db(root) as db:
                clash = db.execute("SELECT id FROM paths WHERE connection_id=? AND table_name=? AND levels_json=? AND status='approved' AND id<>?",
                                   (connection, table, json.dumps(levels), path_id or '')).fetchone()
            if clash: raise DrillPathError('This drill path is already approved')
        elif action in ('reject', 'withdraw'):
            status = 'rejected' if action == 'reject' else 'withdrawn'
        else:
            raise DrillPathError('Unknown action')
        with _db(root) as db:
            pid = path_id or 'drill:' + uuid.uuid4().hex[:12]
            if row:
                db.execute('UPDATE paths SET status=?, signature=?, evidence_json=?, actor=?, note=?, decided_at=? WHERE id=?',
                           (status, sig or row['signature'], json.dumps(evidence or json.loads(row['evidence_json'] or '{}')), actor[:80], note[:600], _now(), pid))
            else:
                db.execute('INSERT INTO paths VALUES (?,?,?,?,?,?,?,?,?,?,?)', (pid, connection, table, json.dumps(levels), status, sig,
                                                                               json.dumps(evidence), actor[:80], note[:600], _now(), _now()))
            db.execute('INSERT INTO history VALUES (?,?,?,?,?,?)', (_now(), pid, action, actor[:80], note[:600],
                                                                    json.dumps({'table': table, 'levels': levels})))
    return next(p for p in list_paths(root) if p['id'] == pid)


def next_level(root, cid, table, column):
    """The level below `column` on an approved, current path of this table (None when there is none)."""
    for p in list_paths(root, 'approved'):
        if p['status'] != 'approved' or p['connection_id'] != cid or p['table'] != table: continue
        lv = p['levels']
        if column in lv[:-1]: return lv[lv.index(column) + 1], p
    return None, None


def history(root, limit=200):
    with _LOCK, _db(root) as db:
        return [dict(r) for r in db.execute('SELECT * FROM history ORDER BY at DESC LIMIT ?', (limit,))]
