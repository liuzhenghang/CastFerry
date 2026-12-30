"""CastFerry | one DLNA renderer per home cinema."""

import contextlib
import http.client
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import preferences as prefs

if not os.getenv("LAN"):
    raise SystemExit("Set LAN to the server IPv4 address in .env or your environment.")
IP = str(ipaddress.IPv4Address(os.environ["LAN"]))
NET = ipaddress.ip_network(IP + "/" + os.getenv("LAN_PREFIX", "24"), strict=False)
BASE = "http://" + IP + ":18765"

CFG = prefs.load()
NAME = CFG["name"]
UID = "uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, BASE))
ROOT = Path(tempfile.mkdtemp())
LOCK = threading.RLock()
SECRET = secrets.token_hex(16)
sources = {}


def spawn(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def validate(url):
    u = urlsplit(url)
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username is not None
        or re.search(r"[\x00-\x20\\]", url)
    ):
        raise ValueError()
    return u


# Only the local media worker can use these short-lived source handles.
def proxy_url(url):
    key = uuid.uuid5(uuid.NAMESPACE_URL, url).hex
    if len(sources) > 24000 and key not in sources:
        raise ValueError()
    sources[key] = url
    ext = Path(urlsplit(url).path).suffix
    if ext.lower() not in (
        ".m3u8",
        ".m3u",
        ".mp4",
        ".m4s",
        ".aac",
        ".mp3",
        ".mkv",
        ".flv",
        ".webm",
        ".key",
        ".vtt",
        ".m4a",
        ".mov",
        ".ts",
    ):
        ext = ".ts"
    return "http://127.0.0.1:18765/" + SECRET + "/" + key + ext


pool = ThreadPoolExecutor(3)
ahead = {}
cache = {}


def warm(url):
    # Use the same HTTP validation, redirect handling and headers as foreground reads.
    import urllib.request

    with urllib.request.urlopen(
        urllib.request.Request(proxy_url(url), headers={"X-Warm": "1"}), timeout=18
    ) as resp:
        data = resp.read(16777217)
        if len(data) <= 16777216:
            return data


def cached(h, url):
    if url in ahead and h.headers.get("Range", "bytes=0-") == "bytes=0-":
        job = cache.pop(url, None)
        for nxt in ahead[url]:
            if len(cache) >= 4:
                cache.pop(next(iter(cache))).cancel()
            if nxt not in cache:
                cache[nxt] = pool.submit(warm, nxt)
        if job:
            try:
                data = job.result(timeout=15)
                if data:
                    return h.reply(data, "video/mp2t")
            except Exception:
                pass
    return relay(h, url)


def relay(h, url):
    for _ in range(6):
        u = validate(url)
        cls = (
            http.client.HTTPSConnection
            if u.scheme == "https"
            else http.client.HTTPConnection
        )
        conn = cls(u.hostname, u.port, timeout=12)
        headers = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36"
        }
        if u.hostname.endswith((".bilivideo.com", ".bilivideo.cn", ".bilibili.com")):
            headers["Referer"] = "https://www.bilibili.com/"
        if "Range" in h.headers:
            headers["Range"] = h.headers["Range"]
        conn.request(
            "GET",
            u._replace(scheme="", netloc="", fragment="").geturl() or "/",
            headers=headers,
        )
        with contextlib.closing(conn), conn.getresponse() as r:
            if r.status in [301, 302, 303, 307, 308]:
                url = urljoin(url, r.getheader("Location"))
                continue
            if r.status not in (200, 206):
                print("upstream", r.status)
                return h.send_error(r.status)
            first = r.read(10)
            if first.lstrip().startswith(b"#EXTM3U"):
                body = (first + r.read(4194304)).decode("utf-8-sig")
                if (
                    "#EXTINF" in body
                    and "#EXT-X-BYTERANGE" not in body
                    and "#EXT-X-MAP" not in body
                ):
                    segments = [
                        urljoin(url, x.strip())
                        for x in body.splitlines()
                        if x.strip() and not x.startswith("#")
                    ]
                    if len(segments) < 20000:
                        for i, item in enumerate(segments):
                            ahead[item] = segments[i + 1 : i + 3]

                def link(s):
                    return proxy_url(urljoin(url, s))

                lines = [
                    re.sub(r'URI="([^"]+)"', lambda m: 'URI="' + link(m[1]) + '"', s)
                    if s.startswith("#") or not s.strip()
                    else link(s.strip())
                    for s in body.splitlines()
                ]
                return h.reply("\n".join(lines) + "\n", "application/vnd.apple.mpegurl")
            h.send_response(r.status)
            for k in [
                "Content-Type",
                "Content-Length",
                "Content-Range",
                "Accept-Ranges",
            ]:
                if r.getheader(k):
                    h.send_header(k, r.getheader(k))
            h.end_headers()
            h.wfile.write(first)
            return shutil.copyfileobj(r, h.wfile, 65536)
    h.send_error(502)


class Session:
    uri = ""
    title = ""
    ready = 0
    hold = False
    seen = 0
    active = CFG
    info = {}
    state = "STOPPED"
    proc = None
    gen = int(time.time()) % 1000000000
    volume = 100
    muted = False
    offset = duration = position = 0
    message = ""
    mode = ""
    metrics = {}

    def collect(self, p):
        values = {}
        for line in p.stdout:
            k, _, v = line.decode(errors="ignore").strip().partition("=")
            if k in ("frame", "fps", "speed", "drop_frames", "out_time", "dup_frames"):
                values[k] = v.strip()
            if k == "progress" and self.proc is p:
                self.metrics = values.copy()

    def stop(self):
        self.gen += 1
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        self.metrics = {}
        self.proc = None
        self.state = "STOPPED"
        self.message = ""
        self.position = 0
        sources.clear()
        ahead.clear()
        for f in list(cache.values()):
            f.cancel()
        cache.clear()
        self.ready = 0
        self.hold = False
        for d in ROOT.iterdir():
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)

    def start(self, at=0):
        self.active = CFG
        self.info = {}
        self.stop()
        self.offset = self.position = at
        self.duration = 0
        self.state = "TRANSITIONING"
        self.mode = "分析片源"
        spawn(self.run, self.gen, self.uri, at, self.active)

    def run(self, g, url, at, cfg):
        RATE, CODEC = cfg["rate"], cfg["codec"]
        H, limit = cfg["height"], cfg["fps"]
        W = {1080: 1920, 720: 1280, 480: 854}[H]
        try:
            src = proxy_url(url)
            inp = [
                "-protocol_whitelist",
                "http,tcp,crypto",
                "-format_whitelist",
                "mov,matroska,webm,mpegts,hls,flv,mpeg,aac,mp3,ogg,avi",
                "-rw_timeout",
                "18000000",
                "-i",
                src,
            ]
            info = json.loads(
                subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_streams",
                        "-show_format",
                        "-of",
                        "json",
                    ]
                    + inp,
                    stderr=subprocess.DEVNULL,
                    timeout=25,
                )
            )
            v = next(x for x in info["streams"] if x["codec_type"] == "video")
            w, h = v["width"], v["height"]
            fps = v.get("avg_frame_rate", "0/1").split("/")
            hz = float(fps[0]) / max(1, float(fps[-1]))
            duration = float(info["format"].get("duration", 0))
            hdr = v.get("color_transfer") in ("smpte2084", "arib-std-b67")
            direct = (
                v["codec_name"] == CODEC
                and w <= W
                and h <= H
                and 0 < hz <= limit
                and not hdr
                and v.get("pix_fmt") == "yuv420p"
                and 0 < int(info["format"].get("bit_rate", 0)) <= RATE * 1000000
                and cfg["copy"]
            )
            scale = f"scale=w='min(iw,{W})':h='min(ih,{H})':force_original_aspect_ratio=decrease:force_divisible_by=2"
            filters = ([f"fps={limit}"] if hz > limit else []) + [scale]
            if hdr:
                filters += [
                    "zscale=t=linear:npl=100",
                    "format=gbrpf32le",
                    "zscale=p=bt709",
                    "tonemap=hable:desat=0",
                    "zscale=t=bt709:m=bt709:r=tv",
                ]
            for mode in (
                (["copy"] if direct else [])
                + (["gpu", "encode"] if not hdr else ["encode"])
                + (["cpu"] if cfg["fallback"] else [])
            ):
                with LOCK:
                    if g != self.gen:
                        return
                    path = ROOT / str(g)
                    if path.exists():
                        shutil.rmtree(path)
                    path.mkdir()
                    gpu = mode in ("gpu", "encode")
                    cmd = [
                        "ffmpeg",
                        "-progress",
                        "pipe:1",
                        "-nostdin",
                        "-loglevel",
                        "error",
                        "-y",
                    ]
                    if gpu:
                        cmd += ["-vaapi_device", "/dev/dri/renderD128"]
                    if mode == "gpu":
                        cmd += ["-hwaccel", "vaapi", "-hwaccel_output_format", "vaapi"]
                    if at:
                        cmd += ["-ss", str(at)]
                    cmd += (
                        ["-readrate", "2.25", "-readrate_initial_burst", "5"]
                        + inp
                        + ["-map", "0:v:0", "-map", "0:a:0?", "-sn"]
                    )
                    if mode == "copy":
                        cmd += ["-c:v", "copy"]
                    else:
                        vf = filters + (
                            ["format=nv12", "hwupload"] if gpu else ["format=yuv420p"]
                        )
                        if mode == "gpu":
                            ratio = min(1, W / w, H / h)
                            vf = ([f"fps={limit}"] if hz > limit else []) + [
                                f"scale_vaapi=w={int(w * ratio) // 2 * 2}:h={int(h * ratio) // 2 * 2}:format=nv12"
                            ]
                        cmd += [
                            "-vf",
                            ",".join(vf),
                            "-c:v",
                            CODEC + "_vaapi"
                            if gpu
                            else ("libx264" if CODEC == "h264" else "libx265"),
                        ]
                        if not gpu:
                            cmd += ["-preset", "ultrafast", "-threads", "3"]
                        cmd += [
                            "-b:v",
                            f"{RATE}M",
                            "-maxrate",
                            f"{RATE + 3}M",
                            "-bufsize",
                            f"{RATE * 2}M",
                            "-force_key_frames",
                            "expr:gte(t,n_forced*2)",
                        ]
                    cmd += [
                        "-c:a",
                        "aac",
                        "-ac",
                        "2",
                        "-ar",
                        "48000",
                        "-b:a",
                        str(cfg["audio"]) + "k",
                        "-f",
                        "hls",
                        "-hls_time",
                        "2",
                        "-hls_list_size",
                        "12",
                        "-hls_flags",
                        "delete_segments+temp_file",
                        "index.m3u8",
                    ]
                    self.mode = (
                        f"{w}×{h} {v['codec_name']}   →   "
                        + dict(
                            copy="视频直通",
                            gpu="VAAPI 硬解硬编",
                            encode="VAAPI 硬编",
                            cpu="CPU 转码",
                        )[mode]
                    )
                    self.duration = duration
                    print(self.mode, flush=True)
                    p = self.proc = subprocess.Popen(
                        cmd, cwd=path, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
                    )
                    prefs.pin(p, cfg["cores"])
                    self.info = dict(
                        width=w,
                        height=h,
                        fps=round(hz, 2),
                        codec=v["codec_name"],
                        engine=mode,
                    )
                    spawn(self.collect, p)
                    last_segment = -1
                    self.seen = time.monotonic()
                while p.poll() is None:
                    time.sleep(0.3)
                    with LOCK:
                        if g != self.gen:
                            return
                        index = path / "index.m3u8"
                        if index.exists():
                            if self.state == "TRANSITIONING":
                                self.state = "PLAYING"
                            for dt, n in re.findall(
                                r"#EXTINF:([\d.]+),[^\n]*\nindex(\d+)\.ts",
                                index.read_text(),
                            ):
                                if int(n) > last_segment:
                                    last_segment = int(n)
                                    self.ready += float(dt)
                            lead = self.ready + self.offset - self.position
                            if self.state == "PLAYING" and p.poll() is None:
                                if self.hold and (
                                    lead < 8 or time.monotonic() - self.seen > 10
                                ):
                                    p.send_signal(signal.SIGCONT)
                                    self.hold = False
                                elif (
                                    not self.hold
                                    and lead >= 13
                                    and time.monotonic() - self.seen <= 10
                                ):
                                    p.send_signal(signal.SIGSTOP)
                                    self.hold = True
                with LOCK:
                    if self.gen != g:
                        return
                    if not p.returncode and (path / "index.m3u8").exists():
                        if self.state == "TRANSITIONING":
                            self.state = "PLAYING"
                        if self.duration:
                            self.ready = max(self.ready, self.duration - self.offset)
                        return
                    if self.state != "TRANSITIONING":
                        break
                    print("fallback", mode, p.returncode)
            raise RuntimeError()
        except Exception as e:
            with LOCK:
                if g == self.gen:
                    self.stop()
                    self.message = "无法读取或转码片源，请更换清晰度或重新投屏"
                    print("failed", type(e).__name__)

    def control(self, action, arg=""):
        if action == "Volume":
            self.volume = min(100, max(0, int(arg)))
            self.muted = False
        elif action == "Mute":
            self.muted = not self.muted
        elif action == "Stop":
            self.stop()
        elif action == "Pause" and self.state == "PLAYING":
            if self.proc.poll() is None:
                self.proc.send_signal(signal.SIGSTOP)
            self.state = "PAUSED_PLAYBACK"
        elif action == "Play":
            if self.state == "PAUSED_PLAYBACK":
                if self.proc.poll() is None:
                    self.proc.send_signal(signal.SIGCONT)
                self.hold = False
                self.state = "PLAYING"
            elif self.state == "STOPPED" and self.uri:
                self.start()
        elif action == "Seek" and self.uri:
            h, m, s = arg.split(":")
            target = max(0, int(h) * 3600 + int(m) * 60 + int(float(s)))
            if self.duration:
                target = min(target, max(0, int(self.duration) - 1))
            self.start(target)


S = Session()

AV = "AVTransport"
RC = "RenderingControl"
CM = "ConnectionManager"
DEVICE = "urn:schemas-upnp-org:device:MediaRenderer:1"
services = {k: "urn:schemas-upnp-org:service:" + k + ":1" for k in [AV, RC, CM]}
targets = ["upnp:rootdevice", UID, DEVICE, *services.values()]
actions = {
    AV: dict(
        SetAVTransportURI="InstanceID CurrentURI CurrentURIMetaData",
        Play="InstanceID Speed",
        Stop="InstanceID",
        Pause="InstanceID",
        Seek="InstanceID Unit Target",
        GetTransportInfo="InstanceID :CurrentTransportState CurrentTransportStatus CurrentSpeed",
        GetPositionInfo="InstanceID :Track TrackDuration TrackMetaData TrackURI RelTime AbsTime RelCount AbsCount",
        GetMediaInfo="InstanceID :NrTracks MediaDuration CurrentURI CurrentURIMetaData NextURI NextURIMetaData PlayMedium RecordMedium WriteStatus",
        GetCurrentTransportActions="InstanceID :Actions",
    ),
    RC: dict(
        GetVolume="InstanceID Channel :CurrentVolume",
        SetVolume="InstanceID Channel DesiredVolume",
        GetMute="InstanceID Channel :CurrentMute",
        SetMute="InstanceID Channel DesiredMute",
    ),
    CM: dict(
        GetProtocolInfo=":Source Sink",
        GetCurrentConnectionIDs=":ConnectionIDs",
        GetCurrentConnectionInfo="ConnectionID :RcsID AVTransportID ProtocolInfo PeerConnectionManager PeerConnectionID Direction Status",
    ),
}


def tags(**kw):
    return "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in kw.items())


xml = '<?xml version="1.0" encoding="utf-8"?>'
spec = "<specVersion><major>1</major><minor>0</minor></specVersion>"
desc = (
    xml
    + '<root xmlns="urn:schemas-upnp-org:device-1-0">'
    + spec
    + "<URLBase>"
    + BASE
    + "/</URLBase><device>"
    + tags(
        deviceType=DEVICE,
        friendlyName=NAME,
        manufacturer="CastFerry",
        modelName="CastFerry TV",
        UDN=UID,
    )
    + "<serviceList>"
    + "".join(
        "<service>"
        + tags(
            serviceType=v,
            serviceId="urn:upnp-org:serviceId:" + k,
            SCPDURL="/" + k + ".xml",
            controlURL="/" + k,
            eventSubURL="/events/" + k,
        )
        + "</service>"
        for k, v in services.items()
    )
    + "</serviceList></device></root>"
)


def scpd(k):
    table = {}
    body = ""
    for action, args in actions[k].items():
        body += "<action>" + tags(name=action) + "<argumentList>"
        for i, group in enumerate(args.split(":")):
            for name in group.split():
                var = "A_ARG_TYPE_" + name
                body += (
                    "<argument>"
                    + tags(
                        name=name, direction=["in", "out"][i], relatedStateVariable=var
                    )
                    + "</argument>"
                )
                table[var] = (
                    "ui4"
                    if name in ["InstanceID", "Track", "NrTracks"]
                    else "ui2"
                    if name.endswith("Volume")
                    else "boolean"
                    if name.endswith("Mute")
                    else "string"
                )
        body += "</argumentList></action>"
    return (
        xml
        + '<scpd xmlns="urn:schemas-upnp-org:service-1-0">'
        + spec
        + "<actionList>"
        + body
        + "</actionList><serviceStateTable>"
        + "".join(
            '<stateVariable sendEvents="no">'
            + tags(name=n, dataType=t)
            + "</stateVariable>"
            for n, t in table.items()
        )
        + "</serviceStateTable></scpd>"
    )


def clock(s):
    return "%02d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)


def soap(k, a, p):
    if a not in actions[k]:
        raise ValueError()
    if a == "SetAVTransportURI":
        uri = p["CurrentURI"]
        if uri:
            validate(uri)
        S.stop()
        S.uri = uri
        S.title = prefs.title(p.get("CurrentURIMetaData", ""), uri)
        S.duration = 0
    elif a in ["Stop", "Pause", "Play", "Seek"]:
        S.control(a, p.get("Target"))
    elif a == "SetVolume":
        S.volume = max(0, min(100, int(p["DesiredVolume"])))
    elif a == "SetMute":
        S.muted = p["DesiredMute"].lower() in ["true", "1"]
    elif a == "GetVolume":
        return tags(CurrentVolume=S.volume)
    elif a == "GetMute":
        return tags(CurrentMute=int(S.muted))
    elif a == "GetTransportInfo":
        return tags(
            CurrentTransportState=S.state,
            CurrentTransportStatus="ERROR_OCCURRED" if S.message else "OK",
            CurrentSpeed=1,
        )
    elif a == "GetPositionInfo":
        return tags(
            Track=1,
            TrackDuration=clock(S.duration),
            TrackMetaData="",
            TrackURI=S.uri,
            RelTime=clock(S.position),
            AbsTime=clock(S.position),
            RelCount=0,
            AbsCount=0,
        )
    elif a == "GetMediaInfo":
        return tags(
            NrTracks=1,
            MediaDuration=clock(S.duration),
            CurrentURI=S.uri,
            CurrentURIMetaData="",
            NextURI="",
            NextURIMetaData="",
            PlayMedium="NETWORK",
            RecordMedium="NOT_IMPLEMENTED",
            WriteStatus="NOT_IMPLEMENTED",
        )
    elif a == "GetProtocolInfo":
        return tags(
            Source="",
            Sink=",".join(
                "http-get:*:" + t + ":*"
                for t in [
                    "video/mp4",
                    "video/mpeg",
                    "application/vnd.apple.mpegurl",
                    "application/x-mpegURL",
                    "video/x-matroska",
                    "video/*",
                    "*",
                ]
            ),
        )
    elif a == "GetCurrentConnectionIDs":
        return tags(ConnectionIDs=0)
    elif a == "GetCurrentConnectionInfo":
        return tags(
            RcsID=0,
            AVTransportID=0,
            ProtocolInfo="",
            PeerConnectionManager="",
            PeerConnectionID=-1,
            Direction="Input",
            Status="OK",
        )
    elif a == "GetCurrentTransportActions":
        return tags(Actions="Play,Pause,Stop,Seek")
    return ""


def udp(discovery):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("", 18766 if discovery else 1900))
    group = "239.255.255.250"
    if not discovery:
        sock.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_ADD_MEMBERSHIP,
            socket.inet_aton(group) + socket.inet_aton(IP),
        )
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(IP))
    sock.settimeout(2)
    last = 0
    while True:
        try:
            if not discovery and time.time() - last > 40:
                last = time.time()
                for t in targets:
                    sock.sendto(
                        (
                            "NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nNTS: ssdp:alive\r\nNT: "
                            + t
                            + advert(t)
                        ).encode(),
                        (group, 1900),
                    )
            data, peer = sock.recvfrom(4096)
            if ipaddress.ip_address(peer[0]) not in NET:
                continue
            if discovery:
                if data == b"CASTFERRY/1":
                    sock.sendto(b"CASTFERRY/1 18765", peer)
            elif data.startswith(b"M-SEARCH"):
                for t in targets:
                    if (
                        t.encode().lower() in data.lower()
                        or b"ssdp:all" in data.lower()
                    ):
                        sock.sendto(
                            (
                                "HTTP/1.1 200 OK\r\nEXT:\r\nST: " + t + advert(t)
                            ).encode(),
                            peer,
                        )
        except OSError:
            pass


def advert(t):
    usn = UID if t == UID else UID + "::" + t
    return f"\r\nUSN: {usn}\r\nLOCATION: {BASE}/desc.xml\r\nCACHE-CONTROL: max-age=120\r\nSERVER: Linux/5 UPnP/1.0 CastFerry/2.0\r\n\r\n"


# GENA callback targets must match the subscribing LAN client.
subscriptions = {}


def notify(sid, url, seq, payload):
    try:
        with contextlib.closing(
            http.client.HTTPConnection(url.hostname, url.port, timeout=3)
        ) as c:
            c.request(
                "NOTIFY",
                url._replace(scheme="", netloc="", fragment="").geturl() or "/",
                payload.encode(),
                {
                    "NT": "upnp:event",
                    "NTS": "upnp:propchange",
                    "SID": sid,
                    "SEQ": str(seq),
                    "Content-Type": "text/xml; charset=utf-8",
                },
            )
            c.getresponse().read(256)
    except Exception:
        pass


def events():
    while True:
        time.sleep(0.5)
        with LOCK:
            for sid, (expiry, url, k, seq, previous) in list(subscriptions.items()):
                if time.time() > expiry:
                    del subscriptions[sid]
                    continue
                if k == CM:
                    data = (
                        soap(k, "GetProtocolInfo", {})
                        .replace("Source>", "SourceProtocolInfo>")
                        .replace("Sink>", "SinkProtocolInfo>")
                    )
                    data += tags(CurrentConnectionIDs=0)
                else:
                    if k == AV:
                        values = dict(
                            TransportState=S.state,
                            TransportStatus="ERROR_OCCURRED" if S.message else "OK",
                            TransportPlaySpeed="1",
                            CurrentTrack=1,
                            CurrentTrackDuration=clock(S.duration),
                            CurrentTransportActions="Play,Pause,Stop,Seek",
                        )
                    else:
                        values = dict(Volume=S.volume, Mute=int(S.muted))
                    channel = ' channel="Master"' if k == RC else ""
                    ns = "AVT" if k == AV else "RCS"
                    items = "".join(
                        f'<{x}{channel} val="{y}"/>' for x, y in values.items()
                    )
                    data = tags(
                        LastChange=f'<Event xmlns="urn:schemas-upnp-org:metadata-1-0/{ns}/"><InstanceID val="0">{items}</InstanceID></Event>'
                    )
                if data != previous:
                    payload = (
                        xml
                        + '<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0"><e:property>'
                        + data
                        + "</e:property></e:propertyset>"
                    )
                    subscriptions[sid] = (expiry, url, k, seq + 1, data)
                    spawn(notify, sid, url, seq, payload)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, typ="text/xml; charset=utf-8", code=200):
        if isinstance(data, str):
            data = data.encode()
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        key = self.path.split("?")[0][1:]
        try:
            if self.client_address[0] == "127.0.0.1" and key.startswith(SECRET + "/"):
                return (relay if self.headers.get("X-Warm") else cached)(
                    self, sources[key.split("/")[1].split(".")[0]]
                )
            if key == "desc.xml":
                return self.reply(
                    desc.replace(
                        tags(friendlyName=NAME), tags(friendlyName=CFG["name"])
                    )
                )
            if key.endswith(".xml") and key[:-4] in services:
                return self.reply(scpd(key[:-4]))
            if key == "status":
                with LOCK:
                    data = dict(
                        app="CastFerry",
                        name=CFG["name"],
                        settings=CFG,
                        current=S.active,
                        stats=prefs.stats,
                        media=S.title,
                        source=S.info,
                        ready=round(S.ready, 2),
                        hold=S.hold,
                        offset=S.offset,
                        muted=S.muted,
                        level=S.volume,
                        state=S.state,
                        id=S.gen,
                        mode=S.mode,
                        ffmpeg=S.metrics,
                        message=S.message,
                        volume=0 if S.muted else S.volume,
                        rate=CFG["rate"],
                        codec=CFG["codec"],
                        duration=S.duration,
                        position=S.position,
                    )
                return self.reply(json.dumps(data), "application/json")
            if key == "CastFerry.m3u":
                playlist = f'#EXTM3U\n#EXTINF:-1 tvg-id="castferry",{CFG["name"]}\n{BASE}/live.m3u8\n'
                return self.reply(playlist, "audio/x-mpegurl; charset=utf-8")
            if key == "live.m3u8":
                data = (ROOT / str(S.gen) / "index.m3u8").read_text()
                return self.reply(
                    re.sub(r"(?m)^index", f"/{S.gen}/index", data),
                    "application/vnd.apple.mpegurl",
                )
            if re.fullmatch(r"\d+/index(\.m3u8|\d+\.ts)", key):
                return self.reply(
                    (ROOT / key).read_bytes(),
                    "video/mp2t"
                    if key.endswith(".ts")
                    else "application/vnd.apple.mpegurl",
                )
            if (
                re.fullmatch(r"demo(?:\.mp4|\.m3u8|\d+\.ts)", key)
                and self.client_address[0] == IP
            ):
                return self.reply(
                    (Path("/tmp") / key).read_bytes(),
                    mimetypes.guess_type(key)[0] or "video/mp2t",
                )
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except FileNotFoundError:
            self.send_error(404)
        except Exception as e:
            print("relay error", type(e).__name__)
            self.send_error(502)

    do_HEAD = do_GET

    def do_SUBSCRIBE(self):
        k = self.path.split("/")[-1]
        sid = self.headers.get("SID")
        try:
            with LOCK:
                if k not in services:
                    raise ValueError()
                if sid:
                    _, url, k, seq, data = subscriptions[sid]
                else:
                    if len(subscriptions) >= 48 or self.command == "UNSUBSCRIBE":
                        raise ValueError()
                    url = urlsplit(self.headers["CALLBACK"].strip("<>"))
                    sid = "uuid:" + str(uuid.uuid4())
                    seq, data = 0, None
                if (
                    url.scheme != "http"
                    or url.hostname != self.client_address[0]
                    or (url.port or 80) < 1024
                ):
                    raise ValueError()
                if self.command == "UNSUBSCRIBE":
                    del subscriptions[sid]
                else:
                    subscriptions[sid] = (time.time() + 300, url, k, seq, data)
            self.send_response(200)
            self.send_header("SID", sid)
            self.send_header("TIMEOUT", "Second-300")
            self.send_header("Content-Length", "0")
            self.end_headers()
        except Exception:
            self.send_error(412)

    do_UNSUBSCRIBE = do_SUBSCRIBE

    def do_POST(self):
        env = (
            xml
            + '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        )
        end = "</s:Body></s:Envelope>"
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 <= n <= 131072:
                raise ValueError()
            if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                raw = bytearray()
                while True:
                    size = int(self.rfile.readline(64).split(b";")[0], 16)
                    if size == 0:
                        break
                    if size < 0 or len(raw) + size > 131072:
                        raise ValueError()
                    raw.extend(self.rfile.read(size))
                    self.rfile.read(2)
            else:
                raw = self.rfile.read(n)
            if self.path == "/settings":
                global CFG
                if os.getenv("TV_IP") and self.client_address[0] != os.environ["TV_IP"]:
                    return self.send_error(403)
                with LOCK:
                    CFG = prefs.save(json.loads(raw))
                return self.reply(json.dumps(CFG), "application/json")
            if self.path == "/tv":
                req = json.loads(raw)
                with LOCK:
                    if req["id"] == S.gen:
                        if "position" in req:
                            S.seen = time.monotonic()
                            S.position = S.offset + max(0, int(req["position"]))
                        if "action" in req:
                            S.control(req["action"], req.get("arg", ""))
                return self.reply("ok", "text/plain")
            try:
                doc = ET.fromstring(raw.strip())
            except ET.ParseError:
                raw = re.sub(
                    rb"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[\da-fA-F]+;)",
                    b"&amp;",
                    raw,
                )
                doc = ET.fromstring(raw.strip())
            node = doc.find("{*}Body")[0]
            k = self.path[1:]
            a = node.tag.split("}")[-1]
            p = {x.tag.split("}")[-1]: x.text or "" for x in node}
            if a in ("Stop", "Play", "Pause", "SetAVTransportURI", "Seek"):
                print("control", a)
            with LOCK:
                result = soap(k, a, p)
            self.reply(
                env
                + f'<u:{a}Response xmlns:u="{services[k]}">'
                + result
                + f"</u:{a}Response>"
                + end
            )
        except Exception as exc:
            print("control error", type(exc).__name__)
            self.reply(
                env
                + '<s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>402</errorCode><errorDescription>Invalid Args</errorDescription></UPnPError></detail></s:Fault>'
                + end,
                code=500,
            )


class Server(ThreadingHTTPServer):
    def verify_request(self, sock, addr):
        sock.settimeout(20)
        return ipaddress.ip_address(addr[0]) in NET or addr[0] == "127.0.0.1"

    def handle_error(self, *args):
        pass


if __name__ == "__main__":
    server = Server(("", 18765), Handler)
    for d in (True, False):
        spawn(udp, d)
    spawn(events)
    spawn(prefs.sample, S)
    server.serve_forever()
