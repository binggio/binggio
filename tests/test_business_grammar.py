"""0.3.0: business phrasings found by the person-checked business question set (bench, 2026-12-20).
Each is either planned the way the question means it, or refused with the reason. Never a guess."""
import csv
import pytest
import binggio

from binggio.engine import planner
from binggio.registry import store


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    for k in ('BINGGIO_LLM_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'BINGGIO_PHASE10_LLM_API_KEY', 'BINGGIO_PLANNER'):
        monkeypatch.delenv(k, raising=False)


TABLES = {
    'customers': (['CustomerID', 'CompanyName', 'ContactName', 'Country', 'FirstName'],
                  [['C1', 'Alfa', 'Maria Anders', 'Germany', 'Maria'], ['C2', 'Bolido', 'Martin Sommer', 'Spain', 'Martin'],
                   ['C3', 'Blauer', 'Hanna Moos', 'Germany', 'Steve'], ['C4', 'Island', 'Helen Bennett', 'UK', 'Helen']]),
    'suppliers': (['SupplierID', 'CompanyName', 'ContactName', 'Country'],
                  [['S1', 'Tokyo Traders', 'Yoshi Nagase', 'Japan'], ['S2', 'Heli Waren', 'Petra Winkler', 'Germany'],
                   ['S3', 'Mayumis', 'Mayumi Ohno', 'Japan']]),
    'employees': (['EmployeeID', 'FirstName', 'LastName', 'City'],
                  [['E1', 'Steve', 'Johnson', 'London'], ['E2', 'Nancy', 'Davolio', 'Seattle'], ['E3', 'Anne', 'King', 'London']]),
    'products': (['ProductID', 'ProductName', 'UnitPrice', 'Discontinued'],
                 [['P1', 'Chai', '18', '0'], ['P2', 'Geitost', '2.5', '1'], ['P3', 'Ikura', '31', '0']]),
    'orders': (['OrderID', 'CustomerID', 'EmployeeID', 'Freight', 'OrderDate', 'ShippedDate'],
               [['O1', 'C1', 'E1', '10', '1996-12-20', '1997-01-03'], ['O2', 'C1', 'E2', '20', '1997-02-01', '1997-02-05'],
                ['O3', 'C1', 'E1', '30', '1997-03-01', '1997-03-09'], ['O4', 'C2', 'E3', '40', '1997-12-30', '1998-01-04'],
                ['O5', 'C2', 'E1', '50', '1998-01-10', '1998-01-12'], ['O6', 'C3', 'E2', '60', '1998-02-01', '']]),
}
ROLES = {'Discontinued': 'CLASSIFICATION', 'CustomerID': 'PRIMARY_KEY_CANDIDATE', 'SupplierID': 'PRIMARY_KEY_CANDIDATE', 'EmployeeID': 'PRIMARY_KEY_CANDIDATE',
         'ProductID': 'PRIMARY_KEY_CANDIDATE', 'OrderID': 'PRIMARY_KEY_CANDIDATE', 'Country': 'CLASSIFICATION',
         'City': 'CLASSIFICATION', 'UnitPrice': 'MEASURE', 'Freight': 'MEASURE', 'OrderDate': 'DATE', 'ShippedDate': 'DATE'}


@pytest.fixture(scope='module')
def shop(tmp_path_factory):
    root = tmp_path_factory.mktemp('shop')
    src = root / 'src'
    src.mkdir()
    for t, (cols, rows) in TABLES.items():
        with open(src / ('%s.csv' % t), 'w', newline='') as f:
            w = csv.writer(f); w.writerow(cols); w.writerows(rows)
    ws = binggio.Workspace.create(root / 'ws')
    ws.add_csv_folder('Shop', src)
    ws.profile(); ws.discover()
    cid = store.list_roles(ws.root, limit=50)['items'][0]['connection_id']
    for t, (cols, _) in TABLES.items():
        for c in cols:
            role = ROLES.get(c, 'TEXT')
            if t == 'orders' and c in ('CustomerID', 'EmployeeID'):
                role = 'FOREIGN_KEY_CANDIDATE'
            store.decide_column(ws.root, cid, t, c, action='approve', actor='t', note='t', expected_revision=0, role=role)
    from binggio import links
    for child, parent in ((('orders', 'CustomerID'), ('customers', 'CustomerID')), (('orders', 'EmployeeID'), ('employees', 'EmployeeID'))):
        e = next((x for x in __import__('binggio.discovery.store', fromlist=['x']).all_edges(ws.root)
                  if (x['child_table'], x['child_column'], x['parent_table'], x['parent_column']) == child + parent), None)
        if e is None:
            e = links.add(ws.root, (cid,) + child, (cid,) + parent, 't', 'test link')['edge']
        store.decide_relationship(ws.root, e['id'], action='approve', actor='t', note='t', expected_revision=0, cardinality='many_to_one')
    return ws


def _plan(ws, q):
    return planner.plan_question(ws.root, q)


def _names(plan):
    return [f.split('::')[-1] for f in plan['select'] + plan['group_by']]


def test_rows_are_shown_by_the_name_a_person_approved(shop):
    r = _plan(shop, 'Which suppliers are from Japan?')
    assert r['status'] == 'plan' and _names(r['plan']) == ['SupplierID']
    assert r['row_name_choices'] == {'suppliers': ['CompanyName', 'ContactName']}     # shown by key, and said so
    shop.name_rows('suppliers', 'CompanyName', by='Ashish', note='suppliers are known by company')
    try:
        r = _plan(shop, 'Which suppliers are from Japan?')
        assert _names(r['plan']) == ['CompanyName'] and 'row_name_choices' not in r
        shop.new_conversation()
        a = shop.ask('Which suppliers are from Japan?')
        assert sorted(x[0] for x in a['rows']) == ['Mayumis', 'Tokyo Traders']
    finally:
        shop.unname_rows('suppliers', by='Ashish')
    assert _names(_plan(shop, 'Which suppliers are from Japan?')['plan']) == ['SupplierID']


def test_a_row_name_can_be_two_columns_side_by_side(shop):
    shop.name_rows('employees', ['FirstName', 'LastName'], by='Ashish')
    try:
        shop.new_conversation()
        a = shop.ask('How many orders did each employee take?')
        assert a['status'] == 'answered'
        got = {tuple(r[1:]) for r in a['rows']}
        assert ('Steve', 'Johnson', 3) in got and ('Nancy', 'Davolio', 2) in got
    finally:
        shop.unname_rows('employees', by='Ashish')


def test_a_row_name_must_be_an_approved_name_column(shop):
    with pytest.raises(store.ReviewValidation, match='cannot be what a row is called'):
        shop.name_rows('orders', 'Freight', by='Ashish')


def test_the_question_s_own_table_decides_a_value_found_in_several(shop):
    r = _plan(shop, 'How many customers are in Germany?')
    assert r['status'] == 'plan' and [f['field'].split('::')[-1] for f in r['plan']['filters']] == ['Country']
    assert r['plan']['entity'].endswith('customers')
    # a person's name next to another value is not that kind of value
    r = _plan(shop, 'How many orders does Steve Johnson have?')
    assert r['status'] == 'unsure'


def test_which_x_has_the_most_y(shop):
    r = _plan(shop, 'Which country has the most customers?')
    p = r['plan']
    assert r['status'] == 'plan' and _names(p) == ['Country'] and p['limit'] == 1 and p['sort'][0]['direction'] == 'desc'


def test_top_n_by_number_of(shop):
    shop.name_rows('customers', 'CompanyName', by='Ashish')
    try:
        shop.new_conversation()
        a = shop.ask('Who are the top 2 customers by number of orders?')
        assert a['status'] == 'answered'
        assert [r[1:] for r in a['rows']] == [['Alfa', 3], ['Bolido', 2]]
    finally:
        shop.unname_rows('customers', by='Ashish')


def test_average_per_its_own_table_is_one_average(shop):
    r = _plan(shop, 'What is the average freight per order?')
    assert r['status'] == 'plan' and r['plan']['group_by'] == [] and r['plan']['aggregate'][0]['fn'] == 'avg'


def test_cheapest_means_the_lowest_price(shop):
    shop.new_conversation()
    a = shop.ask('What is the cheapest product?')
    assert a['status'] == 'answered' and a['rows'][0][0] == 'Geitost'


def test_order_as_a_noun_is_not_a_sort(shop):
    r = _plan(shop, 'List orders in descending order of freight.')
    assert r['status'] == 'plan' and r['plan']['sort'][0]['direction'] == 'desc'


def test_who_is_not_answered_with_another_row_s_key(shop):
    r = _plan(shop, 'Who placed order O1?')
    assert r['status'] == 'unsure' or not any(f.endswith('CustomerID') for f in r['plan']['select'])


def test_a_main_date_is_used_only_when_a_person_approved_it_and_the_question_names_none(shop):
    q = 'How many orders were placed in 1997?'
    assert _plan(shop, q)['status'] == 'unsure'                      # two dates: not guessed
    shop.set_main_date('orders', 'OrderDate', by='Ashish', note='an order is dated when it is placed')
    try:
        shop.new_conversation()
        a = shop.ask(q)
        assert a['status'] == 'answered' and a['rows'] == [[3]]
        assert a['provenance']['main_dates'][0]['column'] == 'OrderDate'
        shop.new_conversation()
        assert shop.ask('How many orders in 1998?')['rows'] == [[2]]
        # a word that names a date of its own still decides
        shop.new_conversation()
        assert shop.ask('How many orders were shipped in 1997?')['rows'] == [[3]]
        r = _plan(shop, 'How many orders were placed per year?')
        assert r['status'] == 'plan' and r['plan']['periods'][0]['field'].endswith('OrderDate')
    finally:
        shop.unset_main_date('orders', by='Ashish')
    assert _plan(shop, q)['status'] == 'unsure'


def test_a_main_date_must_be_an_approved_date(shop):
    with pytest.raises(store.ReviewValidation, match='not as a date'):
        shop.set_main_date('orders', 'Freight', by='Ashish')


def test_a_yes_no_column_named_as_what_the_rows_are_means_yes(shop):
    shop.new_conversation()
    a = shop.ask('Which products are discontinued?')
    assert a['status'] == 'answered' and [r[0] for r in a['rows']] == ['Geitost']


def test_a_value_is_found_wherever_it_is_in_the_table(tmp_path):
    # the only "green" row is far down the table: it must still be found, in that column only
    src = tmp_path / 'src'; src.mkdir()
    with open(src / 'trips.csv', 'w', newline='') as f:
        w = csv.writer(f); w.writerow(['trip_id', 'color', 'payment', 'pickup_borough', 'dropoff_borough'])
        for i in range(6000):
            w.writerow(['T%d' % i, 'green' if i == 5999 else 'yellow', 'cash' if i % 2 else 'card',
                        'Bronx' if i % 3 == 0 else 'Queens', 'Bronx' if i % 5 == 0 else 'Queens'])
    ws = binggio.Workspace.create(tmp_path / 'ws'); ws.add_csv_folder('T', src); ws.profile(); ws.discover()
    cid = store.list_roles(ws.root, limit=50)['items'][0]['connection_id']
    for c, r in (('trip_id', 'PRIMARY_KEY_CANDIDATE'), ('color', 'CLASSIFICATION'), ('payment', 'CLASSIFICATION'),
                 ('pickup_borough', 'CLASSIFICATION'), ('dropoff_borough', 'CLASSIFICATION')):
        store.decide_column(ws.root, cid, 'trips', c, action='approve', actor='t', note='t', expected_revision=0, role=r)
    for q, rows in (('How many green trips are there?', [[1]]), ('How many trips were paid in cash?', [[3000]]),
                    ('How many trips were picked up in the Bronx?', [[2000]]), ('How many trips were dropped off in the Bronx?', [[1200]])):
        ws.new_conversation()
        a = ws.ask(q)
        assert a['status'] == 'answered' and a['rows'] == rows, (q, a.get('message'))
    assert planner.plan_question(ws.root, 'How many trips were there in the Bronx?')['status'] == 'unsure'


def test_having_an_amount_means_more_than_zero_and_no_amount_means_zero(shop):
    shop.new_conversation()
    assert shop.ask('How many orders have a freight?')['rows'] == [[6]]
    r = _plan(shop, 'How many orders with no freight?')
    assert r['status'] == 'plan' and r['plan']['filters'] == [dict(field=r['plan']['filters'][0]['field'], op='eq', value=0)]


def test_a_calculation_a_person_approved_is_used_like_a_column(shop):
    q = 'What is the total shipping cost?'
    assert _plan(shop, q)['status'] == 'unsure'
    shop.add_calculation('shipping cost', 'orders', 'Freight * 2 + 1', words=['shipping costs'], by='Ashish', note='test formula')
    try:
        shop.new_conversation()
        a = shop.ask(q)
        assert a['status'] == 'answered' and a['rows'] == [[426.0]]      # (10+20+...+60)*2 + 6*1
    finally:
        shop.remove_calculation('shipping cost', 'orders', by='Ashish')
    assert _plan(shop, q)['status'] == 'unsure'


@pytest.mark.parametrize('formula, why', [
    ('Freight * OrderDate', 'number columns only'), ('Freight * (2', 'brackets'), ('Freight; DROP TABLE', 'only'),
    ('Freight Freight', 'without'), ('2 * 3', 'at least one column')])
def test_a_formula_uses_only_number_columns_and_arithmetic(shop, formula, why):
    with pytest.raises((store.ReviewValidation, store.ReviewConflict), match=why):
        shop.add_calculation('odd', 'orders', formula, by='Ashish')


def test_a_percentage_is_the_share_of_rows_that_meet_one_condition(shop):
    shop.new_conversation()
    a = shop.ask('What percentage of customers are in Germany?')
    assert a['status'] == 'answered' and a['rows'] == [[50.0]]
    r = _plan(shop, 'What percentage of customers in Germany are in Spain?')
    assert r['status'] == 'unsure'


def test_these_follows_the_rows_of_the_earlier_answer(shop):
    shop.new_conversation()
    assert shop.ask('How many customers are in Germany?')['rows'] == [[2]]
    a = shop.ask('How many of these customers have an order?')
    assert a['status'] == 'answered' and a['rows'] == [[2]] and a['plan']['cohort'] == 'active'
    # a grouped answer keeps the rows it counted, so "these" can follow it too
    shop.new_conversation()
    assert shop.ask('How many customers by country?')['status'] == 'answered'
    assert shop.ask('How many of these customers have an order?')['rows'] == [[3]]
    # "these" are customers; a question about other rows is not answered with them
    a = shop.ask('How many of these orders have a freight?')
    assert a['status'] != 'answered'
