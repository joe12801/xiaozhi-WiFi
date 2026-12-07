# 随身 WiFi 盒子部署手册

> 这台设备是一块 **4G 随身 WiFi**（ARM，内核 5.15，主机名 `4G-wifi`），
> 上面跑小智 AI 语音助手。只有**一个 USB 口**，靠一个 Hub 外接 TI PCM2902 声卡
> （一个 3.5mm 输出 + 一个 3.5mm 麦克风输入）。
>
> 踩过的坑单独写在 [PITFALLS.md](PITFALLS.md)，这份只讲**怎么装、怎么用**。

---

## 一、硬件与环境

| 项 | 值 |
|---|---|
| 主机名 | `4G-wifi` |
| 内核 | 5.15（定制） |
| USB 声卡 | TI PCM2902，`08bb:2902` |
| 声卡挂载 | `1-1.1` 或 `1-1.2`（每次枚举可能不同，别写死） |
| 音频服务 | PulseAudio 14.2（user 会话，`/run/user/1000`） |
| 小智运行用户 | `user`（uid 1000） |
| 项目目录 | `/home/user/xiaozhi-linux` |
| 配置 | `/home/user/.config/xiaozhi/config.json` |

---

## 二、从零部署

### 1. 依赖

```bash
apt install -y libopus0 pulseaudio-utils alsa-utils
cd /home/user/xiaozhi-linux
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

> numpy 装在 `~/.local`（venv 开了 `include-system-site-packages`），
> **root 跑 venv 会找不到 numpy**，见 PITFALLS 5.4。

### 2. 声卡识别

`/usr/local/bin/audio-setup.sh` 负责在开机时找到声卡并设成默认设备。
核心是**按 usbid 找卡，不写死卡号**：

```bash
for c in /proc/asound/card*/usbid; do
    [ "$(cat "$c")" = "08bb:2902" ] && CARD="${c%/usbid}"
done
```

然后按 `alsa_output.usb-*` / `alsa_input.usb-*` 设默认 sink/source。
**找不到就 `exit 1`**，别让它拿着 null 设备硬跑。

```bash
systemctl enable --now audio-setup.service
```

### 3. 等 PulseAudio

`/usr/local/bin/wait-pulse.sh`：主动连一次 socket 触发激活，每秒试，最多 60 秒。

```bash
#!/bin/sh
export XDG_RUNTIME_DIR=/run/user/1000
export HOME=/home/user
i=0
while [ $i -lt 60 ]; do
    if pactl info >/dev/null 2>&1; then
        echo "pulse 就绪，用时 ${i}s"
        exit 0
    fi
    i=$((i + 1))
    sleep 1
done
echo "pulse 60s 内未就绪，仍继续启动（pulse 后端会自愈）" >&2
exit 0
```

### 4. 用户会话常驻

```bash
loginctl enable-linger user
```

不开的话，没人登录时 `systemd --user` 不起，PulseAudio 也就不在。

### 5. 服务

```bash
cp deploy/xiaozhi.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now xiaozhi
```

单元文件内容见 [PITFALLS 4.1](PITFALLS.md#41-服务单元)。

---

## 三、配置文件

`/home/user/.config/xiaozhi/config.json` 关键项：

```json
{
  "audio_backend": "pulse",
  "wake": true,
  "wake_word": "小智小智",
  "barge_in": true,
  "barge_any_speech": false,
  "barge_words": "小智,小智小智,嘿小智,等一下,等等,停,停一下,暂停,打住,别说了,别念了"
}
```

| 配置 | 说明 |
|---|---|
| `audio_backend` | `pulse` 走 PulseAudio；`alsa` 直连声卡 |
| `wake_word` | 待命唤醒词，逗号分隔可写多个 |
| `barge_in` | 播报中允许打断 |
| `barge_any_speech` | `true`=一开口就打断；`false`=只认 `barge_words` 里的词 |
| `barge_words` | 打断词表，逗号/顿号分隔 |

> **改完必须重启服务**：配置只在启动时读一次。

---

## 四、常用命令

```bash
# 服务状态 / 日志
systemctl status xiaozhi
journalctl -u xiaozhi -f

# 看有没有在放音（比看服务状态准）
su user -c 'XDG_RUNTIME_DIR=/run/user/1000 pactl list sink-inputs short'

# 看设备与音量
su user -c 'XDG_RUNTIME_DIR=/run/user/1000 LC_ALL=C pactl list sinks short'
su user -c 'XDG_RUNTIME_DIR=/run/user/1000 LC_ALL=C pactl list sinks | grep -E "Name:|Mute:|Volume:"'

# 手动放一段测试音
su user -c 'XDG_RUNTIME_DIR=/run/user/1000 paplay /usr/share/sounds/alsa/Front_Center.wav'

# 看声卡
cat /proc/asound/cards
cat /proc/asound/card1/usbid

# 看唤醒词 / 打断词命中
journalctl -u xiaozhi | grep -E 'kws 命中|唤醒词命中|播报中喊了'
```

---

## 五、故障速查

| 现象 | 先查什么 | 处理 |
|---|---|---|
| 完全没声音 | `pactl list sink-inputs short` 是否为空 | 空 → 重启小智；还空 → 看 dmesg USB 报错 |
| 能唤醒但不回话 | `pactl list sinks` 的 `Mute`/`Volume` | 取消静音 / 调音量 |
| 喊了没反应 | `journalctl` 有没有 `kws 开始听唤醒词` | 没有 → 连接没就绪，看重连日志 |
| 打断不生效 | 日志里 `打断监听已开（唤醒词）` 还是 `（人声）` | 配置 `barge_any_speech` 不对 |
| 它自己把话掐断 | 日志 `kws 命中: xxx` | 删掉口语类打断词，或调高阈值 |
| `pactl` 全是 Connection refused | `grep State /proc/PID/status` | `Z` → 重启 `user@1000` 或整机 |
| USB 报 `-110` / `-71` | `dmesg \| grep -E 'urb\|set_interface'` | **断电重启**，别在线复位 |
| 说再见后彻底哑了 | `systemctl is-active` | 确认走的是 `enter_standby` 不是 `enter_rest` |

---

## 六、这套仓库相对上游的改动

### 6.1 打断词（`barge_words`）

- 待命唤醒词和播报打断词**分开两套**，打断词独立目录 `models/kws-barge/`；
- 默认 11 个词：`小智 / 小智小智 / 嘿小智 / 等一下 / 等等 / 停 / 停一下 / 暂停 / 打住 / 别说了 / 别念了`；
- 为什么不能共用一份词表，见 [PITFALLS 3.2](PITFALLS.md#32-唤醒词和打断词不能共用一份-keywordstxt)。

### 6.2 告别语只休眠，不退出

- 说「再见 / 退出 / 拜拜 / 晚安 / 先这样…」→ 结束这一轮，回 `READY`，**唤醒词照听**；
- 只有说「关机 / 关闭电源 / 断电」→ 才真正 `ASLEEP`（麦克风全交还）；
- 判定规则和实现见 [PITFALLS 3.6 / 3.7](PITFALLS.md#36-告别语判定为什么跟他说再见这些不触发)。

### 6.3 音频自愈

- `audio-setup.sh` 改成按 usbid 探测，不再写死 `card 1`；
- 服务加 `ExecStartPre=wait-pulse.sh`，等音频就绪最多 60 秒；
- 采集加 `XIAOZHI_INPUT_GAIN=8` 软件增益。

### 6.4 文件清单

| 文件 | 说明 |
|---|---|
| `xiaozhi_linux/farewell.py` | 告别语 + 关机词判定 |
| `xiaozhi_linux/service.py` | `enter_standby()` / `enter_rest()` 两条收尾路径 |
| `xiaozhi_linux/kws.py` | `barge_model_dir()` |
| `xiaozhi_linux/config.py` | `barge_words` |
| `xiaozhi_linux/wake_words.py` | 预置词 + `BARGE_DEFAULT` |

---

## 七、验证过的行为

| 场景 | 预期 | 实测 |
|---|---|---|
| 说「再见」 | 回待命，仍能喊醒 | ✅ 状态 `READY`，`kws 开始听唤醒词` |
| 说「退出」 | 同上（不退出程序） | ✅ |
| 说「关机」 | 停机，麦克风全交还 | ✅ 状态 `ASLEEP` |
| 播报中喊「停」 | 立刻打断 | ✅ `kws 命中: 停` → `播报中喊了唤醒词` |
| 播报中喊「小智」 | 立刻打断 | ✅ |
| 断电重启 | 自动起来 | ✅ 开机 7 秒服务 active |
| 换 USB 口 | 不用改配置 | ✅ 声卡从 `1-1.2` 到 `1-1.1` 都识别 |
