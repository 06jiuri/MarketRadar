"""One delivery per Beijing report date, including retries across midnight."""
import base64
import json
import logging
import os
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import requests

import config

BEIJING_TZ = timezone(timedelta(hours=8))
HOURS = {"morning": 7, "noon": 12, "evening": 18, "weekly": 8}
logger = logging.getLogger(__name__)


def report_date(kind, now=None):
    now = now or datetime.now(BEIJING_TZ)
    day = now.date()
    if os.getenv("GITHUB_EVENT_NAME") == "schedule":
        if now.hour < HOURS[kind]:
            day -= timedelta(days=1)
        if kind == "weekly":
            day -= timedelta(days=(day.weekday() + 1) % 7)
    return day


class Delivery:
    def __init__(self, kind):
        self.kind = kind
        self.day = report_date(kind)
        self.key = self.day.strftime("%Y%m%d")
        self.date_label = self.day.strftime("%Y年%m月%d日")
        self.repo = os.getenv("GITHUB_REPOSITORY", "")
        self.url = f"https://api.github.com/repos/{self.repo}/contents/state.json"
        self.token = os.getenv("GH_TOKEN") or os.getenv("GH_PAT")
        if not self.repo or not self.token:
            raise RuntimeError("缺少 GITHUB_REPOSITORY 或 GH_TOKEN，停止发送")
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def _read(self):
        response = requests.get(self.url, headers=self.headers, timeout=15)
        response.raise_for_status()
        data = response.json()
        state = json.loads(base64.b64decode(data["content"]))
        if not isinstance(state, dict):
            raise ValueError("state.json 格式错误")
        return state, data["sha"]

    def _done(self, state):
        value = state.get(self.kind, "")
        if value.startswith("pending:"):
            if value[8:] == self.key:
                raise RuntimeError("本期发送状态待核实，请核对邮箱和 state.json 后处理")
            value = value[8:]
        return value >= self.key

    def already_sent(self):
        return self._done(self._read()[0])

    def _record(self, pending):
        # SHA comparison protects simultaneous runs and unrelated report updates.
        for _ in range(4):
            state, sha = self._read()
            if pending and self._done(state):
                return False
            if not pending and state.get(self.kind) != "pending:" + self.key:
                raise RuntimeError("发送记录发生变化，请核对邮箱")
            value = ("pending:" if pending else "") + self.key
            state[self.kind] = value
            payload = {"sha": sha, "message": f"state: {self.kind} {value}",
                       "content": base64.b64encode(json.dumps(state).encode()).decode()}
            response = requests.put(self.url, headers=self.headers, json=payload, timeout=15)
            if response.status_code != 409:
                response.raise_for_status()
                return True
        raise RuntimeError("发送状态更新冲突")

    def send(self, subject, html):
        recipients = list(dict.fromkeys(config.RECIPIENTS))
        if not config.SMTP_USER or not config.SMTP_PASS or not recipients:
            raise RuntimeError("SMTP 或收件人未配置")
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = config.SMTP_USER
        msg["To"] = "undisclosed-recipients:;"
        msg.set_content(html, subtype="html", charset="utf-8")
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(config.SMTP_USER, config.SMTP_PASS)
            if not self._record(pending=True):
                logger.info("本期已发送，跳过")
                return
            # If SMTP acceptance is uncertain, leave pending for manual review.
            try:
                refused = server.send_message(msg, config.SMTP_USER, recipients)
            except (OSError, smtplib.SMTPException):
                raise RuntimeError("SMTP 发送结果不确定，请核查后处理 pending 记录") from None
            if refused:
                raise RuntimeError(f"{len(refused)} 个收件人被拒收，请核查后处理 pending 记录")
            self._record(pending=False)
            logger.info("SMTP 已接受 %s，收件人数 %d", subject, len(recipients))
