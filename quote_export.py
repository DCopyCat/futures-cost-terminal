"""Self-contained, offline presentation of the terminal's one-lot estimates.

All pricing is supplied by quote_engine. This module only renders a snapshot;
opening it never fetches market data or changes its dates.
"""
from __future__ import annotations

import html
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlsplit

from quote_engine import SUMMARY_COLUMNS

COMPACT_COLUMNS = tuple(SUMMARY_COLUMNS)
MONEY_FIELDS = frozenset({
    'quote_broker_open', 'quote_exchange_open', 'quote_price',
    'quote_company_margin', 'quote_tick_value', 'quote_broker_close_today',
    'quote_broker_close_yesterday',
})


def _esc(value) -> str:
    return html.escape('—' if value is None or value == '' else str(value), quote=True)


def _money(value) -> str:
    if value is None or isinstance(value, bool):
        return '—'
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return '—'
        return format(number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), ',.2f')
    except (InvalidOperation, ValueError, TypeError):
        return '—'


def _price(value) -> str:
    """Keep sub-cent tick precision (e.g. bond futures) in the price column."""
    if value is None or isinstance(value, bool):
        return '—'
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return '—'
        formatted = format(number.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP), ',.4f')
        return formatted.rstrip('0').rstrip('.')
    except (InvalidOperation, ValueError, TypeError):
        return '—'


def _safe_json(value) -> str:
    # JSON in a script element needs HTML-safe delimiters, even when later
    # assigned exclusively via textContent. In particular neutralise </script>.
    return (json.dumps(value, ensure_ascii=False, allow_nan=False)
            .replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
            .replace('\u2028', '\\u2028').replace('\u2029', '\\u2029'))


def _source_link(value) -> str:
    text = str(value or '').strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        return _esc(text)
    if parts.scheme in {'https', 'http'} and parts.netloc:
        return f'<a href="{_esc(text)}" target="_blank" rel="noopener noreferrer">{_esc(text)}</a>'
    return _esc(text)


def _table(columns, records, *, table_id='', compact=False) -> str:
    headers = ''.join(
        f'<th scope="col" class="{"primary" if key == "quote_broker_open" else ""}">{_esc(title)}</th>'
        for key, title in columns)
    body = []
    for row in records:
        searchable = ' '.join(str(row.get(k) or '') for k in
                              ('exchange_name', 'exchange', 'variety_name', 'variety', 'contract')).lower()
        cells = []
        for key, _ in columns:
            value = row.get(key)
            rendered = _esc(_price(value) if key == 'quote_price' else _money(value) if key in MONEY_FIELDS else value)
            klass = 'primary amount' if key == 'quote_broker_open' else ('amount' if key in MONEY_FIELDS else '')
            if key == 'contract':
                rendered = f'<span class="contract">{_esc(str(value or "—").upper())}</span>'
            if key == 'quote_status':
                klass += ' row-status'
            cells.append(f'<td class="{klass}">{rendered}</td>')
        body.append(f'<tr data-search="{_esc(searchable)}" data-exchange="{_esc(row.get("exchange"))}">' + ''.join(cells) + '</tr>')
    if not records:
        message = '没有可确认的主力合约。请返回工作台更新带持仓量的行情后重新导出。' if compact else '当前快照没有主力合约记录。'
        body.append(f'<tr class="empty-row"><td colspan="{len(columns)}">{message}</td></tr>')
    css = 'table-wrap compact-table' if compact else 'table-wrap audit-table'
    return (f'<div class="{css}"><table id="{_esc(table_id)}"><thead><tr>{headers}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def html_report(report: dict) -> bytes:
    """Render an already enriched quote report as a portable HTML document."""
    from core import COLUMNS, MARKETS

    # The portable page contains main contracts only, including its quote JSON,
    # source tables and counts. An empty main list must never fall back to other
    # months whose open interest does not establish them as the main contract.
    records = list(report.get('main_records') or [])
    multiple = report.get('quote_multiple', 5.0)
    try:
        multiple_label = f'{float(multiple):g}'
    except (TypeError, ValueError):
        multiple_label = '5'
    build_path = Path(__file__).resolve().parent / 'VERSION'
    version = build_path.read_text(encoding='utf-8').strip() if build_path.exists() else 'unknown'
    demo = bool(report.get('is_demo')) or '模拟' in str(report.get('status', '')) or '演示' in str(report.get('company_baseline', ''))
    price_date = report.get('price_date') or '尚无行情'
    prices_available = sum(row.get('quote_price') is not None for row in records)
    quote_count = sum(row.get('quote_broker_open') is not None for row in records)
    markets = sorted({str(row.get('exchange') or '') for row in records if row.get('exchange')})
    market_options = ''.join(f'<option value="{_esc(m)}">{_esc(MARKETS.get(m, m))}</option>' for m in markets)
    choices = records
    selected_index = next((i for i, r in enumerate(choices) if r.get('quote_broker_open') is not None), 0)
    first = choices[selected_index] if choices else {}
    select_options = ''.join(
        f'<option value="{i}"{" selected" if i == selected_index else ""}>'
        f'{_esc(row.get("variety_name") or row.get("variety"))} · {_esc(str(row.get("contract") or "待获取合约").upper())}</option>'
        for i, row in enumerate(choices)) or '<option value="">尚无可确认的主力合约</option>'
    # Only formatted values and search metadata enter the client-side payload.
    # No numeric NaN/Inf, user tokens or dynamically evaluated HTML is included.
    choice_data = [{
        'label': f'{row.get("variety_name") or row.get("variety") or "待获取品种"} · {str(row.get("contract") or "待获取合约").upper()}',
        'search': ' '.join(str(row.get(key) or '') for key in
                           ('exchange_name', 'exchange', 'variety_name', 'variety', 'contract')),
        'market': str(row.get('exchange') or ''),
        'quotable': _money(row.get('quote_broker_open')) != '—',
        'open': _money(row.get('quote_broker_open')),
        'exchange': _money(row.get('quote_exchange_open')),
        'close_yesterday': _money(row.get('quote_broker_close_yesterday')),
        'close_today': _money(row.get('quote_broker_close_today')),
        'margin': _money(row.get('quote_company_margin')),
        'price': _price(row.get('quote_price')),
        'price_kind': str(row.get('quote_price_kind') or '参考价格'),
        'price_date': str(row.get('quote_price_date') or ''),
        'status': str(row.get('quote_status') or '待获取参数'),
        'customer': str(row.get('quote_customer_text') or '暂缺可用费率或价格，请返回工作台补齐后再报价。'),
    } for row in choices]

    notices = []
    if demo:
        notices.append('<div class="notice demo" role="alert"><b>演示数据 · 不可对客</b><span>价格和持仓量为虚构，仅展示界面与计算方式。</span></div>')
    if report.get('suspected_stale'):
        notices.append('<div class="notice"><b>当前为历史行情快照</b><span>请先在工作台更新行情，再用于当天报价。</span></div>')
    missing = report.get('missing_markets') or []
    if missing:
        names = '、'.join(MARKETS.get(m, str(m)) for m in missing)
        notices.append(f'<div class="notice"><b>部分市场暂无行情</b><span>{_esc(names)}。合约数量仅统计本次实际取得的记录。</span></div>')
    lagging = report.get('lagging_markets') or []
    if lagging:
        names = '、'.join(MARKETS.get(m, str(m)) for m in lagging)
        notices.append(f'<div class="notice"><b>市场交易日存在错位</b><span>{_esc(names)} 有更晚行情，本快照使用共同交易日。</span></div>')

    provenance_columns = (
        ('exchange_name', '交易所'), ('contract', '合约'),
        ('quote_basis', '本次报价口径'),
        ('exchange_fee_reference_open_rule', '开仓计费规则'),
        ('exchange_fee_reference_status', '费率状态'),
        ('exchange_fee_reference_source', '费率来源'),
        ('quote_price_date', '价格日期'),
        ('exchange_fee_reference_updated', '费率源更新日期'),
    )
    provenance_table = _table(provenance_columns, records, table_id='provenance-table')
    audit_table = _table(COLUMNS, records, table_id='audit-table')
    unique_sources = sorted({str(row.get('exchange_fee_reference_source') or '') for row in records
                             if row.get('exchange_fee_reference_source')})
    source_links = ''.join(f'<li>{_source_link(source)}</li>' for source in unique_sources)
    source_links = f'<ul class="source-links">{source_links}</ul>' if source_links else '<p>本快照没有额外的手续费来源链接。</p>'
    company_version = report.get('company_baseline_version') or '未记录'
    created = report.get('created_at_bjt') or '未记录'
    initial_text = (first.get('quote_customer_text') or '暂缺可用费率或价格，请返回工作台补齐后再报价。') if choices else '暂无可确认的主力合约，请更新带持仓量的行情后重新导出。'
    if not choices:
        no_quotes = '<div class="empty-note">本次快照没有可确认的主力合约。请返回工作台更新带持仓量的行情，再下载主力报价网页。</div>'
    elif not quote_count:
        no_quotes = '<div class="empty-note">暂无可用的一手主力报价。固定费用需要有效费率；比例费用还需具体合约的有效价格。请返回工作台补齐数据后重新导出。</div>'
    else:
        no_quotes = ''
    html_doc = _TEMPLATE
    replacements = {
        'TITLE_DATE': _esc(price_date), 'VERSION': _esc(version),
        'NOTICES': ''.join(notices), 'MULTIPLE': _esc(multiple_label),
        'PRICE_DATE': _esc(price_date), 'CONTRACT_COUNT': str(len(records)),
        'QUOTE_COUNT': str(quote_count),
        'PRICE_COUNT': str(prices_available), 'SELECT_OPTIONS': select_options,
        'SELECT_DISABLED': '' if choices else ' disabled',
        'COPY_DISABLED': '' if _money(first.get('quote_broker_open')) != '—' else ' disabled',
        'INITIAL_OPEN': _esc(_money(first.get('quote_broker_open'))),
        'INITIAL_EXCHANGE': _esc(_money(first.get('quote_exchange_open'))),
        'INITIAL_CLOSE_Y': _esc(_money(first.get('quote_broker_close_yesterday'))),
        'INITIAL_CLOSE_T': _esc(_money(first.get('quote_broker_close_today'))),
        'INITIAL_MARGIN': _esc(_money(first.get('quote_company_margin'))),
        'INITIAL_PRICE': _esc(_price(first.get('quote_price'))),
        'INITIAL_STATUS': _esc(first.get('quote_status') or ('待获取参数' if choices else '暂无可确认的主力合约')),
        'INITIAL_TEXT': _esc(initial_text), 'NO_QUOTES': no_quotes,
        'MARKET_OPTIONS': market_options,
        'MAIN_TABLE': _table(COMPACT_COLUMNS, records, table_id='main-table', compact=True),
        'PROVENANCE_TABLE': provenance_table, 'AUDIT_TABLE': audit_table,
        'SOURCE_LINKS': source_links, 'COMPANY_VERSION': _esc(company_version),
        'CREATED': _esc(created), 'REPORT_STATUS': _esc(report.get('status') or '未记录'),
        'CHOICE_DATA': _safe_json(choice_data),
    }
    # Replace in one pass so a source value containing another placeholder can
    # never be interpreted as template syntax.
    import re
    html_doc = re.sub(r'@@([A-Z_]+)@@', lambda m: replacements[m.group(1)], html_doc)
    return html_doc.encode('utf-8')


_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>先锋 · 一手成本 | @@TITLE_DATE@@</title>
<style>
:root{--navy:#122d43;--ink:#19354a;--muted:#6b7f8f;--teal:#087f83;--pale:#eef8f7;--line:#e2eaf0;--paper:#fff;--back:#f3f6f8}
*{box-sizing:border-box}body{margin:0;background:var(--back);color:var(--ink);font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;line-height:1.55}
button,input,select{font:inherit}button,select{cursor:pointer}button:focus-visible,input:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #48c2c0;outline-offset:3px}a{color:var(--teal)}button:disabled,select:disabled{cursor:default;opacity:.55}
main{max-width:1460px;margin:0 auto;padding:38px 38px 24px}.masthead{display:flex;justify-content:space-between;align-items:center;gap:20px;margin-bottom:26px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:2.6px;color:var(--teal);margin-bottom:9px}h1{font-size:30px;letter-spacing:-.8px;margin:0;font-weight:750}h1 span{font-weight:400;color:#91a0ac;margin:0 9px}.subheading{font-size:13px;color:var(--muted);margin:8px 0 0}.version{text-align:right;color:var(--muted);font-size:11px}.pill{display:inline-block;padding:5px 11px;border-radius:20px;background:#e4eeee;color:#347b7d;font-size:11px;font-weight:650;margin-bottom:6px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:13px;margin:20px 0 24px}.stat{padding:17px 20px;background:white;border:1px solid var(--line);border-radius:13px}.stat-label{font-size:11px;letter-spacing:.3px;color:var(--muted)}.stat strong{font-size:24px;font-weight:700;display:block;margin-top:3px;font-variant-numeric:tabular-nums;letter-spacing:-.6px}.stat small{font-size:11px;color:var(--muted);display:block;margin-top:2px}
.notice{display:flex;gap:16px;flex-wrap:wrap;padding:11px 16px;border:1px solid #efdcb4;background:#fffaf0;border-radius:10px;font-size:12px;margin-bottom:10px;color:#8a6429}.notice.demo{border-color:#efb6bb;background:#fff0f1;color:#a03947}.notice span{opacity:.95}
.quote-grid{display:grid;grid-template-columns:minmax(320px,1.05fr) minmax(320px,1fr);gap:18px;margin-bottom:28px}.quote-card{background:var(--navy);border-radius:17px;padding:25px 28px;color:white;box-shadow:0 8px 24px #1634480d}.quote-card label{display:block;color:#b9ceda;font-size:11px;margin-bottom:9px}.quote-card select,.quote-card input[type="search"]{width:100%;padding:9px 12px;color:#e8f1f5;background:#254357;border:1px solid #426071;border-radius:8px;font-size:14px}.quote-card select option{color:var(--ink);background:white}.quote-card input[type="search"]{margin-bottom:13px}.quote-card input[type="search"]::placeholder{color:#b9ceda}.quote-result{margin-top:9px;font-size:11px;color:#b9ceda}.quote-topline{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:22px;font-size:12px;color:#c3d3dd}.amount-large{font-size:49px;line-height:1.2;letter-spacing:-1.5px;font-weight:700;font-variant-numeric:tabular-nums;margin:7px 0 9px}.amount-large .currency{font-size:25px;font-weight:400;vertical-align:8px;margin-right:5px;opacity:.7}.amount-large .unit{font-size:13px;font-weight:400;letter-spacing:0;color:#b7cbd8;margin-left:9px}.formula{padding-top:15px;margin-top:18px;border-top:1px solid #3a5264;display:flex;justify-content:space-between;gap:12px;font-size:12px;color:#c3d3dd}.formula b{color:#9ce5df;font-weight:650}.estimate-badge{font-size:10px;padding:3px 8px;background:#31605f;border-radius:20px;color:#c0eeea}
.conversation{background:white;border:1px solid var(--line);border-radius:17px;padding:25px 27px;display:flex;flex-direction:column}.section-kicker{font-size:11px;letter-spacing:1.2px;color:var(--teal);font-weight:700}.conversation h2{font-size:18px;margin:6px 0 16px;font-weight:650}.speech{font-size:17px;line-height:1.9;margin:0;padding:0;flex:1;color:#29495e}.speech:before{content:'“';display:block;font:40px/1 Georgia,serif;color:#c7dcdf;height:24px}.copy-row{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:21px}.hint{font-size:11px;color:var(--muted)}.button{border:1px solid #cddde4;background:white;color:#29485c;border-radius:8px;padding:8px 13px;font-size:12px;font-weight:600}.button:hover{background:var(--pale);border-color:#74b8b7}.button.primary-button{background:var(--teal);color:white;border-color:var(--teal)}
.cost-details{grid-column:1/-1;margin-top:-5px}.cost-details summary{font-size:12px;color:var(--muted);cursor:pointer;padding:2px 0}.detail-costs{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--line);border:1px solid var(--line);border-radius:9px;overflow:hidden;margin-top:11px}.detail-costs div{padding:14px 18px;background:#fff;font-size:11px;color:var(--muted)}.detail-costs b{display:block;color:var(--ink);font-size:17px;font-weight:650;margin-top:4px}.cost-note{font-size:11px;color:var(--muted);margin:10px 0 0}
.section-title{display:flex;justify-content:space-between;align-items:flex-end;gap:15px;margin-bottom:15px}.section-title h2{font-size:19px;font-weight:700;margin:0}.section-title p{font-size:12px;color:var(--muted);margin:4px 0 0}.filters{display:flex;align-items:center;flex-wrap:wrap;gap:11px;margin-bottom:14px}.scope-label{display:inline-block;padding:8px 12px;background:#e4eeee;color:#347b7d;border-radius:8px;font-size:12px;font-weight:650}.search{flex:1;min-width:160px;max-width:310px;position:relative}.search input,.filters select{width:100%;border:1px solid #d7e1e8;border-radius:8px;padding:9px 11px;background:white;color:var(--ink);font-size:12px}.filters select{width:142px}.result-count{font-size:11px;color:var(--muted);margin-left:auto}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:12px;background:white}table{border-collapse:collapse;width:100%;font-size:12px}th,td{padding:13px 15px;text-align:left;border-bottom:1px solid #eaf0f3;white-space:nowrap}th{font-size:10px;font-weight:650;color:#647b8b;background:#f8fafb;position:sticky;top:0;z-index:1}th.primary{background:#e4f1f0;color:#1b7576}td.primary{background:#f1f9f8;color:#087a7c;font-size:14px;font-weight:700}td.amount{font-variant-numeric:tabular-nums;text-align:right}th.primary,th:nth-child(5),th:nth-child(6),th:nth-child(7),th:nth-child(8){text-align:right}td.row-status{max-width:220px;white-space:normal;min-width:130px;font-size:10px;color:var(--muted)}.contract{font-size:11px;font-weight:700;font-family:ui-monospace,"SFMono-Regular",Consolas,monospace;color:#395c71}tbody tr:last-child td{border-bottom:0}tbody tr:hover td{background:#f6fafb}tbody tr:hover td.primary{background:#e8f5f3}.compact-table{max-height:570px}.audit-table{max-height:420px}.audit-table th,.audit-table td{max-width:430px;font-size:11px}.audit-table td{white-space:normal;min-width:135px;word-break:break-word}.empty-row td,.empty-note{padding:26px;text-align:center;color:var(--muted);font-size:13px}.empty-note{border:1px dashed #c9dade;border-radius:12px;background:white;margin-bottom:22px}.filtered-empty{padding:20px;text-align:center;color:var(--muted);font-size:12px;background:white;border:1px solid var(--line);border-radius:10px;margin-top:9px}.table-foot{font-size:11px;color:var(--muted);margin:11px 0 25px}
.sources{margin-top:32px;border-top:1px solid #dbe5ec;padding-top:20px}.sources>summary{cursor:pointer;list-style:none;display:flex;justify-content:space-between;gap:18px;align-items:center;font-size:14px;font-weight:650;padding:9px 0}.sources>summary:after{content:'展开 +';font-size:11px;color:var(--muted);font-weight:400}.sources[open]>summary:after{content:'收起 −'}.source-content{margin-top:16px;color:#5c7485;font-size:12px}.source-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:13px;margin-bottom:18px}.source-box{background:white;border:1px solid var(--line);padding:16px;border-radius:10px}.source-box strong{color:var(--ink);display:block;font-size:12px;margin-bottom:8px}.source-box p{margin:4px 0;line-height:1.8}.source-content h3{font-size:13px;color:var(--ink);margin:23px 0 11px}.source-links{padding-left:18px;font-size:11px;overflow-wrap:anywhere}.audit-section{margin-top:18px}.audit-section summary{cursor:pointer;font-weight:600;color:var(--ink);padding:10px 0}.audit-section .table-wrap{margin-top:10px}footer{display:flex;justify-content:space-between;gap:20px;font-size:10px;color:#82939f;margin-top:27px;padding-top:17px;border-top:1px solid var(--line)}
[hidden]{display:none!important}@media(max-width:1000px){main{padding:27px 22px}.quote-grid{gap:14px}.quote-card,.conversation{padding:23px}.stat{padding:15px}.stat strong{font-size:21px}.source-grid{grid-template-columns:1fr}}
@media(max-width:700px){main{padding:24px 15px}.masthead{gap:10px;align-items:flex-start}h1{font-size:25px}.eyebrow{font-size:9px;letter-spacing:1.6px}.version{font-size:9px;min-width:80px}.pill{font-size:9px}.subheading{font-size:11px}.stats{grid-template-columns:repeat(2,1fr);gap:9px;margin:17px 0}.stat{padding:12px 14px;border-radius:10px}.stat strong{font-size:20px}.stat-label{font-size:10px}.stat small{font-size:10px}.quote-grid{grid-template-columns:1fr}.quote-card,.conversation{padding:22px}.amount-large{font-size:44px}.conversation h2{font-size:17px}.speech{font-size:15px}.detail-costs{grid-template-columns:repeat(2,1fr)}.filters{gap:8px}.search{order:2;max-width:none;flex-basis:calc(100% - 150px)}.filters select{order:3}.result-count{font-size:10px}.section-title h2{font-size:17px}.section-title p{font-size:11px}.notice{gap:3px;font-size:11px}.source-content{font-size:11px}.sources>summary{font-size:13px}footer{flex-direction:column;gap:5px}}
@media print{body{background:white}main{padding:0}.version,.filters,.copy-row button,.cost-details,.sources,#quote-search,#quote-search-label,#quote-result{display:none!important}.quote-card{print-color-adjust:exact;-webkit-print-color-adjust:exact;box-shadow:none}.table-wrap{max-height:none;overflow:visible}table{font-size:9px}th,td{padding:8px 5px}.stats{gap:8px}footer{font-size:9px}}
</style></head><body><main>
<header class="masthead"><div><div class="eyebrow">FUTURES COST TERMINAL</div><h1>先锋<span>·</span>一手成本</h1><p class="subheading">选一个主力合约，直接看开仓大概多少钱一手。</p></div><div class="version"><span class="pill">离线报告快照</span><br>软件版本：@@VERSION@@</div></header>
@@NOTICES@@
<section class="stats" aria-label="快照概览"><div class="stat"><span class="stat-label">价格基准日</span><strong>@@PRICE_DATE@@</strong><small>结算参考，不是实时成交价</small></div><div class="stat"><span class="stat-label">主力合约</span><strong>@@CONTRACT_COUNT@@</strong><small>本快照可确认的具体主力</small></div><div class="stat"><span class="stat-label">可计算开仓费用</span><strong>@@QUOTE_COUNT@@</strong><small>@@PRICE_COUNT@@ 个主力合约有参考价格</small></div><div class="stat"><span class="stat-label">先锋估算口径</span><strong>交易所 × @@MULTIPLE@@</strong><small>仅手续费，未含保障基金</small></div></section>
@@NO_QUOTES@@
<section class="quote-grid" aria-label="单合约一手报价"><div class="quote-card"><label for="quote-search" id="quote-search-label">搜索主力合约</label><input id="quote-search" type="search" placeholder="输入品种、代码或合约号，如 螺纹钢 / rb" autocomplete="off" aria-describedby="quote-result"><label for="quote-select">选择主力合约</label><select id="quote-select"@@SELECT_DISABLED@@>@@SELECT_OPTIONS@@</select><div id="quote-result" class="quote-result" role="status" aria-live="polite">@@CONTRACT_COUNT@@ 个主力合约 · 输入即筛选</div><div class="quote-topline"><span>先锋开仓估算</span><span class="estimate-badge">单边 · 一手</span></div><div class="amount-large"><span class="currency">¥</span><span id="quote-open">@@INITIAL_OPEN@@</span><span class="unit">元 / 手</span></div><div id="quote-status" class="hint" style="color:#b9ceda">@@INITIAL_STATUS@@</div><div class="formula"><span>交易所开仓 <b>¥<span id="quote-exchange">@@INITIAL_EXCHANGE@@</span></b></span><span>× @@MULTIPLE@@ 倍估算</span></div></div><div class="conversation"><div class="section-kicker">客户沟通</div><h2>直接说这一句</h2><blockquote class="speech" id="customer-text">@@INITIAL_TEXT@@</blockquote><div class="copy-row"><span class="hint" id="copy-status" role="status">复制后可按客户语气调整</span><button class="button primary-button" id="copy-button" type="button"@@COPY_DISABLED@@>复制报价</button></div></div>
<details class="cost-details"><summary>展开看平仓费用与保证金</summary><div class="detail-costs"><div>先锋平昨估算 · 元/手<b id="quote-close-y">@@INITIAL_CLOSE_Y@@</b></div><div>先锋平今估算 · 元/手<b id="quote-close-t">@@INITIAL_CLOSE_T@@</b></div><div>公司保证金 · 元/手<b id="quote-margin">@@INITIAL_MARGIN@@</b></div><div>参考价格<b id="quote-price">@@INITIAL_PRICE@@</b></div></div><p class="cost-note">平昨、平今分别按各自的交易所费率 × @@MULTIPLE@@ 估算；缺少规则时留空。保证金只取可用的公司参数，历史情景值在页面末尾。费用均未含保障基金。</p></details></section>
<section aria-labelledby="table-heading"><div class="section-title"><div><h2 id="table-heading">主力合约成本速查</h2><p>先锋开仓放在前面，金额统一按一手显示。</p></div></div><div class="filters"><span class="scope-label">仅主力合约</span><label class="search"><input id="search" type="search" placeholder="搜索主力品种或合约，如 豆粕 / M2701" aria-label="搜索主力成本表" autocomplete="off"></label><select id="market" aria-label="筛选交易所"><option value="">全部交易所</option>@@MARKET_OPTIONS@@</select><span class="result-count" id="result-count"></span></div><div id="main-section">@@MAIN_TABLE@@</div><div id="filtered-empty" class="filtered-empty" hidden>没有匹配的主力合约。试试清空搜索或调整交易所筛选。</div><p class="table-foot">“—”表示缺少可用数据；0.00 表示来源明确为零。按比例收取的费用随参考价格变化。5 倍是本工作台的默认估算策略，可在应用中调整。</p></section>
<details class="sources" id="sources"><summary>数据来源、更新时间与计算明细</summary><div class="source-content"><div class="source-grid"><div class="source-box"><strong>行情与主力</strong><p>价格基准：@@PRICE_DATE@@。主力依据同一交易日持仓量最大且大于零的具体合约选取。</p><p>行情状态：@@REPORT_STATUS@@。CNEquity 读取本机已发布数据；源端缺漏和交易日错位单独标记。</p></div><div class="source-box"><strong>本次先锋报价</strong><p>交易所单边手续费 × @@MULTIPLE@@。此倍数是工作台估算策略，不是已核验的账户收费标准；旧 PDF 参数保留为档案。</p><p>固定收费直接按元/手；比例收费按价格 × 合约乘数 × 比例计算。开、平仓分别计算，保障基金另列。</p></div><div class="source-box"><strong>历史参数与核验记录</strong><p>已保存先锋 PDF 日期：@@COMPANY_VERSION@@。其金额可在全部字段中查询，不替代本次倍数估算。</p><p>历史保证金或旧手工值只作情景参考；当前公司保证金缺失时，主表留空。</p></div></div><h3>主力合约费率依据 · 更新时间在最后一列</h3>@@PROVENANCE_TABLE@@<h3>来源链接</h3>@@SOURCE_LINKS@@<details class="audit-section"><summary>展开主力合约原始字段与历史档案</summary><p>此处保留旧版 PDF、人工覆盖、保证金历史、毛差与核验字段，便于复查。它们不等于上方默认倍数报价。</p>@@AUDIT_TABLE@@</details><p>本 HTML 是生成时的静态快照，打开不会联网更新。要取得新费率、重新估算或修改倍数，请回到工作台页面末尾的“数据来源与更新”。</p></div></details>
<footer><span>FUTURES COST TERMINAL · 本地计算 / 离线可读</span><span>生成于北京时间 @@CREATED@@</span></footer>
</main><script type="application/json" id="quote-data">@@CHOICE_DATA@@</script><script>
(()=>{
'use strict';
const $=id=>document.getElementById(id);
const choices=JSON.parse($('quote-data').textContent);
const selector=$('quote-select');
let rememberedChoice=selector.value===''?null:Number(selector.value);
function setText(id,value){$(id).textContent=value||'—';}
function normalized(value){return String(value||'').normalize('NFKC').toLowerCase().trim().replace(/\s+/gu,' ');}
function matches(text,query){
  const needle=normalized(query),haystack=normalized(text);
  if(!needle)return true;
  return haystack.replace(/\s/gu,'').includes(needle.replace(/\s/gu,''))||needle.split(' ').every(part=>haystack.includes(part));
}
function clearQuote(){
  ['quote-open','quote-exchange','quote-close-y','quote-close-t','quote-margin','quote-price'].forEach(id=>setText(id,'—'));
  const note=choices.length?'没有匹配的主力合约，请调整搜索或交易所筛选。':'暂无可确认的主力合约，请更新带持仓量的行情后重新导出。';
  setText('quote-status',note);
  setText('customer-text',note);
  setText('copy-status','暂无可复制的报价');
  $('copy-button').disabled=true;
}
function updateQuote(){
  if(selector.disabled||selector.value===''){clearQuote();return;}
  const index=Number(selector.value),item=choices[index];
  if(!Number.isInteger(index)||!item){clearQuote();return;}
  rememberedChoice=index;
  setText('quote-open',item.open);
  setText('quote-exchange',item.exchange);
  setText('quote-close-y',item.close_yesterday);
  setText('quote-close-t',item.close_today);
  setText('quote-margin',item.margin);
  setText('quote-price',item.price);
  setText('quote-status',item.status);
  setText('customer-text',item.customer);
  $('copy-button').disabled=!item.quotable;
  setText('copy-status',item.quotable?'复制后可按客户语气调整':'暂缺有效报价，请返回工作台补齐参数');
}
function filterContracts(source){
  if(source){
    const target=source==='quote-search'?'search':'quote-search';
    $(target).value=$(source).value;
  }
  const query=$('quote-search').value,market=$('market').value;
  const visible=[];
  choices.forEach((item,index)=>{if(matches(item.search,query)&&(!market||item.market===market))visible.push(index);});
  let selected=visible.includes(rememberedChoice)?rememberedChoice:visible.find(index=>choices[index].quotable);
  if(selected===undefined)selected=visible[0];
  selector.textContent='';
  visible.forEach(index=>{
    const option=document.createElement('option');
    option.value=String(index);
    option.textContent=choices[index].label;
    option.selected=index===selected;
    selector.appendChild(option);
  });
  selector.disabled=visible.length===0;
  if(selector.disabled){
    const option=document.createElement('option');
    option.value='';
    option.textContent=choices.length?'没有匹配的主力合约':'尚无可确认的主力合约';
    selector.appendChild(option);
  }else{selector.value=String(selected);}
  document.querySelectorAll('#main-table tbody tr[data-search]').forEach(row=>{
    row.hidden=!(matches(row.dataset.search,query)&&(!market||row.dataset.exchange===market));
  });
  setText('result-count',visible.length+' 个主力合约');
  setText('quote-result','找到 '+visible.length+' 个主力合约 · 与下方成本表同步');
  $('filtered-empty').hidden=visible.length>0||choices.length===0;
  updateQuote();
}
async function copyQuote(){
  if($('copy-button').disabled)return;
  const value=$('customer-text').textContent;
  try{
    if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(value);}
    else{
      const area=document.createElement('textarea');
      area.value=value;area.setAttribute('readonly','');area.style.position='fixed';area.style.opacity='0';
      document.body.appendChild(area);area.select();const copied=document.execCommand('copy');area.remove();
      if(!copied)throw new Error('Clipboard unavailable');
    }
    if(!$('copy-button').disabled&&$('customer-text').textContent===value)setText('copy-status','已复制');
  }catch(_){if(!$('copy-button').disabled&&$('customer-text').textContent===value)setText('copy-status','请选中上方文字复制');}
}
selector.addEventListener('change',updateQuote);
$('copy-button').addEventListener('click',copyQuote);
$('quote-search').addEventListener('input',()=>filterContracts('quote-search'));
$('search').addEventListener('input',()=>filterContracts('search'));
$('market').addEventListener('change',()=>filterContracts());
filterContracts();
})();
</script></body></html>'''
