"""One private recipient. Never include request URLs in exceptions or logs."""

import re
from dataclasses import dataclass, field

import requests

from .query import ENTRY, PEOPLE


class DeliveryError(Exception):
    pass


def call(token, method, **payload):
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise DeliveryError("Telegram token 配置无效")
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/{method}",
            json=payload,
            timeout=(5, 15),
            allow_redirects=False,
        )
        data = response.json()
    except (requests.RequestException, ValueError):
        raise DeliveryError("Telegram 请求失败") from None
    if not isinstance(data, dict) or data.get("ok") is not True or "result" not in data:
        raise DeliveryError(f"Telegram API 拒绝请求，HTTP {response.status_code}")
    return data["result"]


def private_chat(token):
    updates = call(token, "getUpdates", timeout=0)
    chats = set()
    for update in updates:
        message = update.get("message", {})
        chat = message.get("chat", {})
        if (
            chat.get("type") == "private"
            and message.get("text", "").strip() == "/start"
            and chat.get("id") == message.get("from", {}).get("id")
        ):
            chats.add(chat["id"])
    if len(chats) != 1:
        raise DeliveryError("需要恰好一个发送 /start 的私聊，请检查 bot 更新")
    return chats.pop()


@dataclass(frozen=True)
class Telegram:
    token: str = field(repr=False)
    chat_id: int

    def send(self, text):
        result = call(
            self.token,
            "sendMessage",
            chat_id=self.chat_id,
            text=f"{text}\n{PEOPLE} 人预约，请在官网第 2 步把数量选为 {PEOPLE}。\n{ENTRY}",
            link_preview_options={"is_disabled": True},
        )
        chat = result.get("chat", {})
        if chat.get("type") != "private" or chat.get("id") != self.chat_id:
            raise DeliveryError("Telegram 收件人不匹配")
        return result["message_id"]
