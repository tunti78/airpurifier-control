# -*- coding: utf-8 -*-
"""Netzwerksuche nach Dyson-Luftreinigern fuer AirPurifier Control.

1. mDNS/DNS-SD: PTR-Abfrage fuer _dyson_mqtt._tcp.local per UDP-Multicast 224.0.0.251:5353
   (eigener minimaler DNS-Parser, nur Standardbibliothek, Python 2.7 und 3).
2. Fallback: TCP-Scan auf Port 1883 im eigenen /24-Subnetz.

Lizenz: GPLv3 (wie das Gesamtprojekt).
"""
import socket
import struct
import threading
import time

MDNS_ADDR = "224.0.0.251"
MDNS_PORT = 5353
SERVICE = "_dyson_mqtt._tcp.local"

# Produkttyp (MQTT-Topic) -> Modell. 664 wird von BP04 und BP03 genutzt -> BP04 vorbelegen.
TYPE_TO_MODEL = {
    "664": "BP04", "438": "TP04", "527": "HP04", "520": "DP04", "438E": "TP07",
    "438K": "TP09", "527E": "HP07", "527K": "HP09", "358": "PH01", "358E": "PH03", "358K": "PH04",
}

MODEL_NAMES = {
    "BP04": "Purifier Big+Quiet Formaldehyde",
    "BP03": "Purifier Big+Quiet Formaldehyde",
    "TP04": "Pure Cool",
    "HP04": "Pure Hot+Cool",
    "DP04": "Pure Cool",
    "TP07": "Purifier Cool",
    "TP09": "Purifier Cool Formaldehyde",
    "HP07": "Purifier Hot+Cool",
    "HP09": "Purifier Hot+Cool Formaldehyde",
    "PH01": "Pure Humidify+Cool",
    "PH03": "Purifier Humidify+Cool",
    "PH04": "Purifier Humidify+Cool Formaldehyde",
}


def model_label(model, product_type=""):
    if model and model in MODEL_NAMES:
        return "%s - %s" % (model, MODEL_NAMES[model])
    if product_type:
        return "Produkttyp %s" % product_type
    return "Unbekanntes Modell"


def _to_text(b):
    if isinstance(b, bytes):
        try:
            return b.decode("utf-8")
        except UnicodeDecodeError:
            return b.decode("latin-1")
    return b


def build_query(service=SERVICE, unicast=True):
    """DNS-Abfrage (PTR) fuer den Dienstnamen. unicast=True setzt das QU-Bit."""
    header = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0)
    q = b""
    for label in service.rstrip(".").split("."):
        lb = label.encode("utf-8")
        q += struct.pack("!B", len(lb)) + lb
    q += b"\x00"
    q += struct.pack("!HH", 12, 0x8001 if unicast else 0x0001)
    return header + q


def read_name(data, off):
    """Liest einen DNS-Namen ab off; folgt Kompressionszeigern. Gibt (name, naechster_offset) zurueck."""
    labels = []
    jumped = False
    next_off = None
    hops = 0
    while True:
        if off >= len(data):
            raise ValueError("Name ausserhalb des Pakets")
        l = bytearray(data)[off]
        if l == 0:
            off += 1
            break
        if l & 0xC0 == 0xC0:
            if off + 1 >= len(data):
                raise ValueError("Zeiger unvollstaendig")
            ptr = ((l & 0x3F) << 8) | bytearray(data)[off + 1]
            if not jumped:
                next_off = off + 2
            jumped = True
            off = ptr
            hops += 1
            if hops > 32:
                raise ValueError("Zeiger-Schleife")
            continue
        if l & 0xC0:
            raise ValueError("ungueltige Label-Laenge")
        off += 1
        labels.append(_to_text(bytes(bytearray(data)[off:off + l])))
        off += l
    if not jumped:
        next_off = off
    return ".".join(labels), next_off


def parse_records(data):
    """Zerlegt ein DNS/mDNS-Paket in Records (answer + authority + additional)."""
    if len(data) < 12:
        raise ValueError("Paket zu kurz")
    _id, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", bytes(bytearray(data)[:12]))
    off = 12
    for _ in range(qd):
        _n, off = read_name(data, off)
        off += 4
    records = []
    for _ in range(an + ns + ar):
        name, off = read_name(data, off)
        if off + 10 > len(data):
            raise ValueError("Record-Kopf unvollstaendig")
        rtype, rclass, ttl, rdlen = struct.unpack("!HHIH", bytes(bytearray(data)[off:off + 10]))
        off += 10
        rdata_off = off
        if off + rdlen > len(data):
            raise ValueError("Record-Daten unvollstaendig")
        rec = {"name": name, "type": rtype, "ttl": ttl}
        if rtype == 12:  # PTR
            rec["ptr"], _ = read_name(data, rdata_off)
        elif rtype == 33:  # SRV
            prio, weight, port = struct.unpack("!HHH", bytes(bytearray(data)[rdata_off:rdata_off + 6]))
            target, _ = read_name(data, rdata_off + 6)
            rec["port"] = port
            rec["target"] = target
        elif rtype == 1 and rdlen == 4:  # A
            rec["ip"] = ".".join(str(b) for b in bytearray(data)[rdata_off:rdata_off + 4])
        elif rtype == 16:  # TXT
            txt = {}
            p = rdata_off
            end = rdata_off + rdlen
            while p < end:
                l = bytearray(data)[p]
                item = _to_text(bytes(bytearray(data)[p + 1:p + 1 + l]))
                p += 1 + l
                if "=" in item:
                    k, v = item.split("=", 1)
                    txt[k] = v
            rec["txt"] = txt
        records.append(rec)
        off += rdlen
    return records


def split_instance(instance):
    """'664_ABC-XX-XXXXXXX' -> ('664', 'ABC-XX-XXXXXXX'); Instanz ohne '_' -> ('', instanz)."""
    inst = instance
    suffix = "." + SERVICE
    if inst.lower().endswith(suffix.lower()):
        inst = inst[:len(inst) - len(suffix)]
    inst = inst.strip()
    if "_" in inst:
        ptype, serial = inst.split("_", 1)
        return ptype.strip().upper(), serial.strip().upper()
    return "", inst.upper()


def devices_from_records(records):
    """Fuehrt PTR/SRV/TXT/A-Records zu Geraeten zusammen."""
    instances = []
    srv = {}
    txt = {}
    a = {}
    for r in records:
        if r["type"] == 12 and r["name"].lower().rstrip(".") == SERVICE and r.get("ptr"):
            if r["ptr"] not in instances:
                instances.append(r["ptr"])
        elif r["type"] == 33:
            srv[r["name"].lower()] = r
        elif r["type"] == 16:
            txt[r["name"].lower()] = r.get("txt") or {}
        elif r["type"] == 1 and r.get("ip"):
            a[r["name"].lower()] = r["ip"]
    # Geraete, die nur per SRV antworten (ohne PTR), ebenfalls aufnehmen
    for r in records:
        if r["type"] == 33 and r["name"].lower().endswith("." + SERVICE):
            if r["name"] not in instances:
                instances.append(r["name"])
    out = []
    for inst in instances:
        ptype, serial = split_instance(inst)
        s = srv.get(inst.lower())
        ip = ""
        port = 1883
        if s:
            port = s.get("port") or 1883
            ip = a.get(s.get("target", "").lower(), "")
        model = TYPE_TO_MODEL.get(ptype, "")
        out.append({
            "instance": inst,
            "serial": serial,
            "product_type": ptype,
            "model": model,
            "label": model_label(model, ptype),
            "ip": ip,
            "port": port,
            "txt": txt.get(inst.lower(), {}),
            "source": "mdns",
        })
    return out


def _collect_mdns(sock, timeout, send_fn, repeats=3, interval=0.7):
    packets = []
    start = time.time()
    end = start + timeout
    sent = 0
    next_send = start
    sock.settimeout(0.25)
    while time.time() < end:
        now = time.time()
        if sent < repeats and now >= next_send:
            try:
                send_fn(sock)
            except Exception:
                pass
            sent += 1
            next_send = now + interval
        try:
            data, addr = sock.recvfrom(9000)
        except socket.timeout:
            continue
        except Exception:
            break
        if len(data) >= 12 and (bytearray(data)[2] & 0x80):
            packets.append((data, addr[0]))
    return packets


def _devices_from_packets(packets):
    found = {}
    for data, src in packets:
        try:
            devs = devices_from_records(parse_records(data))
        except Exception:
            continue
        for d in devs:
            key = d["instance"].lower()
            old = found.get(key)
            if old is None:
                d["responder"] = src
                found[key] = d
            else:
                for k in ("ip", "serial", "product_type", "model"):
                    if not old.get(k) and d.get(k):
                        old[k] = d[k]
                if d.get("txt") and not old.get("txt"):
                    old["txt"] = d["txt"]
    for d in found.values():
        if not d.get("ip"):
            d["ip"] = d.get("responder", "")
    return list(found.values())


def _ephemeral_socket():
    # Eigener UDP-Port ungleich 5353. avahi-daemon belegt 5353; Antworten an 5353
    # landen dann oft dort. Von einem anderen Quellport antwortet das Geraet
    # laut RFC 6762 per Unicast an genau diesen Port.
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    except Exception:
        pass
    sock.bind(("", 0))
    return sock


def mdns_discover(timeout=3.0, service=SERVICE):
    sock = None
    packets = []
    try:
        sock = _ephemeral_socket()
        query = build_query(service, True)

        def send(s):
            s.sendto(query, (MDNS_ADDR, MDNS_PORT))

        packets = _collect_mdns(sock, timeout, send, repeats=3, interval=0.6)
    except Exception:
        packets = []
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return _devices_from_packets(packets)


def mdns_query_host(ip, timeout=2.0, service=SERVICE):
    sock = None
    packets = []
    try:
        sock = _ephemeral_socket()
        query = build_query(service, True)

        def send(s):
            s.sendto(query, (ip, MDNS_PORT))

        packets = _collect_mdns(sock, timeout, send, repeats=2, interval=0.5)
    except Exception:
        packets = []
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    devs = _devices_from_packets(packets)
    out = []
    for d in devs:
        if not d.get("ip") or d.get("ip") == ip or d.get("responder") == ip:
            d["ip"] = ip
            out.append(d)
    return out


def local_ip():
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return ""
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass


def port_scan(port=1883, timeout=0.4, workers=64, subnet_ip=None):
    """Prueft alle Adressen des eigenen /24-Netzes auf einen offenen TCP-Port."""
    ip = subnet_ip or local_ip()
    parts = ip.split(".")
    if len(parts) != 4:
        return []
    base = ".".join(parts[:3])
    targets = ["%s.%d" % (base, i) for i in range(1, 255) if "%s.%d" % (base, i) != ip]
    open_hosts = []
    lock = threading.Lock()
    idx = [0]

    def worker():
        while True:
            with lock:
                if idx[0] >= len(targets):
                    return
                host = targets[idx[0]]
                idx[0] += 1
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.settimeout(timeout)
                if s.connect_ex((host, port)) == 0:
                    with lock:
                        open_hosts.append(host)
            except Exception:
                pass
            finally:
                try:
                    s.close()
                except Exception:
                    pass

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(timeout * 255 / workers + 10)
    open_hosts.sort(key=lambda h: int(h.split(".")[3]))
    return open_hosts


def discover(mdns_timeout=3.0, do_scan=True):
    """mDNS, sonst Portscan und gezielte Unicast-mDNS-Anfrage an Hosts mit Port 1883."""
    devices = mdns_discover(mdns_timeout)
    if not devices:
        devices = mdns_discover(mdns_timeout)
    if devices:
        return devices, "mdns"
    if do_scan:
        hosts = port_scan()
        out = []
        identified = False
        for h in hosts:
            extra = []
            try:
                extra = mdns_query_host(h, 2.0)
            except Exception:
                extra = []
            if extra:
                identified = True
                for d in extra:
                    d["ip"] = h
                    d["source"] = "mdns"
                    out.append(d)
            else:
                out.append({"instance": "", "serial": "", "product_type": "", "model": "",
                            "label": "MQTT-Geraet (Port 1883)", "ip": h, "port": 1883, "txt": {}, "source": "scan"})
        if identified:
            return out, "mdns"
        return out, "scan"
    return [], "mdns"
