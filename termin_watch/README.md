# Aachen Arkaden 居留预约监听

独立进程只读取[预约官网](https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1)的 Infostelle → Beratungs- und Antragsservice ×2 → Ausländeramt Aachen - Aachen Arkaden。两人一起预约时，请在官网第 2 步把数量选为 2。程序核对地点页和时间页的业务数量，若返回的时段短于实测的 40 分钟，会将本轮记为查询异常。查到时间页即停止，不提交时段或个人资料。每条 Telegram 消息末尾都有官网预约入口。收到空位提醒后请去官网手动预约，空位随时可能变化。

- 默认只发德国时间 **2027-03-10 之前**的新时段，突出标记 2027 年 2 月。去重按日期和分钟，成功查询证实时段已消失后，再出现可再次提醒。网络失败不清空记录，私信发送失败的时段下次仍在时会重试。
- 全天按相邻两次查询开始时间调度，每次成功后在 60 至 120 秒之间独立均匀抽取整数秒，含两端。网络耗时过长时不会并发查询。
- 官网返回 HTTP 429、403 或其他查询失败时立即退避，首次 10 分钟，连续失败依次为 20、40、60 分钟，之后保持 60 分钟，每次另加 0 至 30 秒抖动。成功后立即恢复随机间隔。验证码触发暂停和私信，重启也不会解除。
- 连续失败超过一小时或两小时没有成功查询时告警一次，恢复后通知。每天 20:00 汇总当日查询次数、成功率和上次查询的最早时段，日报包含截止日以后的结果。当晚错过 20:00 则启动后补发。
- 服务自身发送告警，主机彻底离线时无法发信。Docker 健康检查验证事件循环心跳，官网查询状态看查询日志与日报。

## 本机验证

在仓库根目录使用 Python 3.11 或更新版本，系统需要欧洲时区数据。

```sh
python3.11 -m venv .venv/watch
.venv/watch/bin/python -m pip install -r termin_watch/requirements.txt pytest
.venv/watch/bin/python -m pytest -q
.venv/watch/bin/python -m termin_watch.query
```

最后一条命令发起一次只读查询。其余测试离线运行，使用精简实测页面以及模拟无号、验证码、维护页。此进程独立于根目录的旧机器人和 GitHub Actions。

## 首次绑定和发布

目标为 SSH 主机别名 `personal`，需要非交互式 sudo 和 ARM64 Docker。用 BotFather 新建专用 bot，将 token 写入本机权限 600 的 `~/.config/api-keys/telegram.env`，变量名为 `TELEGRAM_BOT_TOKEN`。用本人账号在私聊中发 `/start`，及时运行绑定命令。

```sh
.venv/watch/bin/python -m scripts.setup_telegram
./scripts/deploy.sh
```

绑定脚本从 getUpdates 读取唯一发送 /start 的私聊，多个或零个候选都会停止。确认 sendMessage 返回 ok 且收件人一致后才通过 SSH 标准输入写入服务器 `/opt/termin-watch/telegram.env`，权限 600，UID 10001，已有文件不覆盖。请勿打印该文件。运行时只向该 chat_id 发信，不接收指令。

后续发布只执行 `./scripts/deploy.sh`。脚本将当前提交的 termin_watch 目录传给远端 Docker 构建，配置只读挂载，日志和状态保存在 `/opt/termin-watch/data/`。脚本保留上一容器直至新容器健康，启动失败或健康检查超时则恢复上一容器。第一次发布没有可恢复的旧容器。整个过程只管理 termin-watch。

## 运维

```sh
# 查看容器状态和最近查询
ssh personal 'sudo docker ps -a --filter name=termin-watch'
ssh personal 'sudo tail -n 20 /opt/termin-watch/data/monitor.log'

# 暂停和启动
ssh personal 'sudo docker stop -t 45 termin-watch'
ssh personal 'sudo docker start termin-watch'

# 仅在人工确认验证码问题已消除后解除暂停
ssh personal 'sudo touch /opt/termin-watch/data/resume'
```

在服务器 `/opt/termin-watch/telegram.env` 中用 `INTERVAL_MIN_SECONDS` 和 `INTERVAL_MAX_SECONDS` 设置全天查询间隔，默认分别为 60、120。最小值不得低于 60，最大值不得低于最小值。修改后执行 `./scripts/deploy.sh`。日志中相邻两条 `query start` 的时间差是实际间隔，`query ok` 是完成时间。

调整截止日时替换下例日期，使用 ISO 日期，截止当天不提醒。重新发布以便容器重新挂载修改后的配置文件。

```sh
ssh personal "sudo sed -i 's/^CUTOFF_DATE=.*/CUTOFF_DATE=2027-03-10/' /opt/termin-watch/telegram.env"
./scripts/deploy.sh
```

`data/state.json` 保存报警状态、去重记录和当天统计，部署和重启均保留。查询日志按约 2 MB 轮转，最多保留 4 份旧日志。
