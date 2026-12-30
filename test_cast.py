import ipaddress
import json
import os
import socket
import sys
import urllib.request as req
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape


def host():
    addr = os.getenv("LAN")
    if not addr:
        from pathlib import Path

        env = Path(__file__).with_name(".env")
        if env.is_file():
            addr = next(
                (
                    s.split("=", 1)[1].strip()
                    for s in env.read_text().splitlines()
                    if s.startswith("LAN=")
                ),
                None,
            )
    if not addr:
        raise SystemExit("Set LAN in the environment or .env")
    return str(ipaddress.IPv4Address(addr))


def server_url():
    return f"http://{host()}:18765"


def control(action, **params):
    service = "urn:schemas-upnp-org:service:AVTransport:1"
    data = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in params.items())
    xml = f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><u:{action} xmlns:u="{service}"><InstanceID>0</InstanceID>{data}</u:{action}></s:Body></s:Envelope>'
    return req.urlopen(
        req.Request(
            server_url() + "/AVTransport",
            xml.encode(),
            {"SOAPAction": f'"{service}#{action}"', "Content-Type": "text/xml"},
        ),
        timeout=6,
    ).read()


def status():
    print(json.load(req.urlopen(server_url() + "/status", timeout=3)))


if __name__ == "__main__":
    ip_host = host()
    base = server_url()
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "discover":
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((ip_host, 18766))
        ip = s.getsockname()[0]
        s.close()
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind((ip, 0))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
        s.settimeout(4)
        s.sendto(
            b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n',
            ("239.255.255.250", 1900),
        )
        while True:
            raw = s.recv(4096)
            if base.encode() in raw:
                break
        print(raw)
        for f in ["desc", "AVTransport", "RenderingControl", "ConnectionManager"]:
            ET.fromstring(req.urlopen(base + "/" + f + ".xml").read())
    elif action in ("demo", "hls"):
        control(
            "SetAVTransportURI",
            CurrentURI=base + ("/demo.mp4" if action == "demo" else "/demo.m3u8"),
            CurrentURIMetaData="",
        )
        control("Play", Speed=1)
    elif action == "Seek":
        control("Seek", Unit="REL_TIME", Target="00:00:06")
    elif action != "status":
        control(action)
    status()
