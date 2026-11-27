#!/usr/bin/env python3
"""客厅中控屏仪表板(平板横屏 + WallPanel 相框)，经 HA WebSocket API 创建/更新。

与 create_dashboard.py 不同，本脚本**不写死任何实体 ID**：运行时拉全量状态，按友好名称
解析出真实实体 ID 再拼配置。所以脚本可以原样入公开仓库，换一台 HA 只需改 NAMES 里的名字。
集成升降级导致实体 ID 漂移(例如 Petkit 回退后 diao_mao_* 变成 ke_ting_diao_mao_*)也不受影响。

用法:  python create_kiosk_dashboard.py            # 建/更新仪表板 + 屏保辅助开关
       python create_kiosk_dashboard.py --dry-run  # 只解析实体并打印配置，不写入
幂等：仪表板和 input_boolean 已存在则跳过创建，只覆盖 Lovelace 配置。
"""
import asyncio, json, os, re, sys
import websockets

HA_URL = os.environ["HA_URL"].rstrip("/")
TOKEN = os.environ["HA_TOKEN"]
WS_URL = HA_URL.replace("http", "ws", 1) + "/api/websocket"

URL_PATH = "zhong-kong-ping"
TITLE = "中控屏"
SCREENSAVER_HELPER = "中控屏屏保"           # input_boolean：屏保运行时为 on，自动化可读可写
PHOTO_DIR = "media-source://media_source/local/wallpanel"   # HA「媒体」页上传到 wallpanel 文件夹

# ---------- 友好名称 → 别名(运行时解析为实体 ID) ----------
# 匹配规则：去掉 * 和多余空格后整串相等。名字取自 HA 实体的 friendly_name。
NAMES = {
    "weather":        "Forecast 贪玩兰粤",
    "wall_t":         "植物墙温湿度计 温湿度传感器 温度",
    "wall_h":         "植物墙温湿度计 温湿度传感器 湿度",
    "bird_t":         "鸟笼温湿度计 温湿度传感器 温度",
    "bird_h":         "鸟笼温湿度计 温湿度传感器 湿度",
    "pm25":           "米家空气净化器 4 Lite 环境参数 PM2.5",
    "aq":             "米家空气净化器 4 Lite 环境参数 空气质量状态",
    # 猫
    "odq_w":  "哦多茄 上次称重",  "odq_d":  "哦多茄 上次使用日期",  "odq_t":  "哦多茄 上次使用时长",  "odq_u":  "哦多茄 上次使用于",
    "dm_w":   "雕猫 上次称重",    "dm_d":   "雕猫 上次使用日期",    "dm_t":   "雕猫 上次使用时长",    "dm_u":   "雕猫 上次使用于",
    "mm_w":   "妹妹 上次称重",    "mm_d":   "妹妹 上次使用日期",    "mm_t":   "妹妹 上次使用时长",    "mm_u":   "妹妹 上次使用于",
    # 猫厕所
    "max_state":   "全自动猫厕所MAX 状态",
    "max_busy":    "全自动猫厕所MAX 宠物如厕中",
    "max_litter":  "全自动猫厕所MAX 猫砂等级",
    "max_sand":    "全自动猫厕所MAX 猫砂缺少",
    "max_bin":     "全自动猫厕所MAX 垃圾箱已满",
    "max_n50":     "全自动猫厕所MAX 除臭小方N50剩余天数",
    "max_scoop":   "全自动猫厕所MAX 清理",
    "max_deo":     "全自动猫厕所MAX 除臭",
    "pro_state":   "全自动猫厕所 MAX PRO 2 状态",
    "pro_busy":    "全自动猫厕所 MAX PRO 2 宠物如厕中",
    "pro_litter":  "全自动猫厕所 MAX PRO 2 猫砂等级",
    "pro_bin":     "全自动猫厕所 MAX PRO 2 垃圾箱已满",
    "pro_n50":     "全自动猫厕所 MAX PRO 2 除臭小方N50剩余天数",
    "pro_scoop":   "全自动猫厕所 MAX PRO 2 清理",
    # 喂食 / 饮水
    "f1_food":     "米家智能宠物喂食器 宠物喂食机 宠物粮剩余量",
    "f1_dry":      "米家智能宠物喂食器 干燥剂 干燥剂剩余时间",
    "f2_food":     "米家智能宠物喂食器2 宠物喂食器 宠物粮剩余量",
    "f2_bowl":     "米家智能宠物喂食器2 宠物喂食器 实时食盆余粮克数",
    "f2_dry":      "米家智能宠物喂食器2 干燥剂 干燥剂剩余量",
    "fw_filter":   "米家无线智能宠物饮水机 滤芯 滤芯剩余寿命",
    "fw_batt":     "米家无线智能宠物饮水机 电池 电池电量",
    "fw_times":    "米家无线智能宠物饮水机 宠物饮水机 当天出水次数",
}
DOMAIN_HINT = {"weather": "weather."}   # 同名实体按域消歧


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("*", " ")).strip()


def resolve(states):
    by_name = {}
    for s in states:
        by_name.setdefault(norm(s["attributes"].get("friendly_name")), []).append(s["entity_id"])
    out, missing = {}, []
    for key, name in NAMES.items():
        ids = by_name.get(norm(name), [])
        if key in DOMAIN_HINT:
            ids = [i for i in ids if i.startswith(DOMAIN_HINT[key])]
        if len(ids) != 1:
            missing.append(f"{key}: {name!r} -> {ids or '未找到'}")
        else:
            out[key] = ids[0]
    if missing:
        sys.exit("实体解析失败(改 NAMES):\n  " + "\n  ".join(missing))
    return out


BAD = "['unknown','unavailable','none','']"

# ---------- iOS 液态玻璃风格 ----------
# 玻璃 = 半透明底 + backdrop-filter 模糊提饱和 + 细白描边 + 顶部内高光。必须有彩色背景透上来才看得出效果。
GLASS_CSS = ("background: rgba(255,255,255,0.28); "
             "-webkit-backdrop-filter: blur(24px) saturate(180%); backdrop-filter: blur(24px) saturate(180%); "
             "border: 1px solid rgba(255,255,255,0.55); border-radius: 26px; "
             "box-shadow: inset 0 1px 0 rgba(255,255,255,0.75), inset 0 -1px 0 rgba(255,255,255,0.15), "
             "0 8px 32px rgba(31,38,135,0.10);")
# 仪表板背景：几团柔和色斑叠出 iOS 壁纸感（view 的 background 字符串按 CSS background 处理）
GLASS_BG = ("radial-gradient(at 12% 18%, #9ec5ff 0, transparent 42%), "
            "radial-gradient(at 88% 12%, #ffc2df 0, transparent 40%), "
            "radial-gradient(at 75% 88%, #a9ecd0 0, transparent 45%), "
            "radial-gradient(at 18% 90%, #ffdcae 0, transparent 45%), "
            "radial-gradient(at 50% 50%, #d9d2ff 0, transparent 55%), #eef1f8")
# 屏保叠加层(时钟/画作卡片)：深色画面上用更透、更亮的玻璃
WP_GLASS = {"background": "rgba(255,255,255,0.14)",
            "-webkit-backdrop-filter": "blur(28px) saturate(180%)", "backdrop-filter": "blur(28px) saturate(180%)",
            "border": "1px solid rgba(255,255,255,0.35)", "border-radius": "26px",
            "box-shadow": "inset 0 1px 0 rgba(255,255,255,0.55), 0 10px 40px rgba(0,0,0,0.25)",
            "color": "#fff", "text-shadow": "0 1px 2px rgba(0,0,0,0.35)"}


# 屏保卡片 = 时钟 + 画作介绍(EXIF ImageDescription)。WallPanel 每换一幅画都会重写这段 innerHTML：
#  - <style> 里的动画因节点重建而重新开始：从下方弹入 → 停 ~10 秒 → 落下退场（按 display_time=60s 折算百分比）
#  - 模板拿不到当前时间，用 innerHTML 里会执行的 onerror 事件取一次时间——卡片只露 10 秒，取一次就够
_GLASS_INLINE = ";".join(f"{k}:{v}" for k, v in WP_GLASS.items())
WP_CARD_TEMPLATE = (
    "<style>@keyframes wpcard{0%{transform:translateY(160%);opacity:0}"
    "4%{transform:translateY(0);opacity:1}17%{transform:translateY(0);opacity:1}"
    "21%,100%{transform:translateY(160%);opacity:0}}"
    ".wpc{animation:wpcard 60s cubic-bezier(.2,.9,.25,1) both;padding:0.9em 1.1em;" + _GLASS_INLINE + "}"
    ".wpc .wpt{font-size:1.9em;font-weight:600;line-height:1.1}"
    ".wpc .wpd{opacity:.85;margin:.15em 0 .6em;padding-bottom:.6em;border-bottom:1px solid rgba(255,255,255,.25)}"
    ".wpc>div:last-of-type{max-width:none!important}</style>"
    "<div class='wpc'><div class='wpt'></div><div class='wpd'></div>${ImageDescription}"
    "<img src='data:,' alt='' style='display:none' onerror=\"var d=new Date(),p=function(n){return ('0'+n).slice(-2)},"
    "c=this.parentNode;c.querySelector('.wpt').textContent=p(d.getHours())+':'+p(d.getMinutes());"
    "c.querySelector('.wpd').textContent=(d.getMonth()+1)+'月'+d.getDate()+'日 · 周'+'日一二三四五六'[d.getDay()]\"></div>"
)


def glassify(cards):
    """给除标题外的所有卡片挂 card-mod 玻璃样式(需 HACS card-mod；未装时该键被忽略)。"""
    for c in cards:
        if c.get("type") != "heading" and not c.get("text_only") and "card_mod" not in c:   # 标题/纯文字/自带样式的卡跳过
            c["card_mod"] = {"style": "ha-card { " + GLASS_CSS + " }"}
    return cards


def build(E):
    """E: 别名 -> 真实实体 ID。返回 Lovelace 配置。"""
    def s(k):  # 模板里的 states('...')
        return f"states('{E[k]}')"

    def tile(k, name, **kw):
        c = {"type": "tile", "entity": E[k], "name": name, "vertical": False,
             "grid_options": {"columns": 6, "rows": 1}}
        c.update(kw)
        return c

    def press(k, name, icon, color):
        return {"type": "tile", "entity": E[k], "name": name, "icon": icon, "color": color,
                "show_entity_picture": False, "hide_state": True, "vertical": False,
                "grid_options": {"columns": 6, "rows": 1},
                "tap_action": {"action": "perform-action", "perform_action": "button.press",
                               "target": {"entity_id": E[k]},
                               "confirmation": {"text": f"确定执行「{name}」？"}}}

    def food(k, name):  # 粮桶余量原值是 Normal/Low/Empty，翻成中文
        return {"type": "custom:mushroom-template-card", "entity": E[k], "primary": name,
                "secondary": "{{ {'Normal':'粮充足','Low':'粮不多','Empty':'粮桶空','unavailable':'离线','unknown':'—'}.get(" + s(k) + ", " + s(k) + ") }}",
                "icon": "mdi:food-drumstick",
                "icon_color": "{{ 'red' if " + s(k) + " == 'Empty' else 'amber' if " + s(k) + " == 'Low' else 'orange' }}",
                "tap_action": {"action": "more-info"}, "grid_options": {"columns": 6, "rows": 1}}

    # iOS 锁屏式时钟：日期小字在上，时间超大细体
    clock_md = ("<center>\n\n### {{ now().month }}月{{ now().day }}日 "
                "{{ ['星期一','星期二','星期三','星期四','星期五','星期六','星期日'][now().weekday()] }}\n\n"
                "# {{ now().strftime('%H:%M') }}\n\n</center>")
    clock_mod = {"style": {
        ".": "ha-card { background: none; border: none; box-shadow: none; }",
        "ha-markdown$": ("h3 { font-size: 22px; font-weight: 600; opacity: .7; margin: 0; letter-spacing: .5px; } "
                         "h1 { font-size: 112px; font-weight: 200; line-height: 1; margin: 2px 0 0; letter-spacing: -3px; }")}}
    # iOS 天气小组件：只显示今天，天空色渐变按日夜切换（card-mod 模板）
    weather_mod = {"style": (
        "ha-card { background: {% if is_state('sun.sun','above_horizon') %}"
        "linear-gradient(180deg,#3d8be0 0%,#79b6f2 100%){% else %}linear-gradient(180deg,#0e1c3d 0%,#2c4377 100%){% endif %}; "
        "border: 1px solid rgba(255,255,255,0.35); border-radius: 26px; "
        "box-shadow: inset 0 1px 0 rgba(255,255,255,0.45), 0 10px 30px rgba(20,40,100,0.18); "
        "--primary-text-color: #fff; --secondary-text-color: rgba(255,255,255,0.8); color: #fff; } "
        ".temp { font-size: 64px !important; font-weight: 200 !important; } "
        ".state { font-size: 20px !important; font-weight: 600 !important; } "
        ".forecast { display: none !important; }")}

    def cat(icon, name, p):
        return {
            "type": "custom:mushroom-template-card",
            "icon": icon, "icon_color": "pink",
            "primary": name + " · {% set w = " + s(p + "_w") + " %}{{ w ~ ' kg' if w|lower not in " + BAD + " else '体重 —' }}",
            "secondary": ("{% set d = " + s(p + "_d") + " %}{% set t = " + s(p + "_t") + " %}"
                          "最近如厕 {{ d[5:16] if d|lower not in " + BAD + " else '—' }}"
                          "{{ ' · ' ~ t ~ ' 秒' if t|lower not in " + BAD + " else '' }}"),
            "multiline_secondary": True,
            "grid_options": {"columns": 12, "rows": 1},
        }

    def low(k, n):  # 数值 <= n
        return f"{s(k)}|int(999) <= {n}"

    alerts = [
        (f"is_state('{E['max_sand']}','on')", "'🟠 MAX 缺猫砂'"),
        (low("max_litter", 20), f"'🟠 MAX 猫砂 ' ~ {s('max_litter')} ~ '%'"),
        (low("pro_litter", 20), f"'🔴 PRO 2 猫砂 ' ~ {s('pro_litter')} ~ '%'"),
        (low("max_n50", 3), f"'🟡 MAX 除臭剂剩 ' ~ {s('max_n50')} ~ ' 天'"),
        (low("pro_n50", 3), f"'🟡 PRO 2 除臭剂剩 ' ~ {s('pro_n50')} ~ ' 天'"),
        (f"is_state('{E['max_bin']}','on')", "'🗑 MAX 集便箱满'"),
        (f"is_state('{E['pro_bin']}','on')", "'🗑 PRO 2 集便箱满'"),
        (f"is_state('{E['f1_food']}','Empty')", "'🍚 喂食器粮桶空'"),
        (f"is_state('{E['f2_food']}','Empty')", "'🍚 喂食器2 粮桶空'"),
        (low("f1_dry", 1), "'💊 喂食器干燥剂需换'"),
        (low("f2_dry", 10), "'💊 喂食器2 干燥剂需换'"),
        (low("fw_filter", 20), f"'💧 饮水机滤芯 ' ~ {s('fw_filter')} ~ '%'"),
        (low("fw_batt", 30), f"'🔋 饮水机电量 ' ~ {s('fw_batt')} ~ '%'"),
    ]
    alert_md = "{% set a = [] %}\n" + "\n".join(
        "{% if " + cond + " %}{% set a = a + [" + text + "] %}{% endif %}" for cond, text in alerts
    ) + "\n{% if a %}{{ a | join('\\n\\n') }}{% else %}✅ 猫咪用品都充足{% endif %}"

    env_md = ("**室外** {{ state_attr('" + E["weather"] + "','temperature') }}°C　"  # 空调的室外温度关机时不更新，不用
              "**PM2.5** {% set p = " + s("pm25") + " %}{{ p if p|lower not in " + BAD + " else '—' }}"
              "{% set q = " + s("aq") + " %}{{ ' (' ~ q ~ ')' if q|lower not in " + BAD + " else '' }}")

    view = {
        "title": "客厅", "path": "home", "icon": "mdi:tablet-dashboard",
        "type": "sections", "max_columns": 3, "dense_section_placement": True,
        "background": GLASS_BG,
        "sections": [
            # ── 列 1：此刻 + 环境天气 ──
            {"type": "grid", "cards": [
                {"type": "markdown", "content": clock_md, "text_only": True, "card_mod": clock_mod,
                 "grid_options": {"columns": "full"}},
                {"type": "weather-forecast", "entity": E["weather"], "forecast_type": "daily",
                 "name": "贪玩兰粤",
                 # 保留预报数据才有「今日最高/最低」那行；五日预报本身用 CSS 隐藏
                 "show_current": True, "show_forecast": True, "card_mod": weather_mod,
                 "grid_options": {"columns": "full"}},
                {"type": "heading", "heading": "环境", "heading_style": "subtitle", "icon": "mdi:thermometer"},
                {"type": "markdown", "content": env_md, "text_only": True, "grid_options": {"columns": "full"}},
                tile("wall_t", "植物墙", icon="mdi:sprout", color="green"),
                tile("wall_h", "植物墙湿度", icon="mdi:water-percent", color="light-blue"),
                tile("bird_t", "鸟笼", icon="mdi:bird", color="amber"),
                tile("bird_h", "鸟笼湿度", icon="mdi:water-percent", color="light-blue"),
            ]},
            # ── 列 2：三只猫 + 提醒 + 喂食饮水 ──
            {"type": "grid", "cards": [
                {"type": "heading", "heading": "猫咪", "heading_style": "title", "icon": "mdi:cat"},
                cat("mdi:cat", "哦多茄", "odq"),
                cat("mdi:cat", "雕猫", "dm"),
                cat("mdi:cat", "妹妹", "mm"),
                {"type": "heading", "heading": "提醒", "heading_style": "subtitle", "icon": "mdi:bell-outline"},
                {"type": "markdown", "content": alert_md, "grid_options": {"columns": "full"}},
                {"type": "heading", "heading": "喂食 · 饮水", "heading_style": "subtitle", "icon": "mdi:bowl-mix"},
                food("f1_food", "喂食器"),
                food("f2_food", "喂食器2"),
                tile("f2_bowl", "食盆余粮", icon="mdi:bowl", color="deep-orange"),
                tile("fw_times", "今日出水", icon="mdi:water", color="blue"),
            ]},
            # ── 列 3：猫厕所 ──
            {"type": "grid", "cards": [
                {"type": "heading", "heading": "猫厕所", "heading_style": "title", "icon": "mdi:litter-box"},
                tile("max_state", "MAX", icon="mdi:robot", color="indigo"),
                tile("max_litter", "MAX 猫砂", icon="mdi:grain", color="brown"),
                press("max_scoop", "MAX 铲屎", "mdi:shovel", "orange"),
                press("max_deo", "MAX 除臭", "mdi:spray", "cyan"),
                tile("pro_state", "PRO 2", icon="mdi:robot", color="indigo"),
                tile("pro_litter", "PRO 2 猫砂", icon="mdi:grain", color="brown"),
                press("pro_scoop", "PRO 2 铲屎", "mdi:shovel", "orange"),
            ]},
        ],
    }

    for sec in view["sections"]:
        glassify(sec["cards"])

    wallpanel = {
        "enabled": True,              # 桌面端临时关闭：地址后加 ?wp_enabled=false
        "hide_toolbar": True, "hide_sidebar": True, "fullscreen": False,   # 全屏交给 Fully
        "idle_time": 120,             # 无操作 2 分钟进相框
        "display_time": 60, "crossfade_time": 3,   # 每幅画停 1 分钟
        "image_url": PHOTO_DIR,
        "media_order": "random",
        # 横竖都 cover 铺满：用户要求不留边。代价是竖幅/方形画会被裁掉上下一截（只留中段）。
        # 右下角画作介绍卡片取自图片 EXIF 的 ImageDescription(HTML)，由 wallpanel_paintings.py 写入
        "image_fit_landscape": "cover", "image_fit_portrait": "cover", "image_background": "image",
        "show_image_info": True, "image_info_template": WP_CARD_TEMPLATE,
        "screensaver_entity": "input_boolean.zhong_kong_ping_ping_bao",
        # 时钟固定左上角不漂移：本机是 LCD 不怕烧屏；换 OLED 时改回 60/17 让它慢漂
        "info_animation_duration_x": 0, "info_animation_duration_y": 0,
        # 时钟+画作介绍合成一张卡，放在画作信息里渲染；WallPanel 自带的信息框(时钟卡)隐藏
        "style": {"wallpanel-screensaver-info-box": {"display": "none"},
                  "wallpanel-screensaver-image-info": {"background": "none", "border": "none", "padding": "0",
                                                       "box-shadow": "none", "backdrop-filter": "none",
                                                       "left": "28px", "right": "auto", "bottom": "28px",
                                                       "max-width": "300px", "font-size": "0.8em",
                                                       "overflow": "visible"}},
        "cards": [
            {"type": "markdown", "content": "# {{ now().strftime('%H:%M') }}\n"
                                            "{{ now().strftime('%m月%d日') }} · {{ ['周一','周二','周三','周四','周五','周六','周日'][now().weekday()] }}　"
                                            "{{ state_attr('" + E["weather"] + "','temperature') }}°C"},
        ],
    }
    # WallPanel 的 hide_sidebar 只在加载时生效一次，熄屏唤醒后 HA 会把侧边栏重新画出来；
    # kiosk-mode(HACS) 持续生效。电脑上编辑本仪表板时网址加 ?disable_km
    kiosk_mode = {"hide_sidebar": True, "hide_header": True}
    return {"title": TITLE, "kiosk_mode": kiosk_mode, "wallpanel": wallpanel, "views": [view]}


_id = 0


async def call(ws, msg):
    global _id
    _id += 1
    msg["id"] = _id
    await ws.send(json.dumps(msg))
    while True:
        r = json.loads(await ws.recv())
        if r.get("id") == _id:
            if not r.get("success", True):
                sys.exit(f"{msg['type']} 失败: {r.get('error')}")
            return r.get("result")


async def main():
    dry = "--dry-run" in sys.argv
    async with websockets.connect(WS_URL, max_size=64 * 2**20) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
        assert json.loads(await ws.recv())["type"] == "auth_ok", "auth failed"

        E = resolve(await call(ws, {"type": "get_states"}))
        config = build(E)
        if dry:
            print(json.dumps(config, ensure_ascii=False, indent=1))
            return

        if not any(b["name"] == SCREENSAVER_HELPER for b in await call(ws, {"type": "input_boolean/list"})):
            await call(ws, {"type": "input_boolean/create", "name": SCREENSAVER_HELPER, "icon": "mdi:image-frame"})
            print("已建辅助开关:", SCREENSAVER_HELPER)

        dashboards = await call(ws, {"type": "lovelace/dashboards/list"})
        if not any(d["url_path"] == URL_PATH for d in dashboards):
            await call(ws, {"type": "lovelace/dashboards/create", "url_path": URL_PATH, "title": TITLE,
                            "icon": "mdi:tablet-dashboard", "show_in_sidebar": True, "require_admin": False,
                            "mode": "storage"})
            print("已建仪表板:", URL_PATH)
        await call(ws, {"type": "lovelace/config/save", "url_path": URL_PATH, "config": config})
        print("配置已保存:", f"{HA_URL}/{URL_PATH}/home")

asyncio.run(main())
