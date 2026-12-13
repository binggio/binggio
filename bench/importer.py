"""Turn a public dataset's own files into draft label files (task 0.1).

Spider and BIRD describe each database in the same tables.json format:
  table_names_original   ["city", "country", ...]
  column_names_original  [[-1, "*"], [0, "ID"], [0, "Name"], ...]   (table index, column)
  column_types           ["text", "number", ...]
  primary_keys           [1, 9, [12, 13], ...]                        (column indexes; a list = composite)
  foreign_keys           [[3, 8], ...]                                (child column, parent column)
BIRD adds database_description/<table>.csv with a description of every column.

What is imported as truth ("by": "dataset"): primary keys, links, BIRD's column descriptions,
and the key roles they imply. Everything else is a suggestion for the reviewer.
"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from pathlib import Path

from . import labels as L
from .sources import SOURCES


class ImportProblem(Exception):
    pass


def _find_tables_files(root: Path, names) -> list[Path]:
    found = []
    for name in names:
        found += sorted(p for p in root.rglob(name) if p.is_file())
    # train_tables.json and dev_tables.json may both list a database; keep every file
    return found


def _find_db_file(root: Path, db_id: str) -> Path | None:
    """The database's file. Spider ships some databases twice (database/ and test_database/);
    the copy in a folder named exactly 'database' wins, then the shortest path, so every
    machine picks the same file."""
    found = []
    for ext in ('.sqlite', '.db', '.sqlite3'):
        found += [p for p in root.rglob(db_id + ext) if p.parent.name == db_id]
    if not found:
        return None
    return sorted(found, key=lambda p: (p.parent.parent.name != 'database', len(p.parts), str(p)))[0]


def _read_csv_any(path: Path) -> list[dict]:
    raw = path.read_bytes()
    for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return list(csv.DictReader(io.StringIO(text)))


def _descriptions(db_file: Path, tables: dict) -> list[dict]:
    """BIRD's database_description CSVs, matched to real table and column names."""
    folder = db_file.parent / 'database_description'
    if not folder.is_dir():
        return []
    lower = {t.lower(): t for t in tables}
    items = []
    for f in sorted(folder.glob('*.csv')):
        table = lower.get(f.stem.lower())
        if not table:
            continue
        cols = {c.lower().strip(): c for c in tables[table]}
        for row in _read_csv_any(f):
            row = {(k or '').strip().lower(): (v or '').strip() for k, v in row.items()}
            col = cols.get(row.get('original_column_name', '').lower())
            if not col:
                continue
            parts = [row.get('column_description', ''), row.get('value_description', '')]
            text = ' '.join(p for p in parts if p and p.lower() != 'commonsense evidence:').strip()
            if text:
                items.append({'kind': 'meaning', 'table': table, 'column': col, 'text': text[:2000],
                              'by': 'dataset'})
    return items


def _suggest_role(ctype: str, name: str) -> str:
    n = name.lower()
    if ctype == 'time' or any(w in n for w in ('date', 'time', 'year', 'month')):
        return 'DATE'
    if n == 'id' or n.endswith('_id') or n.endswith(' id'):
        return 'IDENTIFIER'
    if ctype == 'number':
        return 'MEASURE'
    if ctype == 'boolean':
        return 'STATUS'
    return 'TEXT'


def build(source: str, entry: dict, db_file: Path | None, db_ref: str | None = None) -> dict:
    meta = SOURCES[source]
    tnames = entry['table_names_original']
    tables = {t: [] for t in tnames if not t.lower().startswith('sqlite_')}
    cols = []  # index -> (table, column, type)
    for (ti, cname), ctype in zip(entry['column_names_original'], entry['column_types']):
        if ti < 0:
            cols.append(None)
            continue
        t = tnames[ti]
        if t.lower().startswith('sqlite_'):  # SQLite's own bookkeeping, not business data
            cols.append(None)
            continue
        tables[t].append(cname)
        cols.append((t, cname, ctype))
    items = []
    pk_cols = set()
    by_table = {}
    for pk in entry.get('primary_keys', []):
        idx = pk if isinstance(pk, list) else [pk]
        for i in idx:
            if 0 <= i < len(cols) and cols[i]:
                by_table.setdefault(cols[i][0], []).append(cols[i][1])
    for t, cs in by_table.items():
        items.append({'kind': 'primary_key', 'table': t, 'columns': cs, 'by': 'dataset'})
        pk_cols.update((t, c) for c in cs)
    fk_cols = set()
    seen = set()
    for child, parent in entry.get('foreign_keys', []):
        if not (0 <= child < len(cols) and 0 <= parent < len(cols) and cols[child] and cols[parent]):
            continue
        c, p = cols[child], cols[parent]
        key = (c[0], c[1], p[0], p[1])
        if key in seen:
            continue
        seen.add(key)
        card = 'many_to_one' if (p[0], p[1]) in pk_cols and len(by_table.get(p[0], [])) == 1 else 'unknown'
        items.append({'kind': 'link', 'child': {'table': c[0], 'column': c[1]},
                      'parent': {'table': p[0], 'column': p[1]}, 'cardinality': card, 'by': 'dataset'})
        fk_cols.add((c[0], c[1]))
    for col in cols:
        if not col:
            continue
        t, c, ctype = col
        if (t, c) in fk_cols and (t, c) not in pk_cols:
            items.append({'kind': 'role', 'table': t, 'column': c, 'role': 'FOREIGN_KEY_CANDIDATE', 'by': 'dataset'})
        elif (t, c) in pk_cols and len(by_table.get(t, [])) == 1:
            items.append({'kind': 'role', 'table': t, 'column': c, 'role': 'PRIMARY_KEY_CANDIDATE', 'by': 'dataset'})
        else:
            items.append({'kind': 'role', 'table': t, 'column': c, 'role': _suggest_role(ctype, c), 'by': 'suggested'})
    if db_file is not None:
        items += _descriptions(db_file, tables)
    doc = {
        'format': L.FORMAT, 'id': '%s/%s' % (source, entry['db_id']), 'source': source,
        'database': entry['db_id'], 'license': meta['license'], 'attribution': meta['attribution'],
        'db_file': db_ref or (db_file.as_posix() if db_file else None),
        'status': 'draft', 'tables': tables, 'labels': items,
    }
    return doc


def import_source(source: str, root: Path, *, downloads_root: Path | None = None) -> dict:
    """Read every database the source's tables files describe and write draft labels.
    Person labels already saved are kept. Returns counts."""
    if source not in SOURCES:
        raise ImportProblem('unknown source %r; known: %s' % (source, ', '.join(SOURCES)))
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise ImportProblem('%s is not a folder' % root)
    downloads_root = Path(downloads_root or root).resolve()
    files = _find_tables_files(root, SOURCES[source]['tables_files'])
    if not files:
        raise ImportProblem('no %s found under %s' % (' or '.join(SOURCES[source]['tables_files']), root))
    done, no_db, invalid = [], [], []
    seen = set()
    for f in files:
        for entry in json.loads(f.read_text(encoding='utf-8')):
            db_id = entry['db_id']
            if db_id in seen:
                continue
            seen.add(db_id)
            db_file = _find_db_file(root, db_id)
            if db_file is None:
                no_db.append(db_id)
                continue
            try:
                ref = (db_file.relative_to(downloads_root).as_posix()
                       if db_file.is_relative_to(downloads_root) else db_file.as_posix())
                doc = build(source, entry, db_file, ref)
                old = None
                try:
                    old = L.load(doc['id'])
                except L.LabelError:
                    pass
                L.save(L.merge_refresh(old, doc))
                done.append(db_id)
            except L.LabelError as e:
                invalid.append('%s: %s' % (db_id, e))
    return {'source': source, 'imported': len(done), 'no_database_file': no_db, 'invalid': invalid}


def sample(db_path: Path, table: str, column: str, n: int = 6) -> dict:
    """Row count, distinct count and a few values of one column, read-only, for the reviewer."""
    uri = 'file:%s?mode=ro' % db_path.as_posix()
    con = sqlite3.connect(uri, uri=True)
    try:
        q = lambda s: '"%s"' % s.replace('"', '""')
        rows = con.execute('SELECT COUNT(*), COUNT(DISTINCT %s), SUM(%s IS NULL) FROM %s'
                           % (q(column), q(column), q(table))).fetchone()
        vals = [r[0] for r in con.execute('SELECT DISTINCT %s FROM %s WHERE %s IS NOT NULL LIMIT %d'
                                          % (q(column), q(table), q(column), n))]
        return {'rows': rows[0], 'distinct': rows[1], 'empty': rows[2] or 0, 'values': vals}
    finally:
        con.close()
