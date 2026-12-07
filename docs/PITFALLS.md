# 踩坑记录 · 随身 WiFi 盒子

> 把 xiaozhi-linux 装到一台 **4G 随身 WiFi 盒子**上时真实踩过的坑。
> 硬件：ARM 内核 5.15，**只有一个 USB 口**，TI PCM2902 USB 声卡（`08bb:2902`）挂在
> Terminus Hub 上。每条都写了现象、根因、处理方式——下次别再花一整晚。

## 目录

- [一、音频链路](#一音频链路)
- [二、PulseAudio](#二pulseaudio)
- [三、唤醒词与打断](#三唤醒词与打断)
- [四、部署与开机自启](#四部署与开机自启)
- [五、远程运维](#五远程运维)
- [六、硬件与电源](#六硬件与电源)

---

## 一、音频链路

### 1.1 表现：小智「在听」，但完全没声音

这是最迷惑的一个故障，因为**服务状态、麦克风、日志全是正常的**：

```
systemctl is-active xiaozhi        → active
pactl list sources short           → RUNNING（麦克风在采）
journalctl -u xiaozhi              → 正常，没有报错
pactl list sink-inputs short       → 空！没有任何播放流
```

内核日志里能对上：

```
usb 1-1.2: 1:0/1:1/2:0/2:1: usb_set_interface failed (-110)
usb 1-1-port2: cannot reset (err = -71)
usb 1-1-port2: Cannot enable. Maybe the USB cable is bad?
timeout: still 12 active urbs on EP #82
```

**根因**：PCM2902 的**播放端点**（EP #1）不消费数据，URB 永远完不成 → ALSA 写阻塞 →
PulseAudio 建不出 sink-input。而**麦克风端点**（EP #2）是好的，所以表现为
「能听不能说」。

**处理**：整机断电重启，让 USB 重新枚举。重启后声卡从 `1-1.2` 变成 `1-1.1`，
`dmesg` 里 USB 错误计数归零。

> 判断「有没有在放音」只看一条命令，别信服务状态：
> ```bash
> su user -c 'XDG_RUNTIME_DIR=/run/user/1000 pactl list sink-inputs short'
> ```
> 空 = 播放通道根本没建起来。

### 1.2 致命：`authorized=0/1` 在线复位会把整个 USB 控制器拖死

试图用 sysfs 复位声卡：

```bash
echo 0 > /sys/bus/usb/devices/1-1.2/authorized
echo 1 > /sys/bus/usb/devices/1-1.2/authorized
```

结果不是声卡恢复，而是**整条 USB 总线死了**：`cat /proc/asound/cards` 直接 EBUSY，
`lsusb` 卡住不返回，只能整机重启。

**根因**：这块板是「单 USB 口 + Hub」，Hub 和声卡在同一条总线上。复位时 Hub 先掉，
`ci_hdrc` 控制器进入异常状态，恢复不回来。

**结论：这块板的 USB 音频链路绝对不能在线复位。** 要复位就断电重启。

### 1.3 声卡名会变，别写死

解绑重绑（unbind/rebind）之后，卡名会从 `Device` 变成 `U0x8bb0x2902`，`amixer` 报
`cannot get min/max values for control`，字符串描述符也读不出来。

**处理**：脚本里不要写死卡号/卡名，用 `/proc/asound/cardN/usbid` 判断：

```bash
for c in /proc/asound/card*/usbid; do
    [ "$(cat "$c")" = "08bb:2902" ] && echo "${c%/usbid}"   # → /proc/asound/card1
done
```

设备名同理，用 `alsa_output.usb-*` / `alsa_input.usb-*` 匹配。

### 1.4 供电卡在上限

`lsusb -v` 里 Hub 和 PCM2902 **都是 `MaxPower 100mA`**，正好卡在单口上限。
音频链路不稳时优先怀疑这里。

排查顺序：**换 Hub 口 → 换带外部供电的 Hub → 换声卡**（CM108 / PCM2704，双 3.5mm 口）。

### 1.5 开机有 ~8.5 秒「聋」窗口

开机后约 8.5 秒内喊唤醒词没反应。这是 Qualcomm 平台声卡**第一次打开 pulse 采集流**
的固有开销，不是 `module-suspend-on-idle` 导致的（关掉也没用）。

属于正常现象，别当故障查。

---

## 二、PulseAudio

### 2.1 僵尸进程会把整个 user 会话一起卡死

这是一条很长的连锁反应，逐级恶化：

1. 声卡播放端点卡死 → PulseAudio 的 ALSA 线程阻塞
2. daemon 还在 `LISTEN`，socket 文件也在，但所有 `pactl` 返回 **Connection refused**
3. `pkill -9 pulseaudio` 之后进程变成 **Z（zombie）**
4. `user@1000.service` 卡在 `deactivating (final-sigkill)`，回收不掉
5. 从此 `systemctl --user restart pulseaudio` **永远起不来**

**判断僵尸**：

```bash
grep State /proc/$(pgrep -x pulseaudio)/status    # State: Z
```

**处理**：`systemctl restart user@1000.service`，或者整机重启。

### 2.2 pactl 14.2 没有新命令

这台机器是 Debian 老版本，`pactl` 14.2：

| 想用的命令 | 实际结果 |
|---|---|
| `pactl get-default-sink` | 不存在 |
| `pactl get-sink-volume` | 不存在 |
| `pactl info` | 输出是中文，脚本解析会挂 |

**处理**：全部改用 `LC_ALL=C pactl list sinks` 解析，别用新命令。

### 2.3 必须以 user 身份访问

```bash
su user -c 'XDG_RUNTIME_DIR=/run/user/1000 LC_ALL=C pactl list sinks short'
```

root 直接跑会连到自己的 pulse 实例（或者根本连不上）。**所有音频检查都要带这串前缀。**

### 2.4 root 和 user 两套 PulseAudio 抢同一块声卡

root 登录时也会起一个 pulse，和 `user` 的抢 `/dev/snd/*`。加 drop-in 禁掉：

```ini
# /etc/systemd/user/pulseaudio.service.d/10-no-root.conf
[Unit]
ConditionUser=!root
```

### 2.5 休眠后唤醒词起不来？先看连接

`_start_wake()` 里有一道硬门槛：

```python
if self.client is None or not self.client.is_ready:
    return
```

唤醒词检测虽然跑在本地，但**要求 WebSocket 连接就绪**。所以任何「回待命」的逻辑都
**不能 abort 客户端**，否则麦克风在采、模型在跑，但永远不会听唤醒词。

服务端对空闲会话有 ~67 秒的策略性断开，`on_closed` 会自己重连，`on_ready` 里再
`_schedule_wake()` 一次，链路是自愈的。

---

## 三、唤醒词与打断

### 3.1 两种打断模式，靠一个配置切

`service.py::_start_barge_watch()`：

| 配置 | 检测器 | 行为 | 日志 |
|---|---|---|---|
| `barge_any_speech: true` | `BargeDetector`（自适应 VAD） | 一开口就掐 | `打断监听已开（人声）` |
| `barge_any_speech: false` | `KwsDetector`（关键词） | 命中词才掐 | `打断监听已开（唤醒词）` |

**配置只在启动时 `_load()` 一次**，改完必须重启服务。

### 3.2 唤醒词和打断词不能共用一份 keywords.txt

两个原因，第二个更隐蔽：

1. sherpa 的 spotter **绑死在一份 `keywords.txt`** 上，两个词表会互相覆盖；
2. `_SpotterCache` 的键是「目录 + 词表内容」，**词表一变就重新加载模型**（2 秒起），
   表现是「播报开头两秒它根本没在听」。

**解决**：打断单独开一个目录 `models/kws-barge/`，模型文件软链过去，`keywords.txt`
各写一份。两个 spotter 各自缓存、互不干扰，内存只多几 MB（模型 4.9MB）。

### 3.3 软链目录不能进 git

`models/kws-barge/*.onnx` 是指向 `/home/user/xiaozhi-linux/models/kws/` 的**绝对路径软链**，
提交上去克隆到别的机器就是断链。

→ `.gitignore` 整个目录忽略掉，运行时 `barge_model_dir()` 会自动重建软链
（不支持软链的文件系统会退化成复制）。

### 3.4 关键词必须在 tokens.txt 里拼得出来

每个词的拼音都要能在 `models/kws/tokens.txt` 里找到对应 token，否则 sherpa **静默跳过**，
不报错、也不生效。加词后必须校验（见 `tests/test_wake_words.py`）：

```
小智     → x iǎo zh ì           ✓
等一下   → d ěng y ī x ià       ✓
别念了   → b ié n iàn l e       ✓
```

### 3.5 TTS 会自己触发打断词

「等一下」「停一下」「别说了」这些词，它**自己念出来**的时候麦克风会拾到
（Linux 上没有系统级回声消除），可能把自己打断。

**处理**：
- 把口语类词从词表删掉，只留叫名字和喊停；
- 或调高 `kws.py` 里的 `keywords_threshold`（默认 `0.25`）。

### 3.6 告别语判定：为什么「跟他说再见这些」不触发

`farewell.py::is_farewell()` 的规则，按顺序：

1. 剥掉标点、空白、符号；
2. 剥掉句首称呼和铺陈（`小智小智` / `小智` / `我` / `好吧` / `行`…），最多剥 3 层；
3. **`把…` / `帮…` / `给我…` 开头的一律不算**（那是在让它操作别的应用）；
4. 只认「整句就是告别词」或「以它收尾」，且整句 ≤ 6 字；
5. 句尾语气词一层层剥，每剥一次判一遍（`挂了吧` → `挂了` → 命中）。

所以「跟他说再见这些」结尾是「这些」，不命中；「退出高德地图」也不命中。

### 3.7 告别语 ≠ 退出程序

两种收尾要分开：

| 说法 | 走哪个方法 | 结果 |
|---|---|---|
| 再见 / 退出 / 拜拜 / 晚安 / 先这样… | `enter_standby()` | `READY`，**唤醒词照听**，随时能叫醒 |
| 关机 / 关闭电源 / 断电… | `enter_rest()` | `ASLEEP`，麦克风全交还，要手动叫回 |

`enter_standby()` 就是 `enter_rest()` 的轻量版：只收「这一轮对话」的东西
（上行音频、播放器、打断监听、音乐、通话），**不断开连接**，然后
`_set_state(READY)` + `_schedule_wake(0.8)`。

> 如果哪天想把「再见」也变成真退出，把 `service.py::on_speech_text` 里的
> `is_farewell` 分支改成走 `enter_rest` 即可。

---

## 四、部署与开机自启

### 4.1 服务单元

```ini
[Unit]
Description=Xiaozhi AI Voice Assistant
After=network-online.target sound.target bluetooth.service audio-setup.service
Wants=network-online.target bluetooth.service audio-setup.service

[Service]
Type=simple
User=user
WorkingDirectory=/home/user/xiaozhi-linux
Environment=XDG_RUNTIME_DIR=/run/user/1000
Environment=HOME=/home/user
# USB 声卡硬件增益已到顶(+23.81dB)，采集仍偏小；x8 软件增益后 KWS 才稳
Environment=XIAOZHI_INPUT_GAIN=8
# 先等 PulseAudio 就绪（会主动连 socket 触发激活），最多 60 秒
ExecStartPre=/usr/local/bin/wait-pulse.sh
ExecStart=/home/user/xiaozhi-linux/.venv/bin/python -m xiaozhi_linux --backend pulse
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

### 4.2 必须主动等 PulseAudio

`systemd --user` 里的 pulseaudio 比系统服务晚起，**实测能差近 2 分钟**。
光靠 `After=audio-setup.service` 保证不了。

`wait-pulse.sh` 的做法：主动 `pactl info` 触发 socket 激活，然后每秒试一次，最多 60 秒；
超时也放行（`--backend pulse` 会自己降级，不会卡死）。

### 4.3 采集增益不够

这块声卡的硬件增益已经到顶（`+23.81dB`），采集音量仍然偏小，KWS 命中不稳。
→ 用 `XIAOZHI_INPUT_GAIN=8`（x8 软件增益），别再去拧 `amixer`。

### 4.4 `Restart=on-failure` 不覆盖正常退出

`q`、正常退出、`sys.exit(0)` 都不算失败，systemd **不会重启**。
→ 如果希望「退了也自动回来」，改成 `Restart=always`。

### 4.5 audio-setup.sh 不能写死卡号

原来写死 `amixer -c 1` + `grep -i "C-Media"`，换机器/换口就废。
现在改成：

1. 扫 `/proc/asound/cardN/usbid` 找 `08bb:2902`；
2. 用 `alsa_output.usb-*` / `alsa_input.usb-*` 匹配设备名；
3. 等 20 秒（给 USB 枚举时间）；
4. 优先选双向卡（有 input 又有 output）；
5. **找不到输出就 `exit 1`**，别让后面的服务拿着 null 设备硬跑。

### 4.6 开机自启的三道保险

| 环节 | 保障 |
|---|---|
| 服务自启 | `systemctl enable xiaozhi` → `enabled` |
| 声卡识别 | `audio-setup.service`（enabled）开机扫描并设默认设备 |
| 音频就绪 | `ExecStartPre=wait-pulse.sh`，最多等 60 秒 |
| 用户会话 | `loginctl enable-linger user`（`/var/lib/systemd/linger/user`） |

实测：**开机 7 秒服务就起来了**，`wait-pulse.sh` 用时 0 秒（pulse 已经被 linger 提前拉起）。

---

## 五、远程运维

### 5.1 Git Bash 会把路径参数转成 Windows 路径

```bash
# 错：/proc/asound/cards 被转成 C:/Program Files/Git/proc/asound/cards
ssh root@host 'cat /proc/asound/cards'

# 对：
MSYS_NO_PATHCONV=1 ssh root@host 'cat /proc/asound/cards'
```

### 5.2 设备没有 SFTP 子系统

`paramiko` 的 `open_sftp()` 直接报 `Channel closed`。
→ 走 exec 通道 + base64 分块传文件（见 `scripts/` 里的思路）。

### 5.3 sshd 分配 pty 会卡住

`chan.get_pty()` 之后命令经常不返回（老 sshd + 非交互 shell）。
→ paramiko 里**去掉 `get_pty()`**，直接 `exec_command`。

### 5.4 venv 里的 numpy 装在 user 的 site-packages

`pyvenv.cfg` 里 `include-system-site-packages = true`，numpy 只装在
`/home/user/.local/lib/python3.x/site-packages`。

→ **root 跑 `.venv/bin/python` 会 `ModuleNotFoundError: numpy`**。
所有验证脚本必须 `su user -c 'cd /home/user/xiaozhi-linux && .venv/bin/python ...'`。

### 5.5 `_default_models_dir()` 与工作目录无关

```python
Path(__file__).parent.parent / "models"
```

所以服务从任何 cwd 启动，模型都在 `/home/user/xiaozhi-linux/models`。排查路径问题时
别被 `WorkingDirectory` 带偏。

---

## 六、硬件与电源

### 6.1 硬断电会损坏 journal 文件

```
systemd-journald: File /var/log/journal/<id>/system.journal corrupted or uncleanly
shut down, renaming and replacing.
```

自动重命名替换，**不影响系统**。但频繁硬断电有风险，能正常 `shutdown` 最好。

### 6.2 只有一个 USB 口

```
$ cat /sys/bus/usb/devices/usb1/maxchild
1
```

→ 想「直插声卡绕开 Hub」是做不到的，只能换 Hub 或换声卡。

### 6.3 电池/供电

这类随身 WiFi 盒子多是单节锂电 + 廉价 PMIC，**断电瞬间电压跌落**会让 USB 设备
进入异常状态（就是 1.1 那个故障的诱因之一）。

如果要做长期常驻设备，建议：
- 用带外部供电的 Hub；
- 加一个低电量优雅关机脚本（`power-guard`），别让它硬掉电。

---

## 附：这套改动动了哪些文件

| 文件 | 改动 |
|---|---|
| `xiaozhi_linux/farewell.py` | 新增 `is_poweroff()`、`POWEROFF_WORDS`；抽出 `_clean()` / `_tail_match()`；`is_farewell()` 先排除关机词 |
| `xiaozhi_linux/service.py` | 新增 `_standbying` / `_standby_timeout()` / `enter_standby()`；`on_speech_text`、`on_tts_stop`、`on_goodbye` 两路分流；状态机注释更新 |
| `xiaozhi_linux/config.py` | 新增 `barge_words` 属性（打断词表，逗号分隔） |
| `xiaozhi_linux/kws.py` | 新增 `barge_model_dir()`（打断词独立模型目录，软链复用模型） |
| `xiaozhi_linux/wake_words.py` | 预置词扩充（等一下/等等/停/停一下/暂停/打住/别说了/别念了）；新增 `BARGE_DEFAULT` |
| `.gitignore` | 忽略 `models/kws-barge/`、`*.bak-*` |

原始文件备份（不提交）：`*.bak-barge`、`*.bak-sleep`。
