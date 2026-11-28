# 进展记录

**约定**：日期只出现在这个文件里。知识与结论按模块沉淀到各文档（见根 README 的文档地图），那边不用日期组织内容；本文件倒序记里程碑，供回溯「什么时候做到了哪一步」。

## 2026-11-29 · 中控屏有脸了：曼波橘猫形象卡

- **管家形象定为橘猫**，不是机器人——曼波音色本身是哈基米那只橘猫的梗，长成机器人会和声音对不上 → `docs/kiosk-tablet.md` 第十二节
- **五态表情卡上屏**：待命眨眼 / 聆听竖耳推声波 / 思考歪头三点 / 说话张嘴 / 离线闭眼灰掉。做法是**整张脸画成 SVG 以 data URI 进 mushroom 的 `picture`**——`<img>` 里的 SVG 跑不了脚本但 **CSS 动画照跑**，既绕开「Markdown 卡剥 style/class」，也不用跟 mushroom 的 shadow DOM 结构较劲。`picture` 是圆形裁切，胡须和三个点都得画在底圆内
- **新增「曼波状态」选择器**：既是没麦克风时在屏上验收各态长相的入口，也是打扰闸门将来的写入口（播报前置「说话」、播完回「自动」）；轻触形象卡开 Assist（`pipeline_id: preferred`，不写死管线 ID）
- **HTTPS 前置闸门：NPM 装好并启动**。它属社区加载项（走 ghcr.io）所以能装，官方的 `core_nginx_proxy`/`core_duckdns` 仍装不了；HA 核心占着 80 口，故把 NPM 的 80 主机映射置空、只收 443 + 管理口 81——**这也就断了 HTTP-01 的路，证书必须走 DNS-01**（内网服务本就不该把 80 暴露到公网）。证书路线定为「真域名 + DNS-01」（阿里云/DNSPod），平板零操作自动信任；自签那条因「安卓 7+ WebView 默认只信系统 CA」风险太大被否 → `docs/kiosk-tablet.md` 第十三节
- **一条需要耐心的观察**：NPM 镜像拉了约 70 分钟。期间重复调 install 会返回空的 `unknown_error`，那是撞上正在跑的任务而非失败；真实进度在 Supervisor 的 `/jobs/info` 里
- **随即把 HTTPS 这摊搁置了**：签证书前问了一句「改用专用语音卫星还要不要这证书」，答案是不要——证书只为「浏览器当麦克风」服务，而 Voice PE 走 ESPHome 原生 API、wyoming-satellite 走 Wyoming 协议，都不经浏览器。客厅的耳朵定为 **Voice PE**，决定性理由是中控屏单麦无 AEC（既要播曼波又要同时听人说话）。NPM 已 `stop` + `boot: manual` 保留作退路（重装要再拉 70 分钟），**新待办是「查实 Voice PE 能否用中文唤醒词」**：端上 microWakeWord 只有英文预置词，需确认能否改成把音频流给 HA、由已有的 sherpa-onnx 唤醒词服务判，买之前查 → `docs/kiosk-tablet.md` 第十三节、蓝图第 11 节
- **一条与本项目无关但值得记的排查**：算力机半夜全网中断，根因是 Intel AX211 Wi-Fi 驱动内部错误（系统日志 `Netwtw14` 5005/5002）掉线，Clash TUN 模式把它放大成全局断网（mihomo 探测不到出站物理接口，连直连规则和内网 HA 一起判死）。教训：TUN 要关就在 Clash 里关，在 Windows「网络连接」里禁用虚拟网卡会造成「路由指着 TUN、出口被关掉」的死锁

## 2026-11-28 · 中控屏接上 MQTT，人来自动切回仪表板

- **Fully 接 MQTT 打通**：算力机 Mosquitto 建 `fully` 账号，`systemctl --user reload` 发 SIGHUP 重读密码文件（不断现有连接）。关键坑是「重启浏览器」重启不了 MQTT 客户端，得经 `fully_kiosk.set_config` 把 `mqttEnabled` 写 false 再写 true → `docs/kiosk-tablet.md` 第十节
- **人来切回仪表板**：一条 `mode: restart` 的自动化同时做防抖（一次走动连发 3 条 onMotion）和「最后一次移动起算 2 分钟」的倒计时，比拆成两条干净；夜间靠已有的熄屏自动化断掉事件源，不用额外加条件 → `docs/kiosk-tablet.md` 第十一节
- 验证不用真人走动：经 HA 的 `mqtt.publish` 往同一主题发假事件即可；订阅验证走 HA WebSocket 的 `mqtt/subscribe`，只用 `HA_TOKEN`，不碰 `fully` 账号密码

## 2026-11-27 · 客厅中控屏上岗

- **客厅 Redmi 平板做中控屏**：新仪表板 `/zhong-kong-ping`（三列横屏：时钟天气环境 / 三猫+耗材+喂食 / 双猫厕所+摄像头），灯光空调故意不上屏；建仪表板脚本改为**按友好名称运行时解析实体 ID**，脚本可直接入公开仓库，也不怕集成升降级换 ID → `docs/kiosk-tablet.md`
- **WallPanel 相框落地**：HACS 装 4.68.1，配置挂在仪表板顶层只作用于中控屏；图源 HA 媒体库 `wallpanel` 文件夹（上传接口会自动建目录，免 SSH）；屏保状态同步到辅助开关「中控屏屏保」供自动化读写 → `docs/kiosk-tablet.md`
- **相框内容**：12 幅公有领域名画（Wikimedia Commons），完整显示 + 模糊背景，文件名当画签 → `docs/kiosk-tablet.md`
- **Fully 接入 HA + 亮灭屏**：亮屏改用平板前置摄像头移动侦测（不用外部人在传感器）；10 分钟无动静 Fully 自己熄屏；23:30–07:00 由两条自动化关掉移动侦测并熄屏。顺手修了 `ha.sh call` 在 zsh 下的 JSON 拼接 bug（`${4:-{}}` 会多出一个 `}`，此前所有 call 都静默失败）→ `docs/kiosk-tablet.md`
- **防退出与隐藏侧边栏**：Fully Kiosk 模式（PIN + 设为默认桌面）堵住回桌面；WallPanel 隐藏侧边栏只生效一次，熄屏唤醒后复现，改装 kiosk-mode 持续隐藏 → `docs/kiosk-tablet.md`
- **相框画作介绍卡片**：介绍以 HTML 写进图片 EXIF，中文转 HTML 实体绕开 exif-js 的 ASCII 解码；时钟改为固定角落 → `docs/kiosk-tablet.md`
- **相框扩到 99 幅 + 液态玻璃**：芝加哥/克利夫兰两家博物馆的 CC0 开放 API 补齐画作；时钟与介绍合成一张卡、每幅画开头 10 秒弹入弹出；横竖都 cover 铺满、每幅 60 秒；仪表板与屏保改 iOS 液态玻璃风格，card-mod 因 HACS 连不上 GitHub 改走 jsDelivr 国内可达镜像 → `docs/kiosk-tablet.md`
- **中控屏重新规划**：定位为「信息展示 + 提醒」，去掉猫厕所控制与摄像头；按此刻 / 宠物 / 喂食与如厕 / 耗材组织，Petkit 头像、图标颜色、饼图余量代替文字；如厕频率改由猫厕所「使用次数 + 上次使用于」推算（Petkit 单猫日期不可靠）；新增本地待办「留言板」 → `docs/kiosk-tablet.md`
- **集便仓三天未清理提醒**：每天 9 点检查，满 3 天往留言板加待办（去重），清理后自动勾掉 → `docs/kiosk-tablet.md`
- **拓竹 P1S 打印完成关灯**：打印状态从 running/pause 变为 finish 时关闭打印仓 LED（限定来源状态，避免断线重连时误关；灯本来就关着则不动作）。自动化在 HA 里直接建，未入库
- **Fully Kiosk 设置清单**：起始页用固定 IP 不用 `.local`、屏保/熄屏都关掉交给 WallPanel 和 HA、HyperOS 保活三件套 → `docs/kiosk-tablet.md`

## 2026-11-23 · 中控屏闲置相框

- **中控屏闲置当电子相框**：Fully 屏保 vs HA 侧 WallPanel 两条路（推荐后者）；人在传感器联动「仪表板 / 相框 / 关屏」三态；屏保不息屏故不影响语音卫星 → 蓝图第 11 节

## 2026-08-17 · 播放链路修复与语音硬件协同设计

- **WSLg 音频桥的边界查明**：只要麦克风在采集，WSLg 的播放就慢 2.5~4 倍，换播放工具救不了（采集单独走是好的，坏的只有并发）。播放绕到 Windows 原生 `Media.SoundPlayer`（`scripts/snd_windows.sh`）后恢复正常 —— 但**牺牲了流式**，是权宜之计不是终局 → `deploy/README.md` 第十六节
- **TTS 首块延迟 5.54s → 1.28s**：断句取的是缓冲区**最后**一个停顿（`max()` 写反了），第一段被撑成巨块，流式形同虚设。改成取最早可用断点 + 首段 6 字阈值 + 60 字硬切兜底；同时补上「首块延迟 / 每句实时率 / 总耗时 vs 音频总长」三个指标——此前没有任何数字能说明流式到底有没有生效 → `docs/voice-tuning.md` 第三节
- **agent harness 专项调研**（HA 社区 / 学术 / 通用框架与工业界三路并行）：「智能家居 agent harness」整体无成体系先例，但部件齐全——两篇最对口解法论文（TaskGround 场景裁剪让 9B≈GPT-5、DS-IA 确定性级联校验 EM+28pp）、一条否决（<10B 采样投票会投坏难题）、工业界三家收敛到「端侧编排+声明式工具目录+分级算力」与三层架构同构；小米 Miloco 官方用 OpenClaw 当 agent runtime，佐证认知层选型；追加 6 项可落地增量（动态内容放提示词末尾、执行前实体校验、高频路径 sentence trigger 等）→ `docs/related-work.md` 第六节
- **一条排查方法论**：这个环境的音频测量噪声比信号大，单次「命令耗时」把流启动、播放、进程滞留三段混在一起，同一条命令能测出 7 秒和 34 秒。有效的只有录 sink 监听端 + `silencedetect` 定位，以及人耳区分「没声音」和「断成两段」

- **安卓终端三合一方案定案**：Fully Kiosk + voice-satellite-card 单 App 实现屏+嘴+耳；HTTPS 列为前置闸门；旧手机管「有屏的点位」→ 蓝图第 11 节
- **触屏小爱刷机复活线**：LX04 刷机后 Fully media_player 播 URL，「小爱音色锁死云端」的弃用判决撤销,可作曼波音色播报点 → 蓝图第 11 节

- **多卫星/多音箱协同方案定案**：先到先得仲裁的坑与应对、Music Assistant 做播放总线、「卫星管听音箱管说」解耦原则 → 蓝图第 09 节
- **闲置 ESP32-S3 套件立项**：书房桌面卫星 + 播报出口，唤醒词复用服务端；记下 MAX98357 不可接线电平（换 PCM5102A）的硬件坑;曼波玩偶(屏幕当脸、表情=管线状态)列为延伸待办 → 蓝图第 09 节

## 2026-08-16 · 语音层从蓝图变成现实

- **语音栈全链路跑通**：faster-whisper STT（热态 0.30s）+ Ollama Qwen3-8B（对话端到端 1.0–1.2s）+ 曼波音色 Wyoming TTS（真流式，首字 0.30s）→ `deploy/README.md`
- **中文唤醒词「你好曼波」**：openWakeWord + wyoming-satellite 跑通，自训管线（数据生成→训练→导出）贯通验证；**同日推翻**——改用 sherpa-onnx 开放词表 KWS，33 MB 模型顶掉 16.5 GB 训练数据，换唤醒词只改一行文本（内部是带调拼音不是汉字），Wyoming 封装没现成的自己写 → `deploy/README.md` 第十五节
- **唤醒词评测集**：168 正样本 / 616 对抗样本扫 threshold × score，两个旋钮的行为都反直觉——threshold 六个取值召回率一个数没变，score 调高反而伤召回；平台区落在 score 1~2 / threshold 0.25，普通话召回 100%、误唤醒 0.17%（粤语 0%，暂不覆盖）→ `scripts/eval_kws.py`
- **暴露面治理**：435 → 83 实体（prompt ~14.2K → ~2.3K token），沉淀官方规则之外的 8 条判定规则；`expose_new` 关闭；switch_as_x 转 24 个继电器为 light/fan → `docs/exposure-policy.md`
- **提示词收敛**：v4 → v16 迭代 + 20 条评测集（走真实 `assist_pipeline/run`），稳定通过 18 条 → `docs/voice-tuning.md`
- **蓝图两处修正**：查明 `prefer_local_intents=True` 就是反射层，自建分层路由一步作废；新增第 14 节认知层框架设计
- **两个否决记录**：TTS 层硬分页（截断策略必须由知道意图的层来定）；全惰性检索 MCP Assist 类方案（多跳工具链是小模型最短板）
- **容量结论**：8B 实体甜点区 80–150、上限 ~250；4B 甜点区 40–80 → `docs/exposure-policy.md`
- **抽象指令四类分诊**：目标态/身体感受/集合运算/条件时序各有出路，在线 LLM 只留感受类；反思层是目标态指令的离线「编译器」→ 蓝图第 04 节
- **全面文献调研**（官方/社区/学术 70+ 来源）：实测结论无一被推翻；三处警告回填蓝图 14 节（打扰预算砍半、负向清单记上下文、「疑似规律」措辞）；识别 5 个原创点与 6 项可落地增量 → `docs/related-work.md`

## 2026-08-15 · 仓库初始化

- 架构蓝图（13 节）、探索问答归档、仪表板脚本入库（公开脱敏版）

## 入库前

- 实体噪音治理：隐藏 1519 个噪音实体
- 单屏 iOS 风仪表板「贪玩兰粤」（WebSocket API 免重启创建）
- HA 官方 MCP Server 接入
