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
from bench.review import run as review_run, pending  # noqa: E402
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
    answers = iter(['c', '', 'm', 'q'])
    out = []
    review_run('spider/shop_1', 'ashish', ask=lambda _: next(answers), say=out.append)
    import_source('spider', root, downloads_root=L.downloads_dir())
    doc = L.load('spider/shop_1')
    mine = {(i['table'], i['column']): i['role'] for i in doc['labels'] if i['by'] == 'person'}
    assert mine == {('store', 'store_id'): 'CLASSIFICATION', ('store', 'district'): 'TEXT', ('store', 'opened'): 'MEASURE'}
    assert all(i['who'] == 'ashish' for i in doc['labels'] if i['by'] == 'person')
    # a person's answer wins over the dataset's for the same column
    assert {(i['table'], i['column']): i['role'] for i in L.truths(doc, 'role')}[('store', 'store_id')] == 'CLASSIFICATION'
    assert any('rows' in line and 'distinct' in line for line in out)  # values were read from the SQLite file


def test_review_to_the_end_marks_reviewed(bench_home):
    root = L.downloads_dir() / 'spider_data'
    _make_db(root / 'database', 'shop_1')
    (root / 'tables.json').write_text(json.dumps([ENTRY]))
    import_source('spider', root, downloads_root=L.downloads_dir())
    r = review_run('spider/shop_1', 'ashish', ask=lambda _: '', say=lambda *_: None)
    assert r['answered'] == 7 and r['status'] == 'reviewed'
    assert pending(L.load('spider/shop_1')) == []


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
