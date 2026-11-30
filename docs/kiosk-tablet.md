# 客厅中控屏（Redmi 平板 + Fully Kiosk + WallPanel）

蓝图第 11 节是方案层，这里是本宅落地实录：仪表板怎么建、Fully 怎么设、HA 怎么接、三态屏幕怎么联动。

## 一、定位与内容

- **位置**：客厅/餐厅，横屏
- **只做信息展示和提醒**，交互只有两处：留言板（点一下勾掉）和曼波形象卡（轻触开 Assist）。灯光、空调、猫厕所控制都不上屏——这些交给语音、自动化和手机
- **多用图、少用字**：猫用 Petkit 头像，状态用图标颜色（绿/橙/红），耗材余量用饼图图标
- **闲置当相框**：HA 侧 WallPanel，见第三节

仪表板 `/zhong-kong-ping`（侧边栏「中控屏」），sections 视图 `max_columns: 3`，按「此刻 → 宠物 → 耗材」分三列，一屏放下：

| 列 | 区块 | 内容 |
|---|---|---|
| 1 | 此刻 | **曼波形象卡**（橘猫脸随语音管线状态换表情，轻触开 Assist，见第十二节）；iOS 锁屏式大时钟；iOS 天气小组件式的今日天气（日夜两套天空渐变）；**留言板**（本地待办，点一下勾掉，隐藏已完成和新建框） |
| 2 | 宠物 | 三只猫：Petkit 头像 + 体重 + 今日如厕次数 + 上次如厕；鹦鹉：鸟笼温湿度 |
| 2 | 喂食与如厕 | 两台喂食器粮桶（碗里余粮）、饮水机今日出水、今日如厕总数、两台猫砂余量、两台集便仓上次清理（满了变红；点一下记录「刚清理过」） |
| 3 | 耗材 | 全屋耗材一张表，饼图图标表示余量，**按余量升序（最缺的在最上）**；低于 20% 的设备电池自动并入；离线设备合成一行「离线 N 项」 |

### 数据从哪来

- **猫头像**：Petkit 每只猫的「上次使用日期」等实体自带 `entity_picture`（Petkit 云端 CDN 地址），mushroom 模板卡的 `picture` 直接引用，脚本里不存 URL
- **体重**：优先「上次称重」，取不到时退回 Petkit 档案里的「重量」（number 实体）
- **如厕频率**：Petkit 给每只猫的「上次使用日期」经常是 Unknown，不可靠。改用每台猫厕所的两个可靠传感器——「使用次数」（当日累计）和「上次使用于」（哪只猫）：次数 +1 时读「上次使用于」，给那只猫的计数器 +1、记下时间；每天 0 点清零。辅助元素与自动化由 `scripts/create_kiosk_helpers.py` 幂等创建
- **集便仓上次清理**：集便仓「在位」off→on（取出再放回）或「已满」解除时自动记录；识别不准时在屏上点一下手动记
- **集便仓三天未清理 → 留言板待办**：每天 9:00 检查（不在夜里往留言板塞东西），距上次清理满 3 天就加一条「检查 xxx 集便仓（已 N 天没清理）」；留言板里已有该台未完成的同类待办则不重复加。集便仓一被清理（自动识别或屏上点记录），同一条自动化顺手把对应待办勾掉。「暂无记录」（默认 00:00）从建辅助元素那天起算
  - 实测：把清理时间改成 4 天前、连触发两次检查 → 只加了一条；用 WS `execute_script` 带 `trigger: {id: MAX}` 变量重放清理动作 → 待办变为已完成
- `input_datetime` 新建时默认是当天 00:00:00，展示模板把这个值当「暂无记录」

### 耗材表的做法

- HA 的 Markdown 卡片会**剥掉 `style` 和 `class` 属性**（实测），做不了彩色进度条；但 `<ha-icon>` 保留
- 于是：余量映射到 `mdi:circle-slice-1…8`（饼图从一小块到满圆），0 用 `mdi:circle-outline`；再用 card-mod 按图标名上色：`ha-icon[icon$='slice-1']` 红、`slice-3/4` 橙、其余绿
- 每行副标题「房间 · 设备」：模板里实时取 `area_name(e)` 和 `device_attr(device_id(e), 'name_by_user' or 'name')`，不手工维护。设备名太长时，「米家/小米」开头的只取第一段并去前缀（「米家空调 自然风Pro 1.5匹…」→「空调」），其余保留全名（否则「全自动猫厕所 MAX PRO 2」会被截成分不清的「全自动猫厕所」）。Markdown 卡片保留 `<br>` 和 `<small>` 标签
- 天数类（除臭小方、干燥剂）按 30 天算满；洗衣机洗涤剂是「余量正常/余量低」枚举，映射成满/低
- **前端渲染 Markdown 模板是 strict 模式**：用 `/api/template` 测能过，上屏却空白。两个坑——字典字段要齐（缺 `bat` 键报 UndefinedError）；`selectattr('attributes.device_class', …)` 遇到没有该属性的实体会抛错，要先 `selectattr('attributes.device_class','defined')`。排查看 HA 系统日志里 `homeassistant.helpers.event` 的 `Error while processing template`

## 二、建仪表板：`scripts/create_kiosk_dashboard.py`

延续第 02 节「WebSocket 建仪表板、免 SSH 免重启」的做法，多了一个改进：**脚本里不写任何实体 ID**。

- 运行时拉 `get_states`，按友好名称（去掉 `*` 和多余空格后整串比对）解析出真实 ID，再拼 Lovelace 配置；解析不到或撞名直接报错退出，不会静默生成坏卡片
- 好处一：脚本能原样进公开仓库，不用另做假名化
- 好处二：**集成升降级导致的 ID 漂移免疫**。Petkit 从 1.29.0 回退到 1.27.0 后，雕猫的称重实体从 `diao_mao_*` 变成了 `ke_ting_diao_mao_*`，旧仪表板里写死 ID 的卡片就此显示「实体不可用」；按名字解析的这份不受影响
- 幂等：仪表板、屏保辅助开关已存在就跳过创建，只覆盖配置。改布局 = 改脚本再跑一遍；`--dry-run` 只打印配置

几个取舍：

- **室外温度取天气实体**，不取空调的「室外环境温度」——空调关机时那个值停在上次开机，实测比天气高 17°C
- 按钮卡用 `perform-action: button.press` + `confirmation`，平板挂在公共区域，防路过误触铲屎
- 模板卡对 `unknown/unavailable` 一律显示 `—`，不把英文状态值露给家人

## 三、WallPanel 相框

- HACS 前端插件 `j-a-n/lovelace-wallpanel`（本宅 4.68.1），装上后 HACS 自动注册 Lovelace 资源
- 配置写在**仪表板配置顶层的 `wallpanel:` 键**里，只对这块仪表板生效，别的仪表板不受影响
- 关键项：`idle_time: 120`（无操作 2 分钟进相框）、`display_time: 20`、`hide_toolbar/hide_sidebar: true`（只在加载时生效一次，不够用，见下文 kiosk-mode）、`fullscreen: false`（全屏交给 Fully）、屏保上叠一张时钟 + 气温卡并让它慢速漂移
- **图源**：`media-source://media_source/local/wallpanel`，即 HA「媒体 → My media → wallpanel」文件夹。往里传照片即上墙，随机顺序
- **当前 99 幅**，全部公有领域 / CC0，清单在 `scripts/wallpanel_paintings_data.py`（来源、画名、作者、年代、收藏、中文介绍），流程脚本 `scripts/wallpanel_paintings.py`：下载 → 长边 2000px → 写介绍 → 删同名旧图 → 上传
  - 图源三家：Wikimedia Commons（31 幅名作）、**芝加哥艺术博物馆**（AIC，36 幅）、**克利夫兰艺术博物馆**（CMA，32 幅）。两家博物馆都是 CC0 开放数据、有正式 API、不限流，数据里只记藏品 ID，图片地址运行时现查
  - Commons 对短时间重复请求回 429：脚本只为缓存里缺的图查 API、遇 429 退避重试；先下完再落盘，中途失败不留空文件
  - 大都会博物馆的开放 API 现已下线（返回 410），没用上
- **画作介绍写进 EXIF**：WallPanel 的 `image_info_template` 能引用 EXIF 标签，且按 innerHTML 渲染。介绍写成一段 HTML 存进 `ImageDescription`。坑：WallPanel 内置的 exif-js 逐字节按 ASCII 读，UTF-8 中文直接乱码——解法是非 ASCII 全转 `&#xxxx;` 实体（Python `encode("ascii", "xmlcharrefreplace")`），浏览器渲染时还原
- **时钟 + 介绍合成一张卡，只在每幅画开头约 10 秒出现**（从下方弹入、停留、落下退场）：
  - WallPanel 自带的信息框（时钟卡）隐藏，卡片整体由 `image_info_template` 渲染：`<style>` 里的 `@keyframes` + `${ImageDescription}`
  - WallPanel 每换一幅画都会重写这段 innerHTML，节点重建 → 动画自然重新开始。动画总长 60s 对齐 `display_time`，按百分比折算弹入/停留/退场
  - 模板里拿不到当前时间：用 innerHTML 中会执行的 `<img onerror>` 取一次时间填进卡片。卡片只露 10 秒，取一次足够。改 `display_time` 时要同步改动画时长
- **铺满**：横竖都用 `cover`（`image_fit_landscape/portrait`），不留边；代价是竖幅、方形画会被裁掉上下一截
- **每幅停 60 秒**（`display_time: 60`）
- **防烧屏**：画面一直在换不怕烧屏，怕的是固定不动的叠加层。现在卡片每分钟只露 10 秒，OLED 也无妨
- **调试技巧**：WallPanel 任何配置项都能用 `?wp_<键>=<值>` 临时覆盖，例如 `?wp_idle_time=5` 五秒进屏保，不用改配置
- **建文件夹不用 SSH**：`/api/media_source/local_source/upload` 上传到不存在的目录时会自动建目录（实测），之后用 WS `media_source/local_source/remove` 删掉占位文件即可
- `screensaver_entity: input_boolean.zhong_kong_ping_ping_bao`（辅助开关「中控屏屏保」）：屏保运行时为 on。自动化把它置 on 能强制进相框，置 off 能唤回仪表板
- **隐藏侧边栏不能只靠 WallPanel**：它的 `hide_sidebar` 只在页面加载时执行一次，熄屏唤醒/退出屏保后 HA 会把侧边栏重新画出来（平板上实测复现）。改由 HACS 前端插件 **kiosk-mode**（NemesisRE）负责，仪表板顶层加 `kiosk_mode: {hide_sidebar: true, hide_header: true}`，它持续监听页面，实测重载、熄屏再亮屏后侧边栏都不再出现。电脑上编辑本仪表板时网址加 `?disable_km`
- 桌面端编辑这块仪表板时，地址后加 `?wp_enabled=false&disable_km` 临时关掉 WallPanel 和 kiosk-mode（工具栏和侧边栏才会出来）

## 四、Fully Kiosk 设置清单

在平板上从右边缘向左滑（或连点左上角）进 Fully 设置。带 ★ 的是 PLUS 功能。

**起始页**

- Web Content Settings → Start URL：`http://<HA 固定 IP>/zhong-kong-ping/home`
  - 用固定 IP 不用 `homeassistant.local`：安卓 WebView 对 mDNS 的 `.local` 解析不稳，偶发打不开就是白屏。固定 IP 见路由器 DHCP 保留，不入库
- Web Browsing Settings：打开 Autoplay Videos（摄像头流要用）
  - 注意：Fully 集成的「截屏」实体截不到视频层，摄像头卡片在截图里是空白，但平板上实际有画面。远程排查时别被截图骗了
- 首次打开会进 HA 登录页：本宅在「设置 → 人员 → 添加人员」建了专用账号「中控屏」（允许登录、仅限本地网络、**非管理员**），平板上用它登录并勾「保持登录状态」。非管理员看不到设置，客厅里谁点都改不了配置

**外观与锁定**

- Toolbars & Appearance：关地址栏、关操作栏；Hide Status Bar / Hide Navigation Bar 打开
- Device Management → Screen Orientation：Landscape
- ★ Kiosk Mode：**不开它平板随时能上滑回桌面**。三步缺一不可：
  1. 设 Kiosk Mode PIN（退出密码，人在平板上设）并打开 Enable Protected Kiosk Mode
  2. 系统弹「选择默认桌面」时选 Fully 并点「始终」——Home 键/上滑回到的「桌面」就是 Fully 本身，这一步是真正堵住退出的地方，只能在平板上点
  3. Disable Status Bar（防下拉通知栏进系统设置）、Disable Other Apps：这两项能经 HA 的 `fully_kiosk.set_config` 远程写
- 生效后 HA 里「资讯站模式」= on，「自助终端锁」开关可远程锁/解锁；实测远程按「发送到后台」后前台应用仍是 Fully
- 退出：左上角连点几下输 PIN
- **远程进系统设置**（Fully 当桌面后人在平板上出不去）：HA 里先关「自助终端锁」，再调 `fully_kiosk.start_application`（`application: com.android.settings`）；改完按「带到前台」「加载起始 URL」并重新打开锁
- **底部上滑出现系统导航栏**：安卓限制，普通应用只能沉浸式隐藏，上滑仍会临时冒出来。三档：
  1. Fully 沉浸：`showNavigationBar=false`、`showStatusBar=false`（可经 `set_config` 远程写，写完按「重启浏览器」）——平时不显示，上滑短暂出现；因已设为默认桌面，点了也只回到 Fully
  2. ~~HyperOS 全面屏手势 + 防误触~~：**走不通**。HyperOS 提示「非系统桌面不支持全面屏手势」——手势导航要求系统桌面是默认桌面，和「Fully 设为默认桌面」（防退出的关键）互斥。本宅取舍：保留 Fully 当桌面 + 三键导航 + 沉浸隐藏，接受偶尔误点「最近任务」（锁屏一次即恢复）
  3. Device Owner 锁定任务模式：彻底禁用，但要删光设备上的小米/Google 账号再用 ADB `dpm set-device-owner`，撤销基本靠恢复出厂。家用不推荐
- **误点「最近任务」卡在空白蒙层**（「近期没有任何内容」）：HyperOS 的最近任务界面由系统桌面提供，Fully 成了默认桌面又屏蔽了其他应用，列表为空且关不掉。实测「带到前台」「重启浏览器」都无效（HA 里前台应用一直显示 Fully，蒙层是盖在上面的系统界面）；**经 HA 熄屏再亮屏（锁屏一次）即恢复**。（换全面屏手势能去掉这个键，但与 Fully 当桌面互斥，见上）

**屏幕与电源**

- Device Management → Keep Screen On：开（亮灭交给 HA 自动化，不让系统超时熄屏）
- Screensaver Timer：**0（关）**——相框由 WallPanel 做，两个屏保同时开会互相打架
- Screen Off Timer：0（关）——同上，由 HA 控制
- Launch on Boot：开；停电重启后自己回到中控屏
- **HA 里的「重启设备」按钮在这台平板上不可用**（返回 500）：安卓不允许普通应用重启整机，Fully 需要 root 或 Device Owner 才能做。要重启只能人在平板上长按电源键
- 如果 HA 远程关屏没反应：给 Fully 开「设备管理器」权限（Fully 在需要时会弹窗申请），这是安卓上程序化息屏的前提（未实测，接入后验证）

**移动检测**

- ★ Motion Detection：开 Visual Motion Detection（前置摄像头）+ Turn Screen On on Motion。本宅亮屏就靠它，见第六节

**HyperOS / MIUI 专属**

- 应用信息 → 省电策略：无限制；自启动：允许；最近任务里给 Fully 上锁。否则系统会在后台杀掉 Fully，屏幕停在桌面

**远程管理（接 HA 用）**

- ★ Remote Administration：Enable Remote Admin；Remote Admin Password 自设；Remote Admin from Local Network 开
- 端口默认 2323

## 五、接入 HA 的 Fully Kiosk Browser 集成

设置 → 设备与服务 → 添加集成 → Fully Kiosk Browser：主机填平板 IP，端口 2323，密码填上一步的 Remote Admin 密码（由人在 HA 界面里填），不勾 SSL。

接入后平板成为一个设备，常用实体：屏幕开关（`switch` / `light` 形式的屏幕与亮度）、屏保开关、电量、充电状态、前台应用、`media_player`（可播 URL，第 11 节「嘴」的那条路）、加载起始页等按钮。

## 六、三态联动（平板摄像头，不用外部传感器）

**决定：亮屏靠平板自己的前置摄像头，不用客厅的人在传感器。** 屏幕跟前有没有人，平板自己看最准；外部传感器管的是整个房间，人在沙发另一头也会把屏点亮。移动侦测在 Fully 本地跑，画面不出平板。

| 状态 | 判定 | 谁来做 |
|---|---|---|
| 有人在跟前操作 | 触摸 | 中控仪表板 |
| 有人经过、没碰平板 | 摄像头侦测到移动 → 亮屏；2 分钟无触摸 | Fully 亮屏，WallPanel 进相框 |
| 没人 | 10 分钟既无触摸也无移动 | Fully「屏幕关闭计时器」= 600 秒熄屏 |
| 深夜 | 23:30–07:00 | HA 自动化：关移动侦测并熄屏，07:00 恢复移动侦测 |

**实测（REDMI Pad 2 SE）**：经 HA 关屏后，人在平板前走动约 4 秒内亮屏——熄屏状态下前置摄像头仍在工作，不需要「调暗代替熄屏」的退路。不少安卓机熄屏即停摄像头，换机型要重测。

深夜那一档必须关掉移动侦测，否则夜里起来喝水路过也会被点亮。

**怎么设的**——全部经 HA 的 Fully 集成完成，没在平板上手动点：

- `switch.<平板>_motion_detection` 打开（「运动侦测」开关）
- `fully_kiosk.set_config`：`screenOnOnMotion=true`、`stopScreensaverOnMotion=true`、`keepScreenOn=true`、`launchOnBoot=true`、`startURL=http://<HA IP>/zhong-kong-ping/home`
- `number.<平板>_screen_off_timer` = 600
- 两条自动化「中控屏 夜间熄屏」「中控屏 早上恢复」

注意：

- `set_config` 只写不读，调完返回 `[]` 就算成功。集成的「运动侦测」开关反映的是 `motionDetection` 键，用开关打开比 `set_config` 可靠（实测 `set_config` 写完开关仍显示 off，改用 `switch.turn_on` 才变 on）
- 起始页改成 IP 后，平板上要**重新登录一次 HA**：登录态按来源地址区分，`homeassistant.local` 和 IP 是两个来源
- Fully 移动侦测是 PLUS 功能，未授权能用但带水印

## 七、已知问题

- Petkit 回退到 1.27.0 后，三猫的「上次使用日期」都是 Unknown，哦多茄和雕猫的称重/时长不可用，所以猫卡片目前大多显示 `—`。这是集成侧的问题，仪表板不用改，集成修好后会自动显示数据
- 主仪表板「贪玩兰粤」里写死的雕猫实体 ID 已经漂移，需要单独修

## 八、iOS 液态玻璃风格

- **原理**：半透明底 + `backdrop-filter: blur() saturate()` + 细白描边 + 顶部内高光。玻璃要有彩色背景透上来才看得出，所以仪表板背景换成几团柔和色斑叠出的渐变（view 的 `background` 字符串按 CSS background 处理，无需图片）
- **屏保卡片**：样式直接写在 WallPanel 的 `style` 和卡片模板里，不依赖插件
- **仪表板卡片**：HA 原生卡片不支持 `backdrop-filter`，需要 HACS 插件 **card-mod**，脚本给每张卡挂 `card_mod.style`（标题和纯文字卡除外）
- **card-mod 装不上的坑**：HACS 下载 card-mod 走 `raw.githubusercontent.com`，HA 主机连接被重置（国内网络），连试多次失败。WallPanel、kiosk-mode 走的是 GitHub Release 附件，不受影响
  - 绕法：Lovelace 资源直接登记 jsDelivr 镜像 `https://gcore.jsdelivr.net/gh/thomasloven/lovelace-card-mod@v4.2.1/card-mod.js`（锁版本）
  - **`cdn.jsdelivr.net` 国内直连不通**，`gcore` / `fastly` / `testingcf` / `quantil` 子域可用。判断平板能否访问：在同一局域网的电脑上 `curl --noproxy '*'` 测——电脑若开着代理，浏览器里能打开不代表平板能打开
  - 代价：平板每次冷启动要从公网 CDN 拉这个文件；CDN 不可达时卡片退回普通白卡，功能不受影响。网络条件允许时改回 HACS 安装
  - 「只显示今天」的天气：`show_forecast: false` 会连今日最高/最低一起关掉，所以保留预报、用 CSS 隐藏 `.forecast` 行
  - 首次加载偶有时序问题（卡片先于 card-mod 渲染，样式没套上，有时只有部分卡片没套上），重载一次即可。根治要把 card-mod 作为 `frontend: extra_module_url` 加载（需改 configuration.yaml），目前没有文件访问，暂不做
  - Fully 的「截屏」在玻璃页面上会把标题和纯文字画得极小、像被压扁，**实际屏幕正常**（和截不到视频层一样，是截图本身的问题）。远程排查样式别只信截图

## 九、未完成 / 续接

按依赖顺序：

1. ~~**Fully 接 MQTT**~~ **已完成**，见第十节。
2. ~~**人来切到中控屏**~~ **已完成**，见第十一节。
3. **打扰闸门 `script.jarvis_speak`（精简版）**：蓝图 14.1 设计了，HA 里尚未实现。约定是所有主动播报必须经它。精简版先做：夜间静默、同 topic 每日上限、每日总量预算；出口暂只有平板（`tts.manbo` → Fully 的 media_player）。做的时候顺手把「曼波状态」置「说话」、播完置回「自动」，形象卡（第十二节）就会跟着动
4. **路过时语音提醒倒集便仓**：依赖 1 和 3。条件取留言板里是否有未完成的「检查 xxx 集便仓」待办（三天提醒已在跑），经闸门播报
5. **card-mod 改为 `extra_module_url` 加载**：根治首次加载时序问题，需要能改 `configuration.yaml`。**前提已具备**——`core_ssh` 加载项已装且在运行（第十三节）
6. **集便仓清理自动识别待验证**：两台目前都是「暂无记录」。若 3 天后照常倒了集便仓却收到提醒，说明「在位 off→on / 已满 on→off」这两个信号在本机型上不可靠，需要换判据
7. ~~**HTTPS 收尾**~~ **已搁置**：客厅的耳朵改用 Voice PE，不经浏览器，证书的前提不成立。NPM 停了但保留，见第十三节。**接替它的待办是「查实 Voice PE 能不能用中文唤醒词『你好曼波』」**——端上 microWakeWord 只有英文预置词，得确认能否改成把音频流给 HA、由已有的 sherpa-onnx 唤醒词服务来判，买之前查
8. 与本屏无关但顺手发现的：Petkit 回退 1.27.0 后部分单猫实体 Unknown / unavailable；主仪表板「贪玩兰粤」里写死的雕猫实体 ID 已漂移（`diao_mao_*` → `ke_ting_diao_mao_*`），需单独修

脚本都幂等，改完重跑即可：`scripts/create_kiosk_dashboard.py`（仪表板）、`scripts/create_kiosk_helpers.py`（计数器 / 时间 / 留言板 / 自动化）、`scripts/wallpanel_paintings.py`（相框画作）。三者都按友好名称在运行时解析实体，不含真实 ID；运行需要项目根 `.env`（`HA_URL` / `HA_TOKEN`），访问内网 HA 时绕过代理。

## 十、Fully 接 MQTT（已通）

平板以 `fully-redmi-pad` / 用户 `fully` 连上算力机 Mosquitto，`fully/#` 上能收到 `deviceInfo`、`onMotion`、`onBatteryLevelChanged`。

### 做法

1. 算力机建账号：`mosquitto_passwd ~/apps/mosquitto/config/passwd fully`（**不带 `-c`**，带了会清空重建，`ha` 与 `hassagent` 一起没）
2. 让 broker 加载新密码：`systemctl --user reload mosquitto-jarvis`。unit 里有 `ExecReload=/bin/kill -HUP $MAINPID`，SIGHUP 重读 password_file，**现有连接不断**，比 restart 干净
3. 平板 Fully → MQTT Integration → MQTT Broker Password 填同一个密码（凭据由人填）
4. 强制 MQTT 客户端重新初始化（见下）

### 两个坑

**「重启浏览器」重启不了 MQTT 客户端。** 按 `button.<平板>_restart_browser` 后等 20s，broker 日志上平板连尝试都没有——它只重启 WebView。有效做法是经 `fully_kiosk.set_config` 把 `mqttEnabled` 先写 `false` 再写 `true`：

```
fully_kiosk.set_config  device_id=<平板>  key=mqttEnabled    value=false
fully_kiosk.set_config  device_id=<平板>  key=mqttEnabled    value=true
```

`set_config` 一次只收一对 key/value，`device_id` 必填（REST 取不到 device registry，用模板 API：`{{ device_id("switch.<平板>_screen") }}`）。顺带可重写 `mqttBrokerUrl` / `mqttBrokerUsername` / `mqttClientId` / `mqttEventsEnabled` 保证一致。

**`trigger_motion_activity` 按钮不产生 onMotion。** 它只重置空闲计时器。`onMotion` 必须真人在前置摄像头前晃，实测走动一次连发 3 条（每秒 1 条）。

### 验证办法（不碰 fully 账号密码）

HA 自己连着 broker，经 HA WebSocket 的 `mqtt/subscribe` 订阅 `fully/#` 即可，只用 `HA_TOKEN`：

```python
await ws.send(json.dumps({"id": 1, "type": "mqtt/subscribe", "topic": "fully/#"}))
```

注意 Python 的 `no_proxy` 不认 CIDR 也不认 `192.168.*` 通配，脚本里要显式 `unset http_proxy https_proxy ...`，否则内网 HA 的 WebSocket 会被代理吞掉。

### 事实

- 平板 deviceId：`666518bb-42424ec9`；主题形如 `fully/event/onMotion/<deviceId>`
- `deviceInfo` 约每 30~60s 广播一次，**payload 里带 GPS 经纬度**。broker 在内网且要账号，但心里有数
- 平板 IP 会漂（曾是另一个地址，现为另一个）。broker 地址写的是算力机 IP，算力机和平板都建议在路由器上做 DHCP 保留，否则换址后 MQTT 静默断开，而 Fully 失败后不会自动重连

## 十一、人来切回仪表板（已通）

人走到平板前 → 退出相框回仪表板；静止两分钟 → 回相框。由 `scripts/create_kiosk_helpers.py` 建的自动化「中控屏 人来切回仪表板」实现。

### 为什么是一条自动化而不是两条

直觉会写成「人来关屏保」+「无操作 2 分钟开屏保」两条，但后者没有干净的触发源——「无操作」不是一个事件。一条 `mode: restart` 的自动化同时解决两件事：

```
triggers: mqtt  fully/event/onMotion/+
mode:     restart
actions:  input_boolean.turn_off 中控屏屏保
          delay 2 分钟
          input_boolean.turn_on  中控屏屏保
```

- **防抖**：一次走动 Fully 连发 3 条 onMotion（实测每秒 1 条），`restart` 让后两条只是重启流程，不会叠加
- **倒计时推回起点**：人还在动就一直 restart，`delay` 永远走不完；最后一次移动起算 2 分钟才回相框

### 两个不用管的地方

- **夜间不用加条件**：23:30 的「中控屏 夜间熄屏」会关掉 `switch.<平板>_motion_detection`，事件源断了，自动化自然不会触发；07:00「早上恢复」再打开
- **亮屏不用管**：那是 Fully 自己的 Turn Screen On on Motion 在做，这条自动化只管屏保（相框）这一层

### 实体 ID 不入库

MQTT 主题末段是 Fully 的 deviceId，用 `+` 通配避开；屏保实体按友好名称「中控屏屏保」在运行时解析，与脚本其余部分一致。

### 验证办法

不用真人走动也能测——经 HA 发一条假事件到同一主题：

```bash
./ha.sh call mqtt publish '{"topic":"fully/event/onMotion/testprobe","payload":"{}"}'
```

实测：屏保 `on` → 发假事件 → 4 秒内变 `off` → 静置 → 2 分钟后自回 `on`。

## 十二、曼波形象卡（已上屏）

中控屏第一列顶上是一张橘猫脸，随语音管线状态换表情。蓝图第 11 节「曼波玩偶的表情按管线状态机驱动」落到屏上就是这张卡。

形象定在**橘猫**而不是机器人：曼波音色本身是哈基米那只橘猫的梗，管家长成机器人会和声音对不上。

### 五个状态

| 状态 | 长相 | 底色 |
|---|---|---|
| 待命 | 慢呼吸，每 5 秒眨一次眼 | 蓝 |
| 聆听 | 耳朵支棱起来抖动、眼睛睁大，两圈向外推的声波 | 绿 |
| 思考 | 歪头，右上角三个点依次亮 | 橙 |
| 说话 | 张嘴开合 + 点头，声波更急 | 紫 |
| 离线 | 灰掉、闭眼、不动 | 灰 |

### 为什么画成 SVG data URI

试过三条路，只有第三条干净：

- **Markdown 卡**：会剥掉 `style` 和 `class`（第一节已记），动画无从写起
- **mdi 图标 + card-mod 往 shadow DOM 里塞 `@keyframes`**：mdi 没有成套的猫表情，且要跟 mushroom 的内部结构（`mushroom-shape-icon` 里的 `.shape`）较劲，换版本就碎
- **整张脸画成 SVG，以 `data:image/svg+xml,...` 进 mushroom 模板卡的 `picture`** ← 采用

关键事实：**`<img>` 里的 SVG 跑不了脚本，但内部 `<style>` 的 CSS 动画照跑**。所以耳朵会抖、眼睛会眨、嘴会开合，而整张图只是一个 `picture` 字符串，不依赖任何卡片内部结构。五张脸由 `cat_svg()` 按状态参数化生成，各约 3 KB。

两处尺寸约束：`picture` 是**圆形裁切**，胡须和思考的三个点都必须画在底圆之内，否则被切掉（第一版就被切了）。

### 状态从哪来

一条模板，优先级从高到低：

1. **`input_select` 「曼波状态」**（`create_kiosk_helpers.py` 建）：选「自动」以外的值即强制覆盖
2. `assist_satellite` 书房卫星：`listening` / `processing` / `responding`
3. 平板 `media_player` 在 `playing` → 说话
4. 卫星 `unknown`/`unavailable` → 离线，其余 → 待命

**「曼波状态」这个覆盖口不是调试残留，有两个正经用途**：一是麦克风坏着、管线进不去声音时，长按卡片就能切状态在屏上验收长相（本次就是这么验的）；二是给未完成清单第 3 项的打扰闸门 `script.jarvis_speak` 留写入口——闸门播报前置「说话」、播完置回「自动」，形象卡不必知道闸门的存在。

### 另外两件事

- **轻触卡片开 Assist 对话框**（`tap_action: assist`，`pipeline_id: preferred`，不写死管线 ID）。`ASSIST_START_LISTENING` 目前是 `False`：HA 还走 http:80，浏览器不给麦克风，直接起麦只会报错。套上 HTTPS 并确认平板能录音后改 `True`，按一下就能说话
- **三个状态源列进 `OPTIONAL`**：解析不到不报错，形象卡退化成「离线」，其余卡片照常。卫星跑在会关机的算力机上、平板也可能被摘掉，不值得为此拦住整块屏

### 验证办法

不用麦克风，也不用真人：

```bash
./ha.sh call input_select select_option '{"entity_id":"<曼波状态>","option":"聆听"}'
```

或直接拿 `/api/template` 跑卡片里的模板，看 `picture` / `secondary` 输出是不是该状态那一套。

**注意 Fully 的「截屏」实体截不到这张卡的实际样子**——相框运行时截到的是 WallPanel 那一层画作；和「截不到视频层」「玻璃页面被画得极小」一样，是截图本身的问题，远程排查别只信它。

## 十三、给 HA 套 HTTPS（已搁置：改走 Voice PE）

> **结论先行**：NPM 装好了、端口让好了，但**证书没签，这摊暂停**。因为客厅的「耳朵」决定用专用语音卫星 Voice PE，而 Voice PE 不经浏览器，整件事的前提就不成立了。推导见本节末「为什么又不做了」。加载项已 `stop` 并设为 `boot: manual`，保留不卸——留着退路，重装一次要再拉 70 分钟镜像。


**为什么要做**：浏览器的 `getUserMedia` 只对**安全上下文**开放麦克风，本宅 HA 走 `http://<内网 IP>`（80 口），所以平板 WebView 里 Assist 的麦克风按钮按不出东西。这是 Chromium 的硬规则，和 Fully 的权限设置无关。蓝图第 11 节早把 HTTPS 列为「屏+嘴+耳」三合一的前置闸门，这一节是落地实录。

**先说清楚这一步换不来什么**：HTTPS 只让平板能**按键说话**，带不来「你好曼波」常时唤醒。HA 网页版 Assist 只有按键说话，没有官方的浏览器唤醒词方案。常时唤醒仍要靠算力机上的 wyoming-satellite，或另立一台 Voice PE；蓝图的终局本来就是「平板当脸和手，旁边立 Voice PE 当耳朵和嘴」。浏览器内跑唤醒词的 voice-satellite-card 是另一条待验证的路（见蓝图第 11 节），它同样以 HTTPS 为前提。

### 已完成

- **Nginx Proxy Manager 加载项 4.1.1（内含 NPM 2.16.0）装好并启动**。它属社区仓库 `hassio-addons`，走 ghcr.io，不受本机拉不到 Docker Hub 的影响——附录里那条限制只卡官方加载项。官方的 `core_nginx_proxy` / `core_duckdns` 在商店里看得见但装不了
  - 镜像拉得极慢（约 70 分钟走完），进度经 Supervisor 的 `/jobs/info` 看，别当成卡死。期间再调一次 install 会返回空的 `unknown_error`，那只是撞上了正在跑的任务，不是失败
- **端口：80 留给 HA，NPM 只收 443 和管理口 81**。HA 核心的 `server_port` 就是 80（`/core/info` 可查），NPM 默认要 80/443/81，直接启会端口冲突。做法是把 80 的主机映射置空（`network` 里给 `"80/tcp": null`，经 `supervisor_ws.py post /addons/<slug>/options` 写）
- **这就决定了证书只能走 DNS-01**：HTTP-01 挑战要求 80 口能被 Let's Encrypt 访问到，而 80 是 HA 的。好在 DNS-01 本来就是更优解——内网服务根本不该把 80 暴露到公网
- 验证：`:81` 返回 200（nginx）；`:443` 的 TLS 握手报 `TLSV1_UNRECOGNIZED_NAME`，这正是「在监听、但还没有 proxy host 匹配这个 SNI」的正常表现；HA 的 `:80` 不受影响

### 证书路线：真域名 + DNS-01（已定）

两条路取舍过：

| | 真域名 + DNS-01 | 自签 + 平板装根证书 |
|---|---|---|
| 平板操作 | **零**，自动信任 | 人工导入根证书 |
| 续期 | NPM 自动 | 到期手动重来 |
| 前提 | 有域名 + DNS 服务商 API | 无 |
| 风险 | 无 | **安卓 7+ 的 WebView 默认只信系统 CA**；用户装的 CA 未必被 Fully 的 WebView 采信，届时只能退而依赖 Fully 的 "Ignore SSL Errors"，而带证书错误的页面能否稳定拿到麦克风权限不确定 |

选了前者。域名挂在阿里云 / DNSPod。

### 为什么又不做了

签证书之前停下来问了一句「改用专用语音卫星的话这证书还有必要吗」，答案是**没有**，而且理由很干净：

**证书只为「浏览器当麦克风」这一件事服务。** 语音卫星走的是另一套通道——Voice PE / ESP32 用 ESPHome 原生 API（6053 口，自带 Noise 加密），算力机上的 wyoming-satellite 用 Wyoming 协议（纯 TCP），两者都不经浏览器，不受 `getUserMedia` 的安全上下文规则约束。

所以 HTTPS 的全部价值只剩一条：**它是「不加硬件就让客厅有耳朵」的那条路**。两档——现在可得的「平板按键对讲」，和以后可能可得的 `voice-satellite-card`（唤醒词在 Fully 的浏览器里跑，把平板变成真 `assist_satellite`，单 App 屏+嘴+耳）。后者**以 HTTPS 为硬前提**。

于是取舍变成「花十几分钟配证书保留不买硬件的选项」vs「直接上 Voice PE」。选了后者，三条理由：

1. **回声消除**。Voice PE 是远场麦克风阵列带 AEC；平板单麦是近场的，而且播曼波的声音时还要同时听人说话，没有 AEC 会很难受（蓝图第 11 节已记）
2. **别给客厅那块屏加依赖链**。走证书意味着平板起始页要改成域名，于是 DNS 服务商 API Token → Let's Encrypt 续期 → NPM 这一串里任何一环出问题，屏就白了。现在它指着内网 IP，连断网都还能亮
3. **`voice-satellite-card` 本身未经验证**，尤其「sherpa-onnx 开放词表的『你好曼波』能不能喂给它」这一条，格式对不对得上是未知数

**随之而来的待查项**：Voice PE 端上的 microWakeWord 只有英文预置词，用不了曼波。可行的替代是让它把音频流给 HA、由 HA 侧已有的 sherpa-onnx Wyoming 唤醒词服务来判——理论上通，但没实测，也没查过 Voice PE 配置里具体怎么开。**买之前先把这条查实**，否则买回来可能只能说英文唤醒词。

### 真要继续时剩下的步骤（凭据一律不经脚本、不入库）

1. 浏览器开 `http://<HA 内网 IP>:81`。NPM 首次登录用它的出厂账号，**登录后会强制改邮箱和密码**——这一步必须人做
2. DNS 侧加一条 A 记录，把准备好的子域（如 `ha.<你的域名>`）指向 **HA 的内网 IP**。公开 DNS 里挂私有 IP 是合法且常见的做法；DNS-01 验证不需要 Let's Encrypt 能从公网连到这台机器
3. NPM → SSL Certificates → Add → Let's Encrypt：填域名，**打开 Use a DNS Challenge**，DNS Provider 选 DNSPod 或 Aliyun，凭据按它给的模板填。国内服务商记录生效快，`propagation_seconds` 给 60~120 足够
4. NPM → Hosts → Proxy Hosts → Add：Domain 填同一子域，Scheme `http`，**Forward Hostname 填 `homeassistant`、Port 填 `80`**（加载项容器里这个名字解析到 HA 核心，不用写 IP）；**必须打开 Websockets Support**，不开就是「Unable to connect to Home Assistant」——页面能加载、WS 连不上；SSL 页选上一步的证书，建议开 Force SSL 和 HTTP/2
5. 平板 Fully → Start URL 改成 `https://ha.<你的域名>/zhong-kong-ping/home`，**改完要在平板上重新登录一次 HA**：登录态按来源地址区分，IP 和域名是两个来源（第六节有同样的坑）
6. 把 `scripts/create_kiosk_dashboard.py` 的 `ASSIST_START_LISTENING` 改成 `True` 并重跑，形象卡轻触即起麦

### 建议顺带做的

- `configuration.yaml` 加 `http: use_x_forwarded_for: true` + `trusted_proxies: [172.30.33.0/24]`（加载项网段），否则 HA 日志里所有客户端都成了代理的容器 IP，封禁与审计都失真
- 本宅 **`core_ssh`（Terminal & SSH）加载项其实已装且在运行**，所以「没有文件访问」这个前提不成立了——上面这条、以及第九节第 5 项「card-mod 改 `extra_module_url`」都可以做了
