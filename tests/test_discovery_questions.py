"""Discovery finds links whose names match in common shapes, and doubts become questions, never approvals."""
import sqlite3

from binggio.workspace import Workspace
from binggio.discovery import store as graph
from binggio.registry import autonomy


def _db(path):
    c = sqlite3.connect(path)
    c.executescript('''
      CREATE TABLE albums (id INTEGER PRIMARY KEY, title TEXT);
      CREATE TABLE tracks (id INTEGER PRIMARY KEY, album_id INTEGER, name TEXT);
      CREATE TABLE stores (store_id INTEGER PRIMARY KEY, city TEXT);
      CREATE TABLE rentals (rental_id INTEGER PRIMARY KEY, store_id INTEGER, amount REAL);
      CREATE TABLE playlists (playlist_id INTEGER PRIMARY KEY, name TEXT);
      CREATE TABLE playlist_tracks (playlist_id INTEGER, track_id INTEGER, PRIMARY KEY (playlist_id, track_id));
      CREATE TABLE countries (country_id INTEGER PRIMARY KEY, country_name TEXT);
      CREATE TABLE makers (maker_id INTEGER PRIMARY KEY, maker_name TEXT, country INTEGER);
    ''')
    c.executemany('INSERT INTO albums VALUES (?,?)', [(i, 'Album %d' % i) for i in range(1, 41)])
    c.executemany('INSERT INTO tracks VALUES (?,?,?)', [(i, 1 + i % 40, 'Track %d' % i) for i in range(1, 201)])
    c.executemany('INSERT INTO stores VALUES (?,?)', [(1, 'Leeds'), (2, 'York')])
    c.executemany('INSERT INTO rentals VALUES (?,?,?)', [(i, 1 + i % 2, 2.5) for i in range(1, 101)])
    c.executemany('INSERT INTO playlists VALUES (?,?)', [(i, 'List %d' % i) for i in range(1, 31)])
    c.executemany('INSERT INTO playlist_tracks VALUES (?,?)', [(1 + i % 30, 1 + (i * 7) % 200) for i in range(300)])
    c.executemany('INSERT INTO countries VALUES (?,?)', [(i, 'Country %d' % i) for i in range(1, 26)])
    c.executemany('INSERT INTO makers VALUES (?,?,?)', [(i, 'Maker %d' % i, 1 + i % 25) for i in range(1, 61)])
    c.commit()
    c.close()


def _edges(tmp_path):
    _db(tmp_path / 'shop.sqlite')
    ws = Workspace.create(tmp_path / 'ws')
    ws.add_sqlite('shop', tmp_path / 'shop.sqlite')
    ws.profile()
    ws.discover()
    edges = graph.all_edges(ws.root)
    return ws, {(e['child_table'], e['child_column'], e['parent_table'], e['parent_column']): e for e in edges}


def test_common_name_shapes_are_found(tmp_path):
    _, edges = _edges(tmp_path)
    # album_id -> albums.id: a plain id key and a child named after its table
    e = edges[('tracks', 'album_id', 'albums', 'id')]
    assert e['evidence']['lexical_family_match'] is True and e['score'] >= 0.85
    # a link table's key columns point at their own tables
    assert ('playlist_tracks', 'playlist_id', 'playlists', 'playlist_id') in edges
    assert ('playlist_tracks', 'track_id', 'tracks', 'id') in edges
    # a column named after another table, though the profiler may read its small numbers as a measure
    assert ('makers', 'country', 'countries', 'country_id') in edges


def test_small_tables_are_asked_never_approved(tmp_path):
    ws, edges = _edges(tmp_path)
    e = edges[('rentals', 'store_id', 'stores', 'store_id')]
    assert e['evidence']['few_values'] is True
    plan = autonomy._build(ws.root)
    approved = {i.get('edge_id') for i in plan['items'] if i['kind'] == 'relationship'}
    assert e['id'] not in approved
    questions = autonomy.link_questions(list(edges.values()), approved)
    assert any(q['kind'] == 'yes_no' and q['edge']['id'] == e['id'] for q in questions)


def test_questions_yes_no_when_names_match_else_one_pick():
    def edge(i, child, parent, named, score=0.9):
        return {'id': i, 'child_connection_id': 'c', 'child_table': child[0], 'child_column': child[1],
                'parent_connection_id': 'c', 'parent_table': parent, 'parent_column': 'id', 'score': score,
                'freshness': 'current', 'evidence': {'lexical_family_match': named}}
    edges = [edge('a', ('orders', 'customer_id'), 'customers', True),
             edge('b', ('orders', 'customer_id'), 'albums', False),
             edge('c', ('customers', 'rep_id'), 'employees', False),
             edge('d', ('customers', 'rep_id'), 'albums', False, 0.95),
             edge('e', ('customers', 'rep_id'), 'genres', False, 0.5)]
    qs = autonomy.link_questions(edges)
    assert [(q['kind'], q.get('edge', {}).get('id')) for q in qs if q['kind'] == 'yes_no'] == [('yes_no', 'a')]
    pick = [q for q in qs if q['kind'] == 'pick_one']
    assert len(pick) == 1 and [e['id'] for e in pick[0]['options']] == ['d', 'c']  # best first, below 0.85 left out
