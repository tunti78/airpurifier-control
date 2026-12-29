#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
AirPurifier Control - lokaler Dienst (Web-App + MQTT + Schwellenwert-Automatik)
fuer Dyson-Luftreiniger. Inoffizielles Open-Source-Community-Projekt, keine
Verbindung zu Dyson. Lizenz: GPLv3.

Laeuft auf Python 2.7 (DreamOS OE 2.5) und Python 3, nur Standardbibliothek.
Startet auch ohne config.json im Setup-Modus.

Aufruf:
  python server.py                 # Normalbetrieb, liest /etc/airpurifier-control/config.json
  python server.py --mock          # ohne Geraet, simuliertes Geraet (UI-Test)
  python server.py --port 8099 --config /pfad/config.json --data-dir /pfad
"""
from __future__ import print_function

import datetime
import json
import os
import re
import socket
import struct
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import discovery
import qrcodegen

try:
    from BaseHTTPServer import BaseHTTPRequestHandler, HTTPServer
    from SocketServer import ThreadingMixIn
except ImportError:
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import ThreadingMixIn

try:
    import Queue as queue
except ImportError:
    import queue

try:
    text_type = unicode  # noqa: F821  (Python 2)
except NameError:
    text_type = str

try:
    from urllib import unquote, quote
except ImportError:
    from urllib.parse import unquote, quote

try:
    from urllib2 import urlopen
except ImportError:
    from urllib.request import urlopen


VERSION = "1.0.11"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")


def log(msg, *args):
    if args:
        try:
            msg = msg % args
        except Exception:
            msg = msg + " " + " ".join([str(a) for a in args])
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = u"[%s] %s" % (ts, msg if isinstance(msg, text_type) else msg.decode("utf-8", "replace"))
    try:
        sys.stdout.write(line + u"\n")
    except UnicodeEncodeError:
        sys.stdout.write(line.encode("utf-8") + b"\n")
    sys.stdout.flush()


def to_bytes(s):
    if isinstance(s, text_type):
        return s.encode("utf-8")
    return s


def to_text(s):
    if isinstance(s, text_type):
        return s
    return s.decode("utf-8", "replace")


def byte_at(buf, i):
    v = buf[i]
    if isinstance(v, int):
        return v
    return ord(v)


def utc_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def to_number(v):
    """Wandelt Dyson-Sensorwerte in float um; None bei OFF/INIT/FAIL/ungueltig."""
    if v is None:
        return None
    if isinstance(v, list):
        v = v[-1] if v else None
        if v is None:
            return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = to_text(v).strip()
    if s == "" or s.upper() in ("OFF", "INIT", "FAIL", "NONE", "INV", "----"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def state_value(state, key):
    """Liest ein Feld aus product-state; STATE-CHANGE liefert [alt, neu]."""
    if not state or key not in state:
        return None
    v = state[key]
    if isinstance(v, list):
        return v[-1] if v else None
    return v


# --------------------------------------------------------------------------
# MQTT 3.1.1 (minimal, nur stdlib)
# --------------------------------------------------------------------------

class MQTTError(Exception):
    pass


def encode_remaining_length(n):
    out = bytearray()
    while True:
        digit = n % 128
        n = n // 128
        if n > 0:
            digit |= 0x80
        out.append(digit)
        if n == 0:
            break
    return bytes(out)


def mqtt_string(s):
    b = to_bytes(s)
    return struct.pack("!H", len(b)) + b


def mqtt_client_id():
    """Client-ID fuer den lokalen Dyson-Broker.
    Der Broker lehnt Client-IDs mit mehr als 23 Zeichen mit CONNACK Code 2 (identifier rejected) ab.
    "apc-" + Prozess-ID bleibt immer deutlich darunter."""
    return "apc-%d" % (os.getpid() % 100000)


class MQTTClient(object):
    """Sehr kleiner MQTT-3.1.1-Client (QoS 0), blockierend mit Socket-Timeout."""

    def __init__(self, host, port, client_id, username=None, password=None, keepalive=30, timeout=10):
        self.host = host
        self.port = int(port)
        self.client_id = client_id
        self.username = username
        self.password = password
        self.keepalive = keepalive
        self.timeout = timeout
        self.sock = None
        self.buf = b""
        self.packet_id = 0
        self.send_lock = threading.Lock()

    def _next_packet_id(self):
        self.packet_id = (self.packet_id % 65535) + 1
        return self.packet_id

    def connect(self):
        self.close()
        s = socket.create_connection((self.host, self.port), self.timeout)
        s.settimeout(1.0)
        self.sock = s
        self.buf = b""
        flags = 0x02  # clean session
        payload = mqtt_string(self.client_id)
        if self.username is not None:
            flags |= 0x80
            payload += mqtt_string(self.username)
        if self.password is not None:
            flags |= 0x40
            payload += mqtt_string(self.password)
        vh = mqtt_string("MQTT") + struct.pack("!BBH", 4, flags, self.keepalive)
        body = vh + payload
        self._send(bytes(bytearray([0x10])) + encode_remaining_length(len(body)) + body)
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            pkt = self.read_packet(deadline - time.time())
            if pkt is None:
                continue
            ptype, pflags, data = pkt
            if ptype == 2:
                if len(data) < 2:
                    raise MQTTError("CONNACK zu kurz")
                rc = byte_at(data, 1)
                if rc != 0:
                    raise MQTTError("CONNACK abgelehnt, Code %d" % rc)
                return True
        raise MQTTError("Kein CONNACK erhalten")

    def _send(self, data):
        if self.sock is None:
            raise MQTTError("nicht verbunden")
        with self.send_lock:
            self.sock.sendall(data)

    def subscribe(self, topic):
        pid = self._next_packet_id()
        body = struct.pack("!H", pid) + mqtt_string(topic) + bytes(bytearray([0]))
        self._send(bytes(bytearray([0x82])) + encode_remaining_length(len(body)) + body)

    def publish(self, topic, payload):
        body = mqtt_string(topic) + to_bytes(payload)
        self._send(bytes(bytearray([0x30])) + encode_remaining_length(len(body)) + body)

    def ping(self):
        self._send(bytes(bytearray([0xC0, 0x00])))

    def close(self):
        s = self.sock
        self.sock = None
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    def read_packet(self, timeout):
        """Liest ein komplettes Paket. Gibt (typ, flags, daten) zurueck oder None bei Timeout.
        Wirft MQTTError / socket.error bei Verbindungsabbruch."""
        if self.sock is None:
            raise MQTTError("nicht verbunden")
        deadline = time.time() + max(0.0, timeout)
        while True:
            pkt = self._parse_buffer()
            if pkt is not None:
                return pkt
            remaining = deadline - time.time()
            if remaining <= 0:
                return None
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                return None
            if not chunk:
                raise MQTTError("Verbindung vom Broker geschlossen")
            self.buf += chunk

    def _parse_buffer(self):
        buf = self.buf
        if len(buf) < 2:
            return None
        first = byte_at(buf, 0)
        multiplier = 1
        value = 0
        idx = 1
        while True:
            if idx >= len(buf):
                return None
            digit = byte_at(buf, idx)
            value += (digit & 127) * multiplier
            idx += 1
            if (digit & 128) == 0:
                break
            multiplier *= 128
            if multiplier > 128 * 128 * 128:
                raise MQTTError("ungueltige Restlaenge")
        if len(buf) < idx + value:
            return None
        data = buf[idx:idx + value]
        self.buf = buf[idx + value:]
        return (first >> 4, first & 0x0F, data)


def parse_publish(flags, data):
    if len(data) < 2:
        return None, b"", None
    tlen = byte_at(data, 0) * 256 + byte_at(data, 1)
    topic = to_text(data[2:2 + tlen])
    pos = 2 + tlen
    qos = (flags >> 1) & 0x03
    pid = None
    if qos > 0:
        pid = byte_at(data, pos) * 256 + byte_at(data, pos + 1)
        pos += 2
    return topic, data[pos:], pid


# --------------------------------------------------------------------------
# Konfiguration & Automatik-Einstellungen
# --------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "host": "",
    "port": 1883,
    "serial": "",
    "product_type": "",
    "model": "",
    "username": "",
    "password": "",
    "room": "",
    "home": "",
    "place": "",
    "postal_code": "",
    "latitude": None,
    "longitude": None,
    "http_host": "0.0.0.0",
    "http_port": 8099,
}

CONFIG_DIR = "/etc/airpurifier-control"

# Modell-Presets fuer das Setup (Anzeigename -> MQTT-Produkttyp)
MODEL_PRESETS = [
    ("BP04", "664"), ("BP03", "664"), ("TP04", "438"), ("HP04", "527"),
    ("DP04", "520"), ("TP07", "438E"), ("TP09", "438K"), ("HP07", "527E"),
    ("HP09", "527K"), ("PH01", "358"), ("PH03", "358E"), ("PH04", "358K"),
]

DEFAULT_AUTOMATION = {
    "enabled": False,
    "on_voc": 40,
    "on_pm25": 25,
    "on_co2": 1200,
    "on_delay_sec": 120,
    "off_voc": 25,
    "off_pm25": 12,
    "off_co2": 900,
    "off_delay_sec": 900,
    "action_mode": "AUTO",
    "night_quiet": False,
    "override_cooldown_sec": 1800,
    # TV-Hinweis "Lueften" auf dem Fernseher (Enigma2 /web/message)
    "tv_hint_enabled": True,
    "tv_hint_co2": 1200,
    "tv_hint_on_auto_start": True,
    "tv_hint_timeout_sec": 5,
    "tv_hint_cooldown_sec": 3600,
    # Taegliche Ruhezeit nach lokaler Systemzeit der Box
    "quiet_enabled": False,
    "quiet_start": "23:00",
    "quiet_end": "07:00",
}

AUTOMATION_LIMITS = {
    "on_voc": (1, 1000), "off_voc": (0, 1000),
    "on_pm25": (1, 1000), "off_pm25": (0, 1000),
    "on_co2": (401, 10000), "off_co2": (0, 10000),
    "on_delay_sec": (0, 7200), "off_delay_sec": (0, 14400),
    "override_cooldown_sec": (0, 86400),
    "tv_hint_co2": (401, 10000),
    "tv_hint_timeout_sec": (1, 60),
    "tv_hint_cooldown_sec": (0, 86400),
}

QUIET_TIME_RE = re.compile(r"\A([01][0-9]|2[0-3]):([0-5][0-9])\Z")


def valid_quiet_time(v):
    if not isinstance(v, (str, text_type)):
        return False
    try:
        return QUIET_TIME_RE.match(to_text(v)) is not None
    except UnicodeDecodeError:
        return False


def quiet_active_at(s, now):
    """Beginn inklusive, Ende exklusive; Fenster ueber Mitternacht erlaubt."""
    if not s.get("quiet_enabled", False):
        return False
    start = to_text(s.get("quiet_start", "23:00"))
    end = to_text(s.get("quiet_end", "07:00"))
    t = time.localtime(now)
    current = "%02d:%02d" % (t.tm_hour, t.tm_min)
    if start < end:
        return start <= current < end
    if start > end:
        return current >= start or current < end
    return False


def quiet_window_id(s, now):
    """Identifiziert ein Ruhezeit-Fenster ueber das lokale Datum seines Beginns."""
    t = time.localtime(now)
    day = datetime.date(t.tm_year, t.tm_mon, t.tm_mday)
    start = to_text(s.get("quiet_start", "23:00"))
    end = to_text(s.get("quiet_end", "07:00"))
    current = "%02d:%02d" % (t.tm_hour, t.tm_min)
    if start > end and current < end:
        day -= datetime.timedelta(days=1)
    return day.isoformat()


BOOL_AUTOMATION_KEYS = ("enabled", "quiet_enabled", "night_quiet", "tv_hint_enabled", "tv_hint_on_auto_start")

# --------------------------------------------------------------------------
# TV-Hinweis (Lueften) ueber das Enigma2-Webinterface der DM920
# --------------------------------------------------------------------------

E2_WEBIF_BASE = "http://127.0.0.1:2380"
E2_SETTINGS = "/etc/enigma2/settings"
_e2_base_cache = {"base": None}


def e2_webif_base():
    """Adresse des Enigma2-Webinterfaces. Der HTTP-Port ist einstellbar (Standard 80,
    auf manchen Boxen z. B. 2380) und wird aus /etc/enigma2/settings gelesen."""
    if _e2_base_cache["base"]:
        return _e2_base_cache["base"]
    ports = []
    try:
        f = open(E2_SETTINGS, "r")
        try:
            for line in f:
                line = line.strip()
                if line.startswith("config.plugins.Webinterface.http.port="):
                    try:
                        ports.append(int(line.split("=", 1)[1]))
                    except ValueError:
                        pass
        finally:
            f.close()
    except Exception:
        pass
    for p in (80, 2380):
        if p not in ports:
            ports.append(p)
    chosen = None
    for p in ports:
        base = "http://127.0.0.1:%d" % p
        try:
            code, body = _http(base + "/web/session", E2_TIMEOUT_SEC)
            if code == 200 and "e2sessionid" in to_text(body).lower():
                chosen = base
                break
        except Exception:
            continue
    if chosen is None:
        return "http://127.0.0.1:%d" % ports[0]
    _e2_base_cache["base"] = chosen
    return chosen
E2_TIMEOUT_SEC = 2
TV_HINT_INFO_TYPE = 1          # Dreambox-Webinterface: 0=Ja/Nein, 1=Info, 2=Message, 3=Attention
TV_HINT_CO2_STABLE_SEC = 45    # CO2 muss so lange ununterbrochen ueber der Schwelle liegen
TV_HINT_MAX_SENSOR_AGE_SEC = 300
TV_HINT_RETRY_SEC = 60         # nach fehlgeschlagenem Senden erst nach dieser Zeit erneut versuchen

_STANDBY_RE = re.compile(r"<e2instandby>\s*(true|false)\s*</e2instandby>", re.IGNORECASE)


E2_USER_AGENT = "airpurifier-control-tvhint"   # Session ist an IP + User-Agent gebunden
_SESSION_RE = re.compile(r"<e2sessionid>\s*([A-Za-z0-9\-]+)\s*</e2sessionid>", re.IGNORECASE)


def _http(url, timeout, data=None):
    """GET (data=None) oder POST (data=Bytes). Gibt (code, body) zurueck."""
    try:
        from urllib2 import Request
    except ImportError:
        from urllib.request import Request
    req = Request(url, data=data, headers={"User-Agent": E2_USER_AGENT})
    resp = urlopen(req, timeout=timeout)
    try:
        code = resp.getcode()
        body = resp.read()
    finally:
        try:
            resp.close()
        except Exception:
            pass
    return code, body


def e2_session_id():
    """Holt die Webinterface-Session-ID (/web/session).
    Noetig, weil auf der DM920 extended_security=true aktiv ist (sonst HTTP 412)."""
    code, body = _http(e2_webif_base() + "/web/session", E2_TIMEOUT_SEC)
    if code != 200:
        return None
    m = _SESSION_RE.search(to_text(body))
    return m.group(1) if m else None


def is_dm920_awake():
    """True NUR wenn /web/powerstate eindeutig <e2instandby>false</e2instandby> liefert.
    Standby, Netzwerk-/HTTP-Fehler oder unklare Antwort -> False.
    Abfrage per POST, weil anti_hijack GET mit Parametern (sessionid) mit HTTP 405 ablehnt."""
    try:
        sid = e2_session_id()
        if not sid:
            log("TV-Hinweis: keine Webinterface-Session erhalten - kein Hinweis")
            return False
        code, body = _http(e2_webif_base() + "/web/powerstate", E2_TIMEOUT_SEC,
                           data=to_bytes("sessionid=" + quote(sid, safe="")))
    except Exception as e:
        log("TV-Hinweis: Standby-Status nicht abrufbar (%s) - kein Hinweis", e)
        return False
    if code != 200:
        log("TV-Hinweis: /web/powerstate HTTP %s - kein Hinweis", code)
        return False
    found = set(m.lower() for m in _STANDBY_RE.findall(to_text(body)))
    if found == set(["false"]):
        return True
    if found != set(["true"]):
        log("TV-Hinweis: unklare /web/powerstate-Antwort - kein Hinweis")
    return False


def send_tv_message(text, timeout_sec):
    """Zeigt eine Info-Einblendung (type=1) fuer timeout_sec Sekunden auf dem TV (per POST)."""
    try:
        sid = e2_session_id()
        if not sid:
            log("TV-Hinweis: keine Webinterface-Session erhalten - nicht gesendet")
            return False
        data = "sessionid=%s&text=%s&type=%d&timeout=%d" % (
            quote(sid, safe=""), quote(to_bytes(text), safe=""), TV_HINT_INFO_TYPE, int(timeout_sec))
        code, body = _http(e2_webif_base() + "/web/message", E2_TIMEOUT_SEC + 1, data=to_bytes(data))
    except Exception as e:
        log("TV-Hinweis: Senden fehlgeschlagen (%s)", e)
        return False
    b = to_text(body).lower().replace(" ", "")
    ok = (code == 200 and "<e2state>true</e2state>" in b) or (code == 200 and "<e2result>true</e2result>" in b)
    if not ok:
        log("TV-Hinweis: Webinterface meldet Fehler (HTTP %s)", code)
    return ok


def _fmt_num(v):
    if v is None:
        return u"\u2013"
    if abs(v - round(v)) < 0.05:
        return u"%d" % int(round(v))
    return u"%.1f" % v


def find_config_path(cli_path=None):
    if cli_path:
        return cli_path
    env = os.environ.get("AIRPURIFIER_CONFIG")
    if env:
        return env
    return os.path.join(CONFIG_DIR, "config.json")


def load_config(path):
    cfg = dict(DEFAULT_CONFIG)
    if path and os.path.exists(path):
        try:
            with open(path, "rb") as f:
                data = json.loads(f.read().decode("utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    cfg[k] = v
        except Exception as e:
            log("Konfigurationsdatei %s konnte nicht gelesen werden (%s) - Setup-Modus", path, e)
    else:
        log("Konfigurationsdatei %s nicht gefunden - Start im Setup-Modus", path)
    return cfg


def is_configured(cfg):
    return bool(to_text(cfg.get("host") or "").strip() and to_text(cfg.get("serial") or "").strip()
                and to_text(cfg.get("product_type") or "").strip() and cfg.get("password"))


def has_location(cfg):
    return _num(cfg.get("latitude")) is not None and _num(cfg.get("longitude")) is not None


def ensure_private_file(path):
    try:
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        if not os.path.exists(path):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        os.chmod(path, 0o600)
    except Exception as e:
        log("Datei %s konnte nicht mit chmod 600 angelegt werden: %s", path, e)


def save_config(path, cfg):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    atomic_write_json(path, cfg)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


def atomic_write_json(path, obj):
    tmp = path + ".tmp"
    data = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False)
    with open(tmp, "wb") as f:
        f.write(to_bytes(data) + b"\n")
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    if hasattr(os, "replace"):
        os.replace(tmp, path)
    else:
        os.rename(tmp, path)


# --------------------------------------------------------------------------
# Luftqualitaet
# --------------------------------------------------------------------------

AQ_LABELS = ["Gut", "Mittel", u"Mäßig", "Schlecht"]

# Obergrenzen je Stufe (Gut, Mittel, Maessig); darueber = Schlecht.
# VOC auf der BP04-Rohskala va10, NO2 auf der Rohskala noxl.
AQ_BANDS = {
    "pm25": (12, 35, 55),
    "voc": (30, 60, 100),
    "co2": (1000, 1500, 2000),
    "no2": (5, 10, 15),
}


def level_for(key, value):
    if value is None:
        return None
    bands = AQ_BANDS[key]
    for i, b in enumerate(bands):
        if value <= b:
            return i
    return 3


def air_quality(sensors):
    levels = {}
    worst = None
    for key in ("pm25", "voc", "co2", "no2"):
        lv = level_for(key, sensors.get(key))
        levels[key] = AQ_LABELS[lv] if lv is not None else None
        if lv is not None and (worst is None or lv > worst):
            worst = lv
    return {
        "label": AQ_LABELS[worst] if worst is not None else None,
        "level": worst,
        "parts": levels,
    }


# --------------------------------------------------------------------------
# Befehle
# --------------------------------------------------------------------------

TILT_STEPS = ["0", "25", "50", "BRZE"]
TIMER_VALUES = ["OFF", "0030", "0060", "0120", "0240", "0480"]


class CommandError(Exception):
    pass


def build_state_set(action, value, current):
    """Uebersetzt eine App-Aktion in das STATE-SET data-Objekt."""
    action = to_text(action or "")
    v = value
    if isinstance(v, text_type):
        v = v.encode("utf-8") if sys.version_info[0] < 3 else v
    if action == "power":
        if v not in ("ON", "OFF"):
            raise CommandError("power muss ON oder OFF sein")
        return {"fpwr": v}
    if action == "auto":
        if v not in ("ON", "OFF"):
            raise CommandError("auto muss ON oder OFF sein")
        if v == "ON":
            return {"auto": "ON", "fpwr": "ON"}
        return {"auto": "OFF"}
    if action == "fan":
        if v == "AUTO":
            return {"auto": "ON", "fpwr": "ON"}
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise CommandError("fan muss 1..10 oder AUTO sein")
        if n < 1 or n > 10:
            raise CommandError("fan muss 1..10 oder AUTO sein")
        return {"fnsp": "%04d" % n, "fpwr": "ON", "auto": "OFF"}
    if action == "tilt":
        v = str(v).replace(u"\u00b0", "") if not isinstance(v, bytes) else v.replace(b"\xc2\xb0", b"")
        v = to_text(v).upper()
        if v in ("BRISE", "BRZE", "359"):
            return {"anct": "BRZE"}
        try:
            n = int(v)
        except ValueError:
            raise CommandError("tilt muss 0, 25, 50 oder BRZE sein")
        if n not in (0, 25, 50):
            raise CommandError("tilt muss 0, 25, 50 oder BRZE sein")
        return {"anct": "CUST", "otal": "%04d" % n, "otau": "%04d" % n}
    if action == "night":
        if v not in ("ON", "OFF"):
            raise CommandError("night muss ON oder OFF sein")
        return {"nmod": v}
    if action == "timer":
        v = to_text(v).upper()
        if v in ("0", "OFF"):
            return {"sltm": "OFF"}
        try:
            n = int(v)
        except ValueError:
            raise CommandError("timer ungueltig")
        s = "%04d" % n
        if s not in TIMER_VALUES:
            raise CommandError("timer muss OFF, 30, 60, 120, 240 oder 480 sein")
        return {"sltm": s}
    if action == "monitoring":
        if v not in ("ON", "OFF"):
            raise CommandError("monitoring muss ON oder OFF sein")
        fpwr = state_value(current, "fpwr") or "OFF"
        return {"rhtm": v, "fpwr": fpwr}
    if action == "refresh":
        return None
    raise CommandError("unbekannte Aktion: %s" % action)


# --------------------------------------------------------------------------
# Geraete-Backend: echter MQTT-Client oder Mock
# --------------------------------------------------------------------------

class DeviceBackend(object):
    def __init__(self, app):
        self.app = app

    def start(self):
        pass

    def stop(self):
        pass

    def send_state_set(self, data):
        raise NotImplementedError

    def request_refresh(self):
        pass


class MQTTBackend(DeviceBackend):
    def __init__(self, app, cfg):
        DeviceBackend.__init__(self, app)
        self.cfg = cfg
        self.root = str(cfg.get("product_type", "664"))
        self.serial = str(cfg["serial"])
        self.status_topic = "%s/%s/status/current" % (self.root, self.serial)
        self.command_topic = "%s/%s/command" % (self.root, self.serial)
        self.outbox = queue.Queue()
        self.running = False
        self.thread = None
        self.client = None
        self.poll_interval = float(os.environ.get("AIRPURIFIER_POLL_SEC", "15"))
        self.ping_interval = 20.0
        self.refresh_at = None

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, name="mqtt")
        self.thread.daemon = True
        self.thread.start()

    def stop(self):
        self.running = False
        if self.client:
            self.client.close()

    def send_state_set(self, data):
        payload = {"msg": "STATE-SET", "time": utc_iso(), "mode-reason": "LAPP", "data": data}
        self.outbox.put(json.dumps(payload))
        self.refresh_at = time.time() + 1.0

    def request_refresh(self):
        self.refresh_at = time.time()

    def _publish_requests(self, client):
        t = utc_iso()
        client.publish(self.command_topic, json.dumps({"msg": "REQUEST-CURRENT-STATE", "time": t}))
        client.publish(self.command_topic, json.dumps({"msg": "REQUEST-PRODUCT-ENVIRONMENT-CURRENT-SENSOR-DATA", "time": t}))

    def _run(self):
        backoff = 1.0
        while self.running:
            client = MQTTClient(self.cfg["host"], self.cfg.get("port", 1883),
                                mqtt_client_id(),
                                username=self.cfg.get("username") or self.serial,
                                password=self.cfg.get("password") or None,
                                keepalive=30)
            self.client = client
            try:
                client.connect()
                client.subscribe(self.status_topic)
                log("MQTT verbunden mit %s:%s, Topic %s", self.cfg["host"], self.cfg.get("port", 1883), self.status_topic)
                self.app.set_connection(True, None)
                backoff = 1.0
                self._publish_requests(client)
                last_poll = time.time()
                last_ping = time.time()
                last_rx = time.time()
                while self.running:
                    # ausgehende Befehle
                    while True:
                        try:
                            payload = self.outbox.get_nowait()
                        except queue.Empty:
                            break
                        client.publish(self.command_topic, payload)
                        try:
                            m = json.loads(payload)
                            log("STATE-SET gesendet: %s", json.dumps(m.get("data"), sort_keys=True))
                        except Exception:
                            pass
                    now = time.time()
                    if self.refresh_at is not None and now >= self.refresh_at:
                        self.refresh_at = None
                        self._publish_requests(client)
                        last_poll = now
                    if now - last_poll >= self.poll_interval:
                        self._publish_requests(client)
                        last_poll = now
                    if now - last_ping >= self.ping_interval:
                        client.ping()
                        last_ping = now
                    if now - last_rx > 75:
                        raise MQTTError("keine Antwort seit 75 s (Keepalive)")
                    pkt = client.read_packet(0.25)
                    if pkt is None:
                        continue
                    last_rx = time.time()
                    ptype, pflags, data = pkt
                    if ptype == 3:
                        topic, payload, pid = parse_publish(pflags, data)
                        if pid is not None:
                            client._send(bytes(bytearray([0x40, 0x02])) + struct.pack("!H", pid))
                        self.app.handle_device_message(payload)
            except Exception as e:
                if self.running:
                    self.app.set_connection(False, str(e))
                    log("MQTT getrennt: %s - neuer Versuch in %d s", e, int(backoff))
            finally:
                client.close()
            self.app.set_connection(False, self.app.connection_error)
            # Befehle, die waehrend der Trennung kamen, verwerfen (nicht spaeter ueberraschend ausfuehren)
            dropped = 0
            while True:
                try:
                    self.outbox.get_nowait()
                    dropped += 1
                except queue.Empty:
                    break
            if dropped:
                log("%d Befehl(e) verworfen, weil MQTT getrennt war", dropped)
            end = time.time() + backoff
            while self.running and time.time() < end:
                time.sleep(0.2)
            backoff = min(backoff * 2, 30.0)


class IdleBackend(DeviceBackend):
    """Setup-Modus: noch kein Geraet konfiguriert, keine MQTT-Verbindung."""

    def start(self):
        self.app.set_connection(False, "Nicht konfiguriert")

    def send_state_set(self, data):
        raise CommandError("Nicht konfiguriert - bitte zuerst Geraet einrichten")


class MockBackend(DeviceBackend):
    """Simulierter BP04 fuer UI-Tests ohne Geraet."""

    def __init__(self, app):
        DeviceBackend.__init__(self, app)
        self.state = {
            "fpwr": "OFF", "auto": "ON", "nmod": "OFF", "rhtm": "ON", "fnst": "OFF", "fnsp": "AUTO",
            "cflr": "0095", "hflr": "0099", "sflt": "SCOH", "sltm": "OFF", "anct": "CUST",
            "otal": "0050", "otau": "0050", "fdir": "OFF", "rssi": "-52",
        }
        self.env = {"tact": "2955", "hact": "0046", "p25r": "0012", "pm25": "0012", "p10r": "0013",
                    "pm10": "0013", "va10": "0025", "noxl": "0004", "hchr": "0014", "hcho": "0014",
                    "co2r": "0803"}
        self.running = False

    def start(self):
        self.running = True
        self.app.set_connection(True, None)
        self._emit()
        t = threading.Thread(target=self._loop, name="mock")
        t.daemon = True
        t.start()

    def stop(self):
        self.running = False

    def _loop(self):
        while self.running:
            time.sleep(5)
            self._emit()

    def _emit(self):
        self.app.handle_device_message(json.dumps({"msg": "CURRENT-STATE", "product-state": self.state}).encode("utf-8"))
        self.app.handle_device_message(json.dumps({"msg": "ENVIRONMENTAL-CURRENT-SENSOR-DATA", "data": self.env}).encode("utf-8"))

    def send_state_set(self, data):
        log("MOCK STATE-SET: %s", json.dumps(data, sort_keys=True))
        for k, v in data.items():
            self.state[k] = v
        if self.state.get("fpwr") == "ON":
            self.state["fnst"] = "FAN"
        else:
            self.state["fnst"] = "OFF"
        self._emit()

    def set_env(self, values):
        for k, v in values.items():
            self.env[k] = v
        self._emit()


# --------------------------------------------------------------------------
# Anwendung: Zustand + Automatik
# --------------------------------------------------------------------------

class App(object):
    def __init__(self, cfg, data_dir, mock=False, clock=None):
        self.cfg = cfg
        self.mock = mock
        self.clock = clock or time.time
        self.lock = threading.RLock()
        self.product_state = {}
        self.env = {}
        self.state_updated = None
        self.env_updated = None
        self.connected = False
        self.connection_error = None
        self.connected_since = None
        self.automation_path = os.path.join(data_dir, "automation.json")
        self.settings = self._load_automation()
        # Neustart mitten in der Ruhezeit: nicht erneut ausschalten,
        # nur die Automatik bis zum Ende sperren. Zustand nur im RAM.
        self.control_lock = threading.RLock()
        now = self.clock()
        self.quiet_signature = self._quiet_sig(self.settings)
        self.quiet_was_active = quiet_active_at(self.settings, now)
        self.quiet_pending_off = False
        self.quiet_last_window = quiet_window_id(self.settings, now) if self.quiet_was_active else None
        # Automatik-Laufzeit (nur im RAM, nie auf Flash)
        self.on_since = None
        self.off_since = None
        self.auto_turned_on = False
        self.override_until = 0
        self.override_reason = None
        self.last_action = None
        self.last_action_time = None
        self.expected_fpwr = None
        self.expected_until = 0
        self.last_fpwr = None
        self.pending = []  # optimistische Werte: Liste von (dict, expires)
        # TV-Hinweis-Laufzeit (nur im RAM: nichts wird gepuffert oder auf Flash geschrieben)
        self.co2_hint_since = None
        self.last_tv_hint_ts = None
        self.last_tv_hint_reason = None
        self.last_tv_hint_text = None
        self.tv_hint_skipped = None
        self.tv_hint_retry_after = 0
        self.tv_hint_skip_logged = None
        self.tv_hint_lock = threading.Lock()
        self.config_path = None
        self.backend_lock = threading.RLock()
        self.cloud_challenges = {}
        if mock:
            self.backend = MockBackend(self)
        elif is_configured(cfg):
            self.backend = MQTTBackend(self, cfg)
        else:
            self.backend = IdleBackend(self)

    # ---- Einstellungen ----
    def _load_automation(self):
        s = dict(DEFAULT_AUTOMATION)
        try:
            if os.path.exists(self.automation_path):
                with open(self.automation_path, "rb") as f:
                    data = json.loads(f.read().decode("utf-8"))
                # Bestehende Dateien ohne enabled-Feld behalten den frueheren Standard.
                if isinstance(data, dict) and "enabled" not in data:
                    s["enabled"] = True
                for k in DEFAULT_AUTOMATION:
                    if k in data:
                        s[k] = data[k]
                if not isinstance(s.get("quiet_enabled"), bool):
                    log("Ungueltiger Wert fuer quiet_enabled - Ruhezeit deaktiviert")
                    s["quiet_enabled"] = False
                for k in ("quiet_start", "quiet_end"):
                    if not valid_quiet_time(s.get(k)):
                        log("Ungueltiger Wert fuer %s - Standard wird verwendet", k)
                        s[k] = DEFAULT_AUTOMATION[k]
                if s["quiet_start"] == s["quiet_end"]:
                    log("Ruhezeit: Beginn und Ende sind gleich - Ruhezeit deaktiviert")
                    s["quiet_enabled"] = False
                    s["quiet_start"] = DEFAULT_AUTOMATION["quiet_start"]
                    s["quiet_end"] = DEFAULT_AUTOMATION["quiet_end"]
        except Exception as e:
            log("automation.json konnte nicht gelesen werden: %s", e)
        return s

    def update_automation(self, data):
        # Vor einer Aenderung den bisherigen Zustand festhalten
        with self.lock:
            self._sync_quiet(self.clock())
            return self._update_automation(data)

    def _update_automation(self, data):
        new = dict(self.settings)
        for k in DEFAULT_AUTOMATION:
            if k not in data:
                continue
            v = data[k]
            if k in BOOL_AUTOMATION_KEYS:
                if isinstance(v, bool):
                    new[k] = v
                elif to_text(v).lower() in ("true", "1", "on", "yes"):
                    new[k] = True
                elif to_text(v).lower() in ("false", "0", "off", "no"):
                    new[k] = False
                else:
                    raise CommandError("%s muss true/false sein" % k)
            elif k in ("quiet_start", "quiet_end"):
                if not valid_quiet_time(v):
                    raise CommandError("%s muss eine Uhrzeit im Format HH:MM sein" % k)
                new[k] = to_text(v)
            elif k == "action_mode":
                if to_text(v).upper() != "AUTO":
                    raise CommandError("action_mode: nur AUTO wird unterstuetzt")
                new[k] = "AUTO"
            else:
                try:
                    n = int(float(v))
                except (TypeError, ValueError):
                    raise CommandError("%s muss eine Zahl sein" % k)
                lo, hi = AUTOMATION_LIMITS[k]
                if n < lo or n > hi:
                    raise CommandError("%s muss zwischen %d und %d liegen" % (k, lo, hi))
                new[k] = n
        if new["quiet_start"] == new["quiet_end"]:
            raise CommandError("Ruhezeit: Beginn und Ende muessen unterschiedlich sein")
        for a, b in (("off_voc", "on_voc"), ("off_pm25", "on_pm25"), ("off_co2", "on_co2")):
            if new[a] >= new[b]:
                raise CommandError("Ausschalt-Schwelle %s muss kleiner als Einschalt-Schwelle %s sein" % (a, b))
        with self.lock:
            changed = new != self.settings
            quiet_changed = self._quiet_sig(new) != self._quiet_sig(self.settings)
            self.settings = new
            self.on_since = None
            self.off_since = None
            if quiet_changed:
                # Aenderung innerhalb einer Ruhezeit: nur Automatik sperren.
                # Ausgeschaltet wird beim naechsten regulaeren Beginn.
                now = self.clock()
                self.quiet_signature = self._quiet_sig(new)
                self.quiet_was_active = quiet_active_at(new, now)
                self.quiet_pending_off = False
                self.quiet_last_window = quiet_window_id(new, now) if self.quiet_was_active else None
            if changed:
                d = os.path.dirname(self.automation_path)
                if d and not os.path.isdir(d):
                    os.makedirs(d)
                atomic_write_json(self.automation_path, new)
                log("Automatik-Einstellungen gespeichert")
        return changed

    # ---- Verbindung ----
    def set_connection(self, ok, err):
        with self.lock:
            if ok and not self.connected:
                self.connected_since = self.clock()
            self.connected = ok
            self.connection_error = None if ok else err

    # ---- Nachrichten vom Geraet ----
    def handle_device_message(self, payload):
        try:
            msg = json.loads(to_text(payload))
        except Exception:
            log("Ungueltige MQTT-Nachricht verworfen")
            return
        kind = msg.get("msg")
        now = self.clock()
        with self.lock:
            if kind in ("CURRENT-STATE", "STATE-CHANGE"):
                ps = msg.get("product-state") or {}
                merged = dict(self.product_state)
                for k, v in ps.items():
                    if isinstance(v, list):
                        v = v[-1] if v else None
                    merged[k] = v
                self.product_state = merged
                self.state_updated = now
                self._clear_confirmed_pending()
                self._detect_power_change(now)
            elif kind == "ENVIRONMENTAL-CURRENT-SENSOR-DATA":
                self.env = msg.get("data") or {}
                self.env_updated = now
            else:
                return
        self.evaluate_automation()

    def _clear_confirmed_pending(self):
        keep = []
        for data, exp in self.pending:
            if all(to_text(self.product_state.get(k, "")) == to_text(v) for k, v in data.items()):
                continue
            keep.append((data, exp))
        self.pending = keep

    def _detect_power_change(self, now):
        fpwr = self.product_state.get("fpwr")
        if fpwr not in ("ON", "OFF"):
            return
        prev = self.last_fpwr
        self.last_fpwr = fpwr
        if prev is None or prev == fpwr:
            return
        if self.expected_fpwr == fpwr and now <= self.expected_until:
            self.expected_fpwr = None
            return
        # unerwartete Aenderung -> manuell (App, MyDyson-App, Fernbedienung, Timer)
        self._set_override(now, "extern" if fpwr == "ON" else "extern")
        if fpwr == "OFF":
            self.auto_turned_on = False
        log("Manuelle Aenderung erkannt: fpwr %s -> %s, Automatik pausiert", prev, fpwr)

    def _set_override(self, now, reason):
        cd = int(self.settings.get("override_cooldown_sec", 1800))
        self.override_until = now + cd
        self.override_reason = reason
        self.on_since = None
        self.off_since = None

    # ---- Sensoren ----
    def sensors(self):
        e = self.env
        tact = to_number(e.get("tact"))
        temp = round(tact / 10.0 - 273.15, 1) if tact is not None else None
        hum = to_number(e.get("hact"))
        pm25 = to_number(e.get("p25r"))
        if pm25 is None:
            pm25 = to_number(e.get("pm25"))
        pm10 = to_number(e.get("p10r"))
        if pm10 is None:
            pm10 = to_number(e.get("pm10"))
        hcho = to_number(e.get("hchr"))
        if hcho is None:
            hcho = to_number(e.get("hcho"))
        return {
            "temperature": temp,
            "humidity": int(hum) if hum is not None else None,
            "pm25": pm25,
            "pm10": pm10,
            "voc": to_number(e.get("va10")),
            "no2": to_number(e.get("noxl")),
            "co2": to_number(e.get("co2r")),
            "hcho": round(hcho / 1000.0, 3) if hcho is not None else None,
        }

    def effective_state(self):
        st = dict(self.product_state)
        now = self.clock()
        keep = []
        for data, exp in self.pending:
            if now < exp:
                st.update(data)
                keep.append((data, exp))
        self.pending = keep
        return st

    # ---- Taegliche Ruhezeit ----
    @staticmethod
    def _quiet_sig(s):
        return (bool(s.get("quiet_enabled", False)), to_text(s.get("quiet_start", "23:00")),
                to_text(s.get("quiet_end", "07:00")))

    def _sync_quiet(self, now):
        """Nur beim beobachteten Uebergang in die Ruhezeit einmal ausschalten."""
        s = self.settings
        active = quiet_active_at(s, now)
        if active and not self.quiet_was_active:
            window = quiet_window_id(s, now)
            # Zeitumstellung im Herbst: dasselbe Fenster nicht zweimal ausloesen
            if window != self.quiet_last_window:
                self.quiet_pending_off = True
                self.quiet_last_window = window
            log("Ruhezeit beginnt - bis %s", to_text(s.get("quiet_end")))
        elif not active and self.quiet_was_active:
            self.quiet_pending_off = False
            self.on_since = None
            self.off_since = None
            log("Ruhezeit beendet - Automatik uebernimmt wieder")
        self.quiet_was_active = active
        return active

    def _process_quiet(self):
        send = False
        with self.lock:
            now = self.clock()
            active = self._sync_quiet(now)
            if active:
                self.on_since = None
                self.off_since = None
                if self.quiet_pending_off and (self.connected or self.mock):
                    # Einmal versuchen und nicht wiederholen, damit manuelles Einschalten moeglich bleibt
                    self.quiet_pending_off = False
                    self.auto_turned_on = False
                    self.last_action = "quiet_off"
                    self.last_action_time = now
                    self.expected_fpwr = "OFF"
                    self.expected_until = now + 30
                    self.pending.append(({"fpwr": "OFF"}, now + 8))
                    send = True
        if send:
            log("Ruhezeit: STATE-SET %s", json.dumps({"fpwr": "OFF"}))
            try:
                self.backend.send_state_set({"fpwr": "OFF"})
            except Exception as e:
                log("Ruhezeit: Ausschalten fehlgeschlagen: %s", e)
        return active

    # ---- Automatik ----
    def evaluate_automation(self):
        # Ticker und MQTT-Nachrichten duerfen denselben Beginn nicht doppelt ausloesen
        with self.control_lock:
            if self._process_quiet():
                try:
                    self.evaluate_tv_hint(False)
                except Exception as e:
                    log("TV-Hinweis-Fehler: %s", e)
                return
            return self._evaluate_automation()

    def _evaluate_automation(self):
        cmd = None
        with self.lock:
            s = self.settings
            now = self.clock()
            if not s.get("enabled"):
                self.on_since = None
                self.off_since = None
        if not self.settings.get("enabled"):
            try:
                self.evaluate_tv_hint(False)
            except Exception as e:
                log("TV-Hinweis-Fehler: %s", e)
            return
        with self.lock:
            if not self.connected:
                return
            sens = self.sensors()
            voc, pm25, co2 = sens["voc"], sens["pm25"], sens["co2"]
            if voc is None and pm25 is None and co2 is None:
                return
            fpwr = self.product_state.get("fpwr")
            above = ((voc is not None and voc >= s["on_voc"]) or
                     (pm25 is not None and pm25 >= s["on_pm25"]) or
                     (co2 is not None and co2 >= s["on_co2"]))
            below = ((voc is None or voc <= s["off_voc"]) and
                     (pm25 is None or pm25 <= s["off_pm25"]) and
                     (co2 is None or co2 <= s["off_co2"]))
            if above:
                self.off_since = None
                if self.on_since is None:
                    self.on_since = now
            elif below:
                self.on_since = None
                if self.off_since is None:
                    self.off_since = now
            else:
                self.on_since = None
                self.off_since = None
            override = now < self.override_until
            night_block = bool(s.get("night_quiet")) and self.product_state.get("nmod") == "ON"
            if (fpwr == "OFF" and above and self.on_since is not None and
                    now - self.on_since >= s["on_delay_sec"] and not override and not night_block):
                cmd = {"fpwr": "ON", "auto": "ON"}
                self.auto_turned_on = True
                self.last_action = "auto_on"
                self.last_action_time = now
                self.on_since = None
            elif (fpwr == "ON" and below and self.off_since is not None and
                    now - self.off_since >= s["off_delay_sec"] and not override):
                cmd = {"fpwr": "OFF"}
                self.auto_turned_on = False
                self.last_action = "auto_off"
                self.last_action_time = now
                self.off_since = None
            auto_started_by_air = False
            if cmd:
                self.expected_fpwr = cmd["fpwr"]
                self.expected_until = now + 30
                if cmd.get("fpwr") == "ON":
                    # Ausloeser B nur, wenn VOC oder PM2.5 die Ursache war
                    auto_started_by_air = ((voc is not None and voc >= s["on_voc"]) or
                                           (pm25 is not None and pm25 >= s["on_pm25"]))
        sent_ok = False
        hint_vals = None
        if cmd:
            log("Automatik: STATE-SET %s", json.dumps(cmd, sort_keys=True))
            if auto_started_by_air:
                with self.lock:
                    hs = self.sensors()
                    hint_vals = (hs["voc"], hs["pm25"])
            try:
                self.backend.send_state_set(cmd)
                sent_ok = True
            except Exception as e:
                log("Automatik: Senden fehlgeschlagen: %s", e)
        try:
            self.evaluate_tv_hint(auto_started_by_air and sent_ok, hint_vals)
        except Exception as e:
            log("TV-Hinweis-Fehler: %s", e)

    # ---- TV-Hinweis (Lueften) ----
    def evaluate_tv_hint(self, auto_started_by_air=False, auto_start_values=None):
        """Prueft die Ausloeser und zeigt ggf. einen kurzen TV-Hinweis.
        Im Standby wird nichts gesendet, nichts gepuffert und kein Cooldown verbraucht."""
        if not self.tv_hint_lock.acquire(False):
            return  # ein anderer Thread prueft gerade
        try:
            with self.lock:
                s = dict(self.settings)
                now = self.clock()
                if not s.get("tv_hint_enabled", True) or not self.connected:
                    self.co2_hint_since = None
                    return
                if self.env_updated is None or now - self.env_updated > TV_HINT_MAX_SENSOR_AGE_SEC:
                    self.co2_hint_since = None
                    return
                sens = self.sensors()
                co2 = sens["co2"]
                voc, pm25 = sens["voc"], sens["pm25"]
                if auto_start_values is not None:
                    voc, pm25 = auto_start_values
                threshold = s.get("tv_hint_co2", 1200)
                if co2 is not None and co2 > 0 and co2 >= threshold:
                    if self.co2_hint_since is None:
                        self.co2_hint_since = now
                else:
                    self.co2_hint_since = None
                co2_ready = (self.co2_hint_since is not None and
                             now - self.co2_hint_since >= TV_HINT_CO2_STABLE_SEC)
                if self.last_tv_hint_ts is not None and now - self.last_tv_hint_ts < s.get("tv_hint_cooldown_sec", 3600):
                    return
                if now < self.tv_hint_retry_after:
                    return
                reason = None
                if co2_ready:
                    reason = "co2"
                    text = u"Luftreiniger: Bitte kurz l\u00fcften"
                elif auto_started_by_air and s.get("tv_hint_on_auto_start", True):
                    reason = "auto_start"
                    text = u"Luftreiniger gestartet \u2013 kurz l\u00fcften"
                if reason is None:
                    return
                timeout_sec = int(s.get("tv_hint_timeout_sec", 5))
            # Netzwerkzugriffe ausserhalb der App-Sperre
            if not is_dm920_awake():
                with self.lock:
                    self.tv_hint_skipped = {"time": now, "reason": reason, "why": "standby_or_unknown"}
                    if self.tv_hint_skip_logged is None or now - self.tv_hint_skip_logged >= 900:
                        self.tv_hint_skip_logged = now
                        log("TV-Hinweis (%s) uebersprungen: DM920 im Standby oder Status unklar", reason)
                return
            ok = send_tv_message(text, timeout_sec)
            with self.lock:
                if ok:
                    self.last_tv_hint_ts = self.clock()
                    self.last_tv_hint_reason = reason
                    self.last_tv_hint_text = text
                    self.tv_hint_skipped = None
                    self.tv_hint_skip_logged = None
                    log("TV-Hinweis gesendet (%s): %s", reason, text)
                else:
                    self.tv_hint_retry_after = self.clock() + TV_HINT_RETRY_SEC
        finally:
            self.tv_hint_lock.release()

    def tv_hint_status(self):
        return {
            "last_tv_hint_ts": self.last_tv_hint_ts,
            "last_tv_hint_reason": self.last_tv_hint_reason,
            "last_tv_hint_text": self.last_tv_hint_text,
            "last_skipped": dict(self.tv_hint_skipped) if self.tv_hint_skipped else None,
            "co2_above_since": self.co2_hint_since,
        }

    def automation_status(self):
        s = self.settings
        now = self.clock()
        if quiet_active_at(s, now) and s.get("enabled"):
            return {"code": "quiet", "label": "Ruhezeit aktiv bis %s" % to_text(s.get("quiet_end")),
                    "detail": "Automatik pausiert. Manuelles Einschalten ist moeglich."}
        if not s.get("enabled"):
            return {"code": "disabled", "label": "Deaktiviert"}
        if now < self.override_until:
            mins = int((self.override_until - now + 59) // 60)
            return {"code": "manual", "label": "Manuell aktiv", "remaining_sec": int(self.override_until - now),
                    "detail": "Automatik pausiert noch ca. %d min" % mins}
        if self.auto_turned_on and self.product_state.get("fpwr") == "ON":
            return {"code": "auto_on", "label": "Automatik hat eingeschaltet"}
        detail = None
        if self.on_since is not None:
            detail = "Einschalten in ca. %d s" % max(0, int(s["on_delay_sec"] - (now - self.on_since)))
        elif self.off_since is not None and self.product_state.get("fpwr") == "ON":
            detail = "Ausschalten in ca. %d s" % max(0, int(s["off_delay_sec"] - (now - self.off_since)))
        return {"code": "watching", "label": u"Überwacht", "detail": detail}

    # ---- Befehle aus der App ----
    def command(self, action, value):
        with self.control_lock:
            return self._command(action, value)

    def _command(self, action, value):
        with self.lock:
            data = build_state_set(action, value, self.product_state)
            if data is None:
                self.backend.request_refresh()
                return {"ok": True, "refresh": True}
            if not self.mock and not self.connected:
                raise CommandError("Luftreiniger ist gerade nicht per MQTT verbunden")
            now = self.clock()
            cur_fpwr = self.effective_state().get("fpwr")
            if "fpwr" in data and data["fpwr"] != cur_fpwr:
                self._set_override(now, "app")
                self.expected_fpwr = data["fpwr"]
                self.expected_until = now + 30
                if data["fpwr"] == "OFF":
                    self.auto_turned_on = False
            self.pending.append((dict(data), now + 8))
        self.backend.send_state_set(data)
        return {"ok": True, "sent": data}

    # ---- API-Ausgabe ----
    def snapshot(self):
        with self.lock:
            st = self.effective_state()
            sens = self.sensors()
            ps = self.product_state

            def pct(key):
                v = to_number(ps.get(key))
                return int(v) if v is not None else None

            tilt = None
            if st.get("anct") == "BRZE":
                tilt = "BRZE"
            else:
                t = to_number(st.get("otau"))
                if t is None:
                    t = to_number(st.get("otal"))
                tilt = str(int(t)) if t is not None else None
            fnsp = st.get("fnsp")
            speed = None
            if st.get("auto") == "ON" or fnsp == "AUTO":
                speed = "AUTO"
            else:
                n = to_number(fnsp)
                speed = int(n) if n is not None else None
            sltm = st.get("sltm")
            now = self.clock()
            return {
                "ok": True,
                "version": VERSION,
                "mock": self.mock,
                "now": now,
                "device": {
                    "serial": self.cfg.get("serial"),
                    "product_type": self.cfg.get("product_type"),
                    "room": self.cfg.get("room", "Wohnzimmer"),
                    "home": self.cfg.get("home") or self.cfg.get("place") or "",
                    "model": self.cfg.get("model") or "",
                    "host": self.cfg.get("host"),
                    "firmware": ps.get("fwy") or ps.get("firmware") or None,
                },
                "connection": {
                    "connected": self.connected,
                    "error": self.connection_error,
                    "since": self.connected_since,
                },
                "state": {
                    "power": st.get("fpwr"),
                    "auto": st.get("auto"),
                    "night": st.get("nmod"),
                    "fan_state": st.get("fnst"),
                    "speed": speed,
                    "tilt": tilt,
                    "timer": sltm,
                    "monitoring": ps.get("rhtm"),
                    "carbon_filter": pct("cflr"),
                    "hepa_filter": pct("hflr"),
                    "catalytic_filter": ps.get("sflt"),
                    "rssi": ps.get("rssi"),
                    "front_airflow": st.get("fdir"),
                    "updated": self.state_updated,
                },
                "sensors": sens,
                "sensors_updated": self.env_updated,
                "air_quality": air_quality(sens),
                "outdoor": self.outdoor.snapshot() if getattr(self, "outdoor", None) is not None else outdoor_unavailable(),
                "setup": {
                    "configured": self.mock or is_configured(self.cfg),
                    "location_configured": has_location(self.cfg),
                },
                "automation": {
                    "settings": dict(self.settings),
                    "quiet": {
                        "enabled": bool(self.settings.get("quiet_enabled", False)),
                        "active": quiet_active_at(self.settings, now),
                        "start": self.settings.get("quiet_start", "23:00"),
                        "end": self.settings.get("quiet_end", "07:00"),
                    },
                    "status": self.automation_status(),
                    "last_action": self.last_action,
                    "last_action_time": self.last_action_time,
                    "tv_hint": self.tv_hint_status(),
                },
                "raw": {"product_state": dict(ps), "environment": dict(self.env)} if self.mock or os.environ.get("AIRPURIFIER_DEBUG_RAW") else None,
            }


# --------------------------------------------------------------------------
# Aussenluft am konfigurierten Ort (Open-Meteo Air Quality API, kostenlos, ohne API-Key)
# Outdoor air quality data by Open-Meteo.com (CC BY 4.0)
# --------------------------------------------------------------------------

OUTDOOR_URL = ("https://air-quality-api.open-meteo.com/v1/air-quality?latitude=%s&longitude=%s"
               "&current=european_aqi,pm2_5,pm10,nitrogen_dioxide,alder_pollen,birch_pollen,grass_pollen,"
               "mugwort_pollen,olive_pollen,ragweed_pollen&timezone=auto")
OUTDOOR_INTERVAL_SEC = 30 * 60
OUTDOOR_RETRY_SEC = 5 * 60
OUTDOOR_TIMEOUT_SEC = 10
OUTDOOR_POLLEN_KEYS = ("alder_pollen", "birch_pollen", "grass_pollen", "mugwort_pollen", "olive_pollen", "ragweed_pollen")


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


def _round_or_none(v, digits=0):
    f = _num(v)
    if f is None:
        return None
    r = round(f, digits)
    if digits == 0:
        return int(r)
    return r


def outdoor_unavailable():
    return {"available": False, "aqi": None, "level": None, "label": None, "pm25": None, "pm10": None,
            "no2": None, "no2_unit": u"µg/m³", "pollen_label": None, "pollen_max": None,
            "updated": None, "source": "Open-Meteo", "place": "", "configured": False}


def parse_outdoor(payload, now=None):
    """Wandelt die Open-Meteo-Antwort in den 'outdoor'-Block fuer /api/state um."""
    if isinstance(payload, (bytes, text_type)):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("unerwartete Antwort")
    cur = payload.get("current")
    if not isinstance(cur, dict):
        raise ValueError("kein 'current' in Antwort")
    aqi_f = _num(cur.get("european_aqi"))
    aqi = int(round(aqi_f)) if aqi_f is not None else None
    if aqi is None:
        level, label = None, None
    elif aqi <= 20:
        level, label = 0, u"Sehr Gut"
    elif aqi <= 40:
        level, label = 0, u"Gut"
    elif aqi <= 60:
        level, label = 1, u"Mittel"
    elif aqi <= 80:
        level, label = 2, u"Schlecht"
    else:
        level, label = 3, u"Sehr Schlecht"
    vals = [_num(cur.get(k)) for k in OUTDOOR_POLLEN_KEYS]
    vals = [v for v in vals if v is not None]
    pmax = max(vals) if vals else 0.0   # Winter: Pollen = null -> Gering
    if pmax < 10:
        pollen = u"Gering"
    elif pmax < 50:
        pollen = u"Mittel"
    elif pmax < 150:
        pollen = u"Hoch"
    else:
        pollen = u"Sehr Hoch"
    pm25 = _round_or_none(cur.get("pm2_5"), 1)
    pm10 = _round_or_none(cur.get("pm10"), 1)
    no2 = _round_or_none(cur.get("nitrogen_dioxide"), 1)
    out = outdoor_unavailable()
    out.update({
        "available": aqi is not None or pm25 is not None,
        "aqi": aqi, "level": level, "label": label,
        "pm25": pm25, "pm10": pm10, "no2": no2,
        "pollen_label": pollen, "pollen_max": round(pmax, 1),
        "updated": int(now if now is not None else time.time()),
    })
    return out


def https_get_json(url, timeout, headers=None, data=None, method=None):
    """HTTPS-Aufruf, gibt (code, json) zurueck. Bei alten CA-Zertifikaten einmal ohne Pruefung."""
    try:
        from urllib2 import Request, URLError, HTTPError
    except ImportError:
        from urllib.request import Request, URLError
        from urllib.error import HTTPError
    req = Request(url, data=data, headers=headers or {})
    if method:
        try:
            req.get_method = lambda: method
        except Exception:
            pass
    ctx = None
    try:
        resp = urlopen(req, timeout=timeout)
    except HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, body
    except (URLError, IOError) as e:
        reason = getattr(e, "reason", e)
        try:
            import ssl
            is_ssl = isinstance(reason, ssl.SSLError) or "CERTIFICATE" in str(reason).upper() or "SSL" in str(reason).upper()
        except Exception:
            is_ssl = False
        if not is_ssl:
            raise
        import ssl
        ctx = ssl._create_unverified_context()
        log("HTTPS: Zertifikatspruefung fehlgeschlagen, lade ohne Pruefung")
        try:
            resp = urlopen(req, timeout=timeout, context=ctx)
        except HTTPError as e2:
            try:
                body = e2.read()
            except Exception:
                body = b""
            return e2.code, body
    try:
        code = resp.getcode()
        body = resp.read()
    finally:
        try:
            resp.close()
        except Exception:
            pass
    return code, body


def fetch_outdoor(lat, lon, timeout=OUTDOOR_TIMEOUT_SEC):
    """Laedt die Aussenluft fuer die Koordinaten. Bei alten CA-Zertifikaten einmal ohne Zertifikatspruefung."""
    try:
        from urllib2 import Request, URLError
    except ImportError:
        from urllib.request import Request, URLError
    try:
        from urllib2 import Request, URLError
    except ImportError:
        from urllib.request import Request, URLError
    url = OUTDOOR_URL % ("%.4f" % float(lat), "%.4f" % float(lon))
    req = Request(url, headers={"User-Agent": "airpurifier-control-outdoor/1.0"})
    try:
        resp = urlopen(req, timeout=timeout)
    except (URLError, IOError) as e:
        reason = getattr(e, "reason", e)
        try:
            import ssl
            is_ssl = isinstance(reason, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(reason) or "SSL" in str(reason).upper()
        except Exception:
            is_ssl = False
        if not is_ssl:
            raise
        import ssl
        ctx = ssl._create_unverified_context()
        log("Aussenluft: Zertifikatspruefung fehlgeschlagen (%s), lade ohne Pruefung", reason)
        resp = urlopen(req, timeout=timeout, context=ctx)
    try:
        body = resp.read()
    finally:
        try:
            resp.close()
        except Exception:
            pass
    if not isinstance(body, text_type):
        body = body.decode("utf-8", "replace")
    return json.loads(body)


class OutdoorMonitor(object):
    """Hintergrund-Thread: holt alle 30 min die Aussenluft, bei Fehler nach 5 min erneut."""

    def __init__(self, fetcher=None, clock=None, fixed=None, location=None):
        self.fetcher = fetcher or fetch_outdoor
        self.clock = clock or time.time
        self.fixed = fixed
        self.location = location  # Funktion -> (lat, lon, place) oder None
        self.lock = threading.Lock()
        self.data = outdoor_unavailable()
        self.last_error = None
        self.stop_evt = threading.Event()
        self.thread = None
        self.wake = threading.Event()

    def snapshot(self):
        with self.lock:
            return dict(self.data)

    def trigger(self):
        self.wake.set()

    def refresh(self):
        loc = None
        if self.location is not None:
            try:
                loc = self.location()
            except Exception:
                loc = None
        if self.fixed is None and not loc:
            with self.lock:
                self.data = outdoor_unavailable()
            return True
        try:
            if self.fixed is not None:
                data = parse_outdoor(self.fixed, self.clock())
            else:
                data = parse_outdoor(self.fetcher(loc[0], loc[1]), self.clock())
            data["configured"] = True
            if loc and len(loc) > 2:
                data["place"] = loc[2] or ""
            with self.lock:
                self.data = data
                self.last_error = None
            return True
        except Exception as e:
            with self.lock:
                self.last_error = str(e)
                if self.data.get("available") and self.data.get("updated") and                         self.clock() - self.data["updated"] > 3 * OUTDOOR_INTERVAL_SEC:
                    self.data = outdoor_unavailable()
            log("Aussenluft nicht verfuegbar: %s", e)
            return False

    def _loop(self):
        while not self.stop_evt.is_set():
            ok = self.refresh()
            self.wake.wait(OUTDOOR_INTERVAL_SEC if ok else OUTDOOR_RETRY_SEC)
            self.wake.clear()

    def start(self):
        self.thread = threading.Thread(target=self._loop, name="outdoor")
        self.thread.daemon = True
        self.thread.start()

    def stop(self):
        self.stop_evt.set()


# --------------------------------------------------------------------------
# Setup: Konfiguration lesen/schreiben, Geocoding, MyDyson-Einmal-Abruf
# --------------------------------------------------------------------------

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search?name=%s&count=5&language=de&format=json"
CLOUD_HOST = "https://appapi.cp.dyson.com"
CLOUD_HEADERS_UA = "android client"
CLOUD_CHALLENGE_TTL = 900


def public_config(app):
    cfg = app.cfg
    return {
        "ok": True,
        "configured": app.mock or is_configured(cfg),
        "host": to_text(cfg.get("host") or ""),
        "port": cfg.get("port", 1883),
        "serial": to_text(cfg.get("serial") or ""),
        "product_type": to_text(cfg.get("product_type") or ""),
        "model": to_text(cfg.get("model") or ""),
        "room": to_text(cfg.get("room") or ""),
        "place": to_text(cfg.get("place") or ""),
        "postal_code": to_text(cfg.get("postal_code") or ""),
        "latitude": cfg.get("latitude"),
        "longitude": cfg.get("longitude"),
        "location_configured": has_location(cfg),
        "has_password": bool(cfg.get("password")),
        "http_port": cfg.get("http_port", 8099),
        "models": [{"model": m, "product_type": t, "name": discovery.MODEL_NAMES.get(m, "")} for m, t in MODEL_PRESETS],
    }


def _clean(v, maxlen=120):
    if v is None:
        return ""
    v = to_text(v).strip()
    if len(v) > maxlen:
        raise CommandError("Eingabe zu lang")
    return v


_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\.\-]{0,252}$")
_SERIAL_RE = re.compile(r"^[A-Za-z0-9\-]{3,40}$")
_TYPE_RE = re.compile(r"^[A-Za-z0-9]{2,8}$")


DACH = ("DE", "AT", "CH", "LI", "LU")


def _open_meteo_raw(q, count, timeout):
    url = GEOCODE_URL % quote(to_bytes(q), safe="")
    url = url.replace("count=5", "count=%d" % count)
    code, body = https_get_json(url, timeout, headers={"User-Agent": "airpurifier-control-geocode/1.0"})
    if code != 200:
        raise CommandError("Geocoding fehlgeschlagen (HTTP %s)" % code)
    return json.loads(to_text(body)).get("results") or []


def _open_meteo_search(q, count=10, timeout=10):
    """Sucht den Ort; bei ASCII-Umschreibungen (Koeln, Zuerich) wird auch die
    Umlaut-Schreibweise probiert. Treffer aus DE/AT/CH/LI/LU werden bevorzugt."""
    q = to_text(q)
    results = _open_meteo_raw(q, count, timeout)
    variants = []
    low = q.lower()
    if any(x in low for x in ("ae", "oe", "ue")):
        v = q
        for a, b in (("ae", u"ä"), ("oe", u"ö"), ("ue", u"ü"),
                     ("Ae", u"Ä"), ("Oe", u"Ö"), ("Ue", u"Ü")):
            v = v.replace(a, b)
        if v != q:
            variants.append(v)
    for v in variants:
        try:
            alt = _open_meteo_raw(v, count, timeout)
        except Exception:
            alt = []
        exact = [r for r in alt if to_text(r.get("name") or "").lower() == v.lower()]
        if exact:
            results = exact + [r for r in alt if r not in exact]
        elif alt and not results:
            results = alt
    dach = [r for r in results if to_text(r.get("country_code") or "") in DACH]
    if dach and results and to_text(results[0].get("country_code") or "") not in DACH:
        # nur bevorzugen, wenn der Name wirklich passt
        n0 = to_text(dach[0].get("name") or "").lower()
        if n0 in [q.lower()] + [to_text(v).lower() for v in variants]:
            results = dach + [r for r in results if r not in dach]
    return results


def _nominatim_postcode(pc, timeout=10):
    """Fallback fuer Postleitzahlen, die Open-Meteo nicht findet (z. B. deutsche PLZ).
    Daten (c) OpenStreetMap-Mitwirkende, ODbL."""
    url = ("https://nominatim.openstreetmap.org/search?postalcode=%s&countrycodes=de,at,ch,li,lu"
           "&format=json&addressdetails=1&accept-language=de&limit=1") % quote(to_bytes(pc), safe="")
    code, body = https_get_json(url, timeout, headers={"User-Agent": "airpurifier-control/1.0 (geocode)"})
    if code != 200:
        return None
    res = json.loads(to_text(body))
    if not res:
        return None
    r = res[0]
    addr = r.get("address") or {}
    name = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or ""
    if not name:
        parts = [x.strip() for x in to_text(r.get("display_name") or "").split(",")]
        name = parts[-2] if len(parts) >= 2 else (parts[0] if parts else pc)
    return float(r["lat"]), float(r["lon"]), (pc + " " + to_text(name)).strip(), pc


def geocode(query, postal_code=None, timeout=10):
    """Ort/PLZ -> (lat, lon, Anzeigename, PLZ) ueber die Open-Meteo Geocoding API.
    Postleitzahlen: Treffer nur, wenn die PLZ in den postcodes des Ergebnisses steht;
    sonst Fallback ueber Nominatim (OpenStreetMap)."""
    q = to_text(query or "").strip()
    if not q:
        raise CommandError("Ort oder PLZ fehlt")
    tokens = q.replace(",", " ").split()
    pc = None
    for t in tokens:
        if t.isdigit() and 4 <= len(t) <= 5:
            pc = t
            break
    rest = " ".join([t for t in tokens if t != pc]).strip()
    if pc:
        if not rest:
            # Reine PLZ: zuerst im deutschsprachigen Raum suchen (Open-Meteo findet z. B.
            # deutsche PLZ nicht und liefert sonst fremde Treffer wie 8001 Kapstadt).
            try:
                fb = _nominatim_postcode(pc, timeout)
            except Exception as e:
                log("PLZ-Suche (OpenStreetMap) fehlgeschlagen: %s", e)
                fb = None
            if fb:
                return fb
        if rest:
            res = _open_meteo_search(rest, 10, timeout)
            for r in res:
                pcs = [to_text(x) for x in (r.get("postcodes") or [])]
                if pc in pcs and (len(pcs) <= 12 or pcs[0] == pc):
                    return float(r["latitude"]), float(r["longitude"]), (pc + " " + to_text(r.get("name") or rest)).strip(), pc
            if res:
                # Ortsname gefunden, PLZ dort nicht gelistet -> Koordinaten des Ortes verwenden
                r = res[0]
                return float(r["latitude"]), float(r["longitude"]), (pc + " " + to_text(r.get("name") or rest)).strip(), pc
        searches = [pc]
        for sq in searches:
            for r in _open_meteo_search(sq, 10, timeout):
                pcs = [to_text(x) for x in (r.get("postcodes") or [])]
                # Grosse Staedte listen hunderte PLZ (z. B. New York) - nur eindeutige Treffer zaehlen
                if pc in pcs and (len(pcs) <= 12 or pcs[0] == pc):
                    name = to_text(r.get("name") or "")
                    return float(r["latitude"]), float(r["longitude"]), (pc + " " + name).strip(), pc
        try:
            fb = _nominatim_postcode(pc, timeout)
        except Exception as e:
            log("PLZ-Fallback fehlgeschlagen: %s", e)
            fb = None
        if fb:
            return fb
        if rest:
            res = _open_meteo_search(rest, 5, timeout)
            if res:
                r = res[0]
                return float(r["latitude"]), float(r["longitude"]), (pc + " " + to_text(r.get("name") or rest)).strip(), pc
        raise CommandError("PLZ '%s' wurde nicht gefunden - bitte zusaetzlich den Ort angeben" % pc)
    results = _open_meteo_search(q, 5, timeout)
    if not results:
        raise CommandError("Ort '%s' wurde nicht gefunden" % q)
    best = results[0]
    name = to_text(best.get("name") or q)
    pcs = best.get("postcodes") or []
    pc0 = to_text(pcs[0]) if len(pcs) == 1 else ""
    label = (pc0 + " " + name).strip() if pc0 else name
    return float(best["latitude"]), float(best["longitude"]), label, pc0


def apply_config_update(app, body):
    """Uebernimmt Setup-Daten, speichert config.json (chmod 600) und verbindet MQTT neu."""
    with app.backend_lock:
        new = dict(app.cfg)
        if "ip" in body and "host" not in body:
            body = dict(body)
            body["host"] = body.get("ip")
        if "host" in body:
            h = _clean(body.get("host"))
            if h and not _HOST_RE.match(h):
                raise CommandError("IP-Adresse/Hostname ungueltig")
            new["host"] = h
        if "serial" in body:
            sr = _clean(body.get("serial"), 40).upper()
            if sr and not _SERIAL_RE.match(sr):
                raise CommandError("Seriennummer ungueltig")
            new["serial"] = sr
            new["username"] = sr
        if "model" in body:
            m = _clean(body.get("model"), 20).upper()
            new["model"] = m
            for pm, pt in MODEL_PRESETS:
                if pm == m and not body.get("product_type"):
                    new["product_type"] = pt
        if "product_type" in body:
            pt = _clean(body.get("product_type"), 8).upper()
            if pt and not _TYPE_RE.match(pt):
                raise CommandError("Produkttyp ungueltig")
            if pt:
                new["product_type"] = pt
        if "port" in body:
            try:
                new["port"] = int(body.get("port"))
            except (TypeError, ValueError):
                raise CommandError("MQTT-Port ungueltig")
        if "room" in body:
            new["room"] = _clean(body.get("room"), 40)
        pw = body.get("password")
        if pw is not None and _clean(pw, 200) != "" and set(_clean(pw, 200)) != set(["*"]):
            new["password"] = _clean(pw, 200)
        loc_changed = False
        pick = body.get("location_pick")
        if isinstance(pick, dict):
            la, lo = _num(pick.get("latitude")), _num(pick.get("longitude"))
            if la is None or lo is None or not (-90 <= la <= 90 and -180 <= lo <= 180):
                raise CommandError("Koordinaten ungueltig")
            label = _clean(pick.get("label") or pick.get("name"), 80)
            if not label:
                raise CommandError("Ort fehlt")
            new["latitude"] = round(la, 4)
            new["longitude"] = round(lo, 4)
            new["place"] = label
            new["postal_code"] = _clean(pick.get("postal_code"), 12)
            new["location_query"] = label
            loc_changed = True
            pick = None
            body = dict(body)
            body.pop("location", None)
            body.pop("place", None)
            body.pop("postal_code", None)
        place_in = body.get("location", body.get("place_query"))
        if place_in is None and ("place" in body or "postal_code" in body):
            place_in = _clean(body.get("postal_code"), 12) or _clean(body.get("place"), 80)
            if "place" in body and "postal_code" in body and _clean(body.get("postal_code"), 12):
                place_in = _clean(body.get("postal_code"), 12)
        if place_in is not None:
            q = _clean(place_in, 80)
            old_q = to_text(app.cfg.get("location_query") or "")
            if q == "":
                new["latitude"] = None
                new["longitude"] = None
                new["place"] = ""
                new["postal_code"] = ""
                new["location_query"] = ""
                loc_changed = True
            elif q != old_q or not has_location(app.cfg):
                lat, lon, label, pc = geocode(q, q if q.isdigit() else None)
                new["latitude"] = round(lat, 4)
                new["longitude"] = round(lon, 4)
                new["place"] = label
                new["postal_code"] = pc
                new["location_query"] = q
                loc_changed = True
        if body.get("latitude") is not None and body.get("longitude") is not None and place_in is None:
            la, lo = _num(body.get("latitude")), _num(body.get("longitude"))
            if la is None or lo is None or not (-90 <= la <= 90 and -180 <= lo <= 180):
                raise CommandError("Koordinaten ungueltig")
            new["latitude"], new["longitude"] = round(la, 4), round(lo, 4)
            loc_changed = True
        if not new.get("product_type"):
            if new.get("host") or new.get("serial"):
                raise CommandError("Modell/Produkttyp fehlt")
        path = app.config_path
        if path:
            save_config(path, new)
        reconnect = any(new.get(k) != app.cfg.get(k) for k in ("host", "port", "serial", "product_type", "password", "username"))
        app.cfg = new
        if not app.mock and reconnect:
            old = app.backend
            try:
                old.stop()
            except Exception:
                pass
            with app.lock:
                app.product_state = {}
                app.env = {}
                app.connected = False
            if is_configured(new):
                app.backend = MQTTBackend(app, new)
            else:
                app.backend = IdleBackend(app)
            app.backend.start()
            log("Konfiguration gespeichert - MQTT-Verbindung neu aufgebaut")
        else:
            log("Konfiguration gespeichert")
        if loc_changed and getattr(app, "outdoor", None) is not None:
            app.outdoor.trigger()
    return public_config(app)


# ---- AES-256-CBC (nur Entschluesselung) fuer die lokalen Zugangsdaten aus der Cloud ----

_SBOX = None


def _build_sbox():
    p = 1
    q = 1
    sbox = [0] * 256
    while True:
        # p = p * 3 in GF(2^8)
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        # q /= 3
        q ^= (q << 1) & 0xFF
        q ^= (q << 2) & 0xFF
        q ^= (q << 4) & 0xFF
        if q & 0x80:
            q ^= 0x09
        q &= 0xFF
        x = q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) ^ ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4))
        sbox[p] = (x ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    return sbox


def _gmul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


def _aes256_expand(key):
    global _SBOX
    if _SBOX is None:
        _SBOX = _build_sbox()
    nk = 8
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 60):
        t = list(w[i - 1])
        if i % nk == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= rcon
            rcon = _gmul(rcon, 2)
        elif i % nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([w[i - nk][j] ^ t[j] for j in range(4)])
    return w


def _aes256_decrypt_block(block, w):
    inv = [0] * 256
    for i, v in enumerate(_SBOX):
        inv[v] = i
    s = list(block)

    def add_round_key(rnd):
        for c in range(4):
            for r in range(4):
                s[c * 4 + r] ^= w[rnd * 4 + c][r]

    def inv_shift_rows():
        for r in range(1, 4):
            col = [s[c * 4 + r] for c in range(4)]
            col = col[-r:] + col[:-r]
            for c in range(4):
                s[c * 4 + r] = col[c]

    def inv_sub():
        for i in range(16):
            s[i] = inv[s[i]]

    def inv_mix():
        for c in range(4):
            a = s[c * 4:c * 4 + 4]
            s[c * 4 + 0] = _gmul(a[0], 14) ^ _gmul(a[1], 11) ^ _gmul(a[2], 13) ^ _gmul(a[3], 9)
            s[c * 4 + 1] = _gmul(a[0], 9) ^ _gmul(a[1], 14) ^ _gmul(a[2], 11) ^ _gmul(a[3], 13)
            s[c * 4 + 2] = _gmul(a[0], 13) ^ _gmul(a[1], 9) ^ _gmul(a[2], 14) ^ _gmul(a[3], 11)
            s[c * 4 + 3] = _gmul(a[0], 11) ^ _gmul(a[1], 13) ^ _gmul(a[2], 9) ^ _gmul(a[3], 14)

    add_round_key(14)
    for rnd in range(13, 0, -1):
        inv_shift_rows()
        inv_sub()
        add_round_key(rnd)
        inv_mix()
    inv_shift_rows()
    inv_sub()
    add_round_key(0)
    return s


_CLOUD_KEY = bytes(bytearray(range(1, 33)))
_CLOUD_IV = bytes(bytearray(16))


def decrypt_local_credentials(enc):
    """Entschluesselt LocalCredentials -> lokales MQTT-Passwort (apPasswordHash)."""
    import base64
    raw = base64.b64decode(to_bytes(enc))
    w = _aes256_expand(bytearray(_CLOUD_KEY))
    out = bytearray()
    prev = bytearray(_CLOUD_IV)
    for i in range(0, len(raw), 16):
        blk = bytearray(raw[i:i + 16])
        dec = _aes256_decrypt_block(blk, w)
        out.extend(bytearray([dec[j] ^ prev[j] for j in range(16)]))
        prev = blk
    if out:
        pad = out[-1]
        if 1 <= pad <= 16:
            out = out[:-pad]
    info = json.loads(bytes(out).decode("utf-8"))
    return info.get("apPasswordHash") or info.get("password")


def _cloud_request(method, path, payload=None, token=None, timeout=15):
    headers = {"User-Agent": CLOUD_HEADERS_UA, "Accept": "application/json"}
    data = None
    if payload is not None:
        data = to_bytes(json.dumps(payload))
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    return https_get_json(CLOUD_HOST + path, timeout, headers=headers, data=data, method=method)


def mydyson_fetch(app, body):
    """Einmal-Assistent: E-Mail -> OTP (+ Kontopasswort) -> lokale MQTT-Zugangsdaten.
    Die Cloud-Sitzung wird sofort danach verworfen; gespeichert wird nur das lokale MQTT-Passwort."""
    import uuid
    step = to_text(body.get("step") or "").lower()
    log("MyDyson-Abruf: Schritt '%s' angefragt", step or "-")
    now = time.time()
    for k in list(app.cloud_challenges.keys()):
        if now - app.cloud_challenges[k]["ts"] > CLOUD_CHALLENGE_TTL:
            del app.cloud_challenges[k]
    country = _clean(body.get("country") or "DE", 2).upper() or "DE"
    if step == "start":
        email = _clean(body.get("email"), 200)
        if "@" not in email:
            log("MyDyson-Abruf: ungueltige E-Mail-Adresse")
            raise CommandError("Bitte eine gültige E-Mail-Adresse eingeben")
        try:
            _cloud_request("GET", "/v1/provisioningservice/application/Android/version")
            code, resp = _cloud_request("POST", "/v3/userregistration/email/userstatus?country=" + quote(country), {"email": email})
            if code != 200:
                raise CommandError("MyDyson-Konto konnte nicht geprüft werden (HTTP %s)" % code)
            st = json.loads(to_text(resp) or "{}")
            if to_text(st.get("accountStatus") or "").upper() != "ACTIVE":
                raise CommandError("Kein aktives MyDyson-Konto für diese E-Mail")
            code, resp = _cloud_request("POST", "/v3/userregistration/email/auth?country=%s&culture=de-DE" % quote(country), {"email": email})
        except CommandError:
            raise
        except Exception as e:
            log("MyDyson-Abruf: Cloud nicht erreichbar (%s)", type(e).__name__); raise CommandError("MyDyson-Cloud nicht erreichbar (%s)" % e)
        if code == 429:
            raise CommandError("Dyson hat weitere Code-Anfragen vorübergehend gesperrt. Bitte ca. 15 Minuten warten und in dieser Zeit keinen neuen Code anfordern. Ein bereits per E-Mail erhaltener Code kann weiter verwendet werden: Bitte den Code und das MyDyson-Kontopasswort unten eingeben.")
        if code != 200:
            log("MyDyson-Abruf: Code-Anforderung fehlgeschlagen (HTTP %s)", code)
            raise CommandError("Code konnte nicht angefordert werden (HTTP %s)" % code)
        challenge = json.loads(to_text(resp) or "{}").get("challengeId")
        if not challenge:
            raise CommandError("Keine Challenge von der MyDyson-Cloud erhalten")
        sid = uuid.uuid4().hex
        app.cloud_challenges[sid] = {"email": email, "challenge": challenge, "ts": now}
        log("MyDyson-Abruf: Einmal-Code angefordert")
        return {"ok": True, "step": "verify", "session": sid,
                "message": "Ein Einmal-Code wurde an die E-Mail-Adresse gesendet."}
    if step == "verify":
        sid = to_text(body.get("session") or "")
        ch = app.cloud_challenges.get(sid)
        if not ch:
            raise CommandError("Die Anmeldung ist abgelaufen (nach ca. 15 Minuten). Bitte oben erneut einen Einmal-Code anfordern.")
        otp = to_text(body.get("otp") or "")
        otp = re.sub(r"\s+", "", otp)
        pw = body.get("account_password")
        pw = to_text(pw) if pw is not None else ""
        if not otp:
            raise CommandError("Einmal-Code fehlt")
        if "@" in otp or not re.search(r"\d", otp):
            raise CommandError("Bitte den Zahlencode aus der Dyson-E-Mail eingeben (nicht die E-Mail-Adresse)")
        if len(otp) > 12:
            raise CommandError("Der Einmal-Code ist zu lang. Bitte nur den Zahlencode aus der Dyson-E-Mail eingeben.")
        token = None
        try:
            code, resp = _cloud_request("POST", "/v3/userregistration/email/verify?country=" + quote(country), {
                "email": ch["email"], "password": pw, "challengeId": ch["challenge"], "otpCode": otp})
            if code in (400, 401, 403):
                raise CommandError("Der Einmal-Code oder das Kontopasswort ist falsch.\n\nBitte prüfen:\n- den neuesten Code aus der Dyson-E-Mail verwenden (ältere Codes gelten nicht mehr)\n- das Passwort deines MyDyson-Kontos eingeben (dasselbe wie in der MyDyson-App), nicht das WLAN-Passwort\n- nicht zu oft einen neuen Code anfordern, sonst sperrt Dyson neue Codes für ca. 15 Minuten")
            if code != 200:
                raise CommandError("Anmeldung fehlgeschlagen (HTTP %s)" % code)
            info = json.loads(to_text(resp) or "{}")
            token = info.get("token")
            if not token:
                raise CommandError("Kein Anmelde-Token erhalten")
            code, resp = _cloud_request("GET", "/v2/provisioningservice/manifest", token=token)
            if code != 200:
                raise CommandError("Geräteliste konnte nicht geladen werden (HTTP %s)" % code)
            devices = json.loads(to_text(resp) or "[]")
        except CommandError:
            raise
        except Exception as e:
            log("MyDyson-Abruf: Cloud nicht erreichbar (%s)", type(e).__name__); raise CommandError("MyDyson-Cloud nicht erreichbar (%s)" % e)
        finally:
            token = None
            info = None
        app.cloud_challenges.pop(sid, None)
        found = []
        for d in devices if isinstance(devices, list) else []:
            if not isinstance(d, dict) or not d.get("LocalCredentials"):
                continue
            try:
                lpw = decrypt_local_credentials(d.get("LocalCredentials"))
            except Exception:
                lpw = None
            if not lpw:
                continue
            found.append({
                "serial": to_text(d.get("Serial") or "").upper(),
                "product_type": to_text(d.get("ProductType") or ""),
                "name": to_text(d.get("Name") or ""),
                "_pw": lpw,
            })
        devices = None
        if not found:
            raise CommandError("Keine Geräte mit lokalen Zugangsdaten im Konto gefunden")
        want = _clean(body.get("serial"), 40).upper() or to_text(app.cfg.get("serial") or "").upper()
        chosen = None
        if want:
            for d in found:
                if d["serial"] == want:
                    chosen = d
        if chosen is None and len(found) == 1:
            chosen = found[0]
        if chosen is None:
            ch_sid = uuid.uuid4().hex
            app.cloud_challenges[ch_sid] = {"ts": now, "devices": found}
            return {"ok": True, "step": "select", "session": ch_sid,
                    "devices": [{"serial": d["serial"], "product_type": d["product_type"], "name": d["name"]} for d in found]}
        return _store_cloud_device(app, chosen)
    if step == "select":
        sid = to_text(body.get("session") or "")
        ch = app.cloud_challenges.pop(sid, None)
        if not ch or "devices" not in ch:
            raise CommandError("Sitzung abgelaufen - bitte erneut starten")
        want = _clean(body.get("serial"), 40).upper()
        for d in ch["devices"]:
            if d["serial"] == want:
                return _store_cloud_device(app, d)
        raise CommandError("Gerät nicht gefunden")
    raise CommandError("step muss start, verify oder select sein")


def _store_cloud_device(app, dev):
    upd = {"password": dev["_pw"]}
    if not app.cfg.get("serial"):
        upd["serial"] = dev["serial"]
    if not app.cfg.get("product_type") and dev.get("product_type"):
        upd["product_type"] = dev["product_type"]
    if app.cfg.get("serial") and dev["serial"] and to_text(app.cfg.get("serial")).upper() != dev["serial"]:
        upd["serial"] = dev["serial"]
    apply_config_update(app, upd)
    dev["_pw"] = None
    log("MyDyson-Abruf: lokales MQTT-Passwort gespeichert, Cloud-Sitzung verworfen")
    return {"ok": True, "step": "done", "serial": dev["serial"], "product_type": dev.get("product_type"),
            "name": dev.get("name"), "has_password": True, "configured": is_configured(app.cfg),
            "message": "Lokales MQTT-Passwort gespeichert. Die Cloud-Sitzung wurde verworfen."}


# --------------------------------------------------------------------------
# Ersteinrichtung: Netzwerksuche, QR-Code, Setup-Status
# --------------------------------------------------------------------------

class DiscoveryState(object):
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.devices = []
        self.method = ""
        self.started = 0
        self.finished = 0
        self.error = ""

    def start(self):
        with self.lock:
            if self.running:
                return False
            self.running = True
            self.started = time.time()
            self.error = ""
        t = threading.Thread(target=self._run, name="discovery")
        t.daemon = True
        t.start()
        return True

    def _run(self):
        devices, method, err = [], "", ""
        try:
            devices, method = discovery.discover()
        except Exception as e:
            err = to_text(str(e))
            log("Netzwerksuche fehlgeschlagen: %s", e)
        with self.lock:
            self.devices = devices
            self.method = method
            self.error = err
            self.finished = time.time()
            self.running = False
        log("Netzwerksuche beendet (%s): %d Geraet(e)", method or "-", len(devices))

    def snapshot(self):
        with self.lock:
            devs = []
            for d in self.devices:
                devs.append({
                    "ip": d.get("ip", ""), "port": d.get("port", 1883), "serial": d.get("serial", ""),
                    "product_type": d.get("product_type", ""), "model": d.get("model", ""),
                    "label": d.get("label", ""), "source": d.get("source", ""),
                })
            return {"ok": True, "running": self.running, "devices": devs, "method": self.method,
                    "error": self.error, "started": self.started, "finished": self.finished}


def setup_url(app):
    ip = discovery.local_ip() or "127.0.0.1"
    port = int(app.cfg.get("http_port", 8099) or 8099)
    return "http://%s:%d/setup" % (ip, port)



def _coord_text(lat, lon):
    def one(v, pos, neg):
        v = float(v)
        return ("%.2f %s" % (abs(v), pos if v >= 0 else neg))
    return one(lat, "N", "S") + ", " + one(lon, "O", "W")


def _location_result(name, lat, lon, postal="", region="", country="", district=""):
    label = to_text(name or "").strip()
    extra = []
    district = to_text(district or "").strip()
    if district and district != label and district not in extra:
        extra.append(district)
    if region and to_text(region) != label and to_text(region) not in extra:
        extra.append(to_text(region))
    if country:
        extra.append(to_text(country))
    display = label
    if extra:
        display = label + ", " + ", ".join(extra)
    pc = to_text(postal or "").strip()
    if pc:
        display += ", PLZ " + pc
    return {
        "name": label,
        "label": display,
        "latitude": round(float(lat), 4),
        "longitude": round(float(lon), 4),
        "postal_code": pc,
    }


def location_search(query, timeout=8):
    q = to_text(query or "").strip()
    if len(q) < 2:
        raise CommandError("Bitte mindestens zwei Buchstaben eingeben")
    url = "https://geocoding-api.open-meteo.com/v1/search?name=%s&language=de&count=10&format=json" % quote(to_bytes(q), safe="")
    code, body = https_get_json(url, timeout, headers={"User-Agent": "airpurifier-control-geocode/1.0"})
    if code != 200:
        raise CommandError("Ortssuche fehlgeschlagen (HTTP %s)" % code)
    results = json.loads(to_text(body) or "{}").get("results") or []
    out = []
    seen = set()
    for r in results[:10]:
        if r.get("latitude") is None or r.get("longitude") is None:
            continue
        # Echte Duplikate (gleicher Ort, praktisch gleiche Koordinaten) nur einmal zeigen
        key = (to_text(r.get("name") or "").strip().lower(), round(float(r["latitude"]), 2), round(float(r["longitude"]), 2))
        if key in seen:
            continue
        seen.add(key)
        pcs = [to_text(x).strip() for x in (r.get("postcodes") or []) if to_text(x).strip()]
        pc = pcs[0] if pcs else ""
        district = r.get("admin3") or r.get("admin2") or ""
        item = _location_result(r.get("name"), r.get("latitude"), r.get("longitude"), pc, r.get("admin1"), r.get("country"), district)
        if not pc:
            item["label"] += ", " + _coord_text(r["latitude"], r["longitude"])
        out.append(item)
    # Bleiben zwei verschiedene Orte gleich beschriftet, Koordinaten anhaengen
    labels = {}
    for item in out:
        labels[item["label"]] = labels.get(item["label"], 0) + 1
    for item in out:
        if labels[item["label"]] > 1 and _coord_text(item["latitude"], item["longitude"]) not in item["label"]:
            item["label"] += ", " + _coord_text(item["latitude"], item["longitude"])
    return {"ok": True, "results": out}


def location_suggest(timeout=6):
    """Ortsvorschlag per IP-Geolocation. Speichert nichts."""
    errors = []
    try:
        code, body = https_get_json("https://ipapi.co/json/", timeout, headers={"User-Agent": "airpurifier-control/1.0"})
        if code == 200:
            data = json.loads(to_text(body) or "{}")
            if data.get("latitude") is not None and data.get("city"):
                item = _location_result(data.get("city"), data.get("latitude"), data.get("longitude"), data.get("postal"), data.get("region"), data.get("country_name"))
                item["ok"] = True
                item["source"] = "ipapi"
                return item
        errors.append("ipapi HTTP %s" % code)
    except Exception as e:
        errors.append("ipapi %s" % type(e).__name__)
    try:
        code, body = _http("http://ip-api.com/json/?fields=status,city,regionName,country,lat,lon,zip", timeout)
        if code == 200:
            data = json.loads(to_text(body) or "{}")
            if data.get("status") == "success" and data.get("city") and data.get("lat") is not None:
                item = _location_result(data.get("city"), data.get("lat"), data.get("lon"), data.get("zip"), data.get("regionName"), data.get("country"))
                item["ok"] = True
                item["source"] = "ip-api"
                return item
        errors.append("ip-api HTTP %s" % code)
    except Exception as e:
        errors.append("ip-api %s" % type(e).__name__)
    log("Ortsvorschlag per IP nicht verfuegbar (%s)", "; ".join(errors))
    return {"ok": False, "error": "Ort konnte per IP nicht ermittelt werden. Bitte den Ort suchen."}


def setup_status(app):
    cfg = app.cfg
    model = to_text(cfg.get("model") or "")
    ptype = to_text(cfg.get("product_type") or "")
    if not model and ptype:
        model = discovery.TYPE_TO_MODEL.get(ptype.upper(), "")
    return {
        "ok": True,
        "configured": app.mock or is_configured(cfg),
        "has_password": bool(cfg.get("password")),
        "host": to_text(cfg.get("host") or ""),
        "serial": to_text(cfg.get("serial") or ""),
        "product_type": ptype,
        "model": model,
        "label": discovery.model_label(model, ptype) if (model or ptype) else "",
        "room": to_text(cfg.get("room") or ""),
        "place": to_text(cfg.get("place") or ""),
        "setup_url": setup_url(app),
        "version": VERSION,
        "connected": bool(app.connected),
        "connection_error": to_text(app.connection_error or ""),
        "location_configured": has_location(cfg),
        "automation_enabled": bool(getattr(app, "settings", {}).get("enabled", False)),
        "pending_login": pending_login(app),
    }


def pending_login(app):
    """Laufende MyDyson-Anmeldung (Code angefordert, noch nicht bestaetigt), damit /setup
    nach einem Neuladen oder auf einem anderen Geraet direkt Code und Passwort abfragt."""
    now = time.time()
    best = None
    for sid, ch in list(app.cloud_challenges.items()):
        if not isinstance(ch, dict) or not ch.get("challenge"):
            continue
        left = CLOUD_CHALLENGE_TTL - (now - ch.get("ts", 0))
        if left <= 0:
            continue
        if best is None or ch.get("ts", 0) > best[1].get("ts", 0):
            best = (sid, ch)
    if best is None:
        return None
    return {"session": best[0], "expires_in": int(CLOUD_CHALLENGE_TTL - (now - best[1].get("ts", 0)))}


SETUP_PAGE = u"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AirPurifier Control - Einrichtung</title>
<link rel="icon" href="/static/icon-192.png">
<style>
body { margin:0; background:#101010; color:#eee; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
.wrap { max-width:520px; margin:0 auto; padding:20px 16px 40px; }
h1 { font-size:24px; margin:6px 0 2px; }
.sub { color:#9a9a9a; font-size:14px; margin:0 0 18px; line-height:1.4; }
.card { background:#1b1b1b; border-radius:16px; padding:18px; margin-bottom:14px; }
h2 { font-size:18px; margin:0 0 8px; }
label { display:block; font-size:14px; color:#bbb; margin:12px 0 4px; }
input, select { width:100%; box-sizing:border-box; font-size:17px; padding:11px; border-radius:10px; border:1px solid #3a3a3a; background:#252525; color:#fff; }
button { font-size:17px; padding:12px 18px; border-radius:12px; border:0; background:#1677d2; color:#fff; margin-top:14px; width:100%; }
button.secondary { background:#333; }
a.btn { display:block; box-sizing:border-box; text-align:center; text-decoration:none; font-size:17px; padding:12px 18px; border-radius:12px; background:#333; color:#fff; margin-top:14px; }
.msg { font-size:15px; margin-top:12px; min-height:20px; line-height:1.4; white-space:pre-line; }
.err { color:#ff6b5b; } .ok { color:#4cd964; }
.dev { color:#cfcfcf; font-size:15px; line-height:1.5; white-space:pre-line; }
.hint { color:#bdbdbd; font-size:14px; line-height:1.45; margin:8px 0 0; }
.saved { color:#4cd964; font-size:17px; font-weight:600; margin:4px 0 6px; }
.note { white-space:pre-line; background:#2a2410; border-left:4px solid #e5b243; border-radius:8px; padding:10px 12px; margin-top:12px; color:#f0e2b6; font-size:15px; line-height:1.45; }
.foot { color:#666; font-size:12px; text-align:center; margin-top:20px; }
</style></head><body><div class="wrap">
<h1>AirPurifier Control</h1>
<p class="sub">Einrichtung: Mit der MyDyson-Anmeldung holt die Dreambox das lokale Passwort des Luftreinigers.</p>
<div class="card"><h2>Gefundenes Gerät</h2><div class="dev" id="dev">wird geladen ...</div></div>
<div class="card" id="login">
<h2>1. MyDyson-E-Mail</h2>
<p class="hint">Bitte die E-Mail-Adresse eingeben, mit der du dich in der MyDyson-App anmeldest. Dyson schickt dann einen Einmal-Code per E-Mail.</p>
<label for="email">E-Mail-Adresse des MyDyson-Kontos</label><input id="email" name="email" type="email" autocomplete="email" inputmode="email">
<button id="send">Einmal-Code anfordern</button>
<div id="step2" style="display:none">
<h2 style="margin-top:18px">2. Code und Kontopasswort</h2>
<p class="hint" id="codeHint">Bitte den Code aus der Dyson-E-Mail und das Passwort deines MyDyson-Kontos eingeben.</p>
<label for="otp">Einmal-Code aus der E-Mail</label><input id="otp" name="one-time-code" type="text" inputmode="numeric" pattern="[0-9]*" autocomplete="one-time-code" autocorrect="off" autocapitalize="off" spellcheck="false">
<label for="pw">Passwort deines MyDyson-Kontos (dasselbe wie in der MyDyson-App)</label><input id="pw" name="password" type="password" autocomplete="current-password">
<button id="verify">Anmeldung abschließen</button>
</div>
<div id="step3" style="display:none">
<h2 style="margin-top:18px">3. Gerät auswählen</h2>
<label for="sel">Gerät</label><select id="sel"></select>
<button id="choose">Übernehmen</button>
</div>
<div class="msg" id="msg"></div>
</div>
<div class="card" id="loc">
<h2>Ort für die Außenluft</h2>
<p class="saved" id="locSaved" style="display:none"></p>
<div id="locSuggestBox">
<p class="dev" id="locSuggest">Vorschlag wird geladen ...</p>
<button id="locAccept" style="display:none">Vorschlag übernehmen</button>
</div>
<div id="locSearchBox">
<label for="locq">Anderen Ort suchen</label><input id="locq" name="place-search" autocomplete="off" placeholder="Ort oder einige Buchstaben">
<button id="locSearch">Suchen</button>
<div id="locResults"></div>
</div>
<button id="locChange" class="secondary" style="display:none">Ort ändern</button>
<div class="msg" id="locMsg"></div>
</div>
<div class="card" id="done" style="display:none"><h2 class="ok" id="doneTitle">Fertig</h2>
<p class="dev" id="doneText">Das lokale Passwort wurde gespeichert. Bitte weiter am Fernseher.</p>
<div class="note" id="autoNote" style="display:none"></div>
<button id="autoOff" class="secondary" style="display:none">Automatik ausschalten</button>
<a class="btn" id="autoLink" href="/#auto" style="display:none">Automatik und Grenzwerte öffnen</a>
<div class="msg" id="autoMsg"></div>
<p class="dev" id="browserNote">Weiter bedienen mit der Browser-Steuerung von AirPurifier Control: Die Steuerung öffnet sich direkt im Browser deines Handys – auch in Chrome unter Android. Du musst dafür nichts installieren.</p>
<p class="dev" style="margin-top:12px">Bitte weiter am Fernseher: Dort Raum und Ort prüfen und mit OK abschließen.</p></div>
<p class="foot">AirPurifier Control - inoffizielles Community-Plugin, keine Verbindung zu Dyson.<br>
Die Cloud-Anmeldung wird nur einmal zum Abruf des lokalen Passworts genutzt und danach verworfen.</p>
</div>
<script>
(function () {
  var session = null, selectSession = null;
  var TIMEOUT_MS = 20000;
  function $(id) { return document.getElementById(id); }
  function msg(t, c) { var e = $("msg"); e.textContent = t || ""; e.className = "msg" + (c ? " " + c : ""); }
  function errText(e) {
    if (e && e.name === "AbortError") return "Zeitüberschreitung: Der Dienst hat nicht innerhalb von 20 Sekunden geantwortet. Bitte erneut versuchen.";
    if (e && e.userMessage) return e.userMessage;
    return "Verbindung zum Dienst fehlgeschlagen. Bitte WLAN prüfen und erneut versuchen.";
  }
  function request(method, path, body) {
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var timer = null;
    var timedOut = false;
    var opt = { method: method, headers: { "Accept": "application/json" }, cache: "no-store" };
    if (body) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    if (ctrl) opt.signal = ctrl.signal;
    var timeoutPromise = new Promise(function (_, reject) {
      timer = setTimeout(function () {
        timedOut = true;
        if (ctrl) { try { ctrl.abort(); } catch (x) {} }
        var err = new Error("timeout"); err.name = "AbortError"; reject(err);
      }, TIMEOUT_MS);
    });
    var fetchPromise = fetch(path, opt).then(function (r) {
      return r.text().then(function (txt) {
        var j = {};
        try { j = txt ? JSON.parse(txt) : {}; } catch (x) { j = {}; }
        if (!r.ok || j.ok === false) {
          var err = new Error("http");
          err.userMessage = j.error || ("Fehler vom Dienst (HTTP " + r.status + ")");
          throw err;
        }
        return j;
      });
    });
    return Promise.race([fetchPromise, timeoutPromise]).then(function (j) {
      clearTimeout(timer); return j;
    }, function (e) {
      clearTimeout(timer);
      if (timedOut) { e = new Error("timeout"); e.name = "AbortError"; }
      throw e;
    });
  }
  function busy(id, on) { var b = $(id); if (b) b.disabled = !!on; }
  function lockSend(sec) {
    var b = $("send");
    var left = sec;
    b.disabled = true;
    b.textContent = "Erneut anfordern in " + left + " s";
    var t = setInterval(function () {
      left -= 1;
      if (left <= 0) {
        clearInterval(t);
        b.disabled = false;
        b.textContent = "Einmal-Code anfordern";
        return;
      }
      b.textContent = "Erneut anfordern in " + left + " s";
    }, 1000);
  }
  function minutesLeft(sec) {
    var m = Math.ceil((sec || 0) / 60);
    if (m < 1) m = 1;
    return m === 1 ? "1 Minute" : (m + " Minuten");
  }
  function showCodeStep(text) {
    $("step2").style.display = "";
    $("codeHint").textContent = text;
  }
  function resumeText(sec) {
    return "Es wurde bereits ein Einmal-Code angefordert. Bitte den Code aus der E-Mail und das MyDyson-Kontopasswort eingeben. " +
      "Die Anmeldung ist noch etwa " + minutesLeft(sec) + " gültig. Ein bereits erhaltener Code kann weiter verwendet werden; bitte keinen neuen Code anfordern.";
  }
  function showAutomation(s) {
    var note = $("autoNote");
    if (s && s.automation_enabled) {
      note.textContent = "Wichtig: Die Automatik ist eingeschaltet. Sie schaltet den Luftreiniger selbstständig ein und aus, sobald die Luft schlechter oder wieder gut ist. Wenn du das nicht möchtest, schalte sie hier aus." +
        "\\n\\nGrenzwerte: Ist VOC, Feinstaub PM2.5 oder CO2 zu hoch, schaltet sich der Luftreiniger ein; sind alle Werte wieder niedrig, schaltet er sich aus. Ändern kannst du die Grenzwerte über „Automatik und Grenzwerte öffnen“.";
      note.style.display = "";
      $("autoOff").style.display = "";
      $("autoLink").style.display = "";
    } else if (s && s.automation_enabled === false) {
      note.textContent = "Die Automatik ist ausgeschaltet. Du schaltest den Luftreiniger selbst ein und aus." +
        "\\n\\nSo schaltest du sie ein: Tippe auf „Automatik und Grenzwerte öffnen“, aktiviere den Schalter „24/7-Schwellenwert-Automatik“ und tippe ganz unten auf „Speichern“. Am Fernseher geht das in AirPurifier Control mit der blauen Taste „Automatik Ein/Aus“." +
        "\\n\\nGrenzwerte: Ist VOC, Feinstaub PM2.5 oder CO2 zu hoch, schaltet sich der Luftreiniger ein; sind alle Werte wieder niedrig, schaltet er sich aus. Die Grenzwerte kannst du auf derselben Seite ändern.";
      note.style.display = "";
      $("autoOff").style.display = "none";
      $("autoLink").style.display = "";
    }
  }
  function setDone(ok, text) {
    var h = $("doneTitle");
    if (ok) {
      h.textContent = "Fertig"; h.className = "ok";
      $("doneText").textContent = "Verbunden mit dem Luftreiniger.";
    } else {
      h.textContent = "Noch nicht verbunden"; h.className = "err";
      $("doneText").textContent = text;
    }
  }
  function waitConnected(n) {
    setDone(false, "Das lokale Passwort wurde gespeichert. Verbindung zum Luftreiniger wird geprüft ...");
    $("doneTitle").className = "";
    request("GET", "/api/setup/status").then(function (s) {
      if (s.connected) { setDone(true, ""); showAutomation(s); return; }
      if (n >= 15) {
        setDone(false, "Das Passwort ist gespeichert, aber die Verbindung zum Luftreiniger steht nicht" + (s.connection_error ? ": " + s.connection_error : ".") + " Bitte prüfen, ob der Luftreiniger eingeschaltet und im Netzwerk ist.");
        showAutomation(s);
        return;
      }
      setTimeout(function () { waitConnected(n + 1); }, 1000);
    }).catch(function (e) {
      if (n >= 15) { setDone(false, errText(e)); return; }
      setTimeout(function () { waitConnected(n + 1); }, 1000);
    });
  }
  function showStatus() {
    request("GET", "/api/setup/status").then(function (s) {
      var t = s.label || "Noch kein Gerät ausgewählt";
      if (s.host) t += " (" + s.host + ")";
      if (s.serial) t += "\\nSeriennummer: " + s.serial;
      $("dev").textContent = t;
      if (s.has_password && s.configured) {
        $("done").style.display = "";
        if (s.connected) { setDone(true, ""); }
        showAutomation(s);
        showSavedLocation(s);
        return;
      }
      if (s.pending_login && s.pending_login.session && !session) {
        session = s.pending_login.session;
        showCodeStep(resumeText(s.pending_login.expires_in));
        msg("");
      }
      showSavedLocation(s);
    }).catch(function (e) { $("dev").textContent = "Status konnte nicht geladen werden: " + errText(e); });
  }
  function afterVerify(r) {
    if (r.step === "select") {
      selectSession = r.session;
      var sel = $("sel"); sel.innerHTML = "";
      (r.devices || []).forEach(function (d) {
        var o = document.createElement("option"); o.value = d.serial;
        o.textContent = (d.name || "Gerät") + " - " + d.serial + " (" + d.product_type + ")";
        sel.appendChild(o);
      });
      $("step3").style.display = "";
      msg("Mehrere Geräte im Konto - bitte auswählen.");
      return;
    }
    $("pw").value = ""; $("otp").value = "";
    $("login").style.display = "none";
    $("done").style.display = "";
    waitConnected(0);
    showStatus();
  }
  $("send").onclick = function () {
    var email = $("email").value.trim();
    if (email.indexOf("@") < 1) { msg("Bitte eine gültige E-Mail-Adresse eingeben.", "err"); return; }
    msg("Fordere Code an ...");
    busy("send", true);
    request("POST", "/api/mydyson/fetch-credentials", { step: "start", email: email }).then(function (r) {
      session = r.session;
      showCodeStep("Dyson hat einen Einmal-Code an deine E-Mail geschickt. Bitte den neuesten Code und das Passwort deines MyDyson-Kontos eingeben. Der Code ist etwa 15 Minuten gültig.");
      msg(r.message || "Code gesendet.", "ok");
      return r;
    }).catch(function (e) {
      msg(errText(e), "err");
      busy("send", false);
      request("GET", "/api/setup/status").then(function (s) {
        if (s.pending_login && s.pending_login.session) {
          session = s.pending_login.session;
          showCodeStep(resumeText(s.pending_login.expires_in));
        }
      }).catch(function () {});
    }).then(function (r) {
      if (r && r.ok !== false && session) { lockSend(60); }
      else { busy("send", false); }
    });
  };
  $("verify").onclick = function () {
    if (!session) { msg("Bitte zuerst einen Einmal-Code anfordern.", "err"); return; }
    msg("Rufe lokales Passwort ab ...");
    busy("verify", true);
    request("POST", "/api/mydyson/fetch-credentials", { step: "verify", session: session, otp: $("otp").value.trim(), account_password: $("pw").value, serial: "" })
      .then(afterVerify).catch(function (e) {
        msg(errText(e), "err");
        if (e && e.userMessage && e.userMessage.indexOf("abgelaufen") >= 0) { session = null; $("step2").style.display = "none"; }
      }).then(function () { busy("verify", false); });
  };
  $("choose").onclick = function () {
    busy("choose", true);
    request("POST", "/api/mydyson/fetch-credentials", { step: "select", session: selectSession, serial: $("sel").value })
      .then(afterVerify).catch(function (e) { msg(errText(e), "err"); }).then(function () { busy("choose", false); });
  };
  $("autoOff").onclick = function () {
    busy("autoOff", true);
    request("POST", "/api/automation", { enabled: false }).then(function () {
      $("autoMsg").textContent = "Die Automatik ist jetzt ausgeschaltet.";
      $("autoMsg").className = "msg ok";
      showAutomation({ automation_enabled: false });
    }).catch(function (e) {
      $("autoMsg").textContent = errText(e);
      $("autoMsg").className = "msg err";
    }).then(function () { busy("autoOff", false); });
  };

  var locPick = null;
  var locSavedName = "";
  function locMsg(t, c) { var e = $("locMsg"); e.textContent = t || ""; e.className = "msg" + (c ? " " + c : ""); }
  function showSavedLocation(s) {
    if (s && s.location_configured && s.place) {
      locSavedName = s.place;
      $("locSaved").textContent = "Gespeicherter Ort: " + s.place;
      $("locSaved").style.display = "";
      $("locSuggestBox").style.display = "none";
      $("locSearchBox").style.display = "none";
      $("locResults").innerHTML = "";
      $("locChange").style.display = "";
    }
  }
  function showLocationChooser() {
    $("locSaved").style.display = "none";
    $("locChange").style.display = "none";
    $("locSuggestBox").style.display = "";
    $("locSearchBox").style.display = "";
  }
  function savePick(item) {
    if (!item) return;
    locMsg("Speichere Ort ...");
    request("POST", "/api/config", { location_pick: { name: item.name || item.label, label: item.label || item.name, latitude: item.latitude, longitude: item.longitude, postal_code: item.postal_code || "" } })
      .then(function (r) {
        var name = (r && r.place) || item.label || item.name;
        showSavedLocation({ location_configured: true, place: name });
        locMsg("Ort gespeichert: " + name, "ok");
      })
      .catch(function (e) { locMsg(errText(e), "err"); });
  }
  function showResults(list) {
    var box = $("locResults"); box.innerHTML = "";
    (list || []).forEach(function (item) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "secondary";
      b.textContent = item.label || item.name;
      b.onclick = function () { savePick(item); };
      box.appendChild(b);
    });
    if (!(list || []).length) locMsg("Kein Ort gefunden. Bitte anders schreiben oder die Postleitzahl eingeben.", "err");
  }
  $("locAccept").onclick = function () { savePick(locPick); };
  $("locChange").onclick = function () { showLocationChooser(); locMsg(""); };
  $("locSearch").onclick = function () {
    var q = $("locq").value.trim();
    if (q.length < 2) { locMsg("Bitte mindestens zwei Buchstaben eingeben.", "err"); return; }
    locMsg("Suche ...");
    request("GET", "/api/location/search?q=" + encodeURIComponent(q)).then(function (r) {
      locMsg("Bitte den passenden Ort antippen."); showResults(r.results || []);
    }).catch(function (e) { locMsg(errText(e), "err"); });
  };
  $("locq").onkeydown = function (ev) { if (ev.key === "Enter" || ev.keyCode === 13) { ev.preventDefault(); $("locSearch").onclick(); } };
  request("GET", "/api/location/suggest").then(function (r) {
    if (r && r.ok && r.name) {
      locPick = r;
      $("locSuggest").textContent = "Vorschlag: " + (r.label || r.name) + ". Erst mit dem Button übernehmen.";
      $("locAccept").style.display = "";
    } else {
      $("locSuggest").textContent = (r && r.error) || "Kein automatischer Vorschlag. Bitte den Ort suchen.";
    }
  }).catch(function () {
    $("locSuggest").textContent = "Kein automatischer Vorschlag. Bitte den Ort suchen.";
  });
  showStatus();
})();
</script></body></html>
"""


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

MIME = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/manifest+json; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json; charset=utf-8",
}


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


DISCOVERY = DiscoveryState()


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AirPurifierControl/" + VERSION
        sys_version = ""

        def log_message(self, fmt, *args):
            if os.environ.get("AIRPURIFIER_HTTP_LOG"):
                log("HTTP " + fmt, *args)

        def _send(self, code, body, ctype, cache="no-store"):
            if isinstance(body, text_type):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

        def _file(self, path, cache="no-cache"):
            if not os.path.isfile(path):
                self._json(404, {"ok": False, "error": "nicht gefunden"})
                return
            ext = os.path.splitext(path)[1].lower()
            with open(path, "rb") as f:
                data = f.read()
            self._send(200, data, MIME.get(ext, "application/octet-stream"), cache)

        def _body_json(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 65536:
                raise CommandError("leerer oder zu grosser Request-Body")
            raw = self.rfile.read(n)
            try:
                obj = json.loads(to_text(raw))
            except Exception:
                raise CommandError("ungueltiges JSON")
            if not isinstance(obj, dict):
                raise CommandError("JSON-Objekt erwartet")
            return obj

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = unquote(self.path.split("?", 1)[0])
            try:
                if path in ("/", "/index.html"):
                    self._file(os.path.join(BASE_DIR, "index.html"))
                elif path in ("/manifest.json", "/manifest.webmanifest"):
                    self._file(os.path.join(BASE_DIR, "manifest.json"))
                elif path == "/sw.js":
                    self._file(os.path.join(BASE_DIR, "sw.js"))
                elif path == "/apple-touch-icon.png" or path == "/apple-touch-icon-precomposed.png":
                    self._file(os.path.join(STATIC_DIR, "icon-180.png"), "max-age=86400")
                elif path == "/favicon.ico":
                    self._file(os.path.join(STATIC_DIR, "icon-192.png"), "max-age=86400")
                elif path.startswith("/static/"):
                    rel = path[len("/static/"):]
                    if ".." in rel or rel.startswith("/") or "\\" in rel:
                        self._json(403, {"ok": False, "error": "verboten"})
                        return
                    self._file(os.path.join(STATIC_DIR, rel), "max-age=86400")
                elif path == "/api/state":
                    self._json(200, app.snapshot())
                elif path == "/api/automation":
                    snap = app.snapshot()["automation"]
                    snap["ok"] = True
                    self._json(200, snap)
                elif path == "/api/health":
                    self._json(200, {"ok": True, "version": VERSION, "connected": app.connected,
                                     "configured": app.mock or is_configured(app.cfg)})
                elif path == "/api/config":
                    self._json(200, public_config(app))
                elif path in ("/setup", "/setup/"):
                    self._send(200, SETUP_PAGE, "text/html; charset=utf-8")
                elif path == "/api/setup/status":
                    self._json(200, setup_status(app))
                elif path == "/api/location/suggest":
                    self._json(200, location_suggest())
                elif path == "/api/location/search":
                    qs = self.path.split("?", 1)[1] if "?" in self.path else ""
                    q = ""
                    for part in qs.split("&"):
                        if part.startswith("q="):
                            try:
                                from urllib import unquote as _unq
                            except ImportError:
                                from urllib.parse import unquote as _unq
                            q = _unq(part[2:].replace("+", " "))
                    try:
                        self._json(200, location_search(q))
                    except CommandError as e:
                        self._json(400, {"ok": False, "error": to_text(str(e))})
                elif path == "/api/setup/qr.png":
                    self._send(200, qrcodegen.make_png(setup_url(app), scale=10, border=4), "image/png")
                elif path == "/api/discover":
                    self._json(200, DISCOVERY.snapshot())
                else:
                    self._json(404, {"ok": False, "error": "nicht gefunden"})
            except Exception as e:
                log("HTTP-Fehler bei GET %s: %s", path, e)
                traceback.print_exc()
                self._json(500, {"ok": False, "error": "interner Fehler"})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                if path == "/api/command":
                    body = self._body_json()
                    res = app.command(body.get("action"), body.get("value"))
                    res["state"] = app.snapshot()
                    self._json(200, res)
                elif path == "/api/config":
                    body = self._body_json()
                    self._json(200, apply_config_update(app, body))
                    return
                elif path == "/api/discover":
                    DISCOVERY.start()
                    self._json(200, DISCOVERY.snapshot())
                    return
                elif path == "/api/mydyson/fetch-credentials":
                    body = self._body_json()
                    self._json(200, mydyson_fetch(app, body))
                    return
                elif path == "/api/automation":
                    body = self._body_json()
                    changed = app.update_automation(body)
                    self._json(200, {"ok": True, "changed": changed, "automation": app.snapshot()["automation"]})
                elif path == "/api/mock/sensors" and app.mock:
                    body = self._body_json()
                    app.backend.set_env(body)
                    self._json(200, {"ok": True})
                else:
                    self._json(404, {"ok": False, "error": "nicht gefunden"})
            except CommandError as e:
                err = to_text(str(e)) if not isinstance(e.args[0], text_type) else e.args[0]
                if path == "/api/mydyson/fetch-credentials":
                    log("MyDyson-Abruf: Fehler an Seite gemeldet: %s", err)
                self._json(400, {"ok": False, "error": err})
            except Exception as e:
                log("HTTP-Fehler bei POST %s: %s", path, e)
                traceback.print_exc()
                self._json(500, {"ok": False, "error": "interner Fehler"})

    return Handler


def automation_ticker(app, stop_evt):
    while not stop_evt.is_set():
        try:
            app.evaluate_automation()
        except Exception as e:
            log("Automatik-Fehler: %s", e)
        stop_evt.wait(1.0)


def main(argv):
    mock = "--mock" in argv
    cli_cfg = None
    port = None
    host = None
    data_dir = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--config" and i + 1 < len(argv):
            cli_cfg = argv[i + 1]
            i += 1
        elif a == "--port" and i + 1 < len(argv):
            port = int(argv[i + 1])
            i += 1
        elif a == "--host" and i + 1 < len(argv):
            host = argv[i + 1]
            i += 1
        elif a == "--data-dir" and i + 1 < len(argv):
            data_dir = argv[i + 1]
            i += 1
        i += 1
    cfg_path = find_config_path(cli_cfg)
    if not mock:
        ensure_private_file(cfg_path)
        try:
            if os.path.exists(cfg_path) and os.path.getsize(cfg_path) == 0:
                save_config(cfg_path, dict(DEFAULT_CONFIG))
        except Exception as e:
            log("config.json konnte nicht initialisiert werden: %s", e)
    cfg = load_config(cfg_path)
    if data_dir is None:
        data_dir = os.environ.get("AIRPURIFIER_DATA_DIR") or os.path.dirname(os.path.abspath(cfg_path))
    if port is None:
        port = int(cfg.get("http_port", 8099))
    if host is None:
        host = cfg.get("http_host", "0.0.0.0")
    if not mock and not cfg.get("password"):
        log("WARNUNG: kein MQTT-Passwort in %s gesetzt", cfg_path)
    app = App(cfg, data_dir, mock=mock)
    app.config_path = cfg_path
    if not mock and not os.path.exists(app.automation_path):
        try:
            atomic_write_json(app.automation_path, app.settings)
        except Exception as e:
            log("automation.json konnte nicht angelegt werden: %s", e)
    if not mock and not is_configured(cfg):
        log("Setup-Modus: noch kein Geraet konfiguriert - Einrichtung ueber http://<dreambox-ip>:%s oder MENU im Plugin", int(port or cfg.get("http_port", 8099)))
    app.backend.start()
    fixed_outdoor = None
    if os.environ.get("AIRPURIFIER_OUTDOOR_FAKE"):
        try:
            fixed_outdoor = json.loads(os.environ["AIRPURIFIER_OUTDOOR_FAKE"])
        except Exception:
            fixed_outdoor = None
    def _location():
        if has_location(app.cfg):
            return (app.cfg.get("latitude"), app.cfg.get("longitude"), to_text(app.cfg.get("place") or ""))
        return None
    app.outdoor = OutdoorMonitor(fixed=fixed_outdoor, location=_location)
    app.outdoor.start()
    stop_evt = threading.Event()
    t = threading.Thread(target=automation_ticker, args=(app, stop_evt), name="automation")
    t.daemon = True
    t.start()
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    log("AirPurifier Control %s gestartet auf http://%s:%d (%s, Daten: %s)", VERSION, host, port,
        "MOCK" if mock else ("MQTT " + str(cfg.get("host")) if is_configured(cfg) else "SETUP"), data_dir)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_evt.set()
        app.backend.stop()
        app.outdoor.stop()
        httpd.server_close()
        log("Beendet")


if __name__ == "__main__":
    main(sys.argv[1:])
