"""One-lot estimates shared by the screen, CSV and offline HTML.

The default 5x multiplier is the user's quotation policy, not a claim about a
broker's published tariff. Archived PDFs and account calculations stay intact.
"""
from __future__ import annotations

import csv
import io
import math
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

DEFAULT_MULTIPLE = 5.0
MARKET_NAMES = {'SHFE': '上期所', 'INE': '能源中心', 'DCE': '大商所',
                'CZCE': '郑商所', 'CFFEX': '中金所', 'GFEX': '广期所'}
SUMMARY_COLUMNS = [
    ('exchange_name', '交易所'), ('variety_name', '品种'), ('contract', '合约'),
    ('quote_broker_open', '先锋开仓估算（元/手）'),
    ('quote_exchange_open', '交易所开仓（元/手）'),
    ('quote_company_margin', '公司保证金参考（元/手）'),
    ('quote_price', '计算价格'), ('quote_tick_value', '每跳盈亏（元/手）'),
    ('quote_status', '报价状态'),
]
QUOTE_AUDIT_COLUMNS = [
    ('quote_price_date', '价格日期'), ('quote_price_kind', '价格类型'),
    ('quote_multiple', '先锋估算倍数'), ('quote_broker_close_yesterday', '先锋平昨估算（元/手）'),
    ('quote_broker_close_today', '先锋平今估算（元/手）'),
    ('quote_fee_date', '费率资料日期'), ('quote_basis', '估算依据'),
    ('quote_margin_status', '公司保证金口径'), ('quote_customer_text', '客户报价说明'),
]


def number(value, *, positive=False):
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(str(value).replace(',', '').strip())
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) and (n > 0 if positive else n >= 0) else None


def rounded(value, digits=2):
    n = number(value)
    return (float(Decimal(str(n)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))
            if n is not None else None)


def money(value):
    n = rounded(value)
    return f'{n:,.2f}' if n is not None else '—'


def _day(value):
    raw = str(value or '').strip().replace('/', '-').replace('-', '')[:8]
    if not re.fullmatch(r'20\d{6}', raw):
        return ''
    try:
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:])).isoformat()
    except ValueError:
        return ''


def _today():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()


def _valid_multiple(value):
    multiple = number(value, positive=True)
    if multiple is None or multiple > 100:
        raise ValueError('报价倍数须为大于0且不超过100的有限数字')
    return multiple


def _fee_amount(record, side, notional, *, price_changed=False):
    from exchange_fee_provider import amount_for_side
    rate = number(record.get(f'exchange_fee_reference_{side}_rate_permyriad'))
    fixed = number(record.get(f'exchange_fee_reference_{side}_fixed_yuan'))
    if rate is not None or fixed is not None:
        return amount_for_side({side+'_rate_permyriad': rate,
                                side+'_fixed_yuan': fixed}, side, notional)
    # Backward-compatible old saved reports are usable at their recorded price.
    # Without explicit rule units it is unsafe to scale a fee to a new price.
    source = ' '.join(str(record.get(key) or '') for key in (
        'exchange_fee_reference_source', 'exchange_fee_reference_status')).lower()
    legacy_akshare = 'akshare' in source or '9qihuo' in source or '九期网' in source
    if not price_changed and not legacy_akshare:
        return number(record.get('exchange_fee_reference_'+side))
    return None


def quote_for_record(record, multiple=DEFAULT_MULTIPLE, price=None,
                     reference_rows=None, report_date=None, is_demo=False):
    """Return a copy; never rewrite PDF, exchange evidence or account fees.

    Fixed fees work without a price. Proportional fees need a valid price and
    multiplier for the exact contract. An explicit input price is a scenario.
    """
    factor = _valid_multiple(multiple)
    out = dict(record)
    trade_day = _day(report_date or record.get('settlement_date')) or _today()
    explicit_price = price is not None
    old_price = number(record.get('settlement'), positive=True)
    quote_price = number(price, positive=True) if explicit_price else old_price
    price_kind = '输入价' if explicit_price else ('结算价' if old_price is not None else '待获取价格')
    price_day = '' if explicit_price else (_day(record.get('settlement_date')) if old_price is not None else '')
    if old_price is None and not explicit_price:
        quote_price = number(record.get('source_price'), positive=True)
        if quote_price is not None:
            price_kind = str(record.get('source_price_kind') or '上游参考价')
            price_day = _day(record.get('source_price_date'))
    if price_day and price_day > trade_day:
        quote_price, price_day, price_kind = None, '', '价格晚于报告日'
    multiplier = number(record.get('multiplier'), positive=True)
    notional = quote_price * multiplier if quote_price is not None and multiplier is not None else None

    if reference_rows is not None:
        from exchange_fee_provider import compare_exchange_vs_broker
        out.update(compare_exchange_vs_broker(reference_rows, str(record.get('exchange', '')),
                    str(record.get('contract', '')), trade_day, notional,
                    number(record.get('company_default_fee_amount'))))
    # A day-specific, sourced manual exchange rule has priority over a relay.
    manual = record.get('quote_exchange_override') or {}
    if _day(manual.get('effective_from')) == trade_day and manual.get('source_note'):
        any_manual = False
        for side, key in [('open', 'open'), ('close_today', 'close_today')]:
            kind = str(manual.get(f'exchange_{key}_fee_type') or '').upper()
            val = number(manual.get(f'exchange_{key}_fee_value'))
            if kind in ('FIXED', 'RATE') and val is not None:
                out[f'exchange_fee_reference_{side}_rate_permyriad'] = val * 10000 if kind == 'RATE' else None
                out[f'exchange_fee_reference_{side}_fixed_yuan'] = val if kind == 'FIXED' else None
                any_manual = True
        if any_manual:
            out['exchange_fee_reference_updated'] = trade_day
            out['exchange_fee_reference_source'] = manual['source_note']
            out['exchange_fee_reference_status'] = '同日报告人工核验项'
            out['exchange_fee_reference_kind'] = 'manual'

    fee_day = _day(out.get('exchange_fee_reference_updated'))
    future_fee = bool(fee_day and fee_day > trade_day)
    fees = {side: (None if future_fee else _fee_amount(out, side, notional,
                  price_changed=explicit_price or quote_price != old_price))
            for side in ('open', 'close_yesterday', 'close_today')}
    # Preserve sub-cent precision until the final displayed amount, including 0.
    broker = {side: (float(Decimal(str(value)) * Decimal(str(factor))) if value is not None else None)
              for side, value in fees.items()}

    margin_rate = number(record.get('company_margin_long_pct'), positive=True)
    margin_source = str(record.get('company_margin_source') or '')
    current_margin = (margin_rate is not None and margin_rate <= 100 and
                      bool(margin_source) and '旧公司覆盖项' not in margin_source and
                      '历史' not in margin_source)
    margin = notional * margin_rate / 100 if current_margin and notional is not None else None
    margin_status = '公司当日录入参数（需匹配账户）' if margin is not None else '待核公司当日参数'
    tick = number(record.get('tick_size'), positive=True)
    tick_value = tick * multiplier if tick is not None and multiplier is not None else None
    age_day = max(trade_day, _today())
    old_fee = bool(fee_day and (date.fromisoformat(age_day) - date.fromisoformat(fee_day)).days > 3)
    old_price_date = bool(price_day and (date.fromisoformat(age_day) - date.fromisoformat(price_day)).days > 3)
    if fees['open'] is None:
        if future_fee or '晚于报告日' in str(out.get('exchange_fee_reference_status')):
            state = '费率晚于报告日'
        elif quote_price is None and number(out.get('exchange_fee_reference_open_rate_permyriad'), positive=True) is not None:
            state = '待输入价格' if not explicit_price else '价格无效'
        elif multiplier is None and number(out.get('exchange_fee_reference_open_rate_permyriad'), positive=True) is not None:
            state = '待核合约乘数'
        else:
            state = '待更新同合约费率'
    elif old_fee:
        state = '历史费率估算'
    elif old_price_date:
        state = '历史价格估算'
    elif not fee_day:
        state = '费率日期待核'
    elif quote_price is not None and not explicit_price and not price_day:
        state = '价格日期待核'
    else:
        state = ('输入价估算' if explicit_price else '结算价估算' if old_price is not None else
                 '参考价估算' if quote_price is not None else '固定每手费估算')
    if is_demo:
        state = '演示 · 虚构数据'
    price_description = (f'输入价 {quote_price:g}' if explicit_price and quote_price is not None else
                         f'{price_day or "日期待核"} {price_kind} {quote_price:g}' if quote_price is not None else
                         '固定每手计费，无需行情价格' if fees['open'] is not None else '尚无计算价格')
    basis = (f'交易所开仓费 × {factor:g}；{price_description}；费率资料 {fee_day or "日期待核"}。'
             '仅开仓手续费，不含保证金及另列保障基金；该倍数为报价假设，账户费率另核。')
    product = str(record.get('variety_name') or record.get('variety') or '该品种')
    contract = str(record.get('contract') or '').upper()
    if broker['open'] is None:
        customer_text = f'{product} {contract} 的一手开仓费用暂缺计算依据，更新同合约费率或输入价格后再报价。'
    else:
        context = (f'按输入价 {quote_price:g}' if explicit_price and quote_price is not None else
                   f'按 {price_day} 结算价' if price_day and price_kind == '结算价' else
                   f'按参考价 {quote_price:g}（价格日期待核）' if quote_price is not None and not price_day else
                   f'按 {price_day} 参考价' if quote_price is not None else '按每手固定费率')
        if old_fee:
            context += f'、{fee_day} 留存费率'
        elif not fee_day:
            context += '（费率日期待核）'
        customer_text = f'{context}估算，{product} {contract} 在先锋开仓大概 {money(broker["open"])} 元/手。'
    if is_demo:
        customer_text = '【演示数据，不用于报价】' + customer_text
    out.update(quote_exchange_open=fees['open'], quote_broker_open=broker['open'],
               quote_broker_close_yesterday=broker['close_yesterday'],
               quote_broker_close_today=broker['close_today'], quote_company_margin=margin,
               quote_price=quote_price, quote_price_kind=price_kind, quote_price_date=price_day,
               quote_multiple=factor, quote_fee_date=fee_day, quote_status=state,
               quote_basis=basis, quote_customer_text=customer_text,
               quote_tick_value=tick_value, quote_margin_status=margin_status,
               quote_notional=notional, quote_is_demo=bool(is_demo))
    return out


def build_offline_quotes(spec_rows, reference_rows, multiple=DEFAULT_MULTIPLE, as_of_date=None):
    """Build exact-contract rows plus honest placeholders, without naming a main.

    A contract's quoted price is only used if the upstream actually provides it.
    Listing reference prices are never supplied as market prices.
    """
    day = _day(as_of_date) or _today()
    specs = {(str(s.get('exchange', '')).upper(), str(s.get('variety', '')).lower()): s
             for s in spec_rows if re.fullmatch(r'[a-z]{1,3}', str(s.get('variety', '')).lower())}
    refs = list(reference_rows)
    from so_listing import INITIAL_CONTRACTS, FIRST_LISTED, official_exchange_fee_record
    if day.replace('-', '') >= FIRST_LISTED:
        for symbol in INITIAL_CONTRACTS:
            # Same-contract 3/4 digit spellings are resolved by the provider.
            if not any(str(r.get('exchange')).upper() == 'CZCE' and
                       str(r.get('contract')).lower() in (symbol, symbol[:2]+symbol[3:]) for r in refs):
                official = official_exchange_fee_record('CZCE', symbol, day)
                if official:
                    refs.append(official)
    buckets = {}
    for ref in refs:
        key = (str(ref.get('exchange', '')).upper(), str(ref.get('variety', '')).lower())
        if key not in specs:
            continue
        symbol = str(ref.get('contract') or '').lower()
        if not re.fullmatch(r'[a-z]{1,3}\d{3,4}', symbol):
            continue
        buckets.setdefault(key, {})[symbol] = ref
    result = []
    for (exchange, variety), spec in sorted(specs.items()):
        rows = list(buckets.get((exchange, variety), {}).values()) or [{}]
        for ref in rows:
            symbol = ref.get('contract', '')
            if exchange == 'CZCE' and re.fullmatch(r'[a-z]{1,3}\d{3}', symbol):
                from exchange_fee_provider import _czce_canonical
                symbol = _czce_canonical(symbol, day)
            record = dict(spec, exchange=exchange, exchange_name=MARKET_NAMES.get(exchange, exchange),
                          variety=variety, contract=symbol, source_contract=ref.get('contract', ''), is_main='待核',
                          settlement=None, settlement_date='',
                          source_price=ref.get('source_price'), source_price_date=ref.get('source_price_date', ''),
                          source_price_kind=ref.get('source_price_kind', ''),
                          reference_contracts=len(buckets.get((exchange, variety), {})))
            result.append(quote_for_record(record, multiple=multiple, reference_rows=refs, report_date=day))
    return result


def prepare_quote_report(report, multiple=DEFAULT_MULTIPLE, reference_rows=None, is_demo=False):
    """Reprice all output surfaces with the same multiplier without side effects."""
    result = dict(report)
    demo = bool(is_demo or report.get('is_demo') or '模拟数据' in str(report.get('status')))
    records = [quote_for_record(row, multiple=multiple, reference_rows=reference_rows,
                report_date=report.get('price_date'), is_demo=demo) for row in report.get('records', [])]
    result.update(records=records, main_records=[r for r in records if r.get('is_main') == '是'],
                  quote_multiple=_valid_multiple(multiple), is_demo=demo)
    return result


def summary_rows(rows):
    monetary = {'quote_broker_open', 'quote_exchange_open', 'quote_company_margin', 'quote_tick_value'}
    return [{label: (rounded(r.get(key)) if key in monetary else
                     str(r.get(key) or '').upper() if key == 'contract' else r.get(key))
             for key, label in SUMMARY_COLUMNS} for r in rows]


def summary_csv_bytes(rows):
    buffer = io.StringIO(newline='')
    columns = SUMMARY_COLUMNS + QUOTE_AUDIT_COLUMNS
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow([label for _, label in columns])
    for row in rows:
        values = []
        for key, _ in columns:
            value = row.get(key)
            if key in {'quote_exchange_open', 'quote_broker_open', 'quote_company_margin',
                       'quote_tick_value', 'quote_broker_close_yesterday', 'quote_broker_close_today'}:
                value = money(value) if number(value) is not None else ''
            if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')):
                value = "'" + value
            values.append('' if value is None else value)
        writer.writerow(values)
    return ('\ufeff' + buffer.getvalue()).encode('utf-8')
