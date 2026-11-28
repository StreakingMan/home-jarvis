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
    "weather":  "Forecast 贪玩兰粤",
    "bird_t":   "鸟笼温湿度计 温湿度传感器 温度",
    "bird_h":   "鸟笼温湿度计 温湿度传感器 湿度",
    "todo":     "留言板",
    # 猫：头像取自 Petkit「上次使用日期」实体的 entity_picture；称重缺失时退回档案体重
    **{f"{k}_{f}": f"{n} {label}" for k, n in (("odq", "哦多茄"), ("dm", "雕猫"), ("mm", "妹妹"))
       for f, label in (("w", "上次称重"), ("d", "上次使用日期"), ("pw", "重量"))},
    **{f"{k}_{f}": f"{n}{label}" for k, n in (("odq", "哦多茄"), ("dm", "雕猫"), ("mm", "妹妹"))
       for f, label in (("cnt", "今日如厕"), ("last", "上次如厕"))},
    # 喂食 / 饮水 / 猫砂 / 集便仓
    "f1_food":   "米家智能宠物喂食器 宠物喂食机 宠物粮剩余量",
    "f2_food":   "米家智能宠物喂食器2 宠物喂食器 宠物粮剩余量",
    "f2_bowl":   "米家智能宠物喂食器2 宠物喂食器 实时食盆余粮克数",
    "fw_times":  "米家无线智能宠物饮水机 宠物饮水机 当天出水次数",
    "max_litter": "全自动猫厕所MAX 猫砂等级",
    "pro_litter": "全自动猫厕所 MAX PRO 2 猫砂等级",
    "max_bin":   "全自动猫厕所MAX 垃圾箱已满",
    "pro_bin":   "全自动猫厕所 MAX PRO 2 垃圾箱已满",
    "max_clean": "MAX集便仓上次清理",
    "pro_clean": "PRO 2集便仓上次清理",
}
DOMAIN_HINT = {"weather": "weather.", "todo": "todo.", "odq_pw": "number.", "dm_pw": "number.", "mm_pw": "number."}

# 耗材：(友好名称, 显示名, 类型)。类型 pct=百分比 / days=剩余天数(30 天算满) / enum=余量正常|余量低。
# 解析不到的条目跳过（设备换了不至于整块报错）；离线的排到列表末尾。
CONSUMABLES = [
    ("全自动猫厕所MAX 除臭小方N50剩余天数", "MAX 除臭小方", "days"),
    ("全自动猫厕所 MAX PRO 2 除臭小方N50剩余天数", "PRO2 除臭小方", "days"),
    ("全自动猫厕所 MAX PRO 2 净味小方N60剩余天数", "PRO2 净味小方", "days"),
    ("米家智能宠物喂食器 干燥剂 干燥剂剩余时间", "喂食器干燥剂", "days"),
    ("米家智能宠物喂食器2 干燥剂 干燥剂剩余量", "喂食器2 干燥剂", "pct"),
    ("米家无线智能宠物饮水机 滤芯 滤芯剩余寿命", "饮水机滤芯", "pct"),
    ("米家无线智能宠物饮水机 电池 电池电量", "饮水机电池", "pct"),
    ("米家空调 自然风Pro 1.5匹 超一级能效 驱蚊滤芯 滤芯剩余寿命", "空调驱蚊滤芯", "pct"),
    ("米家空调 自然风Pro 1.5匹 超一级能效 MIFD滤芯 滤芯剩余寿命", "空调 MIFD 滤芯", "pct"),
    ("米家空气净化器 4 Lite 滤芯 滤芯剩余寿命", "空净滤芯", "pct"),
    ("猪笼草缸 物理滤材 滤芯剩余寿命", "鱼缸物理滤材", "pct"),
    ("猪笼草缸 生化滤材 滤芯剩余寿命", "鱼缸生化滤材", "pct"),
    ("米家洗衣机 分区洗 洗烘15kg 清洁剂管理 清洁剂剩余量", "洗衣液", "enum"),
    ("米家洗衣机 分区洗 洗烘15kg 柔顺剂管理 柔顺剂剩余量", "柔顺剂", "enum"),
    ("米家洗衣机 分区洗 洗烘15kg 专用剂管理 专用剂剩余量", "洗衣专用剂", "enum"),
    ("米家全能扫拖机器人M30 Pro 拖布 拖布剩余寿命", "扫拖拖布", "pct"),
    ("米家全能扫拖机器人M30 Pro 主刷 清扫刷剩余寿命", "扫拖主刷", "pct"),
    ("米家全能扫拖机器人M30 Pro 边刷 清扫刷剩余寿命", "扫拖边刷", "pct"),
    ("米家全能扫拖机器人M30 Pro 滤芯 滤芯剩余寿命", "扫拖滤芯", "pct"),
    ("米家全能扫拖机器人M30 Pro 清洁剂管理 清洁剂剩余量", "扫拖清洁剂", "pct"),
    ("米家全能扫拖机器人M30 Pro 集尘袋 除尘袋剩余寿命", "扫拖集尘袋", "pct"),
]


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
    out["_cons"] = [(by_name[norm(n)][0], label, kind) for n, label, kind in CONSUMABLES
                    if len(by_name.get(norm(n), [])) == 1]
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
        "ha-card { padding: 4px 0; } .content { padding: 12px 16px 0; } "
        ".temp { font-size: 56px !important; font-weight: 200 !important; } "
        ".state { font-size: 20px !important; font-weight: 600 !important; } "
        ".forecast { display: none !important; }")}

    # 「多久以前」：input_datetime 初值是当天 00:00:00，视为暂无记录
    def ago(k, suffix=""):
        return ("{% set t = " + s(k) + " %}{% if t|lower in " + BAD + " or t[-8:] == '00:00:00' %}暂无记录{% else %}"
                "{% set m = ((now() - (t|as_datetime|as_local)).total_seconds() / 60)|int %}"
                "{{ '刚刚' if m < 1 else (m ~ ' 分钟前') if m < 60 else ((m // 60) ~ ' 小时前') if m < 1440 "
                "else ((m // 1440) ~ ' 天前') }}" + suffix + "{% endif %}")

    def mtc(**kw):   # mushroom 模板卡，默认半宽
        c = {"type": "custom:mushroom-template-card", "grid_options": {"columns": 6, "rows": 1}}
        c.update(kw)
        return c

    # ── 宠物：头像 + 体重 + 今日如厕次数 + 上次时间（竖排，头像放大）──
    def cat(name, p):
        w = ("{% set w = " + s(p + "_w") + " %}{% set w = w if w|lower not in " + BAD + " else " + s(p + "_pw") + " %}"
             "{{ (w|float(0))|round(1) }} kg")
        return mtc(
            picture="{{ state_attr('" + E[p + "_d"] + "', 'entity_picture') }}",
            primary=name,
            secondary=w + " · 💩 {{ " + s(p + "_cnt") + " }} 次\n上次 " + ago(p + "_last"),
            multiline_secondary=True, tap_action={"action": "none"},
            grid_options={"columns": 6, "rows": 2},
            card_mod={"style": "ha-card { " + GLASS_CSS + " --icon-size: 56px; justify-content: center; }"})

    pets = [
        cat("哦多茄", "odq"), cat("雕猫", "dm"), cat("妹妹", "mm"),
        mtc(icon="mdi:bird", icon_color="green", primary="鹦鹉",
            secondary="🌡 {{ " + s("bird_t") + " }}° · 💧 {{ " + s("bird_h") + "|float(0)|round(0) }}%\n鸟笼温湿度",
            multiline_secondary=True, tap_action={"action": "none"},
            grid_options={"columns": 6, "rows": 2},
            card_mod={"style": "ha-card { " + GLASS_CSS + " --icon-size: 56px; justify-content: center; }"}),
    ]

    # ── 喂食与如厕：图标颜色即状态 ──
    food_txt = "{{ {'Normal':'粮充足','Low':'粮不多','Empty':'粮桶空','unavailable':'离线'}.get(%s, %s) }}"
    food_col = "{{ 'red' if %s == 'Empty' else 'amber' if %s == 'Low' else 'grey' if %s == 'unavailable' else 'green' }}"
    litter_col = lambda k: ("{% set v = " + s(k) + "|int(-1) %}"
                            "{{ 'grey' if v < 0 else 'red' if v <= 20 else 'amber' if v <= 40 else 'green' }}")

    def bin_card(name, cl, full):
        return mtc(icon="mdi:delete-empty", primary=name,
                   icon_color="{{ 'red' if is_state('" + E[full] + "','on') else 'blue' }}",
                   secondary="{{ '已满，待清理' if is_state('" + E[full] + "','on') else '' }}"
                             "{% if not is_state('" + E[full] + "','on') %}" + ago(cl, " 清理") + "{% endif %}",
                   # 自动识别不准时，清完点一下记录
                   tap_action={"action": "perform-action", "perform_action": "input_datetime.set_datetime",
                               "target": {"entity_id": E[cl]}, "data": {"timestamp": "{{ now().timestamp() }}"},
                               "confirmation": {"text": f"记录「{name}」刚刚清理过？"}})

    feeding = [
        mtc(icon="mdi:food-drumstick", primary="喂食器",
            icon_color=food_col % ((s("f1_food"),) * 3), secondary=food_txt % (s("f1_food"), s("f1_food")),
            tap_action={"action": "none"}),
        mtc(icon="mdi:bowl-mix", primary="喂食器 2",
            icon_color=food_col % ((s("f2_food"),) * 3),
            secondary=food_txt % (s("f2_food"), s("f2_food")) + " · 碗里 {{ " + s("f2_bowl") + " }}g",
            tap_action={"action": "none"}),
        mtc(icon="mdi:water", icon_color="blue", primary="饮水机",
            secondary="今日出水 {{ " + s("fw_times") + " }} 次", tap_action={"action": "none"}),
        mtc(icon="mdi:emoticon-poop", icon_color="brown", primary="今日如厕",
            secondary="共 {{ " + " + ".join(s(p + "_cnt") + "|int(0)" for p in ("odq", "dm", "mm")) + " }} 次",
            tap_action={"action": "none"}),
        mtc(icon="mdi:grain", primary="MAX 猫砂", icon_color=litter_col("max_litter"),
            secondary="{{ " + s("max_litter") + " }}%", tap_action={"action": "none"}),
        mtc(icon="mdi:grain", primary="PRO 2 猫砂", icon_color=litter_col("pro_litter"),
            secondary="{{ " + s("pro_litter") + " }}%", tap_action={"action": "none"}),
        bin_card("MAX 集便仓", "max_clean", "max_bin"),
        bin_card("PRO 2 集便仓", "pro_clean", "pro_bin"),
    ]

    # ── 耗材：饼图图标 = 余量，按余量升序（最缺的在最上），低电量电池自动并入 ──
    items = ", ".join("('%s','%s','%s')" % (eid, label, kind) for eid, label, kind in E["_cons"])
    # 每行副标题「房间 · 设备」：米家/小米开头的长名只取第一段并去前缀（「米家空调 自然风Pro…」→「空调」），其余保留全名
    cons_md = (
        "{% set ns = namespace(rows=[], off=[]) %}"
        "{% for e, label, kind in [" + items + "] %}"
        "{% set v = states(e) %}"
        "{% if v|lower in " + BAD + " %}{% set ns.off = ns.off + [label] %}{% continue %}"
        "{% elif kind == 'enum' %}{% set p = 15 if '低' in v else 100 %}{% set txt = '偏低' if '低' in v else '充足' %}"
        "{% elif kind == 'days' %}{% set p = [[v|float(0) / 30 * 100, 0]|max, 100]|min %}{% set txt = (v|int(0)) ~ ' 天' %}"
        "{% else %}{% set p = [[v|float(0), 0]|max, 100]|min %}{% set txt = (v|float(0))|round(0)|int ~ '%' %}{% endif %}"
        "{% set ns.rows = ns.rows + [{'p': p, 'l': label, 't': txt, 'bat': 0, 's': ((area_name(e) or '') ~ ' · ' ~ ((((device_attr(device_id(e), 'name_by_user') or device_attr(device_id(e), 'name') or '') if device_id(e) else '').split(' ')[0] if ((device_attr(device_id(e), 'name_by_user') or device_attr(device_id(e), 'name') or '') if device_id(e) else '')[:2] in ['米家','小米'] else ((device_attr(device_id(e), 'name_by_user') or device_attr(device_id(e), 'name') or '') if device_id(e) else ''))|replace('米家','')|replace('小米',''))).strip(' ·')}] %}"   # 前端按 strict 渲染，字段要齐
        "{% endfor %}"
        "{% for b in states.sensor|selectattr('attributes.device_class','defined')|selectattr('attributes.device_class','eq','battery')"
        "|rejectattr('state','in'," + BAD + ") %}"
        "{% if b.state|float(100) < 20 %}{% set e = b.entity_id %}{% set ns.rows = ns.rows + [{'p': b.state|float(0), "
        "'l': '电池', 't': (b.state|int) ~ '%', 'bat': 1, 's': ((area_name(e) or '') ~ ' · ' ~ ((((device_attr(device_id(e), 'name_by_user') or device_attr(device_id(e), 'name') or '') if device_id(e) else '').split(' ')[0] if ((device_attr(device_id(e), 'name_by_user') or device_attr(device_id(e), 'name') or '') if device_id(e) else '')[:2] in ['米家','小米'] else ((device_attr(device_id(e), 'name_by_user') or device_attr(device_id(e), 'name') or '') if device_id(e) else ''))|replace('米家','')|replace('小米',''))).strip(' ·')}] %}{% endif %}{% endfor %}"
        "| | | |\n|:-:|:--|--:|\n"
        "{% for r in ns.rows|sort(attribute='p') %}"
        "{% set n = 0 if r.p == 999 else ((r.p / 12.5)|round(0, 'ceil'))|int %}"
        "| <ha-icon icon=\"{{ 'mdi:help-circle-outline' if r.p == 999 else 'mdi:battery-alert-variant-outline' if r.bat "
        "else 'mdi:circle-outline' if n == 0 else 'mdi:circle-slice-' ~ n }}\"></ha-icon> | {{ r.l }}<br><small>{{ r.s }}</small> | {{ r.t }} |\n"
        "{% endfor %}"
        "{% if ns.off %}| <ha-icon icon=\"mdi:wifi-off\"></ha-icon> | 离线 {{ ns.off|length }} 项 | |\n{% endif %}")
    cons_mod = {"style": {
        ".": "ha-card { " + GLASS_CSS + " padding: 4px 12px; }",
        "ha-markdown$": (
            "table { width: 100%; border-collapse: collapse; } thead { display: none; } "
            "table, tr, td, th { border: none !important; } "
            "td { padding: 2px 4px; font-size: 15px; line-height: 1.25; border-bottom: 1px solid rgba(255,255,255,0.35) !important; } "
            "tr:last-child td { border-bottom: none; } td:nth-child(3) { opacity: .75; font-variant-numeric: tabular-nums; } "
            "td small { font-size: 11.5px; opacity: .6; } "
            "ha-icon { --mdc-icon-size: 22px; color: #34c759; } "
            "ha-icon[icon$='slice-1'], ha-icon[icon$='slice-2'], ha-icon[icon$='circle-outline'], "
            "ha-icon[icon*='battery-alert'] { color: #ff3b30; } "
            "ha-icon[icon$='slice-3'], ha-icon[icon$='slice-4'] { color: #ff9500; } "
            "ha-icon[icon*='wifi-off'] { color: #8e8e93; }")}}

    todo_mod = {"style": "ha-card { " + GLASS_CSS + " }"}

    head = lambda text, icon: {"type": "heading", "heading": text, "heading_style": "title", "icon": icon}

    view = {
        "title": "客厅", "path": "home", "icon": "mdi:tablet-dashboard",
        "type": "sections", "max_columns": 3, "dense_section_placement": True,
        "background": GLASS_BG,
        "sections": [
            # ── 列 1：此刻 —— 时钟 / 今日天气 / 留言板（唯一可交互：点一下勾掉）──
            {"type": "grid", "cards": [
                {"type": "markdown", "content": clock_md, "text_only": True, "card_mod": clock_mod,
                 "grid_options": {"columns": "full"}},
                {"type": "weather-forecast", "entity": E["weather"], "forecast_type": "daily",
                 "name": "贪玩兰粤",
                 # 保留预报数据才有「今日最高/最低」那行；五日预报本身用 CSS 隐藏
                 "show_current": True, "show_forecast": True, "card_mod": weather_mod,
                 "grid_options": {"columns": "full", "rows": 2}},
                head("留言板", "mdi:message-text-outline"),
                {"type": "todo-list", "entity": E["todo"], "hide_completed": True, "hide_create": True,
                 "card_mod": todo_mod, "grid_options": {"columns": "full"}},
            ]},
            # ── 列 2：宠物 + 喂食与如厕 ──
            {"type": "grid", "cards": [head("宠物", "mdi:paw"), *pets,
                                       head("喂食与如厕", "mdi:bowl-mix-outline"), *feeding]},
            # ── 列 3：耗材 ──
            {"type": "grid", "cards": [
                head("耗材", "mdi:package-variant-closed"),
                {"type": "markdown", "content": cons_md, "card_mod": cons_mod, "grid_options": {"columns": "full"}},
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
