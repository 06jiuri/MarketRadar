import os
import re
import sys
import time
from delivery import BEIJING_TZ, Delivery
import logging
from datetime import datetime, timedelta

import yfinance as yf
from html import escape
from deep_translator import GoogleTranslator

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# ============================================================
# 配置
# ============================================================
NEWS_SOURCES = ["^GSPC", "^DJI", "^IXIC", "NVDA", "TSLA", "^HSI", "000001.SS",
                "^N225", "^KS11", "BABA", "TSM", "000660.KS", "BIDU", "GC=F"]

# ============================================================
# 一句话标注
# ============================================================

def annotate(title, publisher):
    t = title.lower() if title else ""
    # 优先级从高到低
    for kw, label in [
        (["merge", "acquire", "buyout", "takeover", "deal", "收购", "并购"], "重大交易"),
        (["fed", "powell", "fomc", "rate cut", "rate hike", "hike", "联储", "降息", "加息", "联邦"], "关注利率"),
        (["cpi", "ppi", "inflation", "jobs", "payroll", "gdp", "pmi", "失业", "通胀", "就业", "数据"], "关注宏观"),
        (["earnings", "revenue", "profit", "beat", "miss", "财报", "营收", "利润", "业绩"], "关注业绩"),
        (["upgrade", "raise", "bull", "outperform", "上调", "看涨"], "利好"),
        (["downgrade", "cut", "bear", "underperform", "sell", "下调", "看跌"], "利空"),
        (["surge", "rally", "jump", "record", "新高", "暴涨", "飙升", "突破"], "大涨"),
        (["plunge", "crash", "tumble", "slump", "暴跌", "跳水", "重挫"], "大跌"),
        (["bitcoin", "btc", "ethereum", "eth", "crypto", "加密", "比特币", "以太坊"], "加密动态"),
        (["ai", "chip", "nvidia", "nvda", "英伟达", "人工智能", "芯片", "半导体"], "AI/芯片"),
        (["oil", "gold", "commodity", "crude", "原油", "黄金", "商品"], "商品动态"),
        (["china", "beijing", "xi", "pboc", "中国", "北京", "央行", "上证"], "中国动态"),
        (["trade", "tariff", "sanction", "贸易", "关税", "制裁"], "地缘贸易"),
    ]:
        if any(re.search(r"\b" + re.escape(k) + r"\b", t) if k.isascii() else k in t for k in kw):
            return label
    return "市场动态"


def translate_summary(text, label):
    """翻译英文摘要为中文，加标签前缀"""
    prefix = f"[{label}] "
    if not text or len(text.strip()) < 5:
        return prefix
    try:
        result = GoogleTranslator(source="auto", target="zh-CN").translate(text)
        if result and len(result) > 5:
            return prefix + result
    except Exception:
        pass
    # 翻译失败 → 保留英文原文
    return prefix + text[:90]


# ============================================================
# 拉取新闻
# ============================================================

def fetch_news(source_symbols, cutoff_start, cutoff_end):
    all_news = []
    seen_urls = set()
    for sym in source_symbols:
        try:
            ticker = yf.Ticker(sym)
            news_list = ticker.get_news(count=50)
            for item in news_list or []:
                content = item.get("content") or {}
                url = (content.get("canonicalUrl", {}) or {}).get("url", "")
                if not url:
                    url = (content.get("clickThroughUrl") or {}).get("url", "")
                title = content.get("title")
                if not title or not url or not url.startswith(("https://", "http://")) or url in seen_urls:
                    continue
                try:
                    dt = datetime.fromisoformat(content["pubDate"].replace("Z", "+00:00"))
                except (KeyError, AttributeError, ValueError):
                    continue
                if dt.tzinfo is None or not cutoff_start <= dt.timestamp() < cutoff_end:
                    continue
                seen_urls.add(url)
                publisher = (content.get("provider") or {}).get("displayName") or "Unknown"
                summary = content.get("summary") or content.get("description") or ""
                all_news.append(dict(title=title, publisher=publisher, url=url,
                                     ts=dt.timestamp(), summary=summary.strip()[:200]))
        except Exception as e:
            logger.warning("拉取 %s 新闻失败: %s", sym, e)

    all_news.sort(key=lambda x: x["ts"], reverse=True)
    selected = all_news[:25]
    for item in selected:
        label = annotate(item["title"], item["publisher"])
        item["summary"] = translate_summary(item["summary"], label)
        time.sleep(0.15)
    return selected


# ============================================================
# HTML 渲染
# ============================================================

def render_html(news_items, period_label, date_str):
    title = f"{period_label} - {date_str}"

    items_html = ""
    for item in news_items:
        n = {k: escape(v) for k, v in item.items() if k != "ts"}
        published = datetime.fromtimestamp(item["ts"], BEIJING_TZ).strftime("%m-%d %H:%M")
        items_html += f"""
        <tr>
            <td class="news-item">
                <div class="title">{n['title']}</div>
                <div class="meta">{n['publisher']} · {published} 北京时间</div>
                <div class="summary">{n['summary']}</div>
                <a class="link" href="{n['url']}">→ 阅读原文</a>
            </td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>{title}</title>
<style>
body{{margin:0;padding:0;background:#e8e8e8;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#333}}
.container{{max-width:600px;margin:0 auto;background:#fff}}
.header{{background:#1a1a2e;padding:20px 24px;text-align:center}}
.header h1{{margin:0;font-size:20px;color:#fff;font-weight:700}}
.header .sub{{margin-top:4px;font-size:12px;color:#999}}
.content{{padding:16px 20px}}
table{{width:100%;border-collapse:collapse}}
td.news-item{{padding:12px 0;border-bottom:1px solid #eee}}
.title{{font-size:14px;font-weight:600;line-height:1.4;margin-bottom:4px}}
.meta{{font-size:11px;color:#999;margin-bottom:4px}}
.summary{{font-size:13px;color:#555;line-height:1.5;margin-bottom:6px}}
.link{{font-size:12px;color:#1a1a2e;text-decoration:none}}
.footer{{padding:16px 20px;text-align:center;font-size:11px;color:#999;background:#f5f5f5}}
@media(max-width:480px){{.header h1{{font-size:17px}}}}
</style>
</head>
<body>
<div class="container">
<div class="header"><h1>{title}</h1><div class="sub">共 {len(news_items)} 条</div></div>
<div class="content"><table>{items_html}</table></div>
<div class="footer">每日自动发送 · 数据来源 Yahoo Finance<br>仅供参考，不构成投资建议</div>
</div>
</body>
</html>"""
    return html


# ============================================================
# 发送
# ============================================================

def main():
    report_type = os.getenv("REPORT_TYPE") or ("noon" if datetime.now(BEIJING_TZ).hour <= 12 else "evening")
    delivery = Delivery(report_type)
    noon = datetime.combine(delivery.day, datetime.min.time(), BEIJING_TZ) + timedelta(hours=12)
    if report_type == "noon":
        start, end, label = noon - timedelta(hours=18), noon, "午间金融要闻"
    elif report_type == "evening":
        start, end, label = noon, noon + timedelta(hours=6), "晚间金融要闻"
    else:
        raise ValueError("未知新闻类型")
    cutoff_start, cutoff_end = start.timestamp(), end.timestamp()
    if delivery.already_sent():
        logger.info("%s 今日已发过，跳过", label)
        sys.exit(0)

    logger.info("%s: 窗口 %d ～ %d", label, cutoff_start, cutoff_end)
    news_items = fetch_news(NEWS_SOURCES, cutoff_start, cutoff_end)
    logger.info("过滤后共 %d 条新闻", len(news_items))

    if not news_items:
        raise RuntimeError("窗口内无有效新闻，停止发送")

    html = render_html(news_items, label, delivery.date_label)
    delivery.send(f"{label} - {delivery.date_label}", html)


if __name__ == "__main__":
    main()
