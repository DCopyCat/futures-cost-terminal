"""Local futures quotation desk. Start with: streamlit run app.py."""
from __future__ import annotations

import csv
import html
import io
import json
import traceback
import unicodedata
from datetime import datetime

import pandas as pd
import streamlit as st

from core import BASE, DATA, MARKETS, OUT, TZ, _load_csv, generate, package_report, save_report
from cne_provider import CNEquityFuturesAPI
from cne_runner import CNE_CONFIG, LOG_DIR, refresh_daily
from company_fee_view import format_company_fee_rule
from exchange_fee_provider import SNAPSHOT_NAME, SOURCE_NAME, load_snapshot, refresh_from_akshare, snapshot_status
from fee_pdf import fee_diff, install_fee_pdf, parse_company_fee_pdf
from parameter_import import (
    install_company_margin_csv, install_exchange_margin_csv, merge_company_close_today_csv,
    parse_company_close_today_csv, parse_company_margin_csv, parse_exchange_margin_csv,
)
from quote_engine import (
    build_offline_quotes, money, prepare_quote_report, quote_for_record, summary_csv_bytes,
    summary_rows,
)


def _ensure_local_overrides():
    DATA.mkdir(parents=True, exist_ok=True)
    for name in ('company_overrides', 'exchange_overrides'):
        target = DATA / f'{name}.csv'
        template = BASE / 'templates' / f'{name}.example.csv'
        if not target.exists():
            target.write_bytes(template.read_bytes())


def _money(value):
    return '待获取' if value is None else '¥ ' + money(value)


def _matches_contract_search(record, query):
    """Match names/codes without requiring the user to copy exact casing/spacing."""
    parts = unicodedata.normalize('NFKC', query or '').casefold().split()
    if not parts:
        return True
    haystack = ' '.join(str(record.get(key, '') or '')
                        for key in ('variety_name', 'variety', 'contract'))
    haystack = unicodedata.normalize('NFKC', haystack).casefold()
    # Keep field boundaries: joining "br br2701" would incorrectly match "rb".
    return ''.join(parts) in haystack or all(part in haystack for part in parts)


def _sync_contract_search(source, target):
    # Both controls filter the same contracts, so the quote and table stay aligned.
    st.session_state[target] = st.session_state.get(source, '')


def _csv_download(rows, label, filename, key):
    if not rows:
        return
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    st.download_button(label, ('\ufeff' + buffer.getvalue()).encode('utf-8'),
                       file_name=filename, mime='text/csv', key=key)


def _latest_saved_report():
    """Restore a real local report, including its audit metadata; never a demo."""
    for source in sorted(OUT.glob('*/*_raw.json'), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            raw = json.loads(source.read_text(encoding='utf-8'))
            audit = source.with_name(source.name.replace('_raw.json', '_audit.json'))
            if not audit.exists():
                continue
            report = json.loads(audit.read_text(encoding='utf-8'))
            if not raw.get('records') or report.get('is_demo') or '模拟数据' in report.get('status', ''):
                continue
            report.update(raw)
            report['main_records'] = [r for r in report['records'] if r.get('is_main') == '是']
            return report, str(source.parent)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return None, None


def _generate_report(*, collect, fund, strict, include_dce, force_repair, token):
    """Price collection is explicit. Tariff refresh has its own control at the end."""
    update = None
    try:
        if collect:
            with st.status('正在更新逐合约行情…', expanded=True) as status:
                update = refresh_daily(include_dce=include_dce, force_backfill=force_repair,
                                       progress=lambda message: st.write(message))
                status.update(label='行情采集已结束，正在计算一手成本', state='complete')
            st.session_state['cn_update'] = update
        with st.spinner('正在读取本机行情并计算…'):
            report = generate(CNEquityFuturesAPI(CNE_CONFIG), fund_per_100m=fund,
                              require_complete=strict, tushare_token=token)
            if update:
                report['cn_equity_update_status'] = update.get('status')
                report['cn_equity_quality_gate_exit_code'] = update.get('quality_gate_exit_code')
                report['cn_equity_update_steps'] = [
                    {'command': ' '.join(s.get('args', [])[:4]), 'exit_code': s.get('exit_code')}
                    for s in update.get('steps', [])
                ]
                if any(c != 0 for c in update.get('capture_exit_codes', [])):
                    report['status'] = '部分采集失败，使用本机可用数据'
            directory, _ = save_report(report)
            st.session_state.update(report=report, directory=directory, is_demo=False)
            st.session_state.pop('failure', None)
        st.rerun()
    except Exception as error:
        message = f'{type(error).__name__}: {error}'
        st.session_state['failure'] = message
        LOG_DIR.mkdir(exist_ok=True, parents=True)
        (LOG_DIR / 'last_error.txt').write_text(message + '\n\n' + traceback.format_exc(), encoding='utf-8')
        st.error('行情未能完成更新，已保留原有报价。可在页面末尾检查数据源。')


def _render_history():
    company_rows = _load_csv(DATA / 'company_fees.csv')
    latest = max((r.get('effective_from', '') for r in company_rows), default='')
    rows = [r for r in company_rows if r.get('effective_from') == latest]
    st.markdown('**先锋历史收费档案**')
    st.caption(f'PDF记录日期：{latest or "未知"} · {len(rows)}条。作为历史公司规则对照；首页使用所设倍数估算。')
    catalog = [{
        '交易所': MARKETS.get(r.get('exchange'), r.get('exchange')),
        '品种': r.get('variety_name', ''), '代码': r.get('variety', '').upper(),
        '历史单边规则': format_company_fee_rule(r.get('open_fee_type'), r.get('open_fee_value')),
    } for r in rows]
    st.dataframe(catalog, hide_index=True, use_container_width=True, height=300)
    _csv_download(catalog, '下载历史收费档案', '先锋历史收费档案.csv', 'history_fee_csv')
    from historical_margin import historical_catalog
    history = historical_catalog(DATA)
    names = {(r['exchange'], r['variety']): r.get('variety_name', '')
             for r in _load_csv(DATA / 'contracts.csv')}
    st.markdown('**历史保证金参考**')
    st.caption('历史参数只供复核，不进入首页的当日公司保证金或客户报价。')
    history_view = [{
        '交易所': MARKETS.get(r['exchange'], r['exchange']),
        '品种': names.get((r['exchange'], r['variety']), r['variety']),
        '交易所多头%': r['exchange_long_pct'], '交易所空头%': r['exchange_short_pct'],
        '交易所参考日': r['exchange_as_of'], '先锋多头%': r['company_long_pct'],
        '先锋空头%': r['company_short_pct'], '公司参考日': r['company_as_of'],
        '交易所来源': r['exchange_url'], '公司来源': r['company_url'],
    } for r in history]
    st.dataframe(history_view, hide_index=True, use_container_width=True, height=300)
    _csv_download(history_view, '下载历史保证金档案', '历史保证金参考.csv', 'history_margin_csv')
    from so_listing import listing_contract_rows
    st.markdown('**SO 上市资料**')
    st.caption('首批四个具体合约及挂牌参数保留在档案中；挂牌基准价不代替日行情。')
    st.dataframe(listing_contract_rows(), hide_index=True, use_container_width=True, height=180)


def _render_source_diagnostics(report):
    if st.session_state.get('failure'):
        st.error('最近一次行情更新失败')
        st.code(st.session_state['failure'][:1200], language='text')
    if report:
        st.json({
            '行情交易日': report.get('price_date'),
            '各市场交易日': report.get('market_latest_dates', {}),
            '缺失交易所': report.get('missing_markets', []),
            '落后交易所': report.get('lagging_markets', []),
            '行情读取': report.get('daily_errors', {}),
            '结算参数': report.get('params_errors', {}),
            '行情质量': report.get('cn_equity_source_quality', {}),
        })
    log = LOG_DIR / 'cne_last_run.json'
    if log.exists():
        try:
            last = json.loads(log.read_text(encoding='utf-8'))
            st.write('最近采集状态：', last.get('status', '未知'))
            for i, step in enumerate(last.get('steps', [])):
                st.caption(f"步骤 {i + 1} · 退出码 {step.get('exit_code')}")
                st.code(str(step.get('output', ''))[-1600:] or '无日志', language='text')
            st.download_button('下载本机采集日志', log.read_bytes(), file_name='cne_last_run.json',
                               mime='application/json', key='source_log')
        except (ValueError, OSError) as error:
            st.caption(f'日志无法读取：{error}')
    else:
        st.caption('还没有本机采集日志。首次更新会建立独立期货湖。')

def _render_maintenance():
    st.markdown('#### 默认公司收费与合约规格')
    company_fees = _load_csv(DATA / 'company_fees.csv')
    fee_versions = sorted({r.get('effective_from', '') for r in company_fees if r.get('effective_from')})
    latest_fee = fee_versions[-1] if fee_versions else '未知'
    st.caption(f'公司历史费率来自先锋PDF（记录日期 {latest_fee}）。此处保留核验档案与人工参数；首页开仓估算使用所设倍数。文件与账户费率须核对适用日期。')
    st.markdown('**导入新版公司手续费 PDF（需要人工提供新版公司文件）**')
    st.caption('识别五列表格及更新日期，先预览数量与差异，确认后才会覆盖默认表；旧版自动备份。仅导入开户默认开仓费，绝不猜测平今费和保证金。')
    pdf_upload = st.file_uploader('上传先锋期货最新手续费标准PDF', type=['pdf'], key='company_pdf')
    if pdf_upload is not None:
        try:
            pdf_raw = pdf_upload.getvalue()
            uploaded_version, uploaded_fees = parse_company_fee_pdf(pdf_raw)
            delta = fee_diff(company_fees, uploaded_fees)
            st.info(f'PDF更新日期：{uploaded_version}；识别 {len(uploaded_fees)} 条；收费方式/数值变更 {len(delta)} 条。')
            if delta:
                st.dataframe(delta, hide_index=True, use_container_width=True)
            else:
                st.caption('与当前基准相比无收费数值变化；可能仅更新PDF版本日期。')
            if st.button('确认以此PDF更新公司默认费率', type='primary'):
                result = install_fee_pdf(pdf_raw, DATA)
                st.success(f"公司费率已更新至 {result['version']}，共 {result['rows']} 条；旧版已存到 data/history")
                st.rerun()
        except Exception as error:
            st.error(f'PDF解析/导入校验失败：{type(error).__name__}: {error}')
    st.write(f"已载入 {len(_load_csv(DATA/'contracts.csv'))} 种合约规格、{len(company_fees)} 条公司默认收费。")
    st.caption('公司当日保证金与账户专属费率可通过下方文件补充。首页平今估算使用平今对应的交易所参考费，不沿用开仓费。')
    st.markdown('**批量导入已确认的开户默认平今手续费 CSV**')
    st.caption('采用 templates/company_close_today_template.csv。必须填写生效日、核验日期、具体出处；支持明确免收的 0。仅默认收费，不录客户身份信息，不意味着适用于所有客户账户。')
    closing_upload=st.file_uploader('导入公司默认平今规则（CSV）',type=['csv'],key='bulk_close_today')
    if closing_upload is not None:
        try:
            closing_rows=parse_company_close_today_csv(closing_upload.getvalue())
            st.success(f'格式检查通过：{len(closing_rows)} 条平今规则。请复核来源与账户适用范围。')
            st.dataframe(closing_rows,hide_index=True,use_container_width=True)
            if st.button('确认合并已核验平今规则',key='install_close_today'):
                n=merge_company_close_today_csv(closing_upload.getvalue(),DATA)
                st.success(f'已在本地合并 {n} 条；重新生成报告生效。')
        except Exception as ex:
            st.error('平今规则批量导入失败：'+str(ex))
    st.markdown('**六市场同日合约保证金 CSV（核验补充）**')
    st.caption('采用 templates/exchange_margin_daily_template.csv，必须是官方或经过人工核实的单一交易日、具体合约保证金率。无法自动证明 CSV 真实，且不会延用到次日。')
    margin_upload=st.file_uploader('导入六市场同交易日保证金（CSV）',type=['csv'],key='multi_market_margin')
    if margin_upload is not None:
        try:
            parsed_day, margins=parse_exchange_margin_csv(margin_upload.getvalue())
            count=sum(len(v) for v in margins.values())
            st.success(f'格式检查通过：交易日 {parsed_day}，{count} 个合约。仅按本日适用。')
            if st.button('确认保存该日六市场保证金',key='install_exchange_margin'):
                thedate,n=install_exchange_margin_csv(margin_upload.getvalue(),DATA)
                st.success(f'已在本地保存 {thedate} 共 {n} 个合约；重新生成日报生效。')
        except Exception as ex:
            st.error('交易所保证金导入失败：'+str(ex))
    st.markdown('**公司同交易日保证金 CSV（由内部系统/官方日报核验）**')
    st.caption('采用 templates/company_margin_daily_template.csv，只保存某交易日具体合约的公司默认多空保证金；不收录客户信息，不自动推广为其他交易日或所有账户。')
    company_margin_upload=st.file_uploader('导入公司当日默认保证金（CSV）',type=['csv'],key='company_margin_day')
    if company_margin_upload is not None:
        try:
            dated, confirmed=parse_company_margin_csv(company_margin_upload.getvalue())
            count=sum(len(v) for v in confirmed.values())
            st.success(f'公司保证金 CSV 格式核验：{dated} 共 {count} 个具体合约。')
            if st.button('确认保存公司当日保证金',key='save_company_margin_day'):
                dated,n=install_company_margin_csv(company_margin_upload.getvalue(),DATA)
                st.success(f'保存 {dated} 的公司默认保证金 {n} 条；重新生成日报后更新。')
        except Exception as ex:
            st.error('公司保证金 CSV 校验失败：'+str(ex))
    st.markdown('**公司费率与保证金覆盖项（编辑后需保存）**')
    st.caption('若公司给出了独立平昨或平今费率，可填写 close_yesterday_fee_type/value、close_today_fee_type/value；RATE 为成交金额比例的小数，FIXED 为元/手。**平今必须同时提供 verified_at（核验日）和 source_note（来源说明）才会计算**。勿填入客户身份信息。')
    import pandas as pd
    path = DATA/'company_overrides.csv'
    raw = pd.read_csv(path, dtype=str).fillna('')
    for column in ['close_yesterday_fee_type','close_yesterday_fee_value']:
        if column not in raw.columns: raw[column]=''
    if raw.empty:
        raw = pd.DataFrame([{key:'' for key in raw.columns}])
    edits = st.data_editor(raw, num_rows='dynamic',use_container_width=True, hide_index=True,key='company_overrides')
    if st.button('保存公司参数覆盖项'):
        to_save = edits.fillna('').astype(str)
        to_save = to_save[to_save.apply(lambda row:any(str(x).strip() for x in row.values),axis=1)]
        to_save.to_csv(path,index=False,encoding='utf-8-sig')
        st.success(f'已保存 {len(to_save)} 条覆盖配置（仅当前电脑）')
    st.markdown('**大商所官网/授权系统导出的CSV——无 Token 时的替代方案**')
    st.caption('将官方渠道拿到的数据手工映射成标准 CSV 后导入。程序严格检查交易日，不会把旧结算日参数应用于今天。此处上传文件仅供本机内部核验。')
    date_margin=st.file_uploader('大商所每日合约保证金（CSV）',type=['csv'],key='dce_margin')
    if date_margin is not None:
        try:
            from dce_import import parse_margin_csv
            thedate,pars=parse_margin_csv(date_margin.getvalue())
            st.success(f'已解析 {thedate} 共 {len(pars)} 个合约；这是手工导入的数据，不代表由本程序自动核实官方真伪。')
            if st.button('确认保存该日保证金CSV',key='install_margin'):
                (DATA/('dce_margin_'+thedate+'.csv')).write_bytes(date_margin.getvalue())
                st.success('保证金导入成功；仅用于相同交易日的报告。')
        except Exception as ex:
            st.error('CSV格式校验失败：'+str(ex))
    date_daily=st.file_uploader('大商所每日合约结算价、持仓量（CSV）',type=['csv'],key='dce_daily')
    if date_daily is not None:
        try:
            from dce_import import parse_daily_csv
            thedate,rows=parse_daily_csv(date_daily.getvalue())
            st.success(f'已解析 {thedate} 共 {len(rows)} 个具体合约；仅用于该交易日。')
            if st.button('确认保存该日日行情CSV',key='install_daily'):
                (DATA/('dce_daily_'+thedate+'.csv')).write_bytes(date_daily.getvalue())
                st.success('日行情导入成功；重新生成日报后生效。')
        except Exception as ex:
            st.error('CSV格式校验失败：'+str(ex))
    st.markdown('**交易所缺失参数手工覆盖项**')
    st.caption('交易所人工覆盖只允许 effective_from **精确等于报告结算日**；旧日期不会自动沿用。建议优先用上面的六市场每日保证金 CSV。')
    path2 = DATA/'exchange_overrides.csv'
    raw2 = pd.read_csv(path2,dtype=str).fillna('')
    if raw2.empty:
        raw2 = pd.DataFrame([{key:'' for key in raw2.columns}])
    edits2 = st.data_editor(raw2,num_rows='dynamic',use_container_width=True,hide_index=True,key='exchange_overrides')
    if st.button('保存交易所人工核验项'):
        to_save=edits2.fillna('').astype(str)
        to_save=to_save[to_save.apply(lambda row:any(str(x).strip() for x in row.values),axis=1)]
        to_save.to_csv(path2,index=False,encoding='utf-8-sig')
        st.success(f'已保存 {len(to_save)} 条交易所参数')
    st.caption('fee_type: RATE=成交金额比例的小数（例如万分之5填0.0005），FIXED=元/手；保证金百分比直接填 12 表示12%。交易所原始参数未核单位时仅用于显示。')



_ensure_local_overrides()
st.set_page_config(page_title='先锋 · 一手成本', page_icon='◈', layout='wide', initial_sidebar_state='collapsed')
st.markdown('''<style>
:root{--desk-ink:#142c43;--desk-accent:#177d7f;--desk-muted:#6f7e8e;--desk-line:#e3e9ed}
.stApp{background:#f6f8fa}div.block-container{max-width:1480px;padding:2.1rem 2.5rem 3.5rem}
h1,h2,h3{color:var(--desk-ink);letter-spacing:-.035em}h1{font-size:2.3rem!important;margin-bottom:.15rem!important}
[data-testid="stCaptionContainer"]{color:var(--desk-muted)}
[data-testid="stVerticalBlockBorderWrapper"]>div{border-color:var(--desk-line)!important;border-radius:14px!important;background:#fff}
[data-testid="stMetricLabel"]{color:var(--desk-muted);font-size:13px}
[data-testid="stMetricValue"]{font-variant-numeric:tabular-nums;font-size:1.65rem;font-weight:650;color:var(--desk-ink)}
.stButton button,.stDownloadButton button{border-radius:8px!important;min-height:2.65rem;font-weight:550}
.stButton button[kind="primary"]{background:var(--desk-ink);border-color:var(--desk-ink)}
[data-testid="stExpander"]{background:#fff;border:1px solid var(--desk-line);border-radius:11px}
[data-testid="stDataFrame"]{border:1px solid var(--desk-line);border-radius:10px;overflow:hidden}
.desk-eyebrow{font-size:11px;color:#7b8b99;font-weight:650;letter-spacing:.16em;margin-bottom:.4rem}
.desk-rule{display:inline-block;padding:5px 9px;border-radius:5px;background:#eaf3f1;color:#287b6d;font-size:12px;font-weight:600}
.desk-divider{height:1px;background:var(--desk-line);margin:1.3rem 0 1.5rem}
.quote-hero-label{color:#42716e;font-size:13px;font-weight:600;margin:.4rem 0 .2rem}
.quote-hero-value{font-variant-numeric:tabular-nums;color:#126b63;font-size:3rem;letter-spacing:-.04em;font-weight:700;line-height:1.25}
.quote-hero-value small{font-size:14px;letter-spacing:0;color:#6d8c87;font-weight:400;margin-left:8px}
.quote-note{font-size:12px;color:#7a8996;line-height:1.6;margin-top:.4rem}
@media(max-width:760px){div.block-container{padding:1.3rem 1rem 2rem}.quote-hero-value{font-size:2.4rem}h1{font-size:1.9rem!important}}
</style>''', unsafe_allow_html=True)
_BUILD_VERSION = (BASE / 'VERSION').read_text(encoding='utf-8').strip() if (BASE / 'VERSION').exists() else 'unknown'
_EXCHANGE_FEE_PATH = DATA / SNAPSHOT_NAME

if 'report_loaded' not in st.session_state:
    previous, directory = _latest_saved_report()
    if previous:
        st.session_state.update(report=previous, directory=directory, is_demo=False)
    st.session_state['report_loaded'] = True

with st.sidebar:
    st.markdown('### 报价设置')
    quote_multiple = st.number_input('先锋估算倍数', min_value=0.1, max_value=100.0, value=5.0,
                                    step=0.1, key='quote_multiple',
                                    help='开仓、平昨、平今分别按对应交易所参考费乘此倍数。它是估算口径，不代表已核验账户费率。')
    st.caption('默认：交易所手续费 × 5。\n\n首页金额均为一手、单边、未含保障基金。')
    with st.expander('行情采集设置'):
        strict = st.checkbox('要求六市场同日齐全', value=False, key='strict_markets')
        include_dce = st.checkbox('包含大商所免费行情', value=True, key='include_dce')
        force_repair = st.checkbox('补采最近8日（修复用）', value=False, key='force_repair')
        fund = st.number_input('保障基金（亿分之）', min_value=0.0, max_value=1000.0,
                               value=9.0, step=1.0, key='fund_rate')
        token = st.text_input('Tushare Token（可选）', type='password', key='tushare_token')
        st.caption('Token只保留在当前会话。免费行情由CNEquity采集，保证金单独核验。')
    st.markdown('---')
    st.caption(f'Futures Cost Terminal\n\n版本 {_BUILD_VERSION}')

head, action = st.columns([3.2, 1.8], vertical_alignment='center')
with head:
    st.markdown('<div class="desk-eyebrow">FUTURES COST TERMINAL</div>', unsafe_allow_html=True)
    st.title('先锋 · 一手成本')
    st.caption('看一手大概多少钱，给客户一句明白的报价。')
with action:
    c1, c2 = st.columns(2)
    collect = c1.button('更新行情', type='primary', use_container_width=True, key='collect_prices')
    recalculate = c2.button('读取本机行情', use_container_width=True, key='read_prices')
    st.markdown(f'<div class="desk-rule">先锋估算 = 交易所参考 × {quote_multiple:g}</div>', unsafe_allow_html=True)

if collect or recalculate:
    _generate_report(collect=collect, fund=fund, strict=strict, include_dce=include_dce,
                     force_repair=force_repair, token=token)

references = load_snapshot(_EXCHANGE_FEE_PATH)
reference_status = snapshot_status(_EXCHANGE_FEE_PATH)
raw_report = st.session_state.get('report')
is_demo = bool(st.session_state.get('is_demo'))
report = prepare_quote_report(raw_report, multiple=quote_multiple, reference_rows=references, is_demo=is_demo) if raw_report else None
if report:
    all_rows = report['records']
    main_rows = report['main_records']
    price_date = report.get('price_date', '待获取')
else:
    all_rows = build_offline_quotes(_load_csv(DATA / 'contracts.csv'), references,
                                    multiple=quote_multiple, as_of_date=datetime.now(TZ).date().isoformat())
    main_rows = []
    reference_price_dates = sorted({r.get('quote_price_date') for r in all_rows if r.get('quote_price_date')})
    price_date = (' 至 '.join(dict.fromkeys((reference_price_dates[0], reference_price_dates[-1])))
                  if reference_price_dates else '尚未载入')

if is_demo:
    st.warning('演示模式 · 以下价格和持仓量为虚构数据，仅用于查看界面。')
elif not report:
    st.info('当前显示已保存的合约费用参考。更新行情后可查看具体主力；按成交额收费的合约也可先输入价格试算。')
elif report.get('suspected_stale'):
    st.warning(f'当前报价使用 {price_date} 的历史行情。请更新行情后再按“现在”报价。')
elif report.get('missing_markets') or report.get('lagging_markets'):
    missing = [MARKETS.get(x, x) for x in report.get('missing_markets', [])]
    lagging = [MARKETS.get(x, x) for x in report.get('lagging_markets', [])]
    text = '当前仅展示已取得的合约。'
    if missing:
        text += ' 未覆盖：' + '、'.join(missing) + '。'
    if lagging:
        text += ' 日期未对齐：' + '、'.join(lagging) + '。'
    st.info(text)

summary = st.columns(4)
summary[0].metric('可估算开仓费', f"{sum(r.get('quote_broker_open') is not None for r in all_rows)} 个合约")
summary[1].metric('合约覆盖', f"{sum(bool(r.get('contract')) for r in all_rows)} 个")
summary[2].metric('品种覆盖', f"{len({(r.get('exchange'), r.get('variety')) for r in all_rows})} 个")
summary[3].metric('行情基准日' if report else '参考价日期', price_date)
st.markdown('<div class="desk-divider"></div>', unsafe_allow_html=True)

filter_market, filter_scope = st.columns([1.25, 1.15])
with filter_market:
    market = st.selectbox('交易所', ['全部'] + list(MARKETS),
                          format_func=lambda x: MARKETS.get(x, x), key='quote_market')
with filter_scope:
    scope_options = ['具体主力', '全部合约'] if report else ['已保存合约参考']
    scope = st.selectbox('查看范围', scope_options, key='quote_scope')
base_rows = main_rows if scope == '具体主力' else all_rows

if report and scope == '具体主力' and report.get('unresolved_main'):
    st.caption(f"{len(report['unresolved_main'])}个品种缺少有效持仓量，暂不能确认主力，可切换全部合约查看。")

st.markdown('### 快速报价')
if 'cost_search' not in st.session_state:
    st.session_state['cost_search'] = st.session_state.get('quote_search', '')
keyword = st.text_input('快速定位品种或合约', placeholder='输入：螺纹钢、rb 或 SO2705',
                        key='quote_search', on_change=_sync_contract_search,
                        args=('quote_search', 'cost_search'))
rows = [r for r in base_rows if (market == '全部' or r.get('exchange') == market)
        and _matches_contract_search(r, keyword)]
choices = sorted((r for r in rows if r.get('contract')),
                 key=lambda r: (r.get('quote_broker_open') is None, str(r.get('exchange', '')), str(r.get('contract', ''))))
st.caption(f'找到 {len(choices)} 个具体合约 · 输入后按 Enter，成本表同步定位。')
if choices:
    with st.container(border=True):
        choose, edit = st.columns([2, 1])
        with choose:
            choices_by_id = {str(r.get('exchange', '')).upper() + ':' + str(r.get('contract', '')).lower(): r
                             for r in choices}
            selected_id = st.session_state.get('_selected_quote_contract')
            if st.session_state.get('quote_contract') not in choices_by_id:
                st.session_state['quote_contract'] = (selected_id if selected_id in choices_by_id
                                                     else next(iter(choices_by_id)))
            selected_id = st.selectbox('选择具体合约', list(choices_by_id),
                format_func=lambda key: f"{choices_by_id[key].get('variety_name', '')}  ·  {str(choices_by_id[key].get('contract', '')).upper()}  ·  {MARKETS.get(choices_by_id[key].get('exchange'), choices_by_id[key].get('exchange', ''))}",
                key='quote_contract')
            st.session_state['_selected_quote_contract'] = selected_id
            selected = choices_by_id[selected_id]
        with edit:
            manual = st.checkbox('按输入价格试算', value=False, key='manual_quote_price')
            manual_price = None
            if manual:
                manual_price = st.number_input('输入成交价格', min_value=0.0,
                    value=float(selected.get('quote_price') or selected.get('settlement') or 0.0),
                    format='%.4f', key='price_' + str(selected.get('exchange')) + '_' + str(selected.get('contract')))
                if manual_price <= 0:
                    st.caption('请输入大于0的价格。固定费用不依赖价格。')
        quoted = quote_for_record(selected, multiple=quote_multiple,
                                  price=manual_price if manual else None,
                                  reference_rows=references, report_date=report.get('price_date') if report else None,
                                  is_demo=is_demo)
        hero, secondary = st.columns([1.2, 2])
        with hero:
            st.markdown('<div class="quote-hero-label">先锋开仓估算</div>'
                        f'<div class="quote-hero-value">{html.escape(_money(quoted.get("quote_broker_open")))}<small>元 / 手</small></div>'
                        '<div class="quote-note">单边开仓手续费 · 未含保障基金</div>', unsafe_allow_html=True)
        with secondary:
            fee, margin, tick = st.columns(3)
            fee.metric('交易所开仓参考', _money(quoted.get('quote_exchange_open')))
            margin.metric('公司保证金 / 手', _money(quoted.get('quote_company_margin')))
            tick.metric('每跳盈亏 / 手', _money(quoted.get('quote_tick_value')))
            st.caption(quoted.get('quote_basis', ''))
        st.markdown('**跟客户说**')
        st.code(quoted.get('quote_customer_text') or '暂缺同合约费率或价格，补齐后再报价。', language=None)
        with st.expander('查看开平费用与计算依据'):
            p1, p2, p3 = st.columns(3)
            p1.metric('先锋平昨估算 / 手', _money(quoted.get('quote_broker_close_yesterday')))
            p2.metric('先锋平今估算 / 手', _money(quoted.get('quote_broker_close_today')))
            fund_value = quoted.get('quote_notional')
            p3.metric('开仓保障基金估算 / 手', _money(fund_value * fund / 1e8 if fund_value is not None else None))
            st.caption('开仓、平昨、平今分别按对应交易所费计算；平今未知时不沿用开仓费。以上均为同一参考价格的一手估算。')
            st.caption(f"报价状态：{quoted.get('quote_status', '待获取')} · 保证金状态：{quoted.get('quote_margin_status', '待核')}")
            st.write('交易所开仓规则：', quoted.get('exchange_fee_reference_open_rule', '待获取'))
            st.write('费率来源：', quoted.get('exchange_fee_reference_source') or '待获取')
else:
    st.info('当前筛选下没有可报价的具体合约。清除筛选或更新行情后再试。')

st.markdown('### 一手成本一览')
st.text_input('搜索成本表', placeholder='输入：螺纹钢、rb 或 SO2705',
              key='cost_search', on_change=_sync_contract_search,
              args=('cost_search', 'quote_search'))
st.caption('先锋开仓费用放在第一列金额；所有金额均为元／手。保证金仅展示对应交易日的公司录入值。')
if rows:
    display = summary_rows(rows)
    configuration = {}
    for label in display[0] if display else []:
        if ('元' in label or '参考价' in label or '计算价格' in label) and not any(x in label for x in ('状态', '口径', '规则')):
            configuration[label] = st.column_config.NumberColumn(label, format='%.4f' if label == '计算价格' else '%.2f')
    st.dataframe(pd.DataFrame(display), hide_index=True, use_container_width=True,
                 height=min(560, 38 + len(display) * 35), column_config=configuration)
    st.download_button('下载当前报价表 CSV', summary_csv_bytes(rows),
                        file_name='先锋一手成本' + ('_演示' if is_demo else '') + '.csv',
                        mime='text/csv', key='summary_export')
else:
    st.caption('没有符合筛选的记录。')

if report:
    from core import _html_report, _csv_bytes
    suffix = '_演示' if is_demo else ''
    export_html, export_all, export_zip = st.columns(3)
    export_html.download_button('下载主力报价网页', _html_report(report),
        file_name='先锋主力一手成本_' + price_date + suffix + '.html', mime='text/html',
        use_container_width=True, key='html_export')
    export_all.download_button('下载核验明细 CSV', _csv_bytes(report['records']),
        file_name='期货核验明细_' + price_date + suffix + '.csv', mime='text/csv',
        use_container_width=True, key='audit_export')
    bundle, _ = package_report(report)
    export_zip.download_button('下载全部报告 ZIP', bundle,
        file_name='futures_cost_' + price_date + suffix + '.zip', mime='application/zip',
        use_container_width=True, key='bundle_export')

st.markdown('<div class="desk-divider"></div>', unsafe_allow_html=True)
st.markdown('### 数据与维护')
st.caption('费率规则、旧档案和导入工具集中在这里；首页报价使用同一套金额计算。')

with st.expander('公司参数与核验文件导入', expanded=False):
    _render_maintenance()
with st.expander('历史收费、保证金与上市资料', expanded=False):
    _render_history()
with st.expander('本机历史报告与界面演示', expanded=False):
    saved_reports = sorted(OUT.glob('*/futures_cost_*.html'), reverse=True)
    if saved_reports:
        previous = st.selectbox('选择已保存报告', saved_reports,
                                format_func=lambda p: p.parent.name, key='saved_report')
        st.download_button('下载这份历史报告', previous.read_bytes(),
                            file_name=previous.name, mime='text/html', key='saved_export')
    else:
        st.caption('本机还没有已保存的真实报告。')
    if st.button('打开演示模式（虚构行情）', key='demo_mode'):
        from demo_api import DemoAPI
        demo = generate(DemoAPI(), now=datetime.now(TZ), fund_per_100m=fund)
        demo['status'] = '模拟数据 · 非真实行情'
        demo['is_demo'] = True
        st.session_state.update(report=demo, is_demo=True, directory='演示未保存')
        st.rerun()
    if is_demo and st.button('退出演示模式', key='leave_demo'):
        previous, directory = _latest_saved_report()
        st.session_state.pop('report', None)
        if previous:
            st.session_state['report'] = previous
            st.session_state['directory'] = directory
        st.session_state['is_demo'] = False
        st.rerun()

with st.expander('来源、更新时间与数据诊断', expanded=False):
    st.markdown('**本次报价口径**')
    st.write(f'先锋手续费估算 = 对应具体合约的交易所参考费 × {quote_multiple:g}。默认5倍来自本工作台的报价设置，历史PDF不作为当前账户收费承诺。')
    st.caption('行情优先使用本机已发布的具体合约结算价；输入成交价时按输入值重算。结算价不是盘中实时价。固定元/手费用不依赖价格。')
    st.markdown('**手续费参考来源**')
    st.write(SOURCE_NAME)
    dates = sorted({str(r.get('fee_updated_at', '')) for r in references if r.get('fee_updated_at')})
    st.caption(f'已保存 {len(references)} 条逐合约费率；来源日期：' +
               ((dates[0] + ' 至 ' + dates[-1]) if dates else '待获取'))
    st.caption('官方公告或人工核验记录保留其出处；第三方数据仅作参考。缺少费用、价格或日期时保留对应状态。')
    if reference_status.get('rejected_legacy_rows'):
        st.warning('检测到旧版费率缓存，因计费单位不能确认已暂时停用。请使用本区最后的更新按钮重新获取；原文件仍保留在本机。')
    if reference_status.get('is_historical_seed'):
        st.info('当前使用随软件附带的带日期快照。费率日期、参考价日期分别保留；联网后可刷新。')
    st.caption('本轮适配标准月份合约。大商所18条月均价合约（L/PP/V代码末尾带F）尚未接入，不计入已支持合约数量。')
    st.caption(reference_status.get('status', ''))
    if references:
        source_rows = [{
            '交易所': MARKETS.get(r.get('exchange'), r.get('exchange')),
            '合约': str(r.get('contract', '')).upper(),
            '参考价日期': r.get('source_price_date', ''),
            '费率来源日期': r.get('fee_updated_at', ''),
            '来源': r.get('source_url', '') or r.get('source', ''),
        } for r in references]
        st.dataframe(source_rows, hide_index=True, use_container_width=True, height=220)
    st.markdown('**行情与保证金**')
    st.caption('行情：CNEquity期货湖；交易所结算参数：AKShare、授权接口或同日核验文件；公司保证金：同日公司导入文件。历史保证金与挂牌参数保留为档案，不推成今日应缴金额。')
    _render_source_diagnostics(report)
    st.markdown('[上期所数据](https://www.shfe.com.cn/reports/tradedata/dailyandweeklydata/) · '
                '[能源中心](https://www.ine.cn/) · [大商所](https://www.dce.com.cn/) · '
                '[郑商所](https://www.czce.com.cn/) · [广期所](https://www.gfex.com.cn/) · '
                '[中金所](https://www.cffex.com.cn/)')
    st.markdown('**更新手续费参考**')
    st.caption('联网刷新成功后更新本机缓存；失败时保留可用记录。刷新费率不会修改历史PDF。')
    if st.button('更新手续费参考（联网）', key='refresh_exchange_fee_ref'):
        try:
            with st.spinner('正在读取并核对逐合约费率…'):
                statistics = refresh_from_akshare(_EXCHANGE_FEE_PATH)
            st.session_state['fee_refresh_message'] = (
                statistics.get('status', '手续费参考已更新') +
                f"；当前保留 {statistics['contracts']} 个合约、{statistics['varieties']} 个品种。")
            st.rerun()
        except Exception as error:
            st.warning('手续费参考更新失败，已保留原有可用记录：' + str(error)[:280])
    if st.session_state.get('fee_refresh_message'):
        st.success(st.session_state['fee_refresh_message'])

st.caption(f'先锋 · 一手成本 / {_BUILD_VERSION}　　估算以对应合约、价格和所设倍数为准；实际账户以成交结算为准。')
