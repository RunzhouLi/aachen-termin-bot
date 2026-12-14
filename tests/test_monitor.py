import json
from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest
import requests

from termin_watch import monitor
from termin_watch.monitor import State, delay, tick
from termin_watch.query import BERLIN, Captcha, QueryError
from termin_watch.telegram import DeliveryError, Telegram, private_chat

NOW = datetime(2026, 12, 14, 9, tzinfo=BERLIN)
CUTOFF = date(2027, 3, 10)
FEB = datetime(2027, 2, 1, 13, 30, tzinfo=BERLIN)


@pytest.fixture
def state():
    return State(NOW.timestamp())


def test_notification_lifecycle(state, monkeypatch, tmp_path):
    messages = []
    eligible = [FEB, FEB + timedelta(days=36), FEB + timedelta(days=37)]
    monkeypatch.setattr(
        monitor, "query", Mock(side_effect=[eligible, QueryError(), eligible, [], eligible])
    )
    tick(state, NOW, CUTOFF, messages.append)
    assert len(messages) == 1
    assert "⭐ 二月优先 2027-02-01 13:30" in messages[0]
    assert "2027-03-09" in messages[0] and "2027-03-10" not in messages[0]
    assert "去官网手动预约" in messages[0] and "Aachen Arkaden" in messages[0]
    path = tmp_path / "state.json"
    state.save(path)
    state = State(**json.loads(path.read_text()))
    for minute in [6, 17, 23, 29]:
        tick(state, NOW + timedelta(minutes=minute), CUTOFF, messages.append)
    assert messages == [messages[0]] * 2
    assert (state.successes, state.checks) == (4, 5)


def test_send_failure_is_not_deduplicated(state, monkeypatch):
    monkeypatch.setattr(monitor, "query", lambda: [FEB])
    with pytest.raises(DeliveryError):
        tick(state, NOW, CUTOFF, Mock(side_effect=DeliveryError()))
    assert not state.notified
    messages = []
    tick(state, NOW + timedelta(minutes=6), CUTOFF, messages.append)
    assert len(messages) == 1


def test_captcha_pauses_and_alerts_once(state, monkeypatch):
    messages = []
    fetch = Mock(side_effect=[Captcha(), []])
    monkeypatch.setattr(monitor, "query", fetch)
    tick(state, NOW, CUTOFF, messages.append)
    tick(state, NOW + timedelta(hours=4), CUTOFF, messages.append)
    assert fetch.call_count == 1 and state.paused
    assert len(messages) == 1 and "验证码" in messages[0]
    state.paused = False
    tick(state, NOW + timedelta(hours=5), CUTOFF, messages.append)
    assert len(messages) == 2 and "恢复" in messages[1]


def test_health_alert_and_recovery(state, monkeypatch):
    messages = []
    monkeypatch.setattr(monitor, "query", Mock(side_effect=[requests.Timeout(), QueryError(), []]))
    for minutes in [0, 60, 61, 62, 90]:
        tick(state, NOW + timedelta(minutes=minutes), CUTOFF, messages.append)
    assert len(messages) == 2 and "失败" in messages[0] and "恢复" in messages[1]


def test_long_silence(state, monkeypatch):
    messages = []
    monkeypatch.setattr(monitor, "query", list)
    tick(state, NOW + timedelta(hours=3), CUTOFF, messages.append)
    assert len(messages) == 2 and "失败" in messages[0] and "恢复" in messages[1]


def test_daily_and_cutoff(state, monkeypatch):
    messages = []
    monkeypatch.setattr(monitor, "query", lambda: [FEB + timedelta(days=37)])
    tick(state, NOW.replace(hour=19, minute=59), CUTOFF, messages.append)
    # First check after downtime also reports health, isolate the daily summary.
    messages.clear()
    tick(state, NOW.replace(hour=20), CUTOFF, messages.append)
    tick(state, NOW.replace(hour=20, minute=1), CUTOFF, messages.append)
    assert len(messages) == 1 and "1 次" in messages[0] and "100.0%" in messages[0]
    assert "2027-03-10 13:30" in messages[0]
    tick(state, NOW + timedelta(days=1), CUTOFF, messages.append)
    assert state.checks == 1 and not state.reported


def test_all_day_schedule_draws_fresh_intervals(state, monkeypatch):
    draw = Mock(side_effect=[60, 120, 87])
    monkeypatch.setattr(monitor.random, "randint", draw)
    monkeypatch.setattr(monitor, "query", list)
    now = NOW.replace(hour=23, minute=59)
    state.started = now.timestamp()
    for seconds in (60, 120, 87):
        tick(state, now, CUTOFF, Mock())
        assert state.next_query == now.timestamp() + seconds
        assert draw.call_args.args == (60, 120)
        now += timedelta(seconds=seconds)
        tick(state, now - timedelta(milliseconds=1), CUTOFF, Mock())
    assert draw.call_count == 3


@pytest.mark.parametrize("hour", [0, 5, 6, 12, 21, 22, 23])
def test_configured_range_at_any_hour(state, monkeypatch, hour):
    monkeypatch.setattr(monitor, "query", list)
    now = NOW.replace(hour=hour)
    tick(
        state,
        now,
        CUTOFF,
        Mock(),
        monitor.read_interval({"INTERVAL_MIN_SECONDS": "75", "INTERVAL_MAX_SECONDS": "80"}),
    )
    assert 75 <= state.next_query - now.timestamp() <= 80


@pytest.mark.parametrize("lower,upper", [("0", "120"), ("100", "90"), ("bad", "120")])
def test_invalid_config(lower, upper):
    with pytest.raises(ValueError):
        monitor.read_interval({"INTERVAL_MIN_SECONDS": lower, "INTERVAL_MAX_SECONDS": upper})


@pytest.mark.parametrize("status", [403, 429])
def test_http_backoff_and_recovery(state, monkeypatch, status):
    from termin_watch.query import page

    response = requests.Response()
    response.status_code = status
    response._content = b"blocked"
    monkeypatch.setattr(monitor, "query", lambda: page(response))
    tick(state, NOW, CUTOFF, Mock())
    assert not state.paused and 600 <= state.next_query - NOW.timestamp() <= 630
    tick(state, NOW + timedelta(minutes=5), CUTOFF, Mock())
    assert state.checks == 1
    later = NOW + timedelta(minutes=11)
    tick(state, later, CUTOFF, Mock())
    assert 1200 <= state.next_query - later.timestamp() <= 1230
    monkeypatch.setattr(monitor, "query", list)
    recovered = later + timedelta(minutes=21)
    tick(state, recovered, CUTOFF, Mock())
    assert state.failures == 0 and 60 <= state.next_query - recovered.timestamp() <= 120


def test_captcha_on_forbidden_stops_immediately(state, monkeypatch):
    from termin_watch.query import page

    response = requests.Response()
    response.status_code = 403
    response._content = b'<input name="captcha">'
    monkeypatch.setattr(monitor, "query", lambda: page(response))
    messages = []
    tick(state, NOW, CUTOFF, messages.append)
    tick(state, NOW + timedelta(hours=2), CUTOFF, messages.append)
    assert state.checks == 1 and state.paused and len(messages) == 1


def test_exponential_backoff_cap():
    assert 3600 <= delay(15) <= 3630


def test_private_start_only(monkeypatch):
    def start(chat_id, kind):
        return {
            "message": {
                "chat": {"type": kind, "id": chat_id},
                "from": {"id": chat_id},
                "text": "/start",
            }
        }

    updates = [start(10, "group"), start(11, "private"), start(11, "private")]
    monkeypatch.setattr("termin_watch.telegram.call", lambda *args, **kw: updates)
    assert private_chat("dummy") == 11
    updates.append(start(12, "private"))
    with pytest.raises(DeliveryError):
        private_chat("dummy")


def test_token_never_in_error(monkeypatch):
    token = "123:dummy"
    monkeypatch.setattr(requests, "post", Mock(side_effect=requests.Timeout(token)))
    bot = Telegram(token, 11)
    with pytest.raises(DeliveryError) as error:
        bot.send("test")
    assert token not in repr(bot) and token not in str(error.value)


def test_unreachable_alert_does_not_block_calendar(state, monkeypatch):
    monkeypatch.setattr(monitor, "query", list)
    with pytest.raises(DeliveryError):
        tick(state, NOW + timedelta(hours=3), CUTOFF, Mock(side_effect=DeliveryError()))
    assert state.successes == 1


def test_bootstrap(monkeypatch, tmp_path, capsys):
    from scripts import setup_telegram

    config = tmp_path / "telegram.env"
    config.write_text("TELEGRAM_BOT_TOKEN=123:dummy")
    config.chmod(0o600)
    monkeypatch.setattr(setup_telegram, "TOKEN_PATH", config)
    monkeypatch.setattr(setup_telegram, "private_chat", lambda token: 42)
    post = Mock()
    post.return_value.json.return_value = {
        "ok": True,
        "result": {"message_id": 321, "chat": {"type": "private", "id": 42}},
    }
    monkeypatch.setattr(requests, "post", post)
    ssh = Mock()
    monkeypatch.setattr(setup_telegram.subprocess, "run", ssh)
    setup_telegram.setup()
    assert "123:dummy" not in str(ssh.call_args.args)
    assert "TELEGRAM_CHAT_ID=42" in ssh.call_args.kwargs["input"]
    assert "INTERVAL_MIN_SECONDS=60\nINTERVAL_MAX_SECONDS=120" in ssh.call_args.kwargs["input"]
    output = capsys.readouterr()
    assert "ok=true" in output.out and "dummy" not in str(output)
    post.return_value.json.return_value = {"ok": False}
    with pytest.raises(DeliveryError):
        setup_telegram.setup()
    assert ssh.call_count == 1


def test_every_telegram_message_has_one_booking_link(state, monkeypatch):
    sender = Telegram("123:dummy", 42)
    post = Mock()
    post.return_value.json.return_value = {
        "ok": True,
        "result": {"message_id": 321, "chat": {"type": "private", "id": 42}},
    }
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(monitor, "query", Mock(side_effect=[[FEB], QueryError(), [], Captcha()]))
    tick(state, NOW, CUTOFF, sender.send)
    tick(state, NOW + timedelta(minutes=6), CUTOFF, sender.send)
    tick(state, NOW + timedelta(minutes=67), CUTOFF, sender.send)
    tick(state, NOW + timedelta(minutes=73), CUTOFF, sender.send)
    tick(state, NOW.replace(hour=20), CUTOFF, sender.send)
    messages = [request.kwargs["json"]["text"] for request in post.call_args_list]
    assert len(messages) == 5
    url = "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1"
    for text, expected in zip(
        messages, ["二月优先", "失败", "恢复", "验证码", "日报"], strict=True
    ):
        assert expected in text
        assert "2 人" in text and "数量选为 2" in text
        assert text.splitlines()[-1] == url and text.count(url) == 1


def test_loop_wakes_for_deadline_even_after_delivery_failure(state):
    state.next_query = 103.5
    assert monitor.next_wait(state, 100, 10) == 3.5
    assert monitor.next_wait(state, 100, 60) == 3.5
    assert monitor.next_wait(state, 105, 10) == 0
    state.paused = True
    assert monitor.next_wait(state, 105, 10) == 10
