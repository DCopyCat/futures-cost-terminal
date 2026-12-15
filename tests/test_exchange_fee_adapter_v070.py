"""Regression cases based on the AKShare source adapter's actual wire units."""
import csv
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from exchange_fee_provider import (
    BASE_FIELDS, amount_for_side, compare_exchange_vs_broker, load_snapshot,
    normalize_reference_rows, refresh_from_akshare, select_contract_reference,
    snapshot_status, write_snapshot,
)


def upstream(symbol='ag2702', market='上海期货交易所', updated='2026-12-08', rate=0.00005):
    return {
        '交易所名称': market, '合约代码': symbol,
        '手续费标准-开仓-万分之': rate,
        '手续费标准-开仓-元': '0.5/万分之 (6.2元)' if rate == 0.00005 else None,
        '手续费标准-平昨-万分之': rate,
        '手续费标准-平昨-元': None,
        '手续费标准-平今-万分之': 0.0001,
        '手续费标准-平今-元': '1/万分之 (12.4元)',
        '手续费更新时间': updated,
        '现价': 8266.0, '价格更新时间': '2026-12-09 10:15:00',
    }


def test_actual_akshare_fraction_normalizes_once_and_ignores_illustration():
    row = normalize_reference_rows([upstream()])[0]
    assert row['open_rate_permyriad'] == 0.5
    assert row['open_fixed_yuan'] is None
    assert row['schema_version'] == '2' and row['rate_unit'] == 'permyriad'
    assert amount_for_side(row, 'open', 123990) == 6.1995
    assert amount_for_side(row, 'close_today', 123990) == 12.399


def test_numeric_yuan_preview_never_added_to_nonzero_rate():
    raw = upstream()
    raw['手续费标准-开仓-元'] = 6.2
    row = normalize_reference_rows([raw])[0]
    assert amount_for_side(row, 'open', 123990) == 6.1995


def test_explicit_permyriad_adapter_is_supported_but_no_unit_guessing():
    raw = upstream(rate=0.5)
    row = normalize_reference_rows([raw], rate_unit='permyriad')[0]
    assert row['open_rate_permyriad'] == 0.5
    assert normalize_reference_rows([raw])[0]['open_rate_permyriad'] is None
    with pytest.raises(ValueError):
        normalize_reference_rows([raw], rate_unit='auto')


def test_fixed_fee_does_not_need_price_and_negative_notional_is_rejected():
    assert amount_for_side({'open_rate_permyriad': 0, 'open_fixed_yuan': 3}, 'open', None) == 3
    assert amount_for_side({'open_rate_permyriad': 0, 'open_fixed_yuan': 0}, 'open', None) == 0
    for invalid in (None, 0, -200000, float('nan'), float('inf'), True):
        assert amount_for_side({'open_rate_permyriad': 1}, 'open', invalid) is None
    assert amount_for_side({'open_rate_permyriad': 0.23}, 'open', 1200000) == 27.6


def test_fee_and_price_dates_round_trip_independently(tmp_path):
    path = tmp_path / 'fees.csv'
    rows = normalize_reference_rows([upstream()])
    write_snapshot(path, rows)
    loaded = load_snapshot(path)[0]
    assert loaded['fee_updated_at'] == '2026-12-08'
    assert loaded['source_price'] == 8266
    assert loaded['source_price_date'] == '2026-12-09'
    assert loaded['source_price_kind'] == '第三方现价'
    raw = upstream()
    raw.pop('价格更新时间')
    assert normalize_reference_rows([raw])[0]['source_price_date'] == ''


def write_legacy(path, row):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=BASE_FIELDS, extrasaction='ignore')
        writer.writeheader()
        writer.writerow(row)


def test_old_akshare_cache_is_rejected_without_modifying_file(tmp_path):
    path = tmp_path / 'exchange_fee_reference.csv'
    row = normalize_reference_rows([upstream()])[0]
    row['open_rate_permyriad'] = 0.00005  # legacy adapter's corrupted representation
    write_legacy(path, row)
    before = path.read_bytes()
    assert load_snapshot(path) == []
    status = snapshot_status(path)
    assert status['rejected_legacy_rows'] == 1
    assert status['needs_refresh']
    assert path.read_bytes() == before


def test_invalid_legacy_cache_falls_back_only_to_dated_manual_seed(tmp_path):
    path = tmp_path / 'exchange_fee_reference.csv'
    row = normalize_reference_rows([upstream()])[0]
    write_legacy(path, row)
    row.update(source_name='公开历史参考', source_url='https://example.test/history',
               open_rate_permyriad=0.5, fee_updated_at='2026-11-10')
    write_legacy(tmp_path / 'exchange_fee_seed_20261110.csv', row)
    assert load_snapshot(path)[0]['open_rate_permyriad'] == 0.5
    assert snapshot_status(path)['is_historical_seed']


@pytest.mark.parametrize('api_name', ['futures_fee_9qihuo', 'futures_comm_info'])
def test_refresh_supports_current_and_legacy_api(api_name, tmp_path, monkeypatch):
    calls = []
    def loader(symbol):
        calls.append(symbol)
        return [upstream()]
    monkeypatch.setitem(sys.modules, 'akshare', SimpleNamespace(**{api_name: loader}))
    path = tmp_path / 'fees.csv'
    result = refresh_from_akshare(path, min_contracts=1, min_markets=1)
    assert result['contracts'] == 1 and calls == ['所有']
    assert load_snapshot(path)[0]['open_rate_permyriad'] == 0.5


def test_failed_or_partial_refresh_preserves_previous_file(tmp_path):
    path = tmp_path / 'fees.csv'
    rows = normalize_reference_rows([upstream(symbol=f'ag27{month:02d}') for month in range(1, 11)])
    write_snapshot(path, rows)
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match='缩减'):
        refresh_from_akshare(path, loader=lambda: [upstream()], min_contracts=1, min_markets=1)
    assert path.read_bytes() == before
    for date_value in ('', '2099-01-01'):
        raw = [upstream(symbol=f'ag27{m:02d}', updated=date_value) for m in range(1, 11)]
        with pytest.raises(RuntimeError):
            refresh_from_akshare(path, loader=lambda: raw, min_contracts=1, min_markets=1)
        assert path.read_bytes() == before


def test_future_fee_is_not_used_in_historical_report():
    rows = normalize_reference_rows([upstream(updated='2026-12-10')])
    out = compare_exchange_vs_broker(rows, 'SHFE', 'ag2702', '20261209', 123990, 31)
    assert out['exchange_fee_reference_open'] is None
    assert out['exchange_fee_reference_open_rate_permyriad'] is None
    assert '晚于报告日' in out['exchange_fee_reference_status']


def test_so_newer_same_contract_reference_can_replace_listing_but_not_on_launch():
    raw = upstream('so2705', '郑州商品交易所', updated='2026-11-12', rate=0.0002)
    rows = normalize_reference_rows([raw])
    launch = compare_exchange_vs_broker(rows, 'CZCE', 'SO705', '20261112', 200000, None)
    assert launch['exchange_fee_reference_open'] == 20
    assert launch['exchange_fee_reference_kind'] == 'official_listing'
    raw['手续费更新时间'] = '2026-12-08'
    rows = normalize_reference_rows([raw])
    later = compare_exchange_vs_broker(rows, 'CZCE', 'SO705', '20261209', 200000, None)
    assert later['exchange_fee_reference_open'] == 40
    assert later['exchange_fee_reference_kind'] == 'third_party'
    assert later['exchange_fee_reference_open_rate_permyriad'] == 2
    assert select_contract_reference(rows, 'CZCE', 'SO705', '20261111') is None


def test_czce_alias_matching_is_bidirectional_and_avoids_decade_collision():
    raw = upstream('MA701', '郑州商品交易所', rate=0.0001)
    rows = normalize_reference_rows([raw])
    assert select_contract_reference(rows, 'CZCE', 'ma2701', '20261209') is not None
    assert select_contract_reference(rows, 'CZCE', 'ma3701', '20261209') is None
    raw['合约代码'] = 'MA2701'
    rows = normalize_reference_rows([raw])
    assert select_contract_reference(rows, 'CZCE', 'ma701', '20261209') is not None


def test_open_and_close_are_exported_separately_for_price_recalculation():
    rows = normalize_reference_rows([upstream()])
    out = compare_exchange_vs_broker(rows, 'SHFE', 'ag2702', '20261209', 123990, None)
    assert out['exchange_fee_reference_open_rate_permyriad'] == 0.5
    assert out['exchange_fee_reference_close_yesterday_rate_permyriad'] == 0.5
    assert out['exchange_fee_reference_close_today_rate_permyriad'] == 1
    assert out['exchange_fee_source_price'] == 8266
    assert out['exchange_fee_source_price_date'] == '2026-12-09'


def five_markets():
    return [upstream(symbol, market) for symbol, market in (
        ('ag2702', '上海期货交易所'), ('sc2702', '上海国际能源交易中心'),
        ('j2701', '大连商品交易所'), ('MA701', '郑州商品交易所'),
        ('if2701', '中国金融期货交易所'))]


def test_partial_refresh_retains_missing_market_without_redating(tmp_path):
    path = tmp_path / 'fees.csv'
    old = normalize_reference_rows([
        upstream('si2701', '广州期货交易所', updated='2026-11-10')
    ], retrieved_at_utc='2026-11-10T10:00:00+00:00')
    write_snapshot(path, old)
    result = refresh_from_akshare(path, loader=five_markets, min_contracts=5)
    assert result['partial']
    assert result['fresh_markets'] == ['CFFEX', 'CZCE', 'DCE', 'INE', 'SHFE']
    assert result['retained_markets'] == ['GFEX']
    assert result['missing_markets'] == []
    retained = next(r for r in load_snapshot(path) if r['exchange'] == 'GFEX')
    assert retained['fee_updated_at'] == '2026-11-10'
    assert retained['retrieved_at_utc'] == '2026-11-10T10:00:00+00:00'
    assert retained['open_rate_permyriad'] == 0.5
    status = snapshot_status(path)
    assert status['retained_markets'] == ['GFEX']
    assert '5所更新、1所历史保留' in status['status']


def test_partial_refresh_can_retain_dated_seed_but_does_not_invent_missing_market(tmp_path):
    path = tmp_path / 'fees.csv'
    missing = refresh_from_akshare(path, loader=five_markets, min_contracts=5)
    assert missing['missing_markets'] == ['GFEX']
    assert missing['retained_markets'] == []
    seed = normalize_reference_rows([upstream('si2701', '广州期货交易所', updated='2026-11-10')])[0]
    seed.update(source_name='公开历史参考', source_url='https://example.test/history', retrieved_at_utc='')
    write_legacy(tmp_path / 'exchange_fee_seed_20261110.csv', seed)
    retained = refresh_from_akshare(path, loader=five_markets, min_contracts=5)
    assert retained['retained_markets'] == ['GFEX']
    assert retained['contracts'] == 6
    assert retained['fresh_contracts'] == 5
    assert retained['updated_min'] == '2026-11-10'


def test_strict_six_market_mode_still_rejects_partial_without_overwriting(tmp_path):
    path = tmp_path / 'fees.csv'
    write_snapshot(path, normalize_reference_rows(five_markets()))
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match='5 市场'):
        refresh_from_akshare(path, loader=five_markets, min_contracts=5, min_markets=6)
    assert path.read_bytes() == before


def test_actual_unicode_permyriad_text_survives_akshare_nan_numeric_column():
    # Actual 9qihuo output observed through AKShare 1.20.78 on 2026-12-14.
    raw = upstream('ag2702', rate=float('nan'))
    raw.update({'手续费标准-开仓-元': '0.5‱ (7.9元)',
                '手续费标准-平昨-万分之': float('nan'),
                '手续费标准-平昨-元': '0.5‱ (7.9元)',
                '手续费标准-平今-万分之': float('nan'),
                '手续费标准-平今-元': '0.5‱ (7.9元)'})
    row = normalize_reference_rows([raw])[0]
    for side in ('open', 'close_yesterday', 'close_today'):
        assert row[f'{side}_rate_permyriad'] == 0.5
        assert row[f'{side}_fixed_yuan'] is None
        assert amount_for_side(row, side, 158000) == 7.9


def test_proportional_parse_guard_detects_loss_even_with_enough_fixed_contracts(tmp_path):
    path = tmp_path / 'fees.csv'
    write_snapshot(path, normalize_reference_rows(five_markets()))
    before = path.read_bytes()
    raw = five_markets()
    # Explicit text says 0.5 permyriad but numeric fraction says 2 permyriad.
    raw.append(upstream('si2701', '广州期货交易所', rate=0.0002))
    raw[-1]['手续费标准-开仓-元'] = '0.5‱ (7.9元)'
    with pytest.raises(RuntimeError, match='单位冲突'):
        refresh_from_akshare(path, loader=lambda: raw, min_contracts=5, min_markets=5)
    assert path.read_bytes() == before


def test_five_fixed_markets_cannot_hide_unparsed_proportional_sixth_market(tmp_path):
    raw = five_markets()
    for r in raw:
        for side in ('开仓', '平昨', '平今'):
            r[f'手续费标准-{side}-万分之'] = float('nan')
            r[f'手续费标准-{side}-元'] = '3'
    broken = upstream('si2701', '广州期货交易所', rate=float('nan'))
    for side in ('开仓', '平昨', '平今'):
        broken[f'手续费标准-{side}-万分之'] = float('nan')
        broken[f'手续费标准-{side}-元'] = '无法识别‱ (7.9元)'
    raw.append(broken)
    with pytest.raises(RuntimeError, match='比例费率解析不完整'):
        refresh_from_akshare(tmp_path / 'fees.csv', loader=lambda: raw, min_contracts=5, min_markets=5)


def test_newest_bundled_seed_is_default_but_valid_local_cache_has_priority(tmp_path):
    old = normalize_reference_rows([upstream(updated='2026-11-10')])
    new = normalize_reference_rows([upstream(updated='2026-12-11', rate=0.0001)])
    write_snapshot(tmp_path / 'exchange_fee_seed_20261110.csv', old)
    write_snapshot(tmp_path / 'exchange_fee_seed_20261214.csv', new)
    path = tmp_path / 'exchange_fee_reference.csv'
    assert load_snapshot(path)[0]['open_rate_permyriad'] == 1
    status = snapshot_status(path)
    assert status['snapshot_origin'] == 'bundled'
    assert status['seed_date'] == '2026-12-14'
    assert status['fresh_markets'] == []  # Bundled evidence is not a local fetch.
    assert '2026-12-14' in status['status']
    write_snapshot(path, old)
    assert load_snapshot(path)[0]['open_rate_permyriad'] == 0.5
    assert snapshot_status(path)['snapshot_origin'] == 'local'


def test_asof_selects_latest_known_fee_and_cache_wins_same_day_with_no_duplicate_alias(tmp_path):
    old = normalize_reference_rows([upstream('ma2701', '郑州商品交易所', updated='2026-11-10')])
    new = normalize_reference_rows([upstream('MA701', '郑州商品交易所', updated='2026-12-11', rate=0.0001)])
    cache = normalize_reference_rows([upstream('ma2701', '郑州商品交易所', updated='2026-12-11', rate=0.0002)])
    write_snapshot(tmp_path / 'exchange_fee_seed_20261110.csv', old)
    write_snapshot(tmp_path / 'exchange_fee_seed_20261214.csv', new)
    path = tmp_path / 'exchange_fee_reference.csv'
    write_snapshot(path, cache)
    early = load_snapshot(path, as_of_date='2026-11-11')
    assert len(early) == 1 and early[0]['open_rate_permyriad'] == 0.5
    later = load_snapshot(path, as_of_date='20261214')
    assert len(later) == 1 and later[0]['open_rate_permyriad'] == 2
    assert load_snapshot(path, as_of_date='20261109') == []
    with pytest.raises(ValueError):
        load_snapshot(path, as_of_date='bad-date')


def test_delivered_seed_preserves_historical_report_and_manifest_counts():
    import json
    data = Path(__file__).resolve().parents[1] / 'data'
    current = load_snapshot(data / 'exchange_fee_reference.csv')
    assert len(current) == 839
    assert len({r['exchange'] for r in current}) == 6
    previous = load_snapshot(data / 'exchange_fee_reference.csv', as_of_date='2026-11-11')
    assert len(previous) >= 32
    assert all(r['fee_updated_at'] <= '2026-11-11' for r in previous)
    j = compare_exchange_vs_broker(previous, 'DCE', 'j2701', '20261111', 192750, None)
    assert j['exchange_fee_reference_open'] == 19.275
    manifest = json.loads((data / 'exchange_fee_seed_20261214.json').read_text(encoding='utf-8'))
    assert manifest['raw_rows'] == 857
    assert manifest['accepted_contracts'] == len(current)
    assert manifest['unsupported_contract_rows'] == 18
    assert len(manifest['unsupported_contracts']) == 18
