"""0.3.0: questions planned by Binggio's own rules, with no model. Either a plan that the normal
checks accept, or "not sure" with the reason. Never a guess."""
import pytest
import binggio

from binggio.engine import planner


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    for k in ('BINGGIO_LLM_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'BINGGIO_PHASE10_LLM_API_KEY', 'BINGGIO_PLANNER'):
        monkeypatch.delenv(k, raising=False)


def _ask(ws, q):
    ws.new_conversation()
    return ws.ask(q)


@pytest.mark.parametrize('question, rows', [
    ('How many loans are there?', [[100]]),
    ('How many customers are in the RETAIL segment?', [[30]]),
    ('How many customers are in the RETAIL or PREMIUM segment?', [[60]]),
    ('How many customers are not in the RETAIL segment?', [[90]]),
    ('What is the outstanding exposure?', [[479250000.0]]),
    ('What is the average and maximum outstanding balance?', [[4792500.0, 9000000.0]]),
])
def test_simple_questions_are_answered_without_a_model(demo, question, rows):
    a = _ask(demo, question)
    assert a['status'] == 'answered', a.get('message')
    assert a['pipeline']['planned_by'] == 'rules' and a['provenance']['planned_by'] == 'rules'
    assert a['rows'] == rows


def test_groups_and_rankings(demo):
    a = _ask(demo, 'How many customers are there in each segment?')
    assert sorted(a['rows']) == [['CORPORATE', 30], ['PREMIUM', 30], ['RETAIL', 30], ['STANDARD', 30]]
    a = _ask(demo, 'Show the top 5 loans by outstanding balance')
    assert a['status'] == 'answered' and len(a['rows']) == 5
    balances = [r[-1] for r in a['rows']]
    assert balances == sorted(balances, reverse=True)
    a = _ask(demo, 'List customer names sorted by name')
    names = [r[0] for r in a['rows']]
    assert a['status'] == 'answered' and names == sorted(names)


@pytest.mark.parametrize('question, why', [
    ('Which customers churned last quarter?', 'churned'),                 # a word it cannot place
    ('How many customers have both RETAIL and PREMIUM segments?', ''),     # across rows, not one row
    ('How many loans per galaxy?', 'galaxy'),                              # a word it cannot place
    ('What is the average balance of loans with more than the average?', ''),
])
def test_not_sure_is_said_never_guessed(demo, question, why):
    r = planner.plan_question(demo.root, question)
    assert r['status'] == 'unsure'
    assert why in r['reason'].lower() or why == ''
    a = _ask(demo, question)
    assert a['status'] == 'refused' and a['code'] == 'MODEL_NOT_CONFIGURED' and 'rather than guess' in a['message']


def test_a_value_is_used_only_when_found_in_the_data(demo):
    r = planner.plan_question(demo.root, 'How many customers are in the "GOLD PLUS" segment?')
    assert r['status'] == 'unsure' and 'not found' in r['reason']


def test_a_value_in_several_columns_is_asked_about(demo):
    r = planner.plan_question(demo.root, 'How many records are RETAIL?')
    assert r['status'] == 'unsure' and 'occurs in' in r['reason'] and len(r['choices']) > 1


def test_rules_only_mode_never_calls_a_model(demo, monkeypatch):
    monkeypatch.setenv('BINGGIO_PLANNER', 'rules')
    assert _ask(demo, 'How many loans are there?')['status'] == 'answered'
    a = _ask(demo, 'Which customers churned last quarter?')
    assert a['status'] == 'refused' and a['code'] == 'NOT_SURE'


def test_model_mode_keeps_the_old_behaviour(demo, monkeypatch):
    monkeypatch.setenv('BINGGIO_PLANNER', 'model')
    a = _ask(demo, 'How many loans are there?')
    assert a['status'] == 'refused' and a['code'] == 'MODEL_NOT_CONFIGURED'


def test_every_rules_plan_passes_the_same_validator(demo):
    from binggio.context.context import approved_context
    from binggio.engine import core
    u = core.Universe(approved_context(demo.root))
    for q in ('How many loans are there?', 'What is the total outstanding balance by loan product?',
              'Show the top 5 loans by outstanding balance'):
        r = planner.plan(q, u, project=demo.root)
        assert r['status'] == 'plan'
        core.validate(r['plan'], u)   # raises if the plan is not acceptable


def test_new_question_types(demo):
    # never / have: whether a related row exists
    assert _ask(demo, 'How many customers never complained?')['rows'] == [[20]]
    assert _ask(demo, 'How many customers have complaints?')['rows'] == [[100]]
    # compared with a total
    a = _ask(demo, 'How many loans have an outstanding balance above the average outstanding balance?')
    assert a['status'] == 'answered' and a['rows'] == [[50]]
    # a condition on a count
    r = planner.plan_question(demo.root, 'Which segments have more than 25 customers?')
    assert r['status'] == 'plan' and r['plan']['having'] == [{'alias': 'count_value', 'op': 'gt', 'value': 25}]
    assert sorted(_ask(demo, 'Which segments have more than 25 customers?')['rows']) == \
        [['CORPORATE', 30], ['PREMIUM', 30], ['RETAIL', 30], ['STANDARD', 30]]
    assert _ask(demo, 'Which segments have more than 30 customers?')['rows'] == []


def test_approved_terms_are_applied_and_match_the_saved_answer(demo):
    """"delinquent" is an approved business term: the rules apply it, with the same rows as the saved plan."""
    import json
    from pathlib import Path
    gold = {g['id']: g for g in json.loads((Path(__file__).parent / 'golden' / 'demo_plans.json').read_text())}
    g = next(x for x in gold.values() if x['question'] == 'total outstanding of delinquent loans by product')
    a = _ask(demo, 'What is the total outstanding balance of all delinquent loans for each loan product?')
    assert a['status'] == 'answered' and a['pipeline']['planned_by'] == 'rules'
    assert {r[0]: r[1] for r in a['rows']} == g['expected']
    r = planner.plan_question(demo.root, 'Which loans are both restructured and delinquent? Highest outstanding balance first.')
    assert r['status'] == 'plan' and len(r['plan']['terms']) == 2 and r['plan']['limit'] == 200   # an order, not the top one


# ---------------------------------------------------------------- 0.3.0 time questions

@pytest.fixture
def on_15_july_2024(monkeypatch):
    monkeypatch.setenv('BINGGIO_TODAY', '2024-07-15')


def _filters(plan):
    return [(f['field'].split('::')[-1], f['op'], f['value']) for f in plan['filters']]


@pytest.mark.parametrize('question, window, rows', [
    ('How many loans were originated in 2023?', ('2023-01-01', '2024-01-01'), [[52]]),
    ('How many loans were originated in March 2024?', ('2024-03-01', '2024-04-01'), [[5]]),
    ('How many loans were originated in Q1 2024?', ('2024-01-01', '2024-04-01'), [[13]]),
    ('How many loans were originated in the first quarter of 2024?', ('2024-01-01', '2024-04-01'), [[13]]),
    ('How many loans were originated last month?', ('2024-06-01', '2024-07-01'), [[5]]),
    ('How many loans were originated this year?', ('2024-01-01', '2024-07-16'), [[28]]),
    ('How many loans were originated in the last 6 months?', ('2024-01-16', '2024-07-16'), None),
    ('How many loans were originated year to date?', ('2024-01-01', '2024-07-16'), [[28]]),
])
def test_time_windows_end_on_the_first_day_left_out(demo, on_15_july_2024, question, window, rows):
    # the end is the first day not included, so a time on the last day (2024-03-31T18:00) stays in
    r = planner.plan_question(demo.root, question)
    assert r['status'] == 'plan', r.get('reason')
    assert _filters(r['plan']) == [('origination_date', 'gte', window[0]), ('origination_date', 'lt', window[1])]
    a = _ask(demo, question)
    assert a['status'] == 'answered' and a['pipeline']['planned_by'] == 'rules'
    if rows:
        assert a['rows'] == rows


def test_totals_per_period(demo, on_15_july_2024):
    a = _ask(demo, 'How many loans were originated per quarter?')
    assert a['status'] == 'answered', a.get('message')
    assert a['rows'][:2] == [['2023-Q1', 12], ['2023-Q2', 13]] and sum(r[1] for r in a['rows']) == 100
    a = _ask(demo, 'How many loans per year of origination date?')
    assert a['rows'] == [['2023', 52], ['2024', 48]]
    # the date the question already limits is the one grouped by
    r = planner.plan_question(demo.root, 'What is the average outstanding balance of loans originated in 2024 by quarter?')
    assert r['plan']['periods'] == [{'field': 'conn_31ca3d841ed240::loan_accounts::origination_date', 'grain': 'quarter', 'alias': 'quarter'}]
    a = _ask(demo, 'Compare the number of loans originated in 2023 vs 2024')
    assert a['rows'] == [['2023', 52], ['2024', 48]]


@pytest.mark.parametrize('question, why', [
    ('How many loans per month?', 'several'),                       # origination or maturity date
    ('How many loans were originated in the last year?', 'could mean'),
    ('How many loans per week?', 'week'),
    ('How many loans were originated in 2019 vs 2024?', 'not next to each other'),
    ('How many loans in May?', 'may'),                                # which year
])
def test_time_questions_that_could_mean_two_things_are_asked_back(demo, on_15_july_2024, question, why):
    r = planner.plan_question(demo.root, question)
    assert r['status'] == 'unsure' and why in r['reason'].lower(), r


def test_a_period_needs_iso_dates_and_says_so(demo):
    from binggio.engine import core
    from binggio.context.context import approved_context
    u = core.Universe(approved_context(demo.root))
    L = 'conn_31ca3d841ed240::loan_accounts'
    plan = {'entity': L, 'select': [], 'filters': [], 'exists': [], 'aggregate': [{'fn': 'count', 'field': None, 'alias': 'n'}],
            'group_by': [], 'sort': [], 'limit': 50, 'cohort': None, 'latest': None,
            'periods': [{'field': L + '::outstanding_balance', 'grain': 'month', 'alias': 'month'}]}
    with pytest.raises(core.Blocked, match='date'):
        core.validate(plan, u)


# ---------------------------------------------------------------- checks from the wrong answers on Spider's training databases

def test_a_column_that_repeats_cannot_be_approved_as_a_key(demo):
    from binggio.registry import store as reg
    with pytest.raises(reg.ReviewValidation, match='repeats'):
        reg.decide_column(demo.root, 'conn_31ca3d841ed240', 'loan_repayments', 'loan_id', action='approve', actor='t',
                          note='test', expected_revision=0, role='PRIMARY_KEY_CANDIDATE')


def test_plural_words_ending_in_us_keep_their_stem():
    from binggio.engine.core import _cstem
    assert _cstem('campuses') == _cstem('campus') == 'campus'
    assert _cstem('statuses') == _cstem('status') == 'status'
    assert _cstem('loans') == 'loan' and _cstem('addresses') == 'address'


@pytest.mark.parametrize('question, why', [
    # two different rows, not one row with both values
    ('Which loan products have both loans with outstanding balance above 400000 and loans with outstanding balance below 10000?', 'cannot be above'),
    # a cut-off question
    ('How many loans have an outstanding balance above 1000 and', 'stop in the middle'),
])
def test_questions_that_read_two_ways_are_not_answered(demo, question, why):
    r = planner.plan_question(demo.root, question)
    assert r['status'] == 'unsure' and why in r['reason'], r



# ---------------------------------------------------------------- suggested rewordings

def test_a_refusal_comes_with_rewordings_the_rules_can_answer(demo, on_15_july_2024):
    a = demo.ask('How many loans per month?')
    assert a['status'] == 'refused'
    assert [s['question'] for s in a['suggestions']] == ['How many loans per month of maturity date?',
                                                         'How many loans per month of origination date?']
    for s in a['suggestions']:                       # each one really is answered by the rules
        r = _ask(demo, s['question'])
        assert r['status'] == 'answered' and r['pipeline']['planned_by'] == 'rules'
    r = planner.plan_question(demo.root, 'How many loans were originated in the last year?')
    assert [s['question'] for s in r['suggestions']] == ['How many loans were originated last year?',
                                                         'How many loans were originated in the past year?']
    r = planner.plan_question(demo.root, 'Give me the number of loans')
    assert [s['question'] for s in r['suggestions']] == ['The number of loans']


def test_meaning_words_are_never_dropped_or_respelled(demo):
    r = planner.plan_question(demo.root, 'How many loans are not closed?')
    assert all('not' in s['question'].lower() for s in r.get('suggestions', []))


def test_a_choice_is_offered_whole_or_not_at_all():
    # offering only the readings that happen to plan would hide the others
    class E:
        reason = '"id" could mean a.id, b.id'
        choices = ['a.id', 'b.id']
    import types
    calls = []
    real = planner.plan

    def fake(q, u, project=None, prior=None, suggest=True):
        calls.append(q)
        return {'status': 'plan', 'plan': {}, 'shape': 'list', 'verified_literals': {}} if 'a id' in q else {'status': 'unsure', 'reason': '', 'choices': []}
    planner.plan = fake
    try:
        u = types.SimpleNamespace(fields={}, tables={})
        assert planner.suggestions('What is the id of x?', u, None, E()) == []
    finally:
        planner.plan = real


# ---------------------------------------------------------------- taught words

@pytest.fixture
def open_demo(tmp_path):
    return binggio.Workspace.demo(tmp_path / 'bank', locked=False)


def test_a_taught_word_is_used_says_so_and_can_be_revoked(open_demo):
    ws, q = open_demo, 'How many punters are in the PREMIUM segment?'
    a = ws.ask(q)
    assert a['status'] == 'refused' and a['unknown_words'] == ['punters']
    r = ws.teach_word('punters', 'customer_master', by='Ashish', note='our word for customers')
    assert r['status'] == 'approved' and r['actor'] == 'Ashish'
    ws.new_conversation()
    a = ws.ask(q)
    assert a['status'] == 'answered' and a['pipeline']['planned_by'] == 'rules' and a['rows'] == [[30]]
    assert a['provenance']['taught_words'][0]['word'] == 'punters'
    ws.forget_word('punters', by='Ashish')
    ws.new_conversation()
    assert ws.ask(q)['status'] == 'refused'


def test_words_that_shape_a_question_cannot_be_taught(open_demo):
    from binggio.registry import store
    for w in ('not', 'per', 'last', 'most', 'each'):
        with pytest.raises(store.ReviewValidation, match='fixed meaning'):
            open_demo.teach_word(w, 'customer_master', by='Ashish')


def test_a_word_cannot_make_an_unapproved_column_usable(open_demo):
    from binggio.registry import store
    with pytest.raises(store.ReviewConflict, match='not approved'):
        open_demo.teach_word('gadget age', 'branch_devices', 'age_months', by='Ashish')


def test_one_meaning_per_word(open_demo):
    from binggio.registry import store
    open_demo.teach_word('punters', 'customer_master', by='Ashish')
    with pytest.raises(store.ReviewConflict, match='already has an approved meaning'):
        open_demo.teach_word('punters', 'customer_segments', by='Ashish')


# ---------------------------------------------------------------- built-in business words

def test_a_built_in_word_is_used_only_when_it_reaches_one_thing_and_is_shown(demo):
    # the bank has customer_master and account_holders: "borrowers" could be either, so it is asked
    r = planner.plan_question(demo.root, 'How many borrowers are there?')
    assert r['status'] == 'unsure' and 'customer_master' in r['reason'] and 'account_holders' in r['reason']
    assert [s['question'] for s in r['suggestions']] == ['How many customer master are there?', 'How many account holders are there?']


def test_built_in_words_on_a_small_schema(tmp_path):
    import csv
    from binggio.registry import store
    src = tmp_path / 'shop'
    src.mkdir()
    with open(src / 'customers.csv', 'w', newline='') as f:
        w = csv.writer(f); w.writerow(['customer_id', 'customer_name', 'city'])
        for i, (n, c) in enumerate([('Asha', 'Pune'), ('Ravi', 'Delhi'), ('Meera', 'Pune')], 1):
            w.writerow(['C%d' % i, n, c])
    ws = binggio.Workspace.create(tmp_path / 'ws')
    ws.add_csv_folder('Shop', src)
    ws.profile(); ws.discover()
    cid = store.list_roles(ws.root, limit=50)['items'][0]['connection_id']
    for c, r in (('customer_id', 'PRIMARY_KEY_CANDIDATE'), ('customer_name', 'TEXT'), ('city', 'CLASSIFICATION')):
        store.decide_column(ws.root, cid, 'customers', c, action='approve', actor='t', note='t', expected_revision=0, role=r)
    for q in ('How many clients are there?', 'How many borrowers are in Pune?'):
        ws.new_conversation()
        a = ws.ask(q)
        assert a['status'] == 'answered', a.get('message')
        assert a['provenance']['builtin_words'][0]['read_as'] == 'customer'
    assert a['rows'] == [[2]]
    # a team's own word wins over the built-in one
    ws.teach_word('clients', 'customers', 'city', by='test', note='in this test, clients means cities')
    ws.new_conversation()
    assert 'builtin_words' not in (ws.ask('How many clients are there?').get('provenance') or {})


# ---------------------------------------------------------------- a team's glossary

GLOSSARY = '''word,means,note
punters,customer_master,trading desk word
npa,delinquent
not,customer
ghosts,no_such_table.col
punters,branches
'''


def test_a_glossary_is_previewed_with_reasons_then_approved_and_used(open_demo):
    ws = open_demo
    r = ws.load_glossary(GLOSSARY)
    assert [(a['word'], a['kind']) for a in r['accepted']] == [('punters', 'table'), ('npa', 'synonym')]
    why = {x['row']: x['why'] for x in r['rejected']}
    assert 'fixed meaning' in why[3] and 'no approved column' in why[4] and 'already means customer_master' in why[5]
    assert ws.glossaries() == []                          # nothing is saved by a preview
    out = ws.load_glossary(GLOSSARY, by='Ashish', name='Desk words', approve=True)
    assert out == {'status': 'approved', 'name': 'Desk words', 'entries': 2, 'rejected': 3}
    ws.new_conversation()
    a = ws.ask('How many punters are in the PREMIUM segment?')
    assert a['status'] == 'answered' and a['rows'] == [[30]]
    assert a['provenance']['taught_words'][0]['source'] == 'glossary "Desk words"'
    ws.remove_glossary('Desk words', by='Ashish')
    ws.new_conversation()
    assert ws.ask('How many punters are in the PREMIUM segment?')['status'] == 'refused'


def test_a_word_taught_on_its_own_wins_over_a_glossary(open_demo):
    ws = open_demo
    ws.load_glossary('word,means\npunters,customer_master\n', by='Ashish', name='g', approve=True)
    ws.teach_word('punters', 'customer_segments', by='Ashish')
    ws.new_conversation()
    a = ws.ask('How many punters are there?')
    assert a['provenance']['taught_words'][0]['means'] == 'customer_segments'


def test_two_glossaries_cannot_disagree(open_demo):
    from binggio.registry import store
    open_demo.load_glossary('word,means\npunters,customer_master\n', by='A', name='one', approve=True)
    with pytest.raises(store.ReviewConflict, match='means customer_master'):
        open_demo.load_glossary('word,means\npunters,branches\n', by='A', name='two', approve=True)


def test_domain_packs_follow_the_names(demo):
    from binggio.engine import core
    from binggio.context.context import approved_context
    packs = planner.active_packs(core.Universe(approved_context(demo.root)))
    assert 'general' in packs and 'banking' in packs and 'healthcare' not in packs


# ---------------------------------------------------------------- names written as one word, word forms

def _small(tmp_path, tables, roles):
    """A small approved workspace from CSV tables (for testing the reading of words only)."""
    import csv
    from binggio.registry import store
    src = tmp_path / 'src'
    src.mkdir()
    for name, (cols, rows) in tables.items():
        with open(src / (name + '.csv'), 'w', newline='') as f:
            w = csv.writer(f); w.writerow(cols); w.writerows(rows)
    ws = binggio.Workspace.create(tmp_path / 'ws')
    ws.add_csv_folder('Data', src)
    ws.profile(); ws.discover()
    cid = store.list_roles(ws.root, limit=50)['items'][0]['connection_id']
    for (t, c), r in roles.items():
        store.decide_column(ws.root, cid, t, c, action='approve', actor='t', note='t', expected_revision=0, role=r)
    return ws


def test_glued_names_and_one_word_synonyms(tmp_path):
    ws = _small(tmp_path, {
        'Highschooler': (['ID', 'name', 'grade'], [[1, 'Asha', 9], [2, 'Ravi', 10], [3, 'Meera', 9]]),
        'flights': (['flno', 'DestAirport', 'SourceAirport'], [[1, 'APG', 'ABR'], [2, 'APG', 'ABI'], [3, 'ABR', 'APG']]),
    }, {('Highschooler', 'ID'): 'PRIMARY_KEY_CANDIDATE', ('Highschooler', 'name'): 'TEXT', ('Highschooler', 'grade'): 'MEASURE',
        ('flights', 'flno'): 'PRIMARY_KEY_CANDIDATE', ('flights', 'DestAirport'): 'CLASSIFICATION', ('flights', 'SourceAirport'): 'CLASSIFICATION'})
    a = ws.ask('How many high schoolers are there?')                  # Highschooler, written as two words
    assert a['status'] == 'answered' and a['rows'] == [[3]], a.get('message')
    ws.new_conversation()
    a = ws.ask('How many flights are arriving at APG?')               # "arriving": only DestAirport has "dest"
    assert a['status'] == 'answered' and a['rows'] == [[2]], a.get('message')
    assert a['provenance']['builtin_words'][0]['read_as'] == 'dest'


def test_movies_are_movies_not_movys():
    from binggio.engine.core import _cstem
    assert _cstem('movies') == 'movie' and _cstem('cities') == 'city'


def test_people_who_share_a_name_are_counted_apart(tmp_path):
    ws = _small(tmp_path, {
        'Student': (['ID', 'name'], [[1, 'Gabriel'], [2, 'Gabriel'], [3, 'Asha']]),
        'Friend': (['student_id', 'friend_id'], [[1, 3], [1, 2], [2, 3], [3, 1]]),
    }, {('Student', 'ID'): 'PRIMARY_KEY_CANDIDATE', ('Student', 'name'): 'TEXT',
        ('Friend', 'student_id'): 'FOREIGN_KEY_CANDIDATE'})
    from binggio.discovery import store as graph
    from binggio.registry import store
    for e in graph.all_edges(ws.root):
        if e['child_table'] == 'Friend' and e['child_column'] == 'student_id':
            store.decide_relationship(ws.root, e.get('edge_id') or e['id'], action='approve', actor='t', note='t',
                                      expected_revision=0, cardinality='many_to_one')
    a = ws.ask('Show the names of students who have at least 2 friends.')
    assert a['status'] == 'answered', a.get('message')
    assert [r[-2] for r in a['rows']] == ['Gabriel']                  # one Gabriel has 2 friends; the other has 1


def test_rows_tied_for_the_top_are_all_shown(tmp_path):
    ws = _small(tmp_path, {'concert': (['concert_id', 'name', 'year'], [[1, 'A', 2014], [2, 'B', 2014], [3, 'C', 2015], [4, 'D', 2015], [5, 'E', 2016]])},
                {('concert', 'concert_id'): 'PRIMARY_KEY_CANDIDATE', ('concert', 'name'): 'TEXT', ('concert', 'year'): 'CLASSIFICATION'})
    a = ws.ask('Show the year with the most concerts.')
    assert a['status'] == 'answered', a.get('message')
    assert sorted(r[0] for r in a['rows']) == ['2014', '2015'] or sorted(r[0] for r in a['rows']) == [2014, 2015]
    assert 'share the top value' in a['provenance']['ties']
