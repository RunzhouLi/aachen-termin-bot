"""One-time setup. Read the local token, test the one private chat, pipe over SSH."""

import subprocess
from pathlib import Path

from dotenv import dotenv_values

from termin_watch.telegram import DeliveryError, Telegram, private_chat

TOKEN_PATH = Path.home() / ".config/api-keys/telegram.env"
INSTALL = """sudo -n bash -c '
set -eu
umask 077
install -d -m 700 /opt/termin-watch
cd /opt/termin-watch
test ! -e telegram.env || { echo "Existing configuration left intact" >&2; exit 1; }
cat > telegram.env.new
test -s telegram.env.new
chmod 600 telegram.env.new
chown 10001:10001 telegram.env.new
mv telegram.env.new telegram.env
'"""


def setup():
    if not TOKEN_PATH.exists() or TOKEN_PATH.stat().st_mode & 0o777 != 0o600:
        raise SystemExit("需要权限为 600 的 ~/.config/api-keys/telegram.env")
    token = dotenv_values(TOKEN_PATH, interpolate=False).get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("尚未配置 TELEGRAM_BOT_TOKEN")
    bot = Telegram(token, private_chat(token))
    message_id = bot.send(
        "Aachen Arkaden 预约监听测试。此私聊已连接，请在收到空位提醒后去官网手动预约。"
    )
    print(f"Telegram sendMessage ok=true message_id={message_id}", flush=True)
    config = (
        f"TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_CHAT_ID={bot.chat_id}\n"
        "CUTOFF_DATE=2027-03-10\nINTERVAL_MIN_SECONDS=60\nINTERVAL_MAX_SECONDS=120\n"
    )
    subprocess.run(
        ["ssh", "-T", "-o", "BatchMode=yes", "personal", INSTALL],
        input=config,
        text=True,
        check=True,
    )


if __name__ == "__main__":
    try:
        setup()
    except DeliveryError as exc:
        raise SystemExit(str(exc)) from None
