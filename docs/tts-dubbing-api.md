# 曼波 TTS 配音接口（给内网服务调用）

面向**本机 Windows 侧的另一个服务**：把一批台词交给曼波音色 TTS，拿回逐句 WAV
与时长清单，用于视频配音。本文是调用契约，不是部署文档 —— 服务怎么装、怎么起，见
[`deploy/README.md`](../deploy/README.md)。

本文所有数值均为**本机实测**（RTX 5060 Ti / 曼波 v2Pro / 热态），不是估算。

---

## 一、端点

```
http://127.0.0.1:9881/          # 合成（GET）
http://127.0.0.1:9881/healthz   # 健康检查
```

调用方跑在**同一台机器的 Windows 侧**，WSL 用 `networkingMode=mirrored`，
Windows 与 WSL 共享回环 —— 所以 `127.0.0.1:9881` 直接可达，**不需要改绑定、
不需要开防火墙**。HASS.Agent 走的就是这条路，已长期验证。

> ⚠️ **服务只绑回环**（`127.0.0.1:9881`）。局域网上的**其它机器够不着**。
> 哪天调用方搬到别的主机，需要另做两件事：把 `tts-proxy.service` 的
> `--host` 改成 `0.0.0.0`，再开 Windows 防火墙**两层**规则（普通规则 +
> Hyper-V 规则，缺一层就是静默 DROP，`deploy/README.md` 第三节有原文命令）。
> 在那之前别假设外部可达。

### 为什么是 9881，不是 9880

9880 是 GPT-SoVITS 自带的 `api.py`，9881 是本仓库的缓冲代理
（`scripts/tts_proxy.py`）。**一律用 9881**：

| | 9880 `api.py` | 9881 代理 |
|---|---|---|
| `Content-Length` | ✗ 只有 `chunked` | ✓ 完整缓冲后一次返回 |
| 磁盘缓存 | ✗ | ✓ 按内容哈希，重复台词不重复烧 GPU |
| 播放器兼容 | ✗ 算不出时长，实测「一句话只播第一个字」 | ✓ |

只有一种情况需要直连 9880：要临时换参考音频（`refer_wav_path` /
`change_refer`）或调 `top_k` / `temperature` 这类采样参数 —— 代理不转发它们。
配音场景用不到，别碰。

---

## 二、请求与响应

`GET /`，参数走 query string。

| 参数 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `text` | ✓ | — | 要合成的文本。**必须 URL 编码**（见坑 1） |
| `text_language` | | `zh` | `zh` / `en` / `ja` / `ko` / `yue` / `auto` |
| `speed` | | `1.0` | 语速倍率。实测 `0.8`–`1.2` 自然；再往外拉音质会掉 |
| `cut_punc` | | 空 | 送给上游的切分符号，如 `，。`。空 = 用上游默认切分 |

响应：

| 项 | 值 |
|---|---|
| Content-Type | `audio/wav` |
| 采样率 / 位深 / 声道 | **32000 Hz / 16 bit / 单声道** |
| Content-Length | 有（这正是代理存在的理由） |
| Cache-Control | `public, max-age=86400` |

错误：

| 情况 | 返回 |
|---|---|
| 上游不可达 | `502` + `{"detail":"上游不可达: ..."}` |
| 上游返回非 WAV | `502` + `{"detail":"上游返回异常 status=... len=..."}` |
| `text` 缺失或为空串 | `422` + FastAPI 校验详情（`min_length=1`） |
| `text` 未 URL 编码 | `400` + 纯文本 `Invalid HTTP request received.`（见坑 1） |

单次请求上游超时 **180 秒**。按热态 6x 实时率折算够合成约 18 分钟音频，
但配音**不要**这么用 —— 见下一节。

```bash
# 冒烟：一句话存成文件
curl -s --noproxy '*' -o out.wav -G \
  --data-urlencode 'text=三只猫今天都很乖。' \
  --data-urlencode 'text_language=zh' \
  'http://127.0.0.1:9881/'
```

---

## 三、配音调用约定

**逐句一次调用，自己攒清单。** 不要把整段稿子塞进一次请求：

- 整段返回单个 WAV，**没有任何句边界信息**，剪辑侧没法按字幕对齐
- 长文本合成期间没有中间输出，失败就整段重来
- 逐句还能吃到代理的缓存：改稿只重合成改动的那几句

### 建议流程

1. 稿子按标点切句（句末标点 `。！？；：.!?;:` 切分即可，跟 Wyoming 封装同一套规则）
2. **逐句串行**调用 9881，每句存一个 `NNN.wav`
3. 从 WAV 头读帧数算时长，写一份 `manifest.json`
4. 剪辑侧按 manifest 排轨

参考实现（Python，Windows 侧直接跑）：

```python
import io, json, wave, requests

S = requests.Session()
S.trust_env = False          # 见坑 6：必须绕开系统代理
BASE = "http://127.0.0.1:9881/"

def say(text, speed=1.0):
    r = S.get(BASE, params={"text": text, "text_language": "zh", "speed": speed},
              timeout=300)
    r.raise_for_status()
    if not r.content.startswith(b"RIFF") or len(r.content) <= 44:
        raise RuntimeError(f"空音频，检查文本：{text!r}")   # 见坑 2
    return r.content

lines = ["三只猫今天都很乖。", "这一段要配到画面第十二秒。"]
manifest = []
for i, line in enumerate(lines, 1):
    audio = say(line)
    name = f"{i:03d}.wav"
    open(name, "wb").write(audio)
    with wave.open(io.BytesIO(audio)) as w:
        manifest.append({"file": name, "text": line,
                         "duration": round(w.getnframes() / w.getframerate(), 3),
                         "rate": w.getframerate()})
json.dump(manifest, open("manifest.json", "w"), ensure_ascii=False, indent=2)
```

### 音频交付的三条约定

**1. 尾部静音必须裁。** 实测每句末尾都挂着一段静音，**396–634 ms**（5 句样本），
首部静音只有 **26–115 ms**。按字幕排轨时不裁，句间就会莫名多出半秒。
`ffmpeg` 一行搞定（阈值参考实测底噪，`-50dB` 够用）：

```bash
ffmpeg -i in.wav -af "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05:detection=peak,areverse,silenceremove=start_periods=1:start_threshold=-50dB:detection=peak,areverse" out.wav
```

**2. 电平不用再归一化。** 实测峰值落在 **−1.9 ~ −4.7 dBFS**，已经接近满刻度。
再套一次 normalize 只会把底噪一起抬起来；要压响度请在成片总线上做（EBU R128）。

**3. 32 kHz 要重采样。** 输出是 32000 Hz，视频工程通常吃 48 kHz。
交付前统一重采样，别指望剪辑软件的隐式转换：

```bash
ffmpeg -i in.wav -ar 48000 -ac 1 -c:a pcm_s16le out48.wav
```

### 文本预处理

- **Markdown 会被念出来。** 粗体星号、列表符号、标题井号、行内代码反引号一律先清掉
  （`scripts/wyoming_manbo_tts.py` 里的 `MD_STRIP` 可直接照搬）
- **数字和英文缩写自己先展开**：「P1S」「3D」这类交给模型读，读法不稳
- **`sh` 听起来像 `x`** 是这个音色的特点（参考音频源自日语原声，跨语种声母系统对不上），
  不是缺陷、不修。写稿时知道就好：「书房」听着接近「修房」。详见
  `deploy/README.md`「关于曼波音色的 sh / x」

---

## 四、性能与并发

热态实测：

| 场景 | 合成耗时 | 音频时长 | 实时率 |
|---|---|---|---|
| 短句（22 字） | 0.72 s | 3.70 s | 5.1x |
| 单句（10–13 字，配音典型） | 0.41–0.53 s | 1.9–2.8 s | ~5x |
| 长文（76 字，默认切分） | 2.09 s | 12.74 s | 6.1x |
| 长文（76 字，`cut_punc=，。`） | 2.31 s | 14.84 s | 6.4x |
| 缓存命中 | ~0.00 s | — | — |

**并发没有收益，请串行。** 两路同时打的实测：单路耗时从 0.72 s 涨到 1.56 / 1.88 s，
两路总墙钟 1.88 s —— 而串行跑两句只要约 1.44 s。GPU 就一块，`api.py` 也是
`workers=1`，并发只是把排队搬进了服务里，还让每一路的超时风险变高。

按 5x 实时率估算工期：**10 分钟成片配音 ≈ 2 分钟合成**。够快了，不值得为并发折腾。

---

## 五、七个坑（全部实测踩过）

**1. `text` 不 URL 编码 → `400` + 30 字节纯文本 `Invalid HTTP request received.`**
不是 JSON，没有 `detail` 字段 —— uvicorn 在请求行上就拒了，根本没进到应用层。
按 JSON 解析错误体的客户端会在这里二次崩。用 `--data-urlencode` /
`requests` 的 `params=` / `URLEncoder`，别手拼 query。

**2. 空白或纯标点文本 → HTTP 200 + 44 字节空 WAV，不报错。** 实测 `" "`、`"。。。"`、
`"、"` 都是这个结果：只有 RIFF 头，没有采样。（真正的空串 `""` 会被挡成 `422`，
反倒安全。）这跟部署文档里记的 ffmpeg 版本错配是同一种失败形状 ——
「200 + 0 字节」的静默失败。**客户端必须校验 `len(content) > 44`**，
否则切句时留下的空白行会变成一批时长为 0 的静音文件，而且没有任何报错。

**3. 同一句合成两次，字节不同。** 采样带随机性（`top_k`/`temperature`），
语调与呼吸会变。含义是：
- **产出的 WAV 必须存档**，重跑一遍拿不到同一条音频
- 想稳定复现，靠代理的磁盘缓存：`text|text_language|speed|cut_punc` 完全一致时
  直接回同一个文件。**任何一个参数变了就是新的一条**，包括 `speed` 从 `1` 写成 `1.0`

**4. 冷启动数字全部不可信。** 首次调用会把模型/CUDA 图预热计进耗时：
英文首句 **7.79 s → 热态 0.43 s（18 倍差）**，模型加载本身约 4 s。
量性能前先跑一句丢弃。批量配音的第一句也别用来估工期。

**5. 缓存只涨不清。** `~/apps/jarvis/cache/tts`，当前 54 MB / 244 个文件
（约 220 KB 一句）。批量配音的台词多是一次性的，会持续灌进这个和语音助手
共享的缓存。配音跑完顺手清一下当次产生的文件，或至少定期看一眼体积。

**6. 调用方开了 Clash 之类系统代理 → 502。** 发往 `127.0.0.1` 的请求会被代理吃掉。
Python 侧 `Session.trust_env = False`，curl 加 `--noproxy '*'`。
`no_proxy` 里写 `127.*` **不管用** —— 那是通配格式，Python 的 `proxy_bypass` 不认。

**7. 英文/混合语种能出，但这是中文音色。** `text_language=en` 与 `auto` 都能返回音频，
音色仍是曼波。配音稿以中文为主时，混入的英文单词建议先转写成中文谐音，
比切 `auto` 更可控。

---

## 六、和家里语音助手抢 GPU

同一个 GPT-SoVITS 实例**同时服务两个消费者**：这条配音接口，和 HA Assist
管线里的 `tts.manbo`（经 Wyoming `:10200`，上游同样是 9881）。

- 显存不冲突：合成峰值 4.4 GB，与常驻的 Ollama Qwen3-8B 已验证可共存
- **算力会抢**：批量配音期间家里的语音助手回话会变慢（首字延迟从 1.15 s 往上走）
- 所以：**长批量放在没人使唤助手的时间跑**；串行调用本身也天然限了速

---

## 七、健康检查与排障

```bash
curl -s --noproxy '*' http://127.0.0.1:9881/healthz
# {"ok":true,"upstream":"http://127.0.0.1:9880/","cache":"/home/.../cache/tts"}
```

`healthz` 只证明代理活着，**不证明上游能合成**（它不打上游）。真的要确认，
合成一句短文本看是否 >44 字节。

| 症状 | 大概率原因 |
|---|---|
| 连不上 9881 | `systemctl --user status tts-proxy` |
| 502 上游不可达 | `systemctl --user status gptsovits-api`；或调用方系统代理没绕开（坑 6） |
| 200 但音频 0 字节 | 空文本（坑 2）；或上游 ffmpeg/torchcodec 环境被顶版（`deploy/README.md` 第一节坑 3、4） |
| 第一句特别慢 | 冷启动（坑 4），正常 |

日志：`~/apps/jarvis/logs/tts-proxy.log`、`~/apps/jarvis/logs/gptsovits-api.log`。
