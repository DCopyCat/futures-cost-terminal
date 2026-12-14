"""Offline end-to-end checks for the quotation desk's user journeys."""
from datetime import datetime
from pathlib import Path
import shutil
import socket

import pytest
from streamlit.testing.v1 import AppTest

import core
import cne_runner
import exchange_fee_provider
import quote_engine


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """Every UI test gets its own data/settings/report directories and clock."""
    data = tmp_path / 'data'
    data.mkdir()
    for filename in (
        'contracts.csv', 'company_fees.csv', 'exchange_fee_seed_20261110.csv',
        'historical_company_margin.csv', 'historical_exchange_margin.csv',
    ):
        shutil.copy2(ROOT / 'data' / filename, data / filename)
    shutil.copytree(ROOT / 'data' / 'history', data / 'history')
    shutil.copytree(ROOT / 'templates', tmp_path / 'templates')
    (tmp_path / 'VERSION').write_text('0.7.0-ui-test\n', encoding='utf-8')
    monkeypatch.setattr(core, 'BASE', tmp_path)
    monkeypatch.setattr(core, 'DATA', data)
    monkeypatch.setattr(core, 'OUT', tmp_path / 'reports')
    monkeypatch.setattr(cne_runner, 'CNE_CONFIG', tmp_path / 'lake' / 'config.toml')
    monkeypatch.setattr(cne_runner, 'LOG_DIR', tmp_path / 'logs')
    monkeypatch.setattr(quote_engine, '_today', lambda: '2026-12-14')

    # Keep the clock deterministic while using the real quotation and report code.
    build_offline = quote_engine.build_offline_quotes
    monkeypatch.setattr(quote_engine, 'build_offline_quotes',
        lambda specs, refs, multiple=5.0, as_of_date=None:
            build_offline(specs, refs, multiple=multiple, as_of_date='2026-12-14'))
    generate = core.generate
    def generate_at_fixture_date(api, **kwargs):
        kwargs['now'] = datetime(2026, 12, 14, 10, 0, tzinfo=core.TZ)
        return generate(api, **kwargs)
    monkeypatch.setattr(core, 'generate', generate_at_fixture_date)

    def no_network(*args, **kwargs):
        raise AssertionError('UI regression tests must not access market-data services')
    monkeypatch.setattr(socket, 'create_connection', no_network)
    monkeypatch.setattr(cne_runner, 'refresh_daily', no_network)

    # Simulate a valid partial refresh, including explicit retained-market status.
    refresh_calls = []
    def refresh(path):
        refresh_calls.append(path)
        return {'contracts': 36, 'varieties': 25,
                'fresh_markets': ['SHFE', 'INE', 'DCE', 'CZCE', 'CFFEX'],
                'retained_markets': ['GFEX'], 'missing_markets': [], 'partial': True,
                'status': '5所更新、1所历史保留、0所缺失'}
    monkeypatch.setattr(exchange_fee_provider, 'refresh_from_akshare', refresh)
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30)
    return app, refresh_calls, tmp_path


def assert_clean(app):
    assert not app.exception, [e.message for e in app.exception]


def test_offline_amount_table_and_source_update_at_the_end(desk):
    app, calls, temporary = desk
    app.run()
    assert_clean(app)
    assert app.title[0].value == '先锋 · 一手成本'
    main_table = app.dataframe[0].value
    assert len(main_table.columns) == 9
    assert '先锋开仓估算（元/手）' in main_table.columns
    assert '交易所开仓（元/手）' in main_table.columns
    assert not any('PDF' in name or '费率更新' in name or '规则' in name for name in main_table.columns)
    # Blank variety placeholders must not inflate the specific-contract count.
    contract_count = sum(bool(str(value or '').strip()) for value in main_table['合约'])
    coverage = next(metric for metric in app.metric if metric.label == '合约覆盖')
    assert coverage.value == f'{contract_count} 个'
    assert (temporary / 'data' / 'company_overrides.csv').exists()

    last_section = app.main.get('expander')[-1]
    assert last_section.label == '来源、更新时间与数据诊断'
    assert [button.key for button in last_section.get('button')] == ['refresh_exchange_fee_ref']
    assert app.main.get('button')[-1].key == 'refresh_exchange_fee_ref'
    app.button(key='refresh_exchange_fee_ref').click().run()
    assert_clean(app)
    assert len(calls) == 1
    assert any('5所更新、1所历史保留、0所缺失' in item.value for item in app.success)


def test_input_price_multiplier_and_invalid_price_never_falls_back(desk):
    app, _, _ = desk
    app.run()
    app.text_input(key='quote_search').set_value('SO2705').run()
    app.checkbox(key='manual_quote_price').check().run()
    app.number_input(key='price_CZCE_so2705').set_value(10000.0).run()
    assert_clean(app)
    assert '100.00 元/手' in app.code[0].value
    assert '输入价 10000' in app.code[0].value
    assert 'SO2705' in app.code[0].value
    app.number_input(key='quote_multiple').set_value(4.0).run()
    assert_clean(app)
    assert '80.00 元/手' in app.code[0].value
    app.number_input(key='price_CZCE_so2705').set_value(0.0).run()
    assert_clean(app)
    assert '暂缺计算依据' in app.code[0].value
    assert '80.00 元/手' not in app.code[0].value
    assert '100.00 元/手' not in app.code[0].value


def test_demo_exports_empty_filter_and_return_to_real_mode(desk):
    app, _, temporary = desk
    app.run()
    app.button(key='demo_mode').click().run()
    assert_clean(app)
    assert any('演示模式' in warning.value for warning in app.warning)
    assert app.code[0].value.startswith('【演示数据，不用于报价】')
    export_labels = {button.proto.label for button in app.get('download_button')}
    assert {'下载当前报价表 CSV', '下载完整报价网页', '下载核验明细 CSV', '下载全部报告 ZIP'} <= export_labels
    assert not list((temporary / 'reports').glob('**/*')), 'Demo must not become a saved real report'
    app.selectbox(key='quote_scope').select('全部合约').run()
    assert_clean(app)
    app.text_input(key='quote_search').set_value('no_matching_contract').run()
    assert_clean(app)
    assert any('当前筛选下没有可报价' in info.value for info in app.info)
    app.button(key='leave_demo').click().run()
    assert_clean(app)
    assert not app.session_state['is_demo']
    assert 'report' not in app.session_state
