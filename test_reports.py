import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import pandas as pd

import config
import delivery
import main
import news
import weekly


@patch.dict(os.environ, GITHUB_EVENT_NAME="schedule", GITHUB_REPOSITORY="example/test", GH_TOKEN="fake")
class Reports(unittest.TestCase):
    def test_delayed_run(self):
        now = datetime(2026, 12, 23, 1, tzinfo=delivery.BEIJING_TZ)
        self.assertEqual(delivery.report_date("evening", now).day, 22)
        self.assertEqual(delivery.report_date("weekly", now).day, 20)
        self.assertEqual(delivery.report_date("morning", now.replace(hour=7)).day, 23)

    def test_conflict_rechecks(self):
        d = delivery.Delivery("noon")
        with patch.object(d, "_read", side_effect=[({}, "a"), ({"noon": d.key}, "b")]), \
                patch("delivery.requests.put", return_value=Mock(status_code=409)) as put:
            self.assertFalse(d._record(True))
            put.assert_called_once()

    def test_state_unavailable(self):
        with patch("delivery.requests.get", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                delivery.Delivery("morning").already_sent()

    def test_pending_stops_replay(self):
        d = delivery.Delivery("evening")
        with self.assertRaises(RuntimeError):
            d._done({"evening": "pending:" + d.key})

    @patch.multiple(config, SMTP_USER="test@example.org", SMTP_PASS="fake",
                    RECIPIENTS=["a@example.org"] * 2)
    @patch("delivery.smtplib.SMTP")
    def test_smtp(self, smtp):
        d = delivery.Delivery("morning")
        server = smtp.return_value.__enter__.return_value
        server.send_message.return_value = {}
        with patch.object(d, "_record", return_value=True) as record:
            d.send("test", "<p>test</p>")
            self.assertEqual([c.kwargs["pending"] for c in record.call_args_list], [True, False])
            self.assertEqual(server.send_message.call_args.args[2], ["a@example.org"])
            server.send_message.side_effect = TimeoutError
            with self.assertRaises(RuntimeError):
                d.send("test", "test")
            self.assertTrue(record.call_args.kwargs["pending"])

    def test_trading_days(self):
        hist = pd.DataFrame({"Close": [100, None, 101, 102, 103, 104, 105]})
        self.assertEqual(main.calc_hist_return(hist, 5), 5)
        self.assertIsNone(main.calc_hist_return(hist, 20))

    @patch("main.Delivery")
    @patch("main.fetch_crypto_data", return_value={})
    @patch("main.fetch_fear_greed", return_value=(None, ""))
    @patch("main.fetch_yfinance_batch")
    def test_morning(self, batch, fg, crypto, factory):
        d = factory.return_value
        d.date_label = "2026年12月23日"
        d.already_sent.return_value = False
        batch.return_value = {"^DJI": dict(price=105, prev_close=100, vol_ratio=4, vol_label="放量")}
        main.main()
        subject, html = d.send.call_args.args
        self.assertIn(d.date_label, subject)
        self.assertIn("放量 4.0倍", html)
        self.assertIn(">30日<", html)
        self.assertIn(">20日<", html)
        batch.return_value = {}
        with self.assertRaises(RuntimeError):
            main.main()
        d.send.assert_called_once()

    @patch("news.time.sleep")
    @patch("news.translate_summary", return_value="中文")
    @patch("news.yf.Ticker")
    def test_news_boundaries(self, ticker, translate, sleep):
        start = datetime(2026, 12, 23, 12, tzinfo=delivery.BEIJING_TZ)
        def article(hour):
            return {"content": {"title": "<title>", "pubDate": (start + timedelta(hours=hour)).isoformat(),
                                "canonicalUrl": {"url": f"https://example.org/{hour}"}}}
        ticker.return_value.get_news.return_value = [article(h) for h in [-1, 0, 0, 5, 6]]
        items = news.fetch_news(["A", "B"], start.timestamp(), start.timestamp() + 21600)
        self.assertEqual(len(items), 2)
        self.assertEqual(translate.call_count, 2)
        html = news.render_html(items, "晚报", "日期")
        self.assertIn("共 2 条", html)
        self.assertIn("&lt;title&gt;", html)
        self.assertEqual(news.annotate("The chair speaks", ""), "市场动态")

    @patch("weekly.time.sleep")
    @patch("weekly.yf.download")
    @patch("weekly.yf.Ticker")
    def test_weekly(self, ticker, download, sleep):
        download.return_value = pd.DataFrame({("A", "Close"): [10, 100, 101, None, 102, 103, 104, 110]})
        ticker.return_value.info = {}
        self.assertEqual(weekly.fetch_weekly_returns(["A"])[0]["change_pct"], 10)
        tomorrow = datetime.now(delivery.BEIJING_TZ).date() + timedelta(days=1)
        ticker.return_value.calendar = {"Earnings Date": [tomorrow]}
        with patch.object(weekly, "EARNINGS_STOCKS", ["A"]):
            self.assertEqual(weekly.fetch_earnings_calendar()[0]["sym"], "A")
