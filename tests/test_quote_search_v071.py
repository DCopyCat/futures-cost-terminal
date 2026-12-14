"""Search must locate the same contract in the quote card and cost table."""
import pytest

from test_app_quotes_v070 import assert_clean, desk  # Shared isolated, offline desk fixture.


@pytest.mark.parametrize('query, expected_prefix', [
    (' 葵花籽油 ', 'SO'),
    (' so ', 'SO'),
    ('ＳＯ　２７０５', 'SO2705'),
    ('葵花籽油   so', 'SO'),
])
def test_quote_search_matches_names_codes_and_normalized_text(desk, query, expected_prefix):
    app, _, _ = desk
    app.run()
    app.text_input(key='quote_search').set_value(query).run()
    assert_clean(app)
    assert app.text_input(key='cost_search').value == query
    contracts = app.dataframe[0].value['合约'].tolist()
    assert contracts and all(contract.startswith(expected_prefix) for contract in contracts)
    assert all(expected_prefix in option for option in app.selectbox(key='quote_contract').options)
    assert 'SO2705' in app.code[0].value


def test_cost_table_search_updates_quote_and_keeps_contract_when_cleared(desk):
    app, _, _ = desk
    app.run()
    initial_count = len(app.dataframe[0].value)
    app.text_input(key='cost_search').set_value(' ｓｏ ２７０９ ').run()
    assert_clean(app)
    assert app.text_input(key='quote_search').value == ' ｓｏ ２７０９ '
    assert app.dataframe[0].value['合约'].tolist() == ['SO2709']
    assert app.selectbox(key='quote_contract').value == 'CZCE:so2709'
    assert 'SO2709' in app.code[0].value

    app.text_input(key='cost_search').set_value('').run()
    assert_clean(app)
    assert app.text_input(key='quote_search').value == ''
    assert len(app.dataframe[0].value) == initial_count
    assert app.selectbox(key='quote_contract').value == 'CZCE:so2709'
    assert 'SO2709' in app.code[0].value


def test_search_no_results_removes_old_quote_and_recovers_selection(desk):
    app, _, _ = desk
    app.run()
    app.text_input(key='quote_search').set_value('SO').run()
    app.selectbox(key='quote_contract').select('CZCE:so2707').run()
    app.text_input(key='cost_search').set_value('不存在的品种999').run()
    assert_clean(app)
    assert app.text_input(key='quote_search').value == '不存在的品种999'
    assert not any(box.key == 'quote_contract' for box in app.selectbox)
    assert not app.code, 'A zero-result query must not retain the previous client quote.'
    assert not any(button.key == 'summary_export' for button in app.get('download_button'))
    assert any('当前筛选下没有可报价' in item.value for item in app.info)

    app.text_input(key='quote_search').set_value('SO').run()
    assert_clean(app)
    assert app.text_input(key='cost_search').value == 'SO'
    assert app.selectbox(key='quote_contract').value == 'CZCE:so2707'
    assert 'SO2707' in app.code[0].value


def test_search_preserves_exchange_filter(desk):
    app, _, _ = desk
    app.run()
    app.selectbox(key='quote_market').select('SHFE').run()
    app.text_input(key='cost_search').set_value('SO2705').run()
    assert_clean(app)
    assert app.selectbox(key='quote_market').value == 'SHFE'
    assert not any(box.key == 'quote_contract' for box in app.selectbox)
    assert not app.code
