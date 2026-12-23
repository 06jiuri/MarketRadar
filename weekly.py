import sys
import time
import math
from delivery import BEIJING_TZ, Delivery
import logging
from datetime import date, datetime, timedelta

import yfinance as yf
import requests

from config import EARNINGS_STOCKS

WEEKLY_INDICES = [
    ("道琼斯", "^DJI"),
    ("标普500", "^GSPC"),
    ("纳斯达克", "^IXIC"),
    ("纳斯达克100", "^NDX"),
    ("上证指数", "000001.SS"),
    ("科创50", "000688.SS"),
    ("恒生科技", "^HSTECH"),
    ("日经225", "^N225"),
    ("韩国KOSPI", "^KS11"),
    ("黄金", "GC=F"),
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def _isnan(v):
    try:
        return math.isnan(float(v))
    except Exception:
        return False


def _clean(val):
    return None if _isnan(val) else val


def fmt_change(pct):
    if pct is None:
        return "-"
    sign = "+" if pct > 0 else ""
    return f"{sign}{pct:.2f}%"


def fetch_weekly_returns(symbols):
    """批量拉取周涨跌幅"""
    results = []
    # 分批下载历史数据
    all_hist = {}
    chunk = 12
    for start_idx in range(0, len(symbols), chunk):
        batch = symbols[start_idx:start_idx + chunk]
        ticker_str = " ".join(batch)
        try:
            logger.info("下载周数据 %d/%d", start_idx + 1, len(symbols))
            data = yf.download(ticker_str, period="1mo", group_by="ticker",
                               progress=False, auto_adjust=True)
            if data is not None and not data.empty:
                tickers_found = []
                try:
                    tickers_found = list(data.columns.get_level_values(0).unique())
                except Exception:
                    if "Close" in data.columns:
                        tickers_found = [batch[0]]
                for sym in tickers_found:
                    try:
                        df = data[sym]
                        if df is not None and len(df) >= 2:
                            all_hist[sym] = df.dropna(subset=["Close"])
                    except Exception:
                        pass
            time.sleep(2)
        except Exception as e:
            logger.warning("批量下载周数据失败: %s", e)
            time.sleep(3)

    # 逐个计算涨跌幅
    for sym in symbols:
        hist = all_hist.get(sym)
        if hist is None or len(hist) < 6:
            continue
        try:
            start = float(hist["Close"].iloc[-6])
            end = float(hist["Close"].iloc[-1])
            if not _isnan(start) and not _isnan(end) and start != 0:
                pct = round((end - start) / start * 100, 2)
                try:
                    t = yf.Ticker(sym)
                    name = t.info.get("shortName") or sym
                except Exception:
                    name = sym
                results.append({"sym": sym, "name": name, "change_pct": pct})
        except Exception as e:
            logger.warning("周涨幅计算失败 %s: %s", sym, e)
    return results


def fetch_earnings_calendar():
    """获取接下来 7 天内将发财报的公司"""
    now = datetime.now(BEIJING_TZ)
    next_week = now + timedelta(days=7)
    upcoming = []

    for sym in EARNINGS_STOCKS:
        try:
            time.sleep(0.2)
            t = yf.Ticker(sym)
            cal = t.calendar
            if cal is None:
                continue
            # earnings date 可能是日期范围或列表
            dates_raw = cal.get("Earnings Date", [])
            if not dates_raw:
                continue
            if isinstance(dates_raw, (int, float, date)):
                dates_raw = [dates_raw]

            # 检查是否有日期在未来 7 天内
            in_range = False
            for d in dates_raw:
                try:
                    if isinstance(d, (int, float)):
                        dt = datetime.fromtimestamp(d, tz=BEIJING_TZ)
                    elif isinstance(d, date) and not isinstance(d, datetime):
                        dt = datetime.combine(d, datetime.min.time(), BEIJING_TZ)
                    elif isinstance(d, datetime):
                        dt = d.replace(tzinfo=BEIJING_TZ) if d.tzinfo is None else d
                    else:
                        continue
                    if now.date() < dt.astimezone(BEIJING_TZ).date() <= next_week.date():
                        in_range = True
                        break
                except Exception:
                    continue

            if in_range:
                eps_avg = _clean(cal.get("Earnings Average"))
                rev_avg = _clean(cal.get("Revenue Average"))
                try:
                    name = t.info.get("shortName") or sym
                except Exception:
                    name = sym
                upcoming.append({
                    "sym": sym, "name": name,
                    "eps": f"{eps_avg:.2f}" if eps_avg is not None else "N/A",
                    "revenue": f"{rev_avg:.0f}" if rev_avg is not None else "N/A",
                })
                logger.info("财报: %s EPS≈%s", sym, upcoming[-1]["eps"])
        except Exception as e:
            logger.warning("获取 %s 财报日历失败: %s", sym, e)

    return upcoming


def render_html(week_str, top5, bottom5, earnings, index_weekly):
    items_html = ""
    if top5:
        items_html += '<div class="subtitle">Top 5 涨幅</div><table>'
        for s in top5:
            items_html += f'<tr><td class="name">{s["name"]}</td><td class="val up">{fmt_change(s["change_pct"])}</td></tr>'
        items_html += '</table>'
    if bottom5:
        items_html += '<div class="subtitle">Top 5 跌幅</div><table>'
        for s in bottom5:
            items_html += f'<tr><td class="name">{s["name"]}</td><td class="val down">{fmt_change(s["change_pct"])}</td></tr>'
        items_html += '</table>'
    if index_weekly:
        items_html += '<div class="subtitle">指数 / 黄金 / 比特币</div><table>'
        for s in index_weekly:
            items_html += f'<tr><td class="name">{s["name"]}</td><td class="val {"up" if s["change_pct"]>0 else "down" if s["change_pct"]<0 else ""}">{fmt_change(s["change_pct"])}</td></tr>'
        items_html += '</table>'

    earnings_html = ""
    if earnings:
        earnings_html = '<div class="subtitle">下周发财报</div><table>'
        for e in earnings:
            earnings_html += f'<tr><td class="name">{e["name"]}</td><td class="val">EPS≈{e["eps"]}</td></tr>'
        earnings_html += '</table>'
    else:
        earnings_html = '<p style="font-size:12px;color:#999;">暂无可用的下周财报记录</p>'

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>周报 - {week_str}</title>
<style>
body{{margin:0;padding:0;background:#e8e8e8;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#333}}
.container{{max-width:500px;margin:0 auto;background:#fff}}
.header{{background:#1a1a2e;padding:24px;text-align:center}}
.header h1{{margin:0;font-size:20px;color:#fff;font-weight:700}}
.header .date{{margin-top:6px;font-size:13px;color:#999}}
.content{{padding:16px 20px}}
.subtitle{{font-size:14px;font-weight:700;color:#1a1a2e;margin:16px 0 8px;padding-bottom:4px;border-bottom:2px solid #1a1a2e}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
td{{padding:5px 0;border-bottom:1px solid #f0f0f0}}
td.name{{text-align:left;font-weight:500}}
td.val{{text-align:right;font-weight:600}}
td.up{{color:#d32f2f}}
td.down{{color:#2e7d32}}
.footer{{padding:16px 20px;text-align:center;font-size:11px;color:#999;background:#f5f5f5}}
</style>
</head>
<body>
<div class="container">
<div class="header"><h1>每周市场周报</h1><div class="date">{week_str}</div></div>
<div class="content">
{items_html}
{earnings_html}
</div>
<div class="footer">每周日自动发送 · 仅覆盖晨报持仓标的<br>仅供参考，不构成投资建议</div>
</div>
</body>
</html>"""
    return html


def main():
    delivery = Delivery("weekly")
    if delivery.already_sent():
        logger.info("周报今日已发过，跳过")
        sys.exit(0)

    week_str = delivery.date_label + "（近5个交易日）"

    # 1. 收集所有持股标的（排除指数/商品/ETF）
    all_stocks = list(EARNINGS_STOCKS)

    logger.info("拉取 %d 只个股周涨跌...", len(all_stocks))
    weekly = fetch_weekly_returns(all_stocks)
    if not weekly:
        raise RuntimeError("无有效周行情，停止发送")
    weekly.sort(key=lambda x: x["change_pct"], reverse=True)

    top5 = [w for w in weekly if w["change_pct"] > 0][:5]
    bottom5 = sorted([w for w in weekly if w["change_pct"] < 0], key=lambda x: x["change_pct"])[:5]

    logger.info("各大指数周涨跌...")
    index_symbols = [s for _, s in WEEKLY_INDICES]
    all_indices = fetch_weekly_returns(index_symbols)
    # 用中文名替换符号名
    name_map = {s: n for n, s in WEEKLY_INDICES}
    index_weekly = []
    for item in all_indices:
        item["name"] = name_map.get(item["sym"], item["sym"])
        index_weekly.append(item)

    # 比特币
    logger.info("比特币周涨跌...")
    btc_change = None
    try:
        r = requests.get("https://api.coingecko.com/api/v3/coins/markets",
                         params={"vs_currency": "usd", "ids": "bitcoin",
                                 "price_change_percentage": "7d"}, timeout=10)
        coins = r.json()
        if coins:
            btc_change = coins[0].get("price_change_percentage_7d_in_currency")
    except Exception as e:
        logger.warning("BTC 周数据获取失败: %s", e)
    if btc_change is not None:
        index_weekly.append({"name": "比特币（7天）", "sym": "BTC", "change_pct": round(btc_change, 2)})

    logger.info("拉取财报日历...")
    earnings = fetch_earnings_calendar()

    html = render_html(week_str, top5, bottom5, earnings, index_weekly)
    delivery.send(f"每周市场周报 - {week_str}", html)


if __name__ == "__main__":
    main()
