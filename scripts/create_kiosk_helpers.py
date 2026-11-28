#!/usr/bin/env python3
"""中控屏需要的辅助元素与自动化（幂等，可重复跑）。

Petkit 给每只猫的「上次使用日期」经常是 Unknown，给不出如厕频率；但每台猫厕所有两个可靠数据：
「使用次数」(当日累计) 和「上次使用于」(哪只猫)。于是：
  - 每台猫厕所的使用次数 +1 时，读它的「上次使用于」，给那只猫的「今日如厕」计数器 +1、记下时间
  - 每天 0 点清零计数器
  - 集便仓被取出再放回(在位 off→on)或「已满」解除时，记下该台的「集便仓上次清理」时间
另建本地待办「留言板」，中控屏上点一下即可勾掉。

还有一条与猫无关的：人走到平板前（Fully 视觉移动侦测 → MQTT onMotion）关掉屏保，
WallPanel 随之退出相框回仪表板；静止两分钟再开回相框。

另建「曼波状态」选择器，中控屏的橘猫形象卡据此显示待命/聆听/思考/说话（见下）。

实体一律按友好名称解析，脚本不含真实实体 ID。
用法:  python create_kiosk_helpers.py
"""
import asyncio, json, os, re, sys, urllib.request
import websockets

HA_URL = os.environ["HA_URL"].rstrip("/")
TOKEN = os.environ["HA_TOKEN"]
WS_URL = HA_URL.replace("http", "ws", 1) + "/api/websocket"

CATS = ["哦多茄", "雕猫", "妹妹"]
BOXES = {   # 简称 -> 友好名称前缀
    "MAX": "全自动猫厕所MAX",
    "PRO 2": "全自动猫厕所 MAX PRO 2",
}
TODO_NAME = "留言板"
SCREENSAVER_NAME = "中控屏屏保"   # WallPanel 的 screensaver_entity
IDLE_BACK = 2                     # 最后一次移动后几分钟回相框

# 中控屏的「曼波形象卡」读这个开关决定显示哪一态。「自动」时由管线实体推导，
# 其余值是强制覆盖：既方便没麦克风时在屏上验证各态长相，也给将来的打扰闸门
# (script.jarvis_speak) 留一个写入口——闸门播报前置「说话」，播完置回「自动」。
MANBO_STATE_NAME = "曼波状态"
MANBO_STATES = ["自动", "待命", "聆听", "思考", "说话", "离线"]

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


def rest(method, path, body=None):
    req = urllib.request.Request(HA_URL + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    return json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30))


norm = lambda s: re.sub(r"\s+", " ", (s or "").replace("*", " ")).strip()


async def main():
    async with websockets.connect(WS_URL, max_size=64 * 2**20) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
        assert json.loads(await ws.recv())["type"] == "auth_ok"

        # ---- 辅助元素 ----
        counters = {c["name"] for c in await call(ws, {"type": "counter/list"})}
        for cat in CATS:
            if f"{cat}今日如厕" not in counters:
                await call(ws, {"type": "counter/create", "name": f"{cat}今日如厕", "icon": "mdi:emoticon-poop",
                                "initial": 0, "step": 1, "restore": True})
                print("建计数器", f"{cat}今日如厕")
        selects = {s["name"] for s in await call(ws, {"type": "input_select/list"})}
        if MANBO_STATE_NAME not in selects:
            await call(ws, {"type": "input_select/create", "name": MANBO_STATE_NAME,
                            "icon": "mdi:cat", "options": MANBO_STATES})
            print("建选择器", MANBO_STATE_NAME)
        dts = {d["name"] for d in await call(ws, {"type": "input_datetime/list"})}
        for name in [f"{c}上次如厕" for c in CATS] + [f"{b}集便仓上次清理" for b in BOXES]:
            if name not in dts:
                await call(ws, {"type": "input_datetime/create", "name": name, "has_date": True, "has_time": True,
                                "icon": "mdi:delete-empty" if "集便仓" in name else "mdi:clock-outline"})
                print("建时间", name)

        states = await call(ws, {"type": "get_states"})
        by = {}
        for s in states:
            by.setdefault(norm(s["attributes"].get("friendly_name")), []).append(s["entity_id"])

        def eid(name, domain):
            ids = [i for i in by.get(norm(name), []) if i.startswith(domain + ".")]
            if len(ids) != 1:
                sys.exit(f"解析失败: {domain} {name!r} -> {ids}")
            return ids[0]

        # ---- 留言板（本地待办）----
        if not any(i.startswith("todo.") for i in by.get(TODO_NAME, [])):
            flow = rest("POST", "/api/config/config_entries/flow", {"handler": "local_todo"})
            rest("POST", f"/api/config/config_entries/flow/{flow['flow_id']}", {"todo_list_name": TODO_NAME})
            print("建待办", TODO_NAME)

        states = await call(ws, {"type": "get_states"})   # 留言板可能是刚建的，重新拉一次
        by = {}
        for st in states:
            by.setdefault(norm(st["attributes"].get("friendly_name")), []).append(st["entity_id"])
        todo = eid(TODO_NAME, "todo")
        # 留言板里该集便仓「未完成」的待办（按「检查 xxx 集便仓」前缀匹配）
        open_items = ("{{ (items['%s']['items'] | selectattr('status','eq','needs_action') "
                      "| map(attribute='summary') | select('match', '检查 ' ~ repeat.item.name) | list) }}" % todo)

        screensaver = eid(SCREENSAVER_NAME, "input_boolean")
        cat_map = {c: [eid(f"{c}今日如厕", "counter"), eid(f"{c}上次如厕", "input_datetime")] for c in CATS}
        box = {k: {"times": eid(f"{p} 使用次数", "sensor"), "by": eid(f"{p} 上次使用于", "sensor"),
                   "presence": eid(f"{p} 垃圾箱在位", "binary_sensor"), "full": eid(f"{p} 垃圾箱已满", "binary_sensor"),
                   "cleaned": eid(f"{k}集便仓上次清理", "input_datetime")}
               for k, p in BOXES.items()}
        bad = ["unknown", "unavailable", "none", ""]
        bins = [{"name": f"{k} 集便仓", "dt": b["cleaned"]} for k, b in box.items()]

        automations = {
            "kiosk_cat_toilet_count": {
                "alias": "中控屏 猫咪如厕计数",
                "description": "猫厕所使用次数 +1 时，按「上次使用于」给对应猫的今日计数 +1 并记录时间",
                "mode": "queued",
                "triggers": [{"trigger": "state", "entity_id": b["times"], "id": k} for k, b in box.items()],
                "conditions": [{"condition": "template", "value_template":
                                "{{ trigger.from_state.state not in %s and trigger.to_state.state|int(0) > trigger.from_state.state|int(0) }}" % bad}],
                "actions": [
                    {"delay": {"seconds": 5}},   # 「上次使用于」可能比次数晚一点更新
                    {"variables": {"by": {k: b["by"] for k, b in box.items()}, "m": cat_map}},
                    {"variables": {"cat": "{{ states(by[trigger.id]) }}"}},
                    {"condition": "template", "value_template": "{{ cat in m }}"},
                    {"action": "counter.increment", "target": {"entity_id": "{{ m[cat][0] }}"}},
                    {"action": "input_datetime.set_datetime", "target": {"entity_id": "{{ m[cat][1] }}"},
                     "data": {"timestamp": "{{ now().timestamp() }}"}},
                ],
            },
            "kiosk_cat_toilet_reset": {
                "alias": "中控屏 猫咪如厕计数清零",
                "mode": "single",
                "triggers": [{"trigger": "time", "at": "00:00:00"}],
                "actions": [{"action": "counter.reset", "target": {"entity_id": [v[0] for v in cat_map.values()]}}],
            },
            "kiosk_wastebin_cleaned": {
                "alias": "中控屏 集便仓清理记录",
                "description": "集便仓取出再放回、或「已满」解除时，记录清理时间",
                "mode": "queued",
                "triggers": [t for k, b in box.items() for t in (
                    {"trigger": "state", "entity_id": b["presence"], "from": "off", "to": "on", "id": k},
                    {"trigger": "state", "entity_id": b["full"], "from": "on", "to": "off", "id": k})],
                "actions": [
                    {"variables": {"c": {k: b["cleaned"] for k, b in box.items()}}},
                    {"action": "input_datetime.set_datetime", "target": {"entity_id": "{{ c[trigger.id] }}"},
                     "data": {"timestamp": "{{ now().timestamp() }}"}},
                ],
            },
        }
        # 3 天没清理集便仓 → 每天 9 点往留言板加一条检查待办（已有未完成的同名待办则不重复加）
        automations["kiosk_wastebin_check"] = {
            "alias": "中控屏 集便仓三天未清理提醒",
            "description": "距上次清理满 3 天，往留言板加「检查 xxx 集便仓」待办；清理后由「集便仓清理记录」自动勾掉",
            "mode": "single",
            "triggers": [{"trigger": "time", "at": "09:00:00"}],
            "actions": [
                {"action": "todo.get_items", "target": {"entity_id": todo}, "data": {"status": "needs_action"},
                 "response_variable": "items"},
                {"repeat": {"for_each": bins, "sequence": [
                    {"variables": {"days": "{{ ((now() - (states(repeat.item.dt)|as_datetime|as_local)).total_seconds() / 86400)|int(0) }}",
                                   "pending": open_items}},
                    {"if": [{"condition": "template", "value_template": "{{ days >= 3 and pending|length == 0 }}"}],
                     "then": [{"action": "todo.add_item", "target": {"entity_id": todo},
                               "data": {"item": "检查 {{ repeat.item.name }}（已 {{ days }} 天没清理）"}}]},
                ]}},
            ],
        }
        # 清理记录自动化追加：把该台对应的检查待办勾掉
        automations["kiosk_wastebin_cleaned"]["actions"] += [
            {"action": "todo.get_items", "target": {"entity_id": todo}, "data": {"status": "needs_action"},
             "response_variable": "items"},
            {"variables": {"names": {k: f"{k} 集便仓" for k in box}}},
            {"repeat": {"for_each": "{{ items['%s']['items'] | selectattr('status','eq','needs_action') "
                                    "| map(attribute='summary') | select('match', '检查 ' ~ names[trigger.id]) | list }}" % todo,
                        "sequence": [{"action": "todo.update_item", "target": {"entity_id": todo},
                                      "data": {"item": "{{ repeat.item }}", "status": "completed"}}]}},
        ]
        # 人来切回仪表板：Fully 的视觉移动侦测经 MQTT 过来，关掉屏保（WallPanel 随之退出相框）；
        # 最后一次移动后 IDLE_BACK 分钟没动静再开回相框。
        # mode=restart 一举两用：既是防抖（一次走动 Fully 连发 3 条 onMotion），
        # 又让每次移动都把倒计时推回起点。
        # 夜间不用额外加条件：23:30 的「夜间熄屏」会关掉 motion_detection，没有事件源。
        automations["kiosk_motion_to_dashboard"] = {
            "alias": "中控屏 人来切回仪表板",
            "description": f"收到 onMotion 关屏保回仪表板，静止 {IDLE_BACK} 分钟后回相框",
            "mode": "restart",
            # 末段是 Fully 的 deviceId，用 + 通配，免得真实 ID 入库
            "triggers": [{"trigger": "mqtt", "topic": "fully/event/onMotion/+"}],
            "actions": [
                {"action": "input_boolean.turn_off", "target": {"entity_id": screensaver}},
                {"delay": {"minutes": IDLE_BACK}},
                {"action": "input_boolean.turn_on", "target": {"entity_id": screensaver}},
            ],
        }

        for aid, cfg in automations.items():
            rest("POST", f"/api/config/automation/config/{aid}", cfg)
            print("自动化", cfg["alias"])

asyncio.run(main())
