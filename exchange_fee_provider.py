"""Dated, non-official exchange-fee references from AKShare / 9qihuo.

The source (9qihuo.com via AKShare) publishes indicative exchange tariffs by
concrete futures contract. Never confuse it with an exchange settlement notice,
account-level broker charges, or an exchange rebate / net profit statement.

Internal rate units are permyriad: 1.0 == one ten-thousandth. AKShare's
misleadingly named "万分之" columns ALREADY contain decimal fractions; convert
once at the adapter boundary. Source quote and fee dates are stored separately.
"""
from __future__ import annotations

import csv
import math
import os
import re
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict
from datetime import datetime, date, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SOURCE_URL = 'https://www.9qihuo.com/qihuoshouxufei'
SOURCE_NAME = 'AKShare / 九期网（第三方交易所费参考）'
SNAPSHOT_NAME = 'exchange_fee_reference.csv'
SCHEMA_VERSION = '2'
BASE_FIELDS = ['exchange','contract','variety','open_rate_permyriad','open_fixed_yuan',
          'close_yesterday_rate_permyriad','close_yesterday_fixed_yuan',
          'close_today_rate_permyriad','close_today_fixed_yuan',
          'fee_updated_at','source_name','source_url','retrieved_at_utc']
FIELDS = BASE_FIELDS + ['schema_version','rate_unit','source_price',
                       'source_price_date','source_price_kind']
MARKETS = ('SHFE','INE','DCE','CZCE','GFEX','CFFEX')
EXCHANGE_NAMES = {
    '上海期货交易所':'SHFE','上海交易所':'SHFE','上期所':'SHFE','SHFE':'SHFE',
    '大连商品交易所':'DCE','大商所':'DCE','DCE':'DCE',
    '郑州商品交易所':'CZCE','郑商所':'CZCE','CZCE':'CZCE','CZC':'CZCE',
    '上海国际能源交易中心':'INE','上海能源交易中心':'INE','能源中心':'INE','INE':'INE',
    '中国金融期货交易所':'CFFEX','中金所':'CFFEX','CFFEX':'CFFEX','CFE':'CFFEX',
    '广州期货交易所':'GFEX','广州交易所':'GFEX','广期所':'GFEX','GFEX':'GFEX',
}
CONTRACT_RE = re.compile(r'^([a-z]{1,3})(\d{3,4})$')


def _number(value: Any) -> float | None:
    if value is None or isinstance(value,bool):return None
    try:
        if isinstance(value,str):
            value = value.strip().replace(',','')
            if not value or value in {'—','--','-','nan','NaN','None','null','/'}:
                return None
            value = re.sub(r'(?:元/手|元)$','',value).strip()
        n = float(value)
    except (TypeError,ValueError,OverflowError):
        return None
    return n if math.isfinite(n) and 0<=n<=1000000 else None


def _rate(value: Any) -> float | None:
    n=_number(value)
    # Rates are in permyriad, NOT fractions or percentages.
    return n if n is not None and n<=100 else None


def _date_of(value: Any) -> str:
    s=str(value or '').strip().replace('/','-')
    if re.fullmatch(r'20\d{6}',s):
        s=s[:4]+'-'+s[4:6]+'-'+s[6:]
    m=re.match(r'^(20\d\d)-(\d\d)-(\d\d)',s)
    if not m:return ''
    try:
        date.fromisoformat(m.group(0))
    except ValueError:
        return ''
    return m.group(0)


def _kind(row: dict, side: str, rate_unit: str) -> tuple[float | None,float | None]:
    if side=='开仓':v='开仓'
    elif side=='平昨':v='平昨'
    elif side=='平今':v='平今'
    else:raise ValueError(side)
    raw_rate = _number(row.get(f'手续费标准-{v}-万分之'))
    rate = _rate(raw_rate * 10000 if rate_unit == 'fraction' and raw_rate is not None else raw_rate)
    raw_yuan = row.get(f'手续费标准-{v}-元')
    text = str(raw_yuan if raw_yuan is not None else '').strip()
    # The "元" column can be "0.5/万分之 (6.2元)": that last number is a
    # quote-derived illustration, NOT another fixed fee to add to the rate.
    if '万分之' in text or '‱' in text:
        match = re.match(r'^([0-9]+(?:\.[0-9]+)?)\s*/?\s*(?:万分之|‱)', text)
        explicit = _rate(match.group(1)) if match else None
        if explicit is None or (rate is not None and not math.isclose(rate, explicit, abs_tol=1e-9)):
            return None, None
        return explicit, None
    if raw_rate is not None and rate is None:
        return None, None
    if rate is not None and rate > 0:
        return rate, None
    return rate, _number(raw_yuan)


def normalize_reference_rows(raw_rows: list[dict], *, retrieved_at_utc: str = '',
                             rate_unit: str = 'fraction') -> list[dict]:
    """Normalize AKShare's decimal fractions into our explicit permyriad schema.

    Callers with already-normalized source columns must opt into ``permyriad``.
    Unit detection by numeric magnitude is deliberately not supported.
    """
    if rate_unit not in {'fraction', 'permyriad'}:
        raise ValueError('rate_unit must be fraction or permyriad')
    if not retrieved_at_utc:
        retrieved_at_utc=datetime.now(timezone.utc).isoformat(timespec='seconds')
    unique:dict[tuple[str,str],dict|None] = {}
    for raw in raw_rows:
        ex = EXCHANGE_NAMES.get(str(raw.get('交易所名称') or raw.get('交易所') or '').strip())
        sym=str(raw.get('合约代码') or '').strip().lower().replace(' ','')
        m=CONTRACT_RE.fullmatch(sym)
        if not ex or not m:continue
        params=[_kind(raw,s,rate_unit) for s in ('开仓','平昨','平今')]
        if all(rate is None and fixed is None for rate,fixed in params):continue
        if any(rate is not None and rate<0 or fixed is not None and fixed<0 for rate,fixed in params):continue
        record={'exchange':ex,'contract':sym,'variety':m.group(1),
                'open_rate_permyriad':params[0][0],'open_fixed_yuan':params[0][1],
                'close_yesterday_rate_permyriad':params[1][0],'close_yesterday_fixed_yuan':params[1][1],
                'close_today_rate_permyriad':params[2][0],'close_today_fixed_yuan':params[2][1],
                'fee_updated_at':_date_of(raw.get('手续费更新时间')),
                'source_name':SOURCE_NAME,'source_url':SOURCE_URL,'retrieved_at_utc':retrieved_at_utc,
                'schema_version':SCHEMA_VERSION,'rate_unit':'permyriad',
                'source_price':_number(raw.get('现价')),
                'source_price_date':_date_of(raw.get('价格更新时间')),
                'source_price_kind':'第三方现价'}
        if record['source_price'] is None or record['source_price'] <= 0:
            record['source_price'] = None
            record['source_price_kind'] = ''
        key=(ex,sym)
        old=unique.get(key,'NOT_SEEN')
        if old=='NOT_SEEN':unique[key]=record
        elif old is None:continue
        elif all(old.get(k)==record.get(k) for k in FIELDS if k not in {'retrieved_at_utc'}):continue
        else:
            # Differing duplicated contracts cannot be assigned a deterministic fee.
            unique[key]=None
    return sorted((x for x in unique.values() if x is not None),key=lambda v:(v['exchange'],v['contract']))


def write_snapshot(path: Path, rows: list[dict]) -> None:
    """Atomic data snapshot; don't destroy the last good cache on failed fetch."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8-sig',newline='',
        dir=path.parent,prefix='.exchange_fee_',suffix='.tmp',delete=False) as t:
        writer=csv.DictWriter(t,fieldnames=FIELDS,extrasaction='ignore',lineterminator='\n')
        writer.writeheader();writer.writerows(rows)
        name=t.name
    try:os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def _read_snapshot(path: Path) -> tuple[list[dict], int]:
    """Return usable rows and rejected legacy-unit row count, without mutations."""
    try:
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f)
            if not set(BASE_FIELDS).issubset(reader.fieldnames or []):return [], 0
            rows=list(reader)
    except (OSError,UnicodeError,csv.Error):return [], 0
    verified=[]
    rejected_legacy=0
    for row in rows:
        market=row.get('exchange','')
        code=row.get('contract','')
        if market not in MARKETS or not CONTRACT_RE.fullmatch(code):continue
        # Before v0.7 AKShare fractional rates were accidentally cached as
        # permyriad. Never reuse/multiply ambiguous old rows based on magnitude.
        is_akshare = ('akshare' in row.get('source_name','').lower()
                      or '9qihuo.com' in row.get('source_url',''))
        if is_akshare and (row.get('schema_version') != SCHEMA_VERSION
                          or row.get('rate_unit') != 'permyriad'):
            rejected_legacy += 1
            continue
        if row.get('rate_unit') not in (None,'','permyriad'):
            continue
        parsed={**row}
        for k in FIELDS:
            if k.endswith(('_rate_permyriad','_fixed_yuan')):
                parsed[k]=_rate(row.get(k)) if k.endswith('_rate_permyriad') else _number(row.get(k))
        if not any(parsed.get(k) is not None for k in FIELDS if k.endswith(('_rate_permyriad','_fixed_yuan'))):
            continue
        parsed['fee_updated_at'] = _date_of(row.get('fee_updated_at'))
        parsed['source_price'] = _number(row.get('source_price'))
        if parsed['source_price'] is not None and parsed['source_price'] <= 0:
            parsed['source_price'] = None
        parsed['source_price_date'] = _date_of(row.get('source_price_date'))
        parsed['source_price_kind'] = row.get('source_price_kind','')
        verified.append(parsed)
    return verified, rejected_legacy


def _seed_paths(path: Path) -> list[Path]:
    """Newest bundled capture first; its capture date is not a fee date."""
    candidates=[]
    for candidate in path.parent.glob('exchange_fee_seed_20*.csv'):
        match=re.fullmatch(r'exchange_fee_seed_(20\d{6})\.csv',candidate.name)
        if match and _date_of(match.group(1)):
            candidates.append(candidate)
    return sorted(candidates,key=lambda p:p.name,reverse=True)


def _newest_seed(path: Path) -> tuple[list[dict], Path | None]:
    for candidate in _seed_paths(path):
        rows,_=_read_snapshot(candidate)
        if rows:
            return rows,candidate
    return [],None


def _dated_rows(sources: list[list[dict]], day: str) -> list[dict]:
    """Latest known rate per dated contract; later source wins a same-day tie."""
    selected={}
    priorities={}
    for priority,rows in enumerate(sources):
        for row in rows:
            fee_day=_date_of(row.get('fee_updated_at'))
            if not fee_day or fee_day>day:
                continue
            ex=row['exchange']
            code=_czce_canonical(row['contract'],day) if ex=='CZCE' else row['contract']
            key=(ex,code)
            rank=(fee_day,priority)
            if key not in priorities or rank>priorities[key]:
                selected[key]=row
                priorities[key]=rank
    return [selected[k] for k in sorted(selected)]


def load_snapshot(path: Path, *, as_of_date: str | None = None) -> list[dict]:
    """Use a valid local cache or newest bundled capture for a current view.

    Historical views combine all dated seeds and the cache, selecting the most
    recent fee known by that report day. Cache wins a same-day tie. No duplicate
    contract versions escape into the strict matching/calculation layer.
    """
    path=Path(path)
    rows,_ = _read_snapshot(path)
    if as_of_date is not None:
        day=_date_of(as_of_date)
        if not day:
            raise ValueError('as_of_date must be a valid YYYY-MM-DD or YYYYMMDD date')
        seeds=[_read_snapshot(p)[0] for p in reversed(_seed_paths(path)) if p!=path]
        return _dated_rows(seeds+[rows],day)
    if rows:
        return rows
    return _newest_seed(path)[0]


def snapshot_status(path: Path) -> dict:
    """Explain cache provenance/legacy rejection for the maintenance panel."""
    path=Path(path)
    rows,rejected = _read_snapshot(path)
    direct_seed=bool(re.fullmatch(r'exchange_fee_seed_20\d{6}\.csv',path.name))
    seed = direct_seed or not bool(rows)
    seed_path=path if direct_seed and rows else None
    if rows:
        usable=rows
    else:
        usable,seed_path=_newest_seed(path)
    seed_date=_date_of(seed_path.stem.rsplit('_',1)[-1]) if seed_path else ''
    days = [r['fee_updated_at'] for r in usable if r.get('fee_updated_at')]
    latest_fetch=max((r.get('retrieved_at_utc','') for r in usable),default='')
    fresh=sorted({r['exchange'] for r in usable if not seed and latest_fetch and r.get('retrieved_at_utc')==latest_fetch})
    covered={r['exchange'] for r in usable}
    retained=sorted(covered-set(fresh)) if not seed else []
    missing=sorted(set(MARKETS)-covered)
    coverage_note=f'{len(fresh)}所更新、{len(retained)}所历史保留、{len(missing)}所缺失'
    return {'contracts':len(usable), 'is_historical_seed':seed and bool(usable),
            'is_builtin_seed':seed and bool(usable),
            'snapshot_origin':'bundled' if seed and usable else 'local' if usable else 'none',
            'seed_date':seed_date, 'seed_file':seed_path.name if seed_path else '',
            'rejected_legacy_rows':rejected, 'needs_refresh':bool(rejected) or not rows,
            'status':('旧版费率缓存单位不明确，请重新联网更新' if rejected else
                      f'内置参考快照 {seed_date}；覆盖{len(covered)}所' if seed and usable else
                      '暂无费用参考' if not usable else '本地费用参考；'+coverage_note),
            'fresh_markets':fresh, 'retained_markets':retained,
            'bundled_markets':sorted(covered) if seed else [],
            'missing_markets':missing, 'partial':bool(missing) if seed else len(fresh)<len(MARKETS),
            'updated_min':min(days) if days else '',
            'updated_max':max(days) if days else ''}


def refresh_from_akshare(path: Path, *, loader=None, min_contracts:int=80, min_markets:int=5) -> dict:
    """Refresh available markets, retaining dated evidence for missing markets.

    Upstream source is independently sourced and NOT the exchanges' own API.
    This function is called only on an explicit Streamlit refresh, not in core.
    """
    if loader is None:
        import akshare as ak
        api=getattr(ak,'futures_fee_9qihuo',None) or getattr(ak,'futures_comm_info',None)
        if not callable(api):
            raise RuntimeError('当前 AKShare 未提供九期网手续费接口，请更新 AKShare')
        loader=lambda:api(symbol='所有')
    frame=loader()
    if hasattr(frame,'to_dict'):rows=frame.to_dict(orient='records')
    else:rows=list(frame)
    parsed=normalize_reference_rows(rows)
    # A superficially large cache can still be missing *every* proportional
    # product (e.g. the source replaces 万分之 with Unicode ‱). Compare against
    # actual upstream contracts and fee cells before accepting any snapshot.
    parsed_by_key={(r['exchange'],r['contract']):r for r in parsed}
    raw_keys=set()
    unsupported_symbols=set()
    proportional_cells=0
    failed_proportional=[]
    for raw in rows:
        ex=EXCHANGE_NAMES.get(str(raw.get('交易所名称') or raw.get('交易所') or '').strip())
        sym=str(raw.get('合约代码') or '').strip().lower().replace(' ','')
        if not ex or not CONTRACT_RE.fullmatch(sym):
            if ex and sym:
                unsupported_symbols.add(f'{ex}/{sym}')
            continue
        key=(ex,sym);raw_keys.add(key)
        normalized=parsed_by_key.get(key,{})
        for chinese,side in (('开仓','open'),('平昨','close_yesterday'),('平今','close_today')):
            numeric=_number(raw.get(f'手续费标准-{chinese}-万分之'))
            raw_cell=raw.get(f'手续费标准-{chinese}-元')
            cell=str(raw_cell if raw_cell is not None else '')
            proportional=(numeric is not None and numeric>0) or any(unit in cell for unit in ('万分之','‱','‰','%'))
            if proportional:
                proportional_cells+=1
                if normalized.get(f'{side}_rate_permyriad') is None:
                    failed_proportional.append(f'{ex}/{sym}/{chinese}')
    if failed_proportional:
        examples='、'.join(failed_proportional[:5])
        raise RuntimeError(f'比例费率解析不完整或单位冲突（{len(failed_proportional)}/{proportional_cells} 项；{examples}），已保留原快照')
    if raw_keys and len(parsed)<len(raw_keys)*0.95:
        raise RuntimeError(f'上游合约解析覆盖不足（{len(parsed)}/{len(raw_keys)}），已保留原快照')
    by_market={e:sum(x['exchange']==e for x in parsed) for e in MARKETS}
    if len(parsed)<min_contracts or len([x for x in by_market.values() if x])<min_markets:
        raise RuntimeError(f'第三方费率源覆盖不足（{len(parsed)} 合约，{len([x for x in by_market.values() if x])} 市场），未覆盖旧快照')
    open_ready=sum(r.get('open_rate_permyriad') is not None or r.get('open_fixed_yuan') is not None for r in parsed)
    if open_ready<min_contracts or open_ready<len(parsed)*0.9:
        raise RuntimeError('费用源开仓规则不完整，已保留原快照')
    path=Path(path)
    old,_ = _read_snapshot(path)
    # A missing market may retain its dated seed even when other markets have a
    # newer local cache. Retained rows keep their original fee/retrieval dates.
    seed_sources=[_read_snapshot(p)[0] for p in reversed(_seed_paths(path)) if p!=path]
    seed_rows=_dated_rows(seed_sources,datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat())
    old_keys={(r['exchange'],r['contract']) for r in old}
    old=old+[r for r in seed_rows if (r['exchange'],r['contract']) not in old_keys]
    fresh_markets={e for e,n in by_market.items() if n}
    if old:
        old_counts={e:sum(x['exchange']==e for x in old) for e in MARKETS}
        previous_fresh_count=sum(old_counts[e] for e in fresh_markets)
        if len(parsed)<previous_fresh_count*0.75 or any(old_counts[e] and by_market[e]<max(1,old_counts[e]*0.6) for e in fresh_markets):
            raise RuntimeError('费用源覆盖显著缩减，已保留原快照')
    dated = [r for r in parsed if r['fee_updated_at']]
    if len(dated)<len(parsed):
        raise RuntimeError('费用源缺少有效日期，已保留原快照')
    today=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    if any(r['fee_updated_at']>today or (r['source_price_date'] and r['source_price_date']>today) for r in parsed):
        raise RuntimeError('费用源包含未来日期，已保留原快照')
    old_latest=max((r.get('fee_updated_at','') for r in old if r['exchange'] in fresh_markets),default='')
    if old_latest and max(r['fee_updated_at'] for r in dated)<old_latest:
        raise RuntimeError('费用源日期早于本地快照，已保留原快照')
    retained=[r for r in old if r['exchange'] not in fresh_markets]
    merged=sorted(parsed+retained,key=lambda r:(r['exchange'],r['contract']))
    retained_markets={r['exchange'] for r in retained}
    missing_markets=set(MARKETS)-fresh_markets-retained_markets
    write_snapshot(path,merged)
    days=[r['fee_updated_at'] for r in merged if r.get('fee_updated_at')]
    fresh_days=[r['fee_updated_at'] for r in parsed]
    return {'contracts':len(merged),'fresh_contracts':len(parsed),
            'raw_contracts':len(raw_keys),'proportional_cells':proportional_cells,
            'raw_rows':len(rows),'unsupported_symbols':sorted(unsupported_symbols),
            'varieties':len({(x['exchange'],x['variety']) for x in merged}),
            'markets':{e:sum(x['exchange']==e for x in merged) for e in MARKETS},
            'source':SOURCE_NAME, 'fresh_markets':sorted(fresh_markets),
            'retained_markets':sorted(retained_markets), 'missing_markets':sorted(missing_markets),
            'partial':len(fresh_markets)<len(MARKETS),
            'status':f'{len(fresh_markets)}所更新、{len(retained_markets)}所历史保留、{len(missing_markets)}所缺失',
            'updated_min':min(days) if days else '', 'updated_max':max(days) if days else '',
            'fresh_updated_min':min(fresh_days) if fresh_days else '',
            'fresh_updated_max':max(fresh_days) if fresh_days else ''}


def _czce_canonical(contract: str, report_date: str = '') -> str:
    """Use the dated decade for CZCE's YMM symbol; never guess across decades."""
    contract=str(contract).lower()
    match=CONTRACT_RE.fullmatch(contract)
    if not match or len(match.group(2))==4:
        return contract
    report_day=_date_of(report_date)
    if not report_day:
        return contract
    year=int(report_day[:4]); digit=int(match.group(2)[0])
    candidate=min((year//10*10+digit-10,year//10*10+digit,year//10*10+digit+10),
                  key=lambda x:abs(x-year))
    return match.group(1)+str(candidate)[-2:]+match.group(2)[1:]


def _contract_match(rows:list[dict], exchange:str, contract:str, report_date:str='')->dict|None:
    exchange=str(exchange).upper();contract=str(contract).lower()
    candidates=[r for r in rows if r.get('exchange')==exchange and r.get('contract')==contract]
    if len(candidates)==1:return candidates[0]
    if candidates:return None
    # Both directions, scoped to the report decade when its date is available.
    if exchange=='CZCE' and CONTRACT_RE.fullmatch(contract):
        if _date_of(report_date):
            target=_czce_canonical(contract,report_date)
            candidates=[r for r in rows if r.get('exchange')=='CZCE'
                        and _czce_canonical(r.get('contract',''),report_date)==target]
        elif len(CONTRACT_RE.fullmatch(contract).group(2))==4:
            family=CONTRACT_RE.fullmatch(contract).group(1)
            candidates=[r for r in rows if r.get('exchange')=='CZCE' and r.get('contract')==family+contract[-3:]]
        if len(candidates)==1:return candidates[0]
    return None


def select_contract_reference(rows:list[dict], exchange:str, contract:str,
                              report_date:str)->dict|None:
    """Pick only the same contract and never backdate a future fee snapshot.

    SO's launch notice is a historical fallback. A dated same-contract quote
    *after* launch may replace it, clearly identified as third-party reference.
    """
    from so_listing import official_exchange_fee_record, FIRST_LISTED
    day=_date_of(report_date)
    if not day:
        return None
    exchange=str(exchange).upper();contract=str(contract).lower()
    is_so=exchange=='CZCE' and bool(re.fullmatch(r'so\d{3,4}',contract))
    if is_so and day.replace('-','')<FIRST_LISTED:
        return None
    canonical=_czce_canonical(contract,day) if exchange=='CZCE' else contract
    official=official_exchange_fee_record(exchange,canonical,day)
    cached=_contract_match(rows,exchange,contract,day)
    cached_day=_date_of(cached.get('fee_updated_at')) if cached else ''
    if cached and cached_day and cached_day>day:
        cached=None
    if official is not None:
        if cached is not None and cached_day.replace('-','')>FIRST_LISTED:
            return {**cached,'reference_kind':'third_party'}
        return {**official,'reference_kind':'official_listing'}
    return {**cached,'reference_kind':'third_party'} if cached is not None else None


def amount_for_side(record:dict, side:str, notional:float|None)->float|None:
    p={ 'open':'open','close_yesterday':'close_yesterday','close_today':'close_today' }.get(side)
    if not p:raise ValueError(side)
    fixed=_number(record.get(p+'_fixed_yuan'))
    rate=_rate(record.get(p+'_rate_permyriad'))
    if fixed is None and rate is None:return None
    valid_notional=None
    if not isinstance(notional,bool):
        try:
            value=float(notional)
            if math.isfinite(value) and value>0:valid_notional=value
        except (TypeError,ValueError,OverflowError):pass
    if rate is not None and rate>0 and valid_notional is None:return None
    amount=(fixed or 0.0)+(valid_notional or 0.0)*(rate or 0.0)/10000
    return round(amount,4)


def _money_text(value:float)->str:
    # Conventional half-up display for customer-facing RMB (base remains 4dp).
    rounded=Decimal(str(value)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
    return f'{rounded:,.2f}'


def _as_money(value:float|None)->str:
    return f'¥{_money_text(value)}/手' if value is not None else '待核'


def _side_rule(record:dict, side:str)->str:
    r=_rate(record.get(side+'_rate_permyriad'))
    fixed=_number(record.get(side+'_fixed_yuan'))
    if r is None and fixed is None:return '待核'
    parts=[]
    if r is not None and r!=0:parts.append(f'万分之{r:g}')
    if fixed is not None and fixed!=0:parts.append(f'{fixed:g}元/手')
    if not parts:return '0元/手（此来源标为免收）'
    return ' + '.join(parts)


def compare_exchange_vs_broker(rows:list[dict], exchange:str, contract:str,
                               report_date:str, notional:float|None,
                               broker_default:float|None)->dict:
    """The *gross difference* is not broker profit, net revenue, nor a customer quote."""
    out={'exchange_fee_reference_open':None,'exchange_fee_reference_close_yesterday':None,
         'exchange_fee_reference_close_today':None,'exchange_fee_reference_display':'待核（无匹配合约第三方数据）',
         'exchange_fee_reference_open_rule':'待核','exchange_fee_reference_close_today_rule':'待核',
         'exchange_fee_reference_updated':'','exchange_fee_reference_status':'同合约参考未获取',
         'exchange_fee_reference_source':'','broker_minus_exchange_open':None,
         'broker_minus_exchange_display':'待核','broker_over_exchange_multiple':None,
         'broker_over_exchange_display':'待核'}
    for side in ('open','close_yesterday','close_today'):
        for unit in ('rate_permyriad','fixed_yuan'):
            out[f'exchange_fee_reference_{side}_{unit}']=None
    out.update(exchange_fee_reference_kind='',exchange_fee_source_price=None,
               exchange_fee_source_price_date='',exchange_fee_source_price_kind='')
    from so_listing import ANNOUNCEMENT_DATE
    report_day = _date_of(report_date)
    ref = select_contract_reference(rows,exchange,contract,report_date)
    if ref is None:
        cached=_contract_match(rows,exchange,contract,report_date)
        cached_day=_date_of(cached.get('fee_updated_at')) if cached else ''
        if cached_day and report_day and cached_day>report_day:
            out.update(exchange_fee_reference_updated=cached_day,
                       exchange_fee_reference_status='第三方参考 '+cached_day+'；晚于报告日，未用于计算',
                       exchange_fee_reference_display='待核（费率日期晚于报告日）')
        return out
    official=ref.get('reference_kind')=='official_listing'
    date_text=ref.get('fee_updated_at','')
    extra=''
    if date_text and report_day:
        try:
            difference=(date.fromisoformat(report_day)-date.fromisoformat(date_text)).days
            if difference>3:extra='；早于报告日'
        except ValueError:pass
    status=('郑商所挂牌费率公告 '+ANNOUNCEMENT_DATE+'（2026-11-12起；后续变更待核）'
            if official else '第三方参考 '+(date_text or '日期未知')+extra)
    open_amount=amount_for_side(ref,'open',notional)
    close_y=amount_for_side(ref,'close_yesterday',notional)
    close_t=amount_for_side(ref,'close_today',notional)
    out.update(exchange_fee_reference_open=open_amount,
               exchange_fee_reference_close_yesterday=close_y,
               exchange_fee_reference_close_today=close_t,
               exchange_fee_reference_display=(_as_money(open_amount)+
                    ('（郑商所挂牌公告 2026-11-06）' if official
                     else f'（第三方参考{date_text or "日期待核"}）'))
                    if open_amount is not None else '待核（缺金额/结算价）',
               exchange_fee_reference_open_rule=_side_rule(ref,'open'),
               exchange_fee_reference_close_today_rule=_side_rule(ref,'close_today'),
               exchange_fee_reference_updated=date_text,
               exchange_fee_reference_status=status,
               exchange_fee_reference_source=ref.get('source_url',SOURCE_URL),
               exchange_fee_reference_kind=ref.get('reference_kind',''),
               exchange_fee_source_price=ref.get('source_price'),
               exchange_fee_source_price_date=ref.get('source_price_date',''),
               exchange_fee_source_price_kind=ref.get('source_price_kind',''))
    for side in ('open','close_yesterday','close_today'):
        for unit in ('rate_permyriad','fixed_yuan'):
            out[f'exchange_fee_reference_{side}_{unit}']=ref.get(f'{side}_{unit}')
    if broker_default is not None and open_amount is not None:
        diff=round(broker_default-open_amount,4)
        out['broker_minus_exchange_open']=diff
        out['broker_minus_exchange_display']=f'¥{_money_text(diff)}/手（仅毛差）'
        if open_amount>0:
            mult=round(broker_default/open_amount,4)
            out['broker_over_exchange_multiple']=mult
            out['broker_over_exchange_display']=f'{mult:,.2f}×（参考）'
        else:out['broker_over_exchange_display']='不可计算（交易所参考值为0）'
    return out


def variety_catalog(rows:list[dict], broker_rows:list[dict]) -> list[dict]:
    """One dashboard row per saved broker default, with no invented variety fee."""
    grouped=defaultdict(list)
    for row in rows:grouped[(row['exchange'],row['variety'])].append(row)
    result=[]
    for row in broker_rows:
        ex,var=row.get('exchange'),row.get('variety')
        refs=grouped.get((ex,var),[])
        rule_names={_side_rule(r,'open') for r in refs}
        rule_label=(next(iter(rule_names)) if len(rule_names)==1
                    else '不同合约费率有差异；按合约核验' if refs else '待核')
        latest=max((x['fee_updated_at'] for x in refs if x.get('fee_updated_at')),default='')
        ref_count=len(refs)
        if ex=='CZCE' and var=='so':
            from so_listing import EXCHANGE_FEE_PERMYRIAD, ANNOUNCEMENT_DATE, INITIAL_CONTRACTS, FIRST_LISTED
            newer=[r for r in refs if _date_of(r.get('fee_updated_at')).replace('-','')>FIRST_LISTED]
            if not newer:
                rule_label=f'万分之{EXCHANGE_FEE_PERMYRIAD:g}（郑商所挂牌公告）'
                latest=ANNOUNCEMENT_DATE
                ref_count=len(INITIAL_CONTRACTS)
        result.append({'exchange':ex,'variety':var,'variety_name':row.get('variety_name',''),
                       'exchange_open_rule':rule_label,
                       'exchange_fee_update':latest,
                       'reference_contracts':ref_count,
                       'broker_default_type':row.get('open_fee_type'),
                       'broker_default_value':row.get('open_fee_value'),
                       'broker_date':row.get('effective_from')})
    return result
