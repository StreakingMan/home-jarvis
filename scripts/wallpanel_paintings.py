#!/usr/bin/env python3
"""中控屏相框：下载公有领域名画 → 缩图 → 把「画作介绍卡片」写进 EXIF → 上传到 HA 媒体库 wallpanel 文件夹。

画作介绍怎么显示：WallPanel 的 image_info_template 支持 EXIF 标签(${ImageDescription})，渲染时
用的是 innerHTML。但它内置的 exif-js 按字节读 ASCII，中文 UTF-8 会乱码 —— 所以把介绍写成 HTML，
非 ASCII 字符全部转成 &#xxxx; 实体，EXIF 里存的是纯 ASCII，浏览器渲染时再还原成中文。

用法:  python wallpanel_paintings.py [--cache DIR]      # 默认缓存到 /tmp 下，重复跑不重复下载
加画：往 PAINTINGS 里加一条(Commons 文件名 + 介绍)再跑一遍。已存在的同名文件会先删再传。
"""
import asyncio, io, json, os, sys, tempfile, time, urllib.parse, urllib.request
import websockets
from PIL import Image

HA_URL = os.environ["HA_URL"].rstrip("/")
TOKEN = os.environ["HA_TOKEN"]
WS_URL = HA_URL.replace("http", "ws", 1) + "/api/websocket"
FOLDER = "media-source://media_source/local/wallpanel"
UA = {"User-Agent": "home-dashboard-photo-fetch/1.0"}
LONG_EDGE = 2000

# (Commons 文件名, 画名, 作者, 年代, 收藏, 介绍)
PAINTINGS = [
    ("Van Gogh - Starry Night - Google Art Project.jpg", "星月夜", "梵高", "1889", "纽约现代艺术博物馆",
     "画于圣雷米精神病院，窗外夜景凭记忆与想象重组。旋涡般的星空翻滚，柏树像火焰一样把大地和天空连在一起。"),
    ("Vincent van Gogh - Wheatfield with crows - Google Art Project.jpg", "麦田群鸦", "梵高", "1890", "阿姆斯特丹梵高博物馆",
     "梵高生命最后几周在奥维尔所作。暴风雨前的深蓝天空压着金黄麦田，三条小路通向不同方向，群鸦低飞。"),
    ("Claude Monet, Impression, soleil levant.jpg", "日出·印象", "莫奈", "1872", "巴黎马蒙丹-莫奈美术馆",
     "勒阿弗尔港的晨雾与一轮橙红朝阳。1874 年展出时评论家借画名讥讽这群画家是「印象派」，名字就此留下。"),
    ("Claude Monet - Water Lilies - 1906, Ryerson.jpg", "睡莲", "莫奈", "1906", "芝加哥艺术博物馆",
     "吉维尼花园睡莲系列之一，这个题材莫奈画了约 250 幅。画面里没有岸也没有天，只有水面、浮叶和天光的倒影。"),
    ("Claude Monet - The Magpie - Google Art Project.jpg", "喜鹊", "莫奈", "1868–1869", "巴黎奥赛博物馆",
     "诺曼底埃特勒塔附近的雪景，栅栏门上停着一只喜鹊。莫奈用蓝紫色画雪地阴影，这幅画当年被官方沙龙拒收。"),
    ("Tsunami by hokusai 19th century.jpg", "神奈川冲浪里", "葛饰北斋", "约 1831", "多家博物馆藏有印本",
     "木版画组《富岳三十六景》之一。巨浪如爪扑向小船，远处富士山反而显得渺小。画中的蓝来自当时新传入日本的普鲁士蓝。"),
    ("Pieter Bruegel the Elder - Hunters in the Snow (Winter) - Google Art Project.jpg", "雪中猎人", "老彼得·勃鲁盖尔", "1565", "维也纳艺术史博物馆",
     "描绘一年时节的组画之一（原为六幅，今存五幅）。疲惫的猎人带着猎犬从山坡归来，山下冰面上满是滑冰的村民。"),
    ("Sandro Botticelli - La nascita di Venere - Google Art Project - edited.jpg", "维纳斯的诞生", "波提切利", "约 1484–1486", "佛罗伦萨乌菲齐美术馆",
     "文艺复兴的标志性画作。西风之神把站在贝壳上的维纳斯吹向岸边，时序女神正要为她披上花袍。"),
    ("Georges Seurat - A Sunday on La Grande Jatte -- 1884 - Google Art Project.jpg", "大碗岛的星期天下午", "修拉", "1884–1886", "芝加哥艺术博物馆",
     "点彩派的代表作，修拉用两年时间以无数细小色点铺满画布。巴黎人在塞纳河小岛上消磨周日午后，人人静止得像雕像。"),
    ("Pierre-Auguste Renoir, Le Moulin de la Galette.jpg", "煎饼磨坊的舞会", "雷诺阿", "1876", "巴黎奥赛博物馆",
     "蒙马特高地露天舞会的周日午后。树叶间漏下的光斑落在人们的衣服和脸上，热闹、松弛，是印象派最欢快的一幅。"),
    ("Turner, J. M. W. - The Fighting Téméraire tugged to her last Berth to be broken.jpg", "被拖去解体的战舰无畏号", "透纳", "1839", "伦敦国家美术馆",
     "参加过特拉法加海战的老战舰，被一艘冒烟的蒸汽拖船拖向拆船厂，背后是燃烧般的落日。帆船时代就此谢幕。"),
    ("Caspar David Friedrich - Wanderer above the sea of fog.jpg", "雾海上的旅人", "弗里德里希", "约 1818", "汉堡美术馆",
     "德国浪漫主义的代表作。旅人背对观者立于山巅，脚下云海翻涌——我们看不到他的脸，只能和他一起望向远方。"),
]


def card_html(title, artist, year, museum, intro):
    html = ("<div style='max-width:26em;line-height:1.5;text-align:left'>"
            f"<div style='font-size:1.4em;font-weight:600'>{title}</div>"
            f"<div style='opacity:.85;margin-bottom:.4em'>{artist} · {year} · {museum}</div>"
            f"<div style='font-size:.9em;opacity:.9'>{intro}</div></div>")
    # 非 ASCII → HTML 实体，EXIF ASCII 字段才装得下
    return html.encode("ascii", "xmlcharrefreplace").decode("ascii")


def commons_urls(files):
    q = urllib.parse.urlencode({"action": "query", "format": "json", "prop": "imageinfo",
                                "iiprop": "url", "iiurlwidth": str(LONG_EDGE),
                                "titles": "|".join("File:" + f for f in files)})
    d = json.load(urllib.request.urlopen(urllib.request.Request(
        "https://commons.wikimedia.org/w/api.php?" + q, headers=UA), timeout=30))
    norm = {n["to"]: n["from"] for n in d["query"].get("normalized", [])}
    out = {}
    for p in d["query"]["pages"].values():
        if "imageinfo" in p:
            out[norm.get(p["title"], p["title"]).removeprefix("File:")] = p["imageinfo"][0]["thumburl"]
    return out


def prepare(cache):
    os.makedirs(cache, exist_ok=True)
    raw_of = lambda artist, title: os.path.join(cache, f"{artist}-{title}.src.jpg")
    missing = [p[0] for p in PAINTINGS if not os.path.exists(raw_of(p[2], p[1]))]
    urls = commons_urls(missing) if missing else {}   # 只为缺的图查 API，Commons 对重复请求会 429
    files = []
    for src, title, artist, year, museum, intro in PAINTINGS:
        raw = raw_of(artist, title)
        if not os.path.exists(raw):
            if src not in urls:
                sys.exit(f"Commons 找不到: {src}")
            data = urllib.request.urlopen(urllib.request.Request(urls[src], headers=UA), timeout=120).read()
            open(raw, "wb").write(data)   # 先下完再落盘：下载中途失败不会留下空文件
            time.sleep(1)
        img = Image.open(raw).convert("RGB")
        img.thumbnail((LONG_EDGE, LONG_EDGE))
        exif = Image.Exif()
        exif[270] = card_html(title, artist, year, museum, intro)   # ImageDescription
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85, exif=exif.tobytes())
        files.append((f"{artist}-{title}.jpg", buf.getvalue()))
    return files


def upload(name, data):
    boundary = "----wp" + str(time.time_ns())
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"media_content_id\"\r\n\r\n{FOLDER}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            "Content-Type: image/jpeg\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(HA_URL + "/api/media_source/local_source/upload", data=body, method="POST",
                                 headers={"Authorization": "Bearer " + TOKEN,
                                          "Content-Type": "multipart/form-data; boundary=" + boundary})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return json.load(opener.open(req, timeout=60))["media_content_id"]


async def ws_call(ws, i, msg):
    msg["id"] = i
    await ws.send(json.dumps(msg))
    while True:
        r = json.loads(await ws.recv())
        if r.get("id") == i:
            return r


async def remove_existing(names):
    async with websockets.connect(WS_URL, max_size=16 * 2**20) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
        assert json.loads(await ws.recv())["type"] == "auth_ok"
        r = await ws_call(ws, 1, {"type": "media_source/browse_media", "media_content_id": FOLDER})
        have = {c["title"]: c["media_content_id"] for c in (r.get("result") or {}).get("children", [])}
        i = 2
        for n in names:
            if n in have:
                await ws_call(ws, i, {"type": "media_source/local_source/remove", "media_content_id": have[n]})
                i += 1
        return sorted(set(have) - set(names))


def main():
    cache = sys.argv[sys.argv.index("--cache") + 1] if "--cache" in sys.argv else os.path.join(tempfile.gettempdir(), "wallpanel_paintings")
    files = prepare(cache)
    others = asyncio.run(remove_existing([n for n, _ in files]))
    for n, data in files:
        print("上传", upload(n, data).rsplit("/", 1)[-1], f"{len(data)//1024} KB")
    if others:
        print("文件夹里另有(未动):", ", ".join(others))


main()
