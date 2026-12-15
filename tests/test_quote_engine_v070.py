"""Money and evidence boundaries shared by interactive and exported quotes."""
import csv
import io
from copy import deepcopy

import pytest

from exchange_fee_provider import normalize_reference_rows
from quote_engine import (build_offline_quotes, money, prepare_quote_report,
                          quote_for_record, summary_csv_bytes, summary_rows)


def reference(symbol='j2701', rate=1, fixed=0, close_rate=1.4, day='2026-12-11', exchange='大连商品交易所'):
    return normalize_reference_rows([{
        '交易所名称': exchange, '合约代码': symbol,
        '手续费标准-开仓-万分之': rate / 10000 if rate is not None else None,
        '手续费标准-开仓-元': fixed,
        '手续费标准-平昨-万分之': rate / 10000 if rate is not None else None,
        '手续费标准-平昨-元': fixed,
        '手续费标准-平今-万分之': close_rate / 10000 if close_rate is not None else None,
        '手续费标准-平今-元': 0 if close_rate is not None else None,
        '手续费更新时间': day,
    }])


def record(**changes):
    return dict({'exchange': 'DCE', 'exchange_name': '大商所', 'variety': 'j',
        'variety_name': '焦炭', 'contract': 'j2701', 'is_main': '是',
        'settlement': 1927.5, 'settlement_date': '2026-12-11',
        'multiplier': 100, 'tick_size': 0.5, 'notional': 192750,
        'company_default_fee_amount': 134.925, 'company_fee_open': 134.925,
        'company_fee_close_today': None}, **changes)


def test_one_lot_estimate_is_five_times_exchange_not_historical_pdf():
    original = record()
    before = deepcopy(original)
    q = quote_for_record(original, reference_rows=reference())
    assert q['quote_exchange_open'] == 19.275
    assert q['quote_broker_open'] == 96.375
    assert money(q['quote_broker_open']) == '96.38'
    assert q['quote_broker_close_today'] == pytest.approx(134.925)
    assert q['quote_broker_close_yesterday'] == 96.375
    assert q['quote_tick_value'] == 50
    assert q['company_default_fee_amount'] == 134.925
    assert q['company_fee_close_today'] is None
    assert original == before
    assert '96.38 元/手' in q['quote_customer_text']
    assert '2026-12-11' in q['quote_customer_text']


def test_repricing_scales_ratio_once_and_keeps_flat_fee_constant():
    q = quote_for_record(record(), price=2000, multiple=4, reference_rows=reference())
    assert q['quote_exchange_open'] == 20
    assert q['quote_broker_open'] == 80
    assert '输入价 2000' in q['quote_customer_text']
    assert '5倍' not in q['quote_basis']
    flat = reference(rate=0, fixed=2, close_rate=0)
    assert quote_for_record(record(), reference_rows=flat, price=1)['quote_broker_open'] == 10
    assert quote_for_record(record(), reference_rows=flat, price=99999)['quote_broker_open'] == 10


def test_no_price_no_multiplier_and_unknown_fee_do_not_become_zero():
    refs = reference()
    assert quote_for_record(record(settlement=None), reference_rows=refs)['quote_broker_open'] is None
    assert quote_for_record(record(multiplier=None), reference_rows=refs)['quote_broker_open'] is None
    assert quote_for_record(record(), reference_rows=[])['quote_broker_open'] is None
    assert quote_for_record(record(), reference_rows=refs, price=0)['quote_broker_open'] is None
    assert quote_for_record(record(), reference_rows=refs, price=float('nan'))['quote_broker_open'] is None
    # A historical company PDF is not a fallback for an unknown exchange rule.
    assert quote_for_record(record(), reference_rows=[])['company_default_fee_amount'] == 134.925


def test_free_is_zero_and_missing_close_today_stays_missing():
    free = quote_for_record(record(), reference_rows=reference(rate=0, close_rate=0))
    assert free['quote_broker_open'] == 0
    assert free['quote_broker_close_today'] == 0
    assert '0.00 元/手' in free['quote_customer_text']
    no_close = quote_for_record(record(), reference_rows=reference(close_rate=None))
    assert no_close['quote_broker_close_today'] is None
    assert no_close['quote_broker_open'] == 96.375


def test_legacy_bad_unit_report_cannot_reappear_in_export():
    old = record(exchange_fee_reference_open=0.0019275,
                 exchange_fee_reference_updated='2026-12-11',
                 exchange_fee_reference_source='https://www.9qihuo.com/qihuoshouxufei')
    q = quote_for_record(old)
    assert q['quote_broker_open'] is None
    # An explicit safe source recalculates the same saved contract correctly.
    assert quote_for_record(old, reference_rows=reference())['quote_broker_open'] == 96.375


def test_source_dates_are_not_replaced_by_fetch_time(monkeypatch):
    monkeypatch.setattr('quote_engine._today', lambda: '2026-12-14')
    old = quote_for_record(record(settlement_date='2026-11-10'),
                          reference_rows=reference(day='2026-11-10'))
    assert old['quote_status'].startswith('历史')
    assert '2026-11-10 留存费率' in old['quote_customer_text']
    future = quote_for_record(record(), reference_rows=reference(day='2026-12-15'))
    assert future['quote_broker_open'] is None
    unknown_price_date = quote_for_record(record(settlement=None, settlement_date='',
        source_price=2000, source_price_date='', source_price_kind='上游参考价'),
        reference_rows=reference(), report_date='2026-12-14')
    assert unknown_price_date['quote_broker_open'] == 100
    assert unknown_price_date['quote_status'] == '价格日期待核'
    assert '价格日期待核' in unknown_price_date['quote_customer_text']


def test_only_current_company_parameters_supply_margin():
    historical = record(historical_company_long_pct=14, historical_company_one_lot=26985)
    q = quote_for_record(historical, reference_rows=reference())
    assert q['quote_company_margin'] is None
    old_override = record(company_margin_long_pct=14, company_margin_source='旧公司覆盖项（未按报告交易日复核）')
    assert quote_for_record(old_override, reference_rows=reference())['quote_company_margin'] is None
    current = record(company_margin_long_pct=14, company_margin_source='2026-12-11公司同日CSV')
    q = quote_for_record(current, reference_rows=reference(), price=2000)
    assert q['quote_company_margin'] == pytest.approx(28000)


def test_offline_fixed_fees_work_and_so_needs_a_real_input_price():
    specs = [{'exchange': 'DCE', 'variety': 'a', 'variety_name': '豆一', 'multiplier': 10, 'tick_size': 1},
             {'exchange': 'CZCE', 'variety': 'so', 'variety_name': '葵花籽油', 'multiplier': 20, 'tick_size': 1},
             {'exchange': 'GFEX', 'variety': 'lc', 'variety_name': '碳酸锂', 'multiplier': 1, 'tick_size': 50}]
    refs = reference(symbol='a2701', rate=0, fixed=2, close_rate=0)
    rows = build_offline_quotes(specs, refs, as_of_date='2026-12-14')
    a = next(r for r in rows if r['variety'] == 'a')
    assert a['quote_broker_open'] == 10 and a['quote_price'] is None
    so = [r for r in rows if r['variety'] == 'so']
    assert len(so) == 4
    assert {r['contract'] for r in so} == {'so2705', 'so2707', 'so2709', 'so2711'}
    assert all(r['quote_broker_open'] is None for r in so)
    assert all(r['is_main'] == '待核' for r in rows)
    assert quote_for_record(so[0], price=10000)['quote_broker_open'] == 100
    lc = next(r for r in rows if r['variety'] == 'lc')
    assert lc['contract'] == '' and lc['reference_contracts'] == 0


def test_report_csv_html_share_the_chosen_multiplier_and_rounded_amount():
    import core
    base = {'records': [record()], 'main_records': [record()], 'price_date': '2026-12-11',
            'report_date': '2026-12-14', 'created_at_bjt': '2026-12-14T10:00:00+08:00',
            'status': '部分行情覆盖', 'missing_markets': [], 'company_baseline_version': '2026-11-02'}
    report = prepare_quote_report(base, multiple=7, reference_rows=reference())
    q = report['main_records'][0]
    assert q['quote_broker_open'] == 134.925
    assert summary_rows([q])[0]['先锋开仓估算（元/手）'] == 134.93
    rows = list(csv.DictReader(io.StringIO(summary_csv_bytes([q]).decode('utf-8-sig'))))
    assert rows[0]['先锋开仓估算（元/手）'] == '134.93'
    assert rows[0]['先锋估算倍数'] == '7.0'
    page = core._html_report(report).decode()
    assert '134.93' in page and '先锋开仓估算' in page
    assert report['quote_multiple'] == 7 and 'quote_multiple' not in base


def test_demo_and_untrusted_text_cannot_be_copied_as_live_quotes():
    q = quote_for_record(record(variety_name='=1+1'), reference_rows=reference(), is_demo=True)
    assert q['quote_status'] == '演示 · 虚构数据'
    assert q['quote_customer_text'].startswith('【演示数据，不用于报价】')
    row = next(csv.DictReader(io.StringIO(summary_csv_bytes([q]).decode('utf-8-sig'))))
    assert row['品种'] == "'=1+1"


@pytest.mark.parametrize('factor', [0, -1, float('nan'), float('inf'), 101, True])
def test_invalid_quote_multipliers_are_rejected(factor):
    with pytest.raises(ValueError):
        quote_for_record(record(), multiple=factor)
