import json
import logging
import random
import signal
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Event

import requests
from dotenv import dotenv_values

from .query import BERLIN, PEOPLE, PLACE, SERVICE, Captcha, QueryError, query
from .telegram import DeliveryError, Telegram

logger = logging.getLogger(__name__)
DATA = Path("/data")
CONFIG = Path("/run/termin.env")
DEFAULT_INTERVAL = (60, 120)


@dataclass
class State:
    started: float
    next_query: float = 0
    last_success: float = 0
    failed_since: float = 0
    failures: int = 0
    paused: bool = False
    alert: str = ""
    day: str = ""
    checks: int = 0
    successes: int = 0
    reported: bool = False
    earliest: str = ""
    notified: list[str] = field(default_factory=list)

    def save(self, path):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self)))
        tmp.replace(path)


def read_interval(config):
    lower = int(config.get("INTERVAL_MIN_SECONDS", DEFAULT_INTERVAL[0]))
    upper = int(config.get("INTERVAL_MAX_SECONDS", DEFAULT_INTERVAL[1]))
    if lower < 60 or upper < lower:
        raise ValueError("查询间隔至少 60 秒，最大值不能低于最小值")
    return lower, upper


def delay(failures, interval=DEFAULT_INTERVAL):
    if not failures:
        return random.randint(*interval)
    # Keep the existing five-minute backoff base even with faster successful checks.
    return min(3600, 300 * 2 ** min(failures, 4)) + random.randint(0, 30)


def next_wait(state, now, poll):
    if state.paused:
        return poll
    return min(poll, max(0, state.next_query - now))


def notify_slots(state, slots, now, cutoff, send):
    eligible = [s.strftime("%Y-%m-%d %H:%M") for s in slots if s > now and s.date() < cutoff]
    state.notified = sorted(set(state.notified).intersection(eligible))
    fresh = sorted(set(eligible).difference(state.notified))
    for index in range(0, len(fresh), 120):
        batch = fresh[index : index + 120]
        lines = [("⭐ 二月优先 " if s.startswith("2027-02-") else "") + s for s in batch]
        text = f"{PLACE}，Trierer Straße 1\n{SERVICE}（德国时间）\n"
        send(text + "\n".join(lines) + "\n去官网手动预约")
        state.notified.extend(batch)


def check(state, now, cutoff, send, interval):
    logger.info("query start people=%s", PEOPLE)
    state.checks += 1
    try:
        available = query()
    except (QueryError, requests.RequestException) as exc:
        state.failures += 1
        state.failed_since = state.failed_since or now.timestamp()
        state.paused = isinstance(exc, Captcha)
        logger.warning(
            "query failed count=%s reason=%s",
            state.failures,
            str(exc) if isinstance(exc, QueryError) else type(exc).__name__,
        )
        state.next_query = now.timestamp() + delay(state.failures)
        return

    state.next_query = now.timestamp() + delay(0, interval)
    state.successes += 1
    state.failures = 0
    state.failed_since = 0
    state.last_success = now.timestamp()
    state.earliest = available[0].strftime("%Y-%m-%d %H:%M") if available else "明确无号"
    logger.info("query ok people=%s count=%s earliest=%s", PEOPLE, len(available), state.earliest)
    notify_slots(state, available, now, cutoff, send)


def health(state, now, send):
    elapsed = now.timestamp()
    if state.paused:
        if state.alert != "captcha":
            send("Arkaden 出现验证码，已暂停查询。请人工检查后恢复。")
            state.alert = "captcha"
        return
    if (
        state.alert
        and not state.failed_since
        and state.last_success
        and elapsed - state.last_success <= 7200
    ):
        send("Arkaden 查询已恢复。")
        state.alert = ""
        return
    if not state.alert and (
        (state.failed_since and elapsed - state.failed_since > 3600)
        or elapsed - (state.last_success or state.started) > 7200
    ):
        send("Arkaden 查询连续失败超过 1 小时或超过 2 小时未成功，请检查日志。")
        state.alert = "outage"


def tick(state, now, cutoff, send, interval=DEFAULT_INTERVAL):
    if state.day != now.date().isoformat():
        state.day = now.date().isoformat()
        state.checks = state.successes = 0
        state.reported = False

    due = not state.paused and now.timestamp() >= state.next_query
    try:
        health(state, now, send)
    finally:
        # A failed Telegram health alert must not stall the calendar.
        if due:
            check(state, now, cutoff, send, interval)
    if due:
        health(state, now, send)

    if now.hour >= 20 and not state.reported:
        rate = f"{state.successes / state.checks:.1%}" if state.checks else "暂无"
        earliest = state.earliest or "未知"
        if state.failed_since or state.paused:
            earliest = f"查询异常，上次结果 {earliest}"
        send(
            f"Arkaden 日报 {state.day}\n今日查询 {state.checks} 次，成功率 {rate}\n最早可约（德国时间） {earliest}"
        )
        state.reported = True


def main():
    config = dotenv_values(CONFIG, interpolate=False)
    interval = read_interval(config)
    bot = Telegram(config["TELEGRAM_BOT_TOKEN"], int(config["TELEGRAM_CHAT_ID"]))
    cutoff = date.fromisoformat(config.get("CUTOFF_DATE", "2027-03-10"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(DATA / "monitor.log", maxBytes=2_000_000, backupCount=4),
        ],
    )
    path = DATA / "state.json"
    state = State(**json.loads(path.read_text())) if path.exists() else State(time.time())
    # Replace a pending legacy daytime or night delay, never an active backoff.
    if (
        state.last_success
        and not state.failures
        and not state.paused
        and not interval[0] <= state.next_query - state.last_success <= interval[1]
    ):
        state.next_query = state.last_success + delay(0, interval)
        state.save(path)
    heartbeat = Path("/tmp/heartbeat")
    logger.info("watch started cutoff=%s paused=%s interval=%s", cutoff, state.paused, interval)
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    while not stopped.is_set():
        resume = DATA / "resume"
        if resume.exists():
            resume.unlink()
            if state.paused:
                state.paused = False
                state.next_query = 0
        before = asdict(state)
        wait = 10
        try:
            tick(state, datetime.now(BERLIN), cutoff, bot.send, interval)
        except DeliveryError as exc:
            logger.warning("%s", exc)
            wait = 60
        if before != asdict(state):
            state.save(path)
        heartbeat.touch()
        stopped.wait(next_wait(state, time.time(), wait))


if __name__ == "__main__":
    main()
