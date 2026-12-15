"""The downloaded HTML contains main contracts only, including hidden payloads.

Run this file with an output filename to create the real rendered pages consumed
by html_export_smoke.cjs. The fictional fixture is shared by both checks.
"""
from __future__ import annotations

from copy import deepcopy
from html.parser import HTMLParser
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from quote_export import html_report


class Page(HTMLParser):
    """Collect tags and their text with the standard HTML parser, without JS."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.nodes = []
        self.stack = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "text": "", "parents": self.stack[:]}
        self.nodes.append(node)
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        for node in self.stack:
            node["text"] += data

    def by_id(self, identifier):
        return next(node for node in self.nodes if node["attrs"].get("id") == identifier)

    def within(self, identifier, tag):
        return [node for node in self.nodes if node["tag"] == tag and any(
            parent["attrs"].get("id") == identifier for parent in node["parents"]
        )]


def _row(exchange, name, variety, contract, amount, *, is_main="是", price=3000):
    return {
        "exchange": exchange,
        "exchange_name": {"SHFE": "上期所", "CZCE": "郑商所", "DCE": "大商所"}[exchange],
        "variety_name": name,
        "variety": variety,
        "contract": contract,
        "is_main": is_main,
        "quote_broker_open": amount,
        "quote_exchange_open": amount / 5,
        "quote_broker_close_today": amount * 2,
        "quote_broker_close_yesterday": amount,
        "quote_company_margin": 5000,
        "quote_price": price,
        "quote_price_date": "2026-12-14",
        "quote_price_kind": "测试参考价",
        "quote_tick_value": 10,
        "quote_status": "演示 · 虚构数据",
        "quote_customer_text": f"【演示数据，不用于报价】{name} {contract.upper()} 约 {amount:.2f} 元/手。",
        "quote_basis": "测试用虚构价格，交易所手续费 × 5",
        "exchange_fee_reference_open_rule": "固定元/手（测试）",
        "exchange_fee_reference_status": "测试来源",
        "exchange_fee_reference_updated": "2026-12-14",
        "exchange_fee_reference_source": f"https://example.test/main/{contract}",
    }


def sample_report():
    main = [
        _row("SHFE", "螺纹钢", "rb", "rb2701", 15.20),
        _row("CZCE", "葵花籽油", "so", "so2705", 98.49, price=9849),
        _row("DCE", "豆粕", "m", "m2701", 7.50),
    ]
    non_main = _row("SHFE", "远月不应展示", "rb", "rb2705", 98765.43, is_main="否")
    non_main["exchange_fee_reference_source"] = "https://example.test/UNLISTED_FAR_MONTH_SOURCE"
    return {
        "records": [*main, non_main],
        "main_records": main,
        "quote_multiple": 5,
        "price_date": "2026-12-14",
        "created_at_bjt": "2026-12-14T16:00:00+08:00",
        "status": "演示模拟数据",
        "is_demo": True,
        "company_baseline_version": "2026-11-02",
    }


def untrusted_report():
    report = sample_report()
    row = report["main_records"][0]
    injection = '</script><img src="x" onerror="globalThis.__exportInjected=1"> & <script>globalThis.__exportInjected=2</script>'
    row["variety_name"] = injection
    row["quote_customer_text"] = injection
    row["exchange_fee_reference_source"] = 'javascript:globalThis.__exportInjected=3'
    return report, injection


def test_only_main_contracts_reach_every_export_surface():
    report = sample_report()
    original = deepcopy(report)
    html = html_report(report).decode("utf-8")
    page = Page(html)
    assert report == original, "Rendering must not mutate the collected report."
    assert "rb2705" not in html.casefold()
    assert "远月不应展示" not in html
    assert "UNLISTED_FAR_MONTH_SOURCE" not in html
    assert "98,765.43" not in html
    assert "全部合约" not in html
    assert not any(node["attrs"].get("id") in {"all-section", "all-table", "allbtn", "mainbtn"} for node in page.nodes)

    choices = json.loads(page.by_id("quote-data")["text"])
    assert len(choices) == 3
    assert len(page.within("quote-select", "option")) == 3
    for table in ("main-table", "provenance-table", "audit-table"):
        rows = [node for node in page.within(table, "tr") if "data-search" in node["attrs"]]
        assert len(rows) == 3, table
        text = " ".join(row["text"] for row in rows).casefold()
        assert all(contract in text for contract in ("rb2701", "so2705", "m2701")), table
    stat_values = [node["text"] for node in page.nodes if node["tag"] == "strong" and any(
        "stat" in parent["attrs"].get("class", "").split() for parent in node["parents"]
    )]
    assert stat_values[1:3] == ["3", "3"], "Counts must describe the main-only export."


def test_search_is_available_beside_contract_selector_and_cost_table():
    page = Page(html_report(sample_report()).decode("utf-8"))
    for identifier in ("quote-search", "search"):
        assert page.by_id(identifier)["tag"] == "input"
        assert page.by_id(identifier)["attrs"].get("type") == "search"
    assert "disabled" not in page.by_id("quote-select")["attrs"]
    assert "disabled" not in page.by_id("copy-button")["attrs"]
    assert not any(node["tag"] == "script" and "src" in node["attrs"] for node in page.nodes)
    assert not any(node["tag"] == "link" and node["attrs"].get("rel") == "stylesheet" for node in page.nodes)


def test_missing_main_list_never_falls_back_to_all_contracts():
    for absent in (False, True):
        report = sample_report()
        if absent:
            report.pop("main_records")
        else:
            report["main_records"] = []
        html = html_report(report).decode("utf-8")
        page = Page(html)
        assert json.loads(page.by_id("quote-data")["text"]) == []
        assert "disabled" in page.by_id("quote-select")["attrs"]
        assert "disabled" in page.by_id("copy-button")["attrs"]
        assert "没有可确认的主力合约" in html
        assert "rb2701" not in html.casefold()
        assert "so2705" not in html.casefold()
        assert "98.49" not in page.by_id("quote-open")["text"]


def test_untrusted_source_text_stays_text_and_json_is_safe():
    report, injection = untrusted_report()
    html = html_report(report).decode("utf-8")
    page = Page(html)
    choices = json.loads(page.by_id("quote-data")["text"])
    assert choices[0]["customer"] == injection
    assert "\\u003c/script\\u003e" in page.by_id("quote-data")["text"]
    assert not any(node["tag"] == "img" for node in page.nodes)
    assert len([node for node in page.nodes if node["tag"] == "script"]) == 2
    assert not any(name.startswith("on") for node in page.nodes for name in node["attrs"])
    assert not any(node["attrs"].get("href", "").lower().startswith("javascript:") for node in page.nodes)


def test_quotes_with_missing_amount_are_not_marked_copyable():
    report = sample_report()
    for row in report["main_records"]:
        row["quote_broker_open"] = None
        row["quote_customer_text"] = "缺少计算依据，请更新数据。"
    page = Page(html_report(report).decode("utf-8"))
    choices = json.loads(page.by_id("quote-data")["text"])
    assert choices and not any(choice["quotable"] for choice in choices)
    assert "disabled" in page.by_id("copy-button")["attrs"]


def write_browser_fixtures(destination):
    report = sample_report()
    boundary = deepcopy(report)
    br = _row("SHFE", "丁二烯橡胶", "br", "br2701", 20)
    boundary["main_records"].append(br)
    boundary["records"].append(br)
    empty = deepcopy(report)
    empty["main_records"] = []
    unknown = deepcopy(report)
    for row in unknown["main_records"]:
        row["quote_broker_open"] = None
        row["quote_customer_text"] = "缺少计算依据，请更新数据。"
    unsafe, injection = untrusted_report()
    fixtures = {
        "populated": html_report(report).decode("utf-8"),
        "empty": html_report(empty).decode("utf-8"),
        "unknown": html_report(unknown).decode("utf-8"),
        "unsafe": html_report(unsafe).decode("utf-8"),
        "field_boundary": html_report(boundary).decode("utf-8"),
        "injection": injection,
    }
    Path(destination).write_text(json.dumps(fixtures, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tests/test_quote_export_v072.py output-fixtures.json")
    write_browser_fixtures(sys.argv[1])
