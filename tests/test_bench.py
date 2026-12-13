"""The rule test bench's label format, importer and labelling tool (tasks 0.1 and 0.2).

These tests build a tiny dataset in the Spider and BIRD file layouts, only to exercise the
code; the bench itself runs on the real public datasets."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import labels as L  # noqa: E402
from bench.importer import import_source  # noqa: E402
from bench.review import run as review_run, run_masters, run_hierarchies, pending, set_role  # noqa: E402
from bench.__main__ import main as bench_main  # noqa: E402


def _make_db(folder: Path, db_id: str):
    d = folder / db_id
    d.mkdir(parents=True)
    con = sqlite3.connect(d / (db_id + '.sqlite'))
    con.executescript('''
      CREATE TABLE store (store_id INTEGER PRIMARY KEY, district TEXT, opened DATE);
      CREATE TABLE sale (sale_id INTEGER, store_id INTEGER, amount REAL, status TEXT,
                         PRIMARY KEY (sale_id));
      INSERT INTO store VALUES (1,'North','2020-01-01'),(2,'South','2021-03-01');
      INSERT INTO sale VALUES (10,1,99.5,'PAID'),(11,1,20,'DUE'),(12,2,5,'PAID');
    ''')
    con.commit()
    con.close()
    return d


ENTRY = {
    'db_id': 'shop_1',
    'table_names_original': ['store', 'sale'],
    'column_names_original': [[-1, '*'], [0, 'store_id'], [0, 'district'], [0, 'opened'],
                              [1, 'sale_id'], [1, 'store_id'], [1, 'amount'], [1, 'status']],
    'column_types': ['text', 'number', 'text', 'time', 'number', 'number', 'number', 'text'],
    'primary_keys': [1, 4],
    'foreign_keys': [[5, 1]],
}


@pytest.fixture
def bench_home(tmp_path, monkeypatch):
    monkeypatch.setenv('BINGGIO_BENCH_HOME', str(tmp_path / 'home'))
    return tmp_path / 'home'


def test_spider_import_keys_links_and_roles(bench_home):
    root = L.downloads_dir() / 'spider_data'
    _make_db(root / 'database', 'shop_1')
    (root / 'tables.json').write_text(json.dumps([ENTRY]))
    r = import_source('spider', root, downloads_root=L.downloads_dir())
    assert r['imported'] == 1 and not r['invalid']
    doc = L.load('spider/shop_1')
    assert L.validate(doc) == []
    assert doc['db_file'] == 'spider_data/database/shop_1/shop_1.sqlite'
    keys = {(i['table'], tuple(i['columns'])) for i in L.truths(doc, 'primary_key')}
    assert keys == {('store', ('store_id',)), ('sale', ('sale_id',))}
    [link] = L.truths(doc, 'link')
    assert (link['child'], link['parent'], link['cardinality']) == (
        {'table': 'sale', 'column': 'store_id'}, {'table': 'store', 'column': 'store_id'}, 'many_to_one')
    truth_roles = {(i['table'], i['column']): i['role'] for i in L.truths(doc, 'role')}
    assert truth_roles == {('store', 'store_id'): 'PRIMARY_KEY_CANDIDATE', ('sale', 'sale_id'): 'PRIMARY_KEY_CANDIDATE',
                           ('sale', 'store_id'): 'FOREIGN_KEY_CANDIDATE'}
    # guesses are kept for the reviewer but never count as truth
    guessed = {(i['table'], i['column']): i['role'] for i in doc['labels'] if i['kind'] == 'role' and i['by'] == 'suggested'}
    assert guessed[('store', 'opened')] == 'DATE' and guessed[('sale', 'amount')] == 'MEASURE'


def test_bird_descriptions_become_meanings(bench_home):
    root = L.downloads_dir() / 'bird' / 'dev'
    d = _make_db(root / 'dev_databases', 'shop_1')
    (d / 'database_description').mkdir()
    (d / 'database_description' / 'Sale.csv').write_bytes(
        'original_column_name,column_name,column_description,data_format,value_description\n'
        'amount,amount,Amount paid in rupees,real,\n'
        'status,status,Payment status,text,"PAID or DUE; caf\xe9"\n'.encode('cp1252'))
    (root / 'dev_tables.json').write_text(json.dumps([ENTRY]))
    import_source('bird', root, downloads_root=L.downloads_dir())
    doc = L.load('bird/shop_1')
    meanings = {(i['table'], i['column']): i['text'] for i in L.truths(doc, 'meaning')}
    assert meanings[('sale', 'amount')] == 'Amount paid in rupees'
    assert 'PAID or DUE' in meanings[('sale', 'status')]


def test_reimport_keeps_person_labels(bench_home):
    root = L.downloads_dir() / 'spider_data'
    _make_db(root / 'database', 'shop_1')
    (root / 'tables.json').write_text(json.dumps([ENTRY]))
    import_source('spider', root, downloads_root=L.downloads_dir())
    # the dataset already gives the three key columns, so review starts at store.district
    assert pending(L.load('spider/shop_1'))[0] == ('store', 'district')
    answers = iter(['c', '', 'm', 'q'])
    out = []
    review_run('spider/shop_1', 'ashish', ask=lambda _: next(answers), say=out.append)
    import_source('spider', root, downloads_root=L.downloads_dir())
    doc = L.load('spider/shop_1')
    mine = {(i['table'], i['column']): i['role'] for i in doc['labels'] if i['by'] == 'person'}
    assert mine == {('store', 'district'): 'CLASSIFICATION', ('store', 'opened'): 'DATE', ('sale', 'amount'): 'MEASURE'}
    assert all(i['who'] == 'ashish' for i in doc['labels'] if i['by'] == 'person')
    assert any('rows' in line and 'distinct' in line for line in out)  # values were read from the SQLite file
    # a person's answer wins over the dataset's for the same column
    set_role(doc, 'store', 'store_id', 'IDENTIFIER', 'ashish')
    assert {(i['table'], i['column']): i['role'] for i in L.truths(doc, 'role')}[('store', 'store_id')] == 'IDENTIFIER'


def test_review_roles_masters_and_hierarchies_to_reviewed(bench_home):
    root = L.downloads_dir() / 'spider_data'
    _make_bigger_db(root / 'database', 'shop_1')
    con = sqlite3.connect(root / 'database' / 'shop_1' / 'shop_1.sqlite')
    con.execute('ALTER TABLE store ADD COLUMN region TEXT')
    con.execute("UPDATE store SET region = CASE WHEN district IN ('D0','D1') THEN 'East' ELSE 'West' END")
    con.commit()
    con.close()
    entry = dict(ENTRY, column_names_original=ENTRY['column_names_original'] + [[0, 'region']],
                 column_types=ENTRY['column_types'] + ['text'])
    (root / 'tables.json').write_text(json.dumps([entry]))
    import_source('spider', root, downloads_root=L.downloads_dir())
    r = review_run('spider/shop_1', 'ashish', ask=lambda _: '', say=lambda *_: None)
    assert r['answered'] == 5 and r['status'] == 'draft'  # masters and hierarchies still to do
    answers = iter(['', '', 'n'])  # store: suggested master, entity name = table; sale: not a master
    run_masters('spider/shop_1', 'ashish', ask=lambda _: next(answers), say=lambda *_: None)
    doc = L.load('spider/shop_1')
    assert {i['table']: i['kind'] for i in L.truths(doc, 'master')} == {'store': 'master'}
    seen = []
    # yes only to region > district; Binggio's own proposals for this table get a no
    answer = lambda _: 'y' if any(': region > district' in x for x in seen[-3:]) else 'n'
    r = run_hierarchies('spider/shop_1', 'ashish', ask=answer, say=seen.append)
    doc = L.load('spider/shop_1')
    assert [i['levels'] for i in L.truths(doc, 'hierarchy')] == [['region', 'district']]
    assert r['status'] == 'reviewed' and doc['status'] == 'reviewed'
    assert L.validate(doc) == []


def test_validate_catches_bad_labels():
    doc = {'format': L.FORMAT, 'id': 'x/y', 'source': 'x', 'database': 'y', 'license': 'CC BY-SA 4.0',
           'tables': {'t': ['a']}, 'labels': [
               {'kind': 'role', 'table': 't', 'column': 'b', 'role': 'MEASURE', 'by': 'dataset'},
               {'kind': 'role', 'table': 't', 'column': 'a', 'role': 'NUMBER', 'by': 'dataset'},
               {'kind': 'role', 'table': 't', 'column': 'a', 'role': 'MEASURE', 'by': 'person'},
               {'kind': 'link', 'child': {'table': 't', 'column': 'a'}, 'parent': {'table': 'u', 'column': 'a'},
                'cardinality': 'many_to_one', 'by': 'dataset'},
           ]}
    errs = ' | '.join(L.validate(doc))
    assert 'unknown column t.b' in errs and 'role must be one of' in errs
    assert 'needs "who"' in errs and 'parent' in errs
    with pytest.raises(L.LabelError):
        L.path_for('../etc')


def test_cli_list_and_stats(bench_home, capsys):
    root = L.downloads_dir() / 'spider_data'
    _make_db(root / 'database', 'shop_1')
    (root / 'tables.json').write_text(json.dumps([ENTRY]))
    assert bench_main(['import', 'spider', str(root)]) == 0
    assert bench_main(['list']) == 0
    assert bench_main(['validate']) == 0
    assert bench_main(['stats']) == 0
    out = capsys.readouterr().out
    assert 'spider/shop_1' in out and '1 databases' in out and '0 with problems' in out
    assert bench_main(['review', 'spider/shop_1', '--who', ' ']) == 2


def _make_bigger_db(folder: Path, db_id: str):
    d = folder / db_id
    d.mkdir(parents=True)
    con = sqlite3.connect(d / (db_id + '.sqlite'))
    con.executescript('''
      CREATE TABLE store (store_id INTEGER PRIMARY KEY, district TEXT, opened DATE);
      CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, store_id INTEGER, amount REAL, status TEXT);''')
    con.executemany('INSERT INTO store VALUES (?,?,?)', [(i, 'D%d' % (i % 4), '2020-01-%02d' % (1 + i % 28)) for i in range(1, 41)])
    con.executemany('INSERT INTO sale VALUES (?,?,?,?)', [(i, 1 + i % 40, i * 1.25, ('PAID', 'DUE')[i % 2]) for i in range(1, 400)])
    con.commit()
    con.close()


def test_harness_scores_links_and_roles(bench_home):
    root = L.downloads_dir() / 'spider_data'
    _make_bigger_db(root / 'database', 'shop_1')
    (root / 'tables.json').write_text(json.dumps([ENTRY]))
    import_source('spider', root, downloads_root=L.downloads_dir())
    from bench.harness import run as harness_run
    s, folder = harness_run(['spider/shop_1'], progress=None)
    assert s['scored'] == 1 and s['links_labelled'] == 1
    assert s['links']['all']['right'] == 1 and s['links']['all']['recall_pct'] == 100.0
    assert s['profiler_roles']['labelled'] == 3
    assert (folder / 'report.md').exists() and (folder / 'results.json').exists()
    text = (folder / 'report.md').read_text()
    assert 'Links between tables' in text and 'PAID' not in (folder / 'results.json').read_text()


def test_todo_lists_set_progress(bench_home, capsys):
    from bench.__main__ import read_set
    assert len(read_set('spider_core30')) == 30
    assert bench_main(['todo', 'spider_core30']) == 0
    assert 'not imported' in capsys.readouterr().out


def test_sqlite_internal_tables_are_left_out_and_stale_labels_dropped(bench_home):
    root = L.downloads_dir() / 'spider_data'
    _make_db(root / 'database', 'shop_1')
    entry = dict(ENTRY, table_names_original=ENTRY['table_names_original'] + ['sqlite_sequence'],
                 column_names_original=ENTRY['column_names_original'] + [[2, 'name'], [2, 'seq']],
                 column_types=ENTRY['column_types'] + ['text', 'text'])
    (root / 'tables.json').write_text(json.dumps([entry]))
    import_source('spider', root, downloads_root=L.downloads_dir())
    doc = L.load('spider/shop_1')
    assert 'sqlite_sequence' not in doc['tables']
    # a person label left over from an older import that showed the internal table
    doc['tables']['sqlite_sequence'] = ['name']
    doc['labels'].append({'kind': 'master', 'table': 'sqlite_sequence', 'entity': 's', 'by': 'person', 'who': 'ashish'})
    set_role(doc, 'store', 'district', 'CLASSIFICATION', 'ashish')
    L.save(doc)
    import_source('spider', root, downloads_root=L.downloads_dir())
    doc = L.load('spider/shop_1')
    assert 'sqlite_sequence' not in doc['tables'] and not L.truths(doc, 'master')
    assert {(i['table'], i['column']) for i in doc['labels'] if i['by'] == 'person'} == {('store', 'district')}


def test_only_who_keeps_one_persons_labels():
    doc = {'labels': [
        {'kind': 'role', 'table': 't', 'column': 'a', 'role': 'TEXT', 'by': 'person', 'who': 'ashish'},
        {'kind': 'role', 'table': 't', 'column': 'b', 'role': 'TEXT', 'by': 'person', 'who': 'claude (ashish rules)'},
        {'kind': 'role', 'table': 't', 'column': 'c', 'role': 'TEXT', 'by': 'dataset'},
        {'kind': 'role', 'table': 't', 'column': 'd', 'role': 'TEXT', 'by': 'suggested'}]}
    kept = L.only_who(doc, 'ashish')
    assert [i['column'] for i in kept['labels']] == ['a', 'c', 'd']
    assert len(doc['labels']) == 4  # the original is untouched


def test_decisions_split_automatic_and_asked():
    from bench.harness import _decisions
    truth_links = {('a', 'x', 'b', 'id'), ('c', 'y', 'b', 'id')}
    asked = [('yes_no', [('c', 'y', 'b', 'id')]), ('pick_one', [('c', 'z', 'a', 'x'), ('c', 'z', 'b', 'id')])]
    cols = {('a', 'x'): {'role': 'FOREIGN_KEY_CANDIDATE'}, ('a', 'n'): {'role': 'TEXT'}, ('c', 'q'): {'role': 'MEASURE'}}
    d = _decisions(asked, truth_links, {('a', 'x', 'b', 'id')}, cols,
                   {('a', 'n'): 'TEXT', ('c', 'q'): 'MEASURE', ('a', 'x'): 'FOREIGN_KEY_CANDIDATE'},
                   {('a', 'x'): 'IDENTIFIER'}, {'masters': {'proposed': 2}})
    assert d['links_auto_right'] == 1 and d['links_auto_wrong'] == 0
    assert d['links_yes_no'] == 1 and d['links_yes_no_yes'] == 1
    assert d['links_pick_one'] == 1 and d['links_pick_one_has_answer'] == 0
    assert d['links_asked'] == 2 and d['links_not_asked_lost'] == 0
    assert d['roles_auto_right'] == 1 and d['roles_asked'] == 2 and d['roles_asked_suggestion_right'] == 2
    assert d['masters_asked'] == 2 and d['questions'] == 6 and d['auto_wrong'] == 0
    assert d['minutes_grouped'] <= d['minutes_one_by_one']
