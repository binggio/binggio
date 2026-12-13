from binggio.registry.autonomy import _name_words, _role_check


def _col(name, **kw):
    c = {'name': name, 'semantic_role_candidate': 'MEASURE', 'role_confidence_label': 'high',
         'observed_type': 'integer', 'missing_count': 0, 'findings': []}
    c.update(kw)
    return c


PROFILE = {'sample_complete': True, 'sample_rows': 500, 'table_findings': []}


def test_measure_names_match_whole_words_only():
    assert _name_words('Country') == {'country'}
    assert {'total', 'amount'} <= _name_words('TotalAmount')
    assert 'count' in _name_words('dock_count')
    assert 'count' not in _name_words('account_id')


def test_country_ids_are_not_approved_as_a_measure():
    role, reasons = _role_check(PROFILE, _col('Country'))
    assert role == 'MEASURE' and 'No clear measure naming evidence' in reasons


def test_a_measure_whose_values_match_another_key_is_held_back():
    role, reasons = _role_check(PROFILE, _col('total_count'), links_elsewhere=True)
    assert any('another table' in r for r in reasons)
    assert _role_check(PROFILE, _col('total_count'))[1] == []
