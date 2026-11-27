#!/usr/bin/env python3
"""中控屏相框：下载公有领域名画 → 缩图 → 把「画作介绍卡片」写进 EXIF → 上传到 HA 媒体库 wallpanel 文件夹。

画作介绍怎么显示：WallPanel 的 image_info_template 支持 EXIF 标签(${ImageDescription})，渲染时
用的是 innerHTML。但它内置的 exif-js 按字节读 ASCII，中文 UTF-8 会乱码 —— 所以把介绍写成 HTML，
非 ASCII 字符全部转成 &#xxxx; 实体，EXIF 里存的是纯 ASCII，浏览器渲染时再还原成中文。

用法:  python wallpanel_paintings.py [--cache DIR]      # 默认缓存到 /tmp 下，重复跑不重复下载
画作清单在 wallpanel_paintings_data.py：加画就加一行再跑。已存在的同名文件会先删再传。
需要访问外网(Commons/博物馆 API)和内网 HA：有代理时把 HA 主机加进 no_proxy。
"""
import asyncio, io, json, os, sys, tempfile, time, urllib.error, urllib.parse, urllib.request
import websockets
from PIL import Image

HA_URL = os.environ["HA_URL"].rstrip("/")
TOKEN = os.environ["HA_TOKEN"]
WS_URL = HA_URL.replace("http", "ws", 1) + "/api/websocket"
FOLDER = "media-source://media_source/local/wallpanel"
UA = {"User-Agent": "home-dashboard-photo-fetch/1.0"}
LONG_EDGE = 2000

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wallpanel_paintings_data import PAINTINGS   # (来源, 引用, 画名, 作者, 年代, 收藏, 介绍)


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


def museum_url(src, ref):
    """CC0 博物馆：按藏品 ID 现查图片地址。"""
    get = lambda u: json.load(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60))
    if src == "aic":
        image_id = get(f"https://api.artic.edu/api/v1/artworks/{ref}?fields=image_id")["data"]["image_id"]
        return f"https://www.artic.edu/iiif/2/{image_id}/full/1686,/0/default.jpg"   # AIC IIIF 允许的最大宽度
    if src == "cma":
        images = get(f"https://openaccess-api.clevelandart.org/api/artworks/{ref}")["data"]["images"]
        return (images.get("print") or images["web"])["url"]
    raise ValueError(src)


def fetch(url, tries=5):
    for n in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120).read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or n == tries - 1:
                raise
            time.sleep(30 * (n + 1))   # Commons 限流，退避重试


def prepare(cache):
    os.makedirs(cache, exist_ok=True)
    raw_of = lambda artist, title: os.path.join(cache, f"{artist}-{title}.src.jpg")
    todo = [p for p in PAINTINGS if not os.path.exists(raw_of(p[3], p[2]))]
    commons = commons_urls([p[1] for p in todo if p[0] == "commons"]) if any(p[0] == "commons" for p in todo) else {}
    for src, ref, title, artist, *_ in todo:   # 只下缓存里缺的，Commons 对重复请求会 429
        url = commons.get(ref) if src == "commons" else museum_url(src, ref)
        if not url:
            sys.exit(f"找不到图源: {src} {ref}")
        data = fetch(url)
        open(raw_of(artist, title), "wb").write(data)   # 先下完再落盘：中途失败不留空文件
        print("下载", artist, title, f"{len(data)//1024} KB")
        time.sleep(3 if src == "commons" else 0.5)
    files = []
    for src, ref, title, artist, year, museum, intro in PAINTINGS:
        img = Image.open(raw_of(artist, title)).convert("RGB")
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
