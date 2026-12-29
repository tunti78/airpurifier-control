# -*- coding: utf-8 -*-
# AirPurifier Control - Enigma2-Plugin zur lokalen Steuerung von Dyson-Luftreinigern.
# Inoffizielles Open-Source-Community-Plugin, keine Verbindung zu Dyson. Lizenz: GPLv3.
# Spricht nur lokal mit dem Dienst airpurifier-control.service (http://127.0.0.1:8099).
# Look: MetrixStyleHD (1280x720). Python 2.7 (DreamOS OE 2.5).
import copy
import httplib
import json
import os
import socket
import textwrap
import time
import xml.etree.cElementTree as ET

from Plugins.Plugin import PluginDescriptor
from Screens.Screen import Screen
from Screens.MessageBox import MessageBox
from Screens.VirtualKeyBoard import VirtualKeyBoard
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Pixmap import Pixmap
from Components.ConfigList import ConfigListScreen
from Components.config import ConfigClock, ConfigText, ConfigSelection, ConfigPassword, ConfigIP, NoSave, getConfigListEntry
from Components.Sources.StaticText import StaticText
from enigma import eTimer, gRGB
from skin import parseColor

API_HOST = "127.0.0.1"
API_PORT = 8099
API_TIMEOUT = 1.5
REFRESH_MS = 3000
IMG_PATH = os.path.join(os.path.dirname(__file__), "airpurifier_icon.png")
BACKEND_CONFIG = "/etc/airpurifier-control/config.json"
PLUGIN_TITLE = "AirPurifier Control"


def backend_port():
    """HTTP-Port des lokalen Dienstes (Standard 8099, konfigurierbar in config.json)."""
    try:
        f = open(BACKEND_CONFIG, "r")
        try:
            data = json.load(f)
        finally:
            f.close()
        p = int(data.get("http_port", API_PORT))
        if 1 <= p <= 65535:
            return p
    except Exception:
        pass
    return API_PORT


def ip_to_list(value):
    """'a.b.c.d' -> [a, b, c, d] fuer ConfigIP; alles andere -> [0, 0, 0, 0]."""
    parts = to_str(value).strip().split(".")
    if len(parts) == 4:
        try:
            nums = [int(x) for x in parts]
        except ValueError:
            return [0, 0, 0, 0]
        if all(0 <= n <= 255 for n in nums) and all(x.strip().isdigit() for x in parts):
            return nums
    return [0, 0, 0, 0]


def list_to_ip(value):
    """ConfigIP-Wert [a, b, c, d] -> 'a.b.c.d'; [0, 0, 0, 0] gilt als leer."""
    try:
        nums = [int(x) for x in value]
    except Exception:
        return ""
    if len(nums) != 4 or nums == [0, 0, 0, 0]:
        return ""
    return ".".join([str(n) for n in nums])


def box_ip():
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("0."):
            return ip
    except Exception:
        pass
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
    return "<dreambox-ip>"

SETTINGS_PATH = os.path.join(os.path.dirname(__file__), "settings.json")

BG_COLORS = {"black": "#00000000", "transparent": "#e6101010"}
BG_LABELS = {"black": "Schwarz", "transparent": "Transparent"}


def load_bg_mode():
    try:
        f = open(SETTINGS_PATH, "r")
        try:
            data = json.load(f)
        finally:
            f.close()
        mode = data.get("bg_mode")
        if isinstance(mode, unicode):
            mode = mode.encode("utf-8")
        if mode in BG_COLORS:
            return mode
    except Exception:
        pass
    return "black"


def save_bg_mode(mode):
    try:
        tmp = SETTINGS_PATH + ".tmp"
        f = open(tmp, "w")
        try:
            json.dump({"bg_mode": mode}, f)
        finally:
            f.close()
        os.rename(tmp, SETTINGS_PATH)
        return True
    except Exception:
        return False

FAN_VALUES = ["AUTO"] + [str(i) for i in range(1, 11)]
TILT_VALUES = ["0", "25", "50", "BRZE"]

ACCENT = 0x1677D2
ROW_BG = 0x252525
ROW_ACTIVE = 0x164A80

COL_GREEN = "#4cd964"
COL_YELLOW = "#e5b243"
COL_ORANGE = "#f47d19"
COL_RED = "#f23d20"
COL_GREY = "#9a9a9a"
COL_WHITE = "#ffffff"
COL_ACCENT = "#3fa0f0"


def to_str(v):
    if v is None:
        return ""
    if isinstance(v, unicode):
        return v.encode("utf-8")
    return str(v)


def api_request(method, path, payload=None, timeout=API_TIMEOUT):
    """HTTP-Aufruf an den lokalen AirPurifier-Control-Dienst. Gibt (ok, daten_oder_fehler) zurueck, wirft nie."""
    conn = None
    try:
        conn = httplib.HTTPConnection(API_HOST, backend_port(), timeout=timeout)
        headers = {"Connection": "close", "Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        try:
            parsed = json.loads(data) if data else {}
        except Exception:
            parsed = {}
        if 200 <= status < 300:
            return True, parsed
        err = parsed.get("error") if isinstance(parsed, dict) else None
        return False, to_str(err) if err else "HTTP %d" % status
    except Exception as e:
        return False, to_str(str(e))
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def fmt_num(v, digits=0):
    if v is None:
        return "--"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "--"
    if digits == 0:
        s = "%d" % int(round(f))
    else:
        s = ("%." + str(digits) + "f") % f
    return s.replace(".", ",")


def level_color(level):
    try:
        lv = int(level)
    except (TypeError, ValueError):
        return COL_GREY
    return [COL_GREEN, COL_YELLOW, COL_ORANGE, COL_RED][max(0, min(3, lv))]


def tilt_text(t):
    t = to_str(t)
    if t == "BRZE":
        return "Breeze"
    if t in ("0", "25", "50"):
        return t + "\xc2\xb0"
    return "--"


SENSOR_KEYS = [
    ("s_temp", "temperature", 1, " \xc2\xb0C"),
    ("s_hum", "humidity", 0, " %"),
    ("s_co2", "co2", 0, " ppm"),
    ("s_voc", "voc", 0, ""),
    ("s_pm25", "pm25", 0, " \xc2\xb5g/m\xc2\xb3"),
    ("s_pm10", "pm10", 0, " \xc2\xb5g/m\xc2\xb3"),
    ("s_no2", "no2", 0, ""),
    ("s_hcho", "hcho", 3, ""),
]


def _tile(x, y, w, h, name, caption):
    return (
        '<eLabel position="%d,%d" size="%d,%d" backgroundColor="#1e1e1e" zPosition="0" />'
        '<eLabel position="%d,%d" size="%d,3" backgroundColor="#2c2c2c" zPosition="1" />'
        '<eLabel position="%d,%d" size="%d,26" text="%s" font="Regular;19" foregroundColor="#9a9a9a" backgroundColor="#1e1e1e" halign="center" valign="center" transparent="0" zPosition="1" />'
        '<widget name="%s" position="%d,%d" size="%d,46" font="Regular;34" foregroundColor="#ffffff" backgroundColor="#1e1e1e" halign="center" valign="center" transparent="1" zPosition="2" />'
    ) % (x, y, w, h, x, y, w, x, y + 12, w, caption, name, x, y + 42, w)


def _light_font_name():
    """RegularLight gibt es nur in manchen Skins (z. B. MetrixStyleHD).
    Fehlt die Schrift im aktiven Skin, wird die Standardschrift Regular verwendet."""
    paths = []
    try:
        from Components.config import config
        name = config.skin.primary_skin.value
        if name:
            paths.append(name if name.startswith("/") else os.path.join("/usr/share/enigma2", name))
    except Exception:
        pass
    paths.append("/etc/enigma2/skin_user.xml")
    paths.append("/usr/share/enigma2/skin_default.xml")
    for p in paths:
        try:
            if os.path.isfile(p):
                f = open(p, "r")
                try:
                    data = f.read()
                finally:
                    f.close()
                if 'name="RegularLight"' in data or "name='RegularLight'" in data:
                    return "RegularLight"
        except Exception:
            pass
    return "Regular"


def _skin_fonts(skin):
    if "RegularLight" in skin:
        font = _light_font_name()
        if font != "RegularLight":
            skin = skin.replace("RegularLight;", font + ";")
    return skin


def _build_skin(bg_color="#00000000"):
    parts = []
    parts.append('<screen name="AirPurifierScreen" position="center,center" size="1200,680" flags="wfNoBorder" backgroundColor="%s" title="AirPurifier Control">' % bg_color)
    # Kopf
    parts.append('<eLabel position="0,0" size="1200,70" backgroundColor="#181818" zPosition="-1" />')
    parts.append('<eLabel position="0,70" size="1200,3" backgroundColor="#1677d2" zPosition="1" />')
    parts.append('<widget name="title" position="30,8" size="520,38" font="Regular;32" foregroundColor="#ffffff" backgroundColor="#181818" valign="center" transparent="1" />')
    parts.append('<widget name="room" position="31,44" size="400,22" font="RegularLight;18" foregroundColor="#9a9a9a" backgroundColor="#181818" valign="center" transparent="1" />')
    parts.append('<widget name="quiet_status" position="435,14" size="315,42" font="Regular;20" foregroundColor="#3fa0f0" backgroundColor="#181818" halign="center" valign="center" transparent="1" />')
    parts.append('<eLabel position="760,12" size="410,46" backgroundColor="#252525" zPosition="0" />')
    parts.append('<widget name="outdoor_badge" position="770,12" size="300,46" font="Regular;22" foregroundColor="#4cd964" backgroundColor="#252525" halign="center" valign="center" transparent="1" zPosition="1" />')
    parts.append('<widget name="conn" position="1070,12" size="95,46" font="Regular;17" foregroundColor="#9a9a9a" backgroundColor="#252525" halign="center" valign="center" transparent="1" zPosition="1" />')
    # Linke Spalte
    parts.append('<widget name="image" position="40,92" size="230,230" alphatest="blend" transparent="1" zPosition="2" />')
    parts.append('<eLabel position="30,330" size="250,24" text="Innenluft" font="Regular;18" foregroundColor="#9a9a9a" backgroundColor="#101010" halign="center" valign="center" transparent="1" />')
    parts.append('<widget name="indoor" position="20,354" size="270,46" font="Regular;38" foregroundColor="#4cd964" backgroundColor="#101010" halign="center" valign="center" transparent="1" />')
    parts.append('<widget name="opstate" position="15,404" size="280,32" font="Regular;22" foregroundColor="#ffffff" backgroundColor="#101010" halign="center" valign="center" transparent="1" />')
    # Sensor-Kacheln 4x2
    caps = [("s_temp", "Temperatur"), ("s_hum", "Luftfeuchte"), ("s_co2", "CO2"), ("s_voc", "VOC"),
            ("s_pm25", "PM2.5"), ("s_pm10", "PM10"), ("s_no2", "NO2"), ("s_hcho", "HCHO")]
    tw, th, gap = 210, 104, 10
    x0, y0 = 310, 92
    for i, (name, cap) in enumerate(caps):
        col = i % 4
        row = i // 4
        parts.append(_tile(x0 + col * (tw + gap), y0 + row * (th + gap), tw, th, name, cap))
    # Status-Streifen
    parts.append('<eLabel position="30,452" size="1140,1" backgroundColor="#333333" zPosition="1" />')
    parts.append('<widget name="filters" position="30,460" size="1140,30" font="Regular;21" foregroundColor="#e0e0e0" backgroundColor="#101010" halign="center" valign="center" transparent="1" />')
    parts.append('<widget name="outdoor_line" position="30,492" size="1140,26" font="RegularLight;19" foregroundColor="#9a9a9a" backgroundColor="#101010" halign="center" valign="center" transparent="1" />')
    # Steuerung
    # 3 Steuerzeilen zwischen Aussenluft-Zeile (endet 518) und Farbtastenleiste (beginnt 620)
    rows = (("row_fan", 522), ("row_tilt", 554), ("row_bg", 586))
    for prefix, y in rows:
        parts.append('<widget name="%s_bg" position="150,%d" size="900,30" backgroundColor="#252525" zPosition="0" />' % (prefix, y))
        parts.append('<widget name="%s_lbl" position="175,%d" size="300,30" font="Regular;21" foregroundColor="#ffffff" backgroundColor="#252525" valign="center" transparent="1" zPosition="1" />' % (prefix, y))
        parts.append('<widget name="%s_val" position="480,%d" size="420,30" font="Regular;23" foregroundColor="#ffffff" backgroundColor="#252525" halign="center" valign="center" transparent="1" zPosition="1" />' % (prefix, y))
    parts.append('<widget name="feedback" position="1060,522" size="130,94" font="Regular;17" foregroundColor="#3fa0f0" backgroundColor="#101010" halign="center" valign="center" transparent="1" zPosition="1" />')
    parts.append('<widget name="hint" position="10,522" size="135,94" font="RegularLight;16" foregroundColor="#777777" backgroundColor="#101010" halign="center" valign="center" transparent="1" zPosition="1" />')
    # Farbtasten
    parts.append('<eLabel position="0,620" size="1200,60" backgroundColor="#181818" zPosition="-1" />')
    keys = [("key_red", "#f23d20"), ("key_green", "#389416"), ("key_yellow", "#e5b243"), ("key_blue", "#1677d2")]
    kw = 270
    for i, (name, col) in enumerate(keys):
        x = 30 + i * (kw + 20)
        parts.append('<eLabel position="%d,628" size="%d,4" backgroundColor="%s" zPosition="1" />' % (x, kw, col))
        parts.append('<widget name="%s" position="%d,634" size="%d,40" font="Regular;21" foregroundColor="#e6e6e6" backgroundColor="#181818" halign="center" valign="center" transparent="1" zPosition="1" />' % (name, x, kw))
    parts.append('</screen>')
    return "".join(parts)


_NEUTRAL_KEYBOARD_SKIN = """<screen name="AirPurifierVirtualKeyBoard" title="Virtual KeyBoard" position="center,center" size="720,410">
    <widget name="header" position="10,0" size="700,70" font="Regular;26" halign="center" valign="center" transparent="1" />
    <eLabel position="10,70" size="700,60" zPosition="1" backgroundColor="#ffffff" />
    <eLabel position="12,72" size="696,56" zPosition="2" backgroundColor="#141677d2" />
    <widget name="text" position="14,79" size="690,46" zPosition="3" font="Regular;40" foregroundColor="#ffffff" backgroundColor="#141677d2" noWrap="1" halign="right" />
    <widget name="list" position="12,140" size="696,225" selectionDisabled="1" foregroundColor="white" backgroundColor="black" transparent="1" />
    <eLabel position="250,375" size="6,30" backgroundColor="#389416" />
    <eLabel position="480,375" size="6,30" backgroundColor="#e5b243" />
    <eLabel text=" &lt; &lt; " position="10,370" size="170,40" font="Regular;30" foregroundColor="red" halign="left" valign="center" transparent="1" />
    <eLabel text="OK" position="270,375" size="170,30" font="Regular;22" valign="center" transparent="1" />
    <eLabel text="Language" position="500,375" size="200,30" font="Regular;22" valign="center" transparent="1" />
</screen>"""


def _kb_rect(node):
    try:
        pos = node.get("position", "").split(",")
        size = node.get("size", "").split(",")
        if len(pos) != 2 or len(size) != 2:
            return None
        return [int(pos[0]), int(pos[1]), int(size[0]), int(size[1])]
    except (TypeError, ValueError):
        return None


def _kb_is_flag(node):
    if node.tag != "widget":
        return False
    for attr in ("source", "name"):
        value = node.get(attr, "")
        if value in ("country", "parent.country", "flag", "parent.flag"):
            return True
    for child in list(node):
        if child.tag == "convert" and (child.text or "").strip() == "LanguageCode":
            return True
    return False


def _kb_expand(node, layouts):
    for child in list(node):
        if child.tag == "layout":
            index = list(node).index(child)
            node.remove(child)
            for item in layouts[child.get("name", "")]:
                node.insert(index, copy.deepcopy(item))
                index += 1
        else:
            _kb_expand(child, layouts)


def _kb_remove_flags(node):
    for child in list(node):
        if not _kb_is_flag(child):
            _kb_remove_flags(child)
            continue
        flag = _kb_rect(child)
        node.remove(child)
        if flag is None:
            continue
        fx, fy, fw, fh = flag
        # Gleiche Zeile: das Eingabefeld rechts neben der Fahne nach links erweitern.
        right = []
        for other in list(node):
            r = _kb_rect(other)
            if r is None:
                continue
            x, y, w, h = r
            overlap = min(fy + fh, y + h) - max(fy, y)
            if overlap > 0 and overlap >= min(fh, h) // 2 and x >= fx + fw:
                right.append((other, r))
        if right and any(o.tag == "widget" and o.get("name") == "text" for o, r in right):
            start = min(r[0] for o, r in right)
            delta = start - fx
            for other, r in right:
                x, y, w, h = r
                other.set("position", "%d,%d" % (x - delta, y))
                other.set("size", "%d,%d" % (w + delta, h))
            continue
        # Fahne rechts neben der Ueberschrift: Ueberschrift bis dorthin verbreitern.
        for other in list(node):
            r = _kb_rect(other)
            if r is None or other.tag != "widget" or other.get("name") != "header":
                continue
            x, y, w, h = r
            overlap = min(fy + fh, y + h) - max(fy, y)
            if overlap > 0 and x + w <= fx:
                other.set("size", "%d,%d" % (fx + fw - x, h))


class AirPurifierVirtualKeyBoard(VirtualKeyBoard):
    """Bildschirmtastatur nur fuer AirPurifier Control, ohne Laenderfahne."""

    def __init__(self, session, title="", text=""):
        VirtualKeyBoard.__init__(self, session, title=title, text=text)
        self.skinName = "AirPurifierVirtualKeyBoard"
        self.skin = _NEUTRAL_KEYBOARD_SKIN
        try:
            import skin as enigma_skin
            from enigma import getDesktop
            style_id = getDesktop(0).getStyleID()
            original, path = enigma_skin.lookupScreen("VirtualKeyBoard", style_id)
            if original is not None:
                neutral = copy.deepcopy(original)
                _kb_expand(neutral, enigma_skin.layouts)
                _kb_remove_flags(neutral)
                neutral.set("name", "AirPurifierVirtualKeyBoard")
                self.skin = ET.tostring(neutral, encoding="utf-8")
                self.skin_path = path
        except Exception:
            self.skin = _NEUTRAL_KEYBOARD_SKIN


class AirPurifierSummary(Screen):
    skin = '<screen position="0,0" size="132,64" backgroundColor="#000000"><widget name="text" position="0,0" size="1,1" font="Regular;10" transparent="1" /></screen>'

    def __init__(self, session, parent):
        Screen.__init__(self, session, parent)
        self["text"] = Label("")


class AirPurifierScreen(Screen):
    def __init__(self, session):
        self.bg_mode = load_bg_mode()
        self.skin = _skin_fonts(_build_skin(BG_COLORS[self.bg_mode]))
        Screen.__init__(self, session)
        self.setTitle(PLUGIN_TITLE)
        self["title"] = Label(PLUGIN_TITLE)
        self["room"] = Label("")
        self["outdoor_badge"] = Label("Aussen: --")
        self["conn"] = Label("")
        self["image"] = Pixmap()
        self["indoor"] = Label("--")
        self["opstate"] = Label("")
        for name, _, _, _ in SENSOR_KEYS:
            self[name] = Label("--")
        self["filters"] = Label("")
        self["quiet_status"] = Label("")
        self["outdoor_line"] = Label("")
        self["row_fan_bg"] = Label("")
        self["row_fan_lbl"] = Label("L\xc3\xbcfterstufe")
        self["row_fan_val"] = Label("--")
        self["row_tilt_bg"] = Label("")
        self["row_tilt_lbl"] = Label("Winkel")
        self["row_tilt_val"] = Label("--")
        self["row_bg_bg"] = Label("")
        self["row_bg_lbl"] = Label("Hintergrund")
        self["row_bg_val"] = Label("Schwarz")
        self["feedback"] = Label("")
        self["hint"] = Label("Hoch/Runter:\nZeile\nLinks/Rechts:\nWert")
        self["key_red"] = Label("Schliessen")
        self["key_green"] = Label("Ein / Aus")
        self["key_yellow"] = Label("AUTO / Nacht")
        self["key_blue"] = Label("Automatik Ein/Aus")

        self["actions"] = ActionMap(
            ["OkCancelActions", "DirectionActions", "ColorActions", "MenuActions"],
            {
                "ok": self.on_ok,
                "cancel": self.close,
                "menu": self.open_settings,
                "up": self.row_up,
                "down": self.row_down,
                "left": self.on_left,
                "right": self.on_right,
                "red": self.close,
                "green": self.toggle_power,
                "yellow": self.toggle_night,
                "blue": self.toggle_automation,
            },
            -1,
        )

        self.sel_row = 0  # 0 = Luefterstufe, 1 = Winkel, 2 = Hintergrund
        self.state = {}
        self.fan_idx = None
        self.tilt_idx = None
        self.editing_until = 0
        self.feedback_ticks = 0
        self.closed = False
        self.configured = None
        self.wizard_checked = False

        self.timer = eTimer()
        self.timer_conn = self.timer.timeout.connect(self.refresh)
        self.wizard_timer = eTimer()
        self.wizard_timer_conn = self.wizard_timer.timeout.connect(self.open_wizard_auto)
        self.onLayoutFinish.append(self.layout_done)
        self.onClose.append(self.on_closed)

    def createSummary(self):
        return AirPurifierSummary

    # ---------- Aufbau ----------
    def layout_done(self):
        try:
            if os.path.exists(IMG_PATH):
                self["image"].instance.setPixmapFromFile(IMG_PATH)
        except Exception:
            pass
        self.apply_bg()
        self.update_rows()
        self.refresh()
        if not self.closed:
            self.timer.start(REFRESH_MS, False)

    def on_closed(self):
        self.closed = True
        try:
            self.timer.stop()
        except Exception:
            pass
        self.timer_conn = None
        try:
            self.wizard_timer.stop()
        except Exception:
            pass
        self.wizard_timer_conn = None

    def apply_bg(self):
        try:
            self.instance.setBackgroundColor(parseColor(BG_COLORS.get(self.bg_mode, "#00000000")))
            self.instance.invalidate()
        except Exception:
            pass

    def set_bg(self, name, color):
        try:
            self[name].instance.setBackgroundColor(gRGB(color))
        except Exception:
            pass

    def set_fg(self, name, color):
        try:
            self[name].instance.setForegroundColor(gRGB(int(color.lstrip("#"), 16)))
        except Exception:
            pass

    def feedback(self, text, color=COL_ACCENT):
        self["feedback"].setText(text)
        self.set_fg("feedback", color)
        self.feedback_ticks = 2

    # ---------- Anzeige ----------
    def refresh(self):
        if self.closed:
            return
        if self.feedback_ticks > 0:
            self.feedback_ticks -= 1
            if self.feedback_ticks == 0:
                self["feedback"].setText("")
        ok, data = api_request("GET", "/api/state")
        if not ok or not isinstance(data, dict):
            self["conn"].setText("offline")
            self.set_fg("conn", COL_RED)
            self["opstate"].setText("Dienst nicht erreichbar")
            return
        setup = data.get("setup") or {}
        if setup.get("configured") is False:
            self.show_not_configured(data)
            if not self.wizard_checked:
                self.wizard_checked = True
                try:
                    self.timer.stop()
                except Exception:
                    pass
                # Nicht direkt in onLayoutFinish oeffnen: dort ist der Screen noch nicht modal
                # (RuntimeError "modal open are allowed only from a screen which is modal!").
                self.wizard_timer.start(300, True)
            return
        self.configured = True
        self.apply_state(data)

    def show_not_configured(self, data):
        self.configured = False
        dev = data.get("device") or {}
        self["room"].setText(to_str(dev.get("room")))
        self["conn"].setText("Setup")
        self.set_fg("conn", COL_YELLOW)
        self["indoor"].setText("--")
        self.set_fg("indoor", COL_GREY)
        for name, _, _, _ in SENSOR_KEYS:
            self[name].setText("--")
            self.set_fg(name, COL_WHITE)
        self["opstate"].setText("Nicht konfiguriert")
        self["filters"].setText("Nicht konfiguriert - MENU > Erweitert > Einrichtung neu starten oder http://%s:%d" % (box_ip(), backend_port()))
        self["outdoor_badge"].setText("")
        self["outdoor_line"].setText("")
        self["quiet_status"].setText("")
        self.fan_idx = None
        self.tilt_idx = None
        self.update_rows()

    def open_settings(self):
        try:
            self.timer.stop()
        except Exception:
            pass
        self.session.openWithCallback(self.advanced_closed, AirPurifierAdvanced)

    def advanced_closed(self, choice=None):
        if choice == "settings":
            self.session.openWithCallback(self.settings_closed, AirPurifierSetup)
        elif choice == "wizard":
            self.session.openWithCallback(self.wizard_closed, AirPurifierWizard)
        else:
            self.settings_closed()

    def open_wizard_auto(self):
        if not self.closed:
            self.session.openWithCallback(self.wizard_closed, AirPurifierWizard)

    def wizard_closed(self, *args):
        self.wizard_checked = True
        self.settings_closed()

    def settings_closed(self, *args):
        if not self.closed:
            self.refresh()
            self.timer.start(REFRESH_MS, False)

    def apply_state(self, data):
        st = data.get("state") or {}
        sens = data.get("sensors") or {}
        aq = data.get("air_quality") or {}
        out = data.get("outdoor") or {}
        auto = data.get("automation") or {}
        conn = data.get("connection") or {}
        dev = data.get("device") or {}
        self.state = st

        room = to_str(dev.get("room"))
        model = to_str(dev.get("model"))
        self["room"].setText(room if room else model)

        if conn.get("connected"):
            self["conn"].setText("verbunden")
            self.set_fg("conn", COL_GREEN)
        else:
            self["conn"].setText("getrennt")
            self.set_fg("conn", COL_RED)

        # Aussenluft-Badge (ohne konfigurierten Ort ausgeblendet)
        outdoor_configured = out.get("configured", True)
        if not outdoor_configured:
            self["outdoor_badge"].setText("")
        elif out.get("available"):
            lbl = to_str(out.get("label")) or "--"
            aqi = out.get("aqi")
            txt = "Aussen: %s" % lbl
            if aqi is not None:
                txt += " (%s AQI)" % fmt_num(aqi)
            self["outdoor_badge"].setText(txt)
            self.set_fg("outdoor_badge", level_color(out.get("level")))
        else:
            self["outdoor_badge"].setText("Aussen: --")
            self.set_fg("outdoor_badge", COL_GREY)

        # Innenluft
        il = to_str(aq.get("label"))
        self["indoor"].setText(il if il else "--")
        self.set_fg("indoor", level_color(aq.get("level")))

        # Betrieb
        power = st.get("power")
        if power == "OFF":
            op = "AUS"
        elif power == "ON":
            bits = ["EIN"]
            if st.get("night") == "ON":
                bits.append("Nachtmodus")
            sp = st.get("speed")
            if sp == "AUTO":
                bits.append("AUTO")
            elif sp is not None:
                bits.append("Stufe %s" % to_str(sp))
            t = st.get("tilt")
            if t is not None:
                bits.append(tilt_text(t))
            op = " \xc2\xb7 ".join(bits)
        else:
            op = "--"
        self["opstate"].setText(op)

        # Sensoren
        parts = aq.get("parts") or {}
        part_map = {"s_co2": "co2", "s_voc": "voc", "s_pm25": "pm25", "s_no2": "no2"}
        label_level = {"Gut": 0, "Mittel": 1, "M\xc3\xa4\xc3\x9fig": 2, "Schlecht": 3}
        for name, key, digits, unit in SENSOR_KEYS:
            v = sens.get(key)
            txt = fmt_num(v, digits)
            if txt != "--":
                txt += unit
            self[name].setText(txt)
            if name in part_map:
                pl = to_str(parts.get(part_map[name]))
                self.set_fg(name, level_color(label_level.get(pl)) if pl in label_level else COL_WHITE)
            else:
                self.set_fg(name, COL_WHITE)

        # Filter + Automatik
        settings = auto.get("settings") or {}
        hepa = st.get("hepa_filter")
        carb = st.get("carbon_filter")
        if settings.get("enabled"):
            atxt = "AN (VOC %s/%s)" % (fmt_num(settings.get("on_voc")), fmt_num(settings.get("off_voc")))
            astatus = to_str((auto.get("status") or {}).get("label"))
            if astatus and astatus not in ("\xc3\x9cberwacht",):
                atxt += " \xc2\xb7 " + astatus
        else:
            atxt = "AUS"
        quiet = auto.get("quiet") or {}
        self["quiet_status"].setText("Ruhezeit aktiv bis %s" % to_str(quiet.get("end")) if quiet.get("active") else "")
        self["filters"].setText("HEPA: %s %%    |    Aktivkohle: %s %%    |    Automatik: %s" % (
            fmt_num(hepa) if hepa is not None else "--",
            fmt_num(carb) if carb is not None else "--",
            atxt))

        if not outdoor_configured:
            self["outdoor_line"].setText("")
        elif out.get("available"):
            self["outdoor_line"].setText("Aussen %s:  PM2.5 %s \xc2\xb7 PM10 %s \xc2\xb7 NO2 %s \xc2\xb5g/m\xc2\xb3 \xc2\xb7 Pollen %s" % (
                _short_place(out.get("place")) or "am Ort",
                fmt_num(out.get("pm25"), 1), fmt_num(out.get("pm10"), 1), fmt_num(out.get("no2"), 1),
                to_str(out.get("pollen_label")) or "--"))
        else:
            place = _short_place(out.get("place"), 60)
            self["outdoor_line"].setText(("Aussen %s: keine Daten" % place) if place else "Aussen: keine Daten")

        # Steuerzeilen nur uebernehmen, wenn der Nutzer nicht gerade blaettert
        import time
        if time.time() >= self.editing_until:
            sp = st.get("speed")
            sp = to_str(sp) if sp is not None else None
            self.fan_idx = FAN_VALUES.index(sp) if sp in FAN_VALUES else None
            t = to_str(st.get("tilt")) if st.get("tilt") is not None else None
            self.tilt_idx = TILT_VALUES.index(t) if t in TILT_VALUES else None
        self.update_rows()

    def update_rows(self):
        fan = FAN_VALUES[self.fan_idx] if self.fan_idx is not None else "--"
        if self.fan_idx is not None and fan != "AUTO":
            fan = "Stufe " + fan
        tilt = tilt_text(TILT_VALUES[self.tilt_idx]) if self.tilt_idx is not None else "--"
        bg = BG_LABELS.get(self.bg_mode, "Schwarz")
        self["row_fan_val"].setText("<   %s   >" % fan if self.sel_row == 0 else fan)
        self["row_tilt_val"].setText("<   %s   >" % tilt if self.sel_row == 1 else tilt)
        self["row_bg_val"].setText("<   %s   >" % bg if self.sel_row == 2 else bg)
        for row, names in ((0, ("row_fan_bg", "row_fan_lbl", "row_fan_val")), (1, ("row_tilt_bg", "row_tilt_lbl", "row_tilt_val")), (2, ("row_bg_bg", "row_bg_lbl", "row_bg_val"))):
            active = row == self.sel_row
            for n in names:
                self.set_bg(n, ROW_ACTIVE if active else ROW_BG)
            self.set_fg(names[2], COL_WHITE if active else "#c8c8c8")

    # ---------- Bedienung ----------
    def row_up(self):
        if self.sel_row > 0:
            self.sel_row -= 1
        self.update_rows()

    def row_down(self):
        if self.sel_row < 2:
            self.sel_row += 1
        self.update_rows()

    def step(self, direction):
        import time
        self.editing_until = time.time() + 4
        if self.sel_row == 0:
            idx = self.fan_idx if self.fan_idx is not None else 0
            self.fan_idx = (idx + direction) % len(FAN_VALUES)
            self.send_fan()
        elif self.sel_row == 1:
            idx = self.tilt_idx if self.tilt_idx is not None else 0
            self.tilt_idx = (idx + direction) % len(TILT_VALUES)
            self.send_tilt()
        else:
            self.toggle_bg()
        self.update_rows()

    def on_left(self):
        self.step(-1)

    def on_right(self):
        self.step(1)

    def on_ok(self):
        if self.sel_row == 0:
            self.send_fan()
        elif self.sel_row == 1:
            self.send_tilt()
        else:
            self.toggle_bg()
            self.update_rows()

    def toggle_bg(self):
        self.bg_mode = "transparent" if self.bg_mode == "black" else "black"
        save_bg_mode(self.bg_mode)
        self.apply_bg()
        self.feedback("Hintergrund\n%s" % BG_LABELS[self.bg_mode], COL_GREEN)

    def send_command(self, action, value, ok_text):
        ok, res = api_request("POST", "/api/command", {"action": action, "value": value})
        if ok:
            self.feedback(ok_text, COL_GREEN)
            if isinstance(res, dict) and isinstance(res.get("state"), dict):
                self.apply_state(res["state"])
        else:
            self.feedback("Fehler", COL_RED)
            self["opstate"].setText("Fehler: %s" % to_str(res)[:40])

    def send_fan(self):
        if self.fan_idx is None:
            return
        v = FAN_VALUES[self.fan_idx]
        self.send_command("fan", v, "Gesendet:\n%s" % ("AUTO" if v == "AUTO" else "Stufe " + v))

    def send_tilt(self):
        if self.tilt_idx is None:
            return
        v = TILT_VALUES[self.tilt_idx]
        self.send_command("tilt", v, "Gesendet:\n%s" % tilt_text(v))

    def toggle_power(self):
        cur = self.state.get("power")
        if cur not in ("ON", "OFF"):
            ok, data = api_request("GET", "/api/state")
            if ok and isinstance(data, dict):
                cur = (data.get("state") or {}).get("power")
        nxt = "ON" if cur == "OFF" else "OFF"
        self.send_command("power", nxt, "Ein" if nxt == "ON" else "Aus")

    def toggle_night(self):
        cur = self.state.get("night")
        nxt = "OFF" if cur == "ON" else "ON"
        self.send_command("night", nxt, "Nacht\n%s" % ("Aus" if nxt == "OFF" else "Ein"))

    def toggle_automation(self):
        ok, data = api_request("GET", "/api/automation")
        if not ok or not isinstance(data, dict):
            self.feedback("Fehler", COL_RED)
            return
        settings = data.get("settings") or {}
        new = not bool(settings.get("enabled"))
        ok2, res = api_request("POST", "/api/automation", {"enabled": new})
        if ok2:
            self.feedback("Automatik\n%s" % ("AN" if new else "AUS"), COL_GREEN)
            self.refresh()
        else:
            self.feedback("Fehler", COL_RED)




# --------------------------------------------------------------------------
# Ersteinrichtungs-Assistent (Vollbild, MetrixStyleHD-Look)
# --------------------------------------------------------------------------

WIZ_QR_PATH = "/tmp/airpurifier-setup-qr.png"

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
TYPE_TO_MODEL = {
    "664": "BP04", "438": "TP04", "527": "HP04", "520": "DP04", "438E": "TP07",
    "438K": "TP09", "527E": "HP07", "527K": "HP09", "358": "PH01", "358E": "PH03", "358K": "PH04",
}



def quote_q(q):
    try:
        from urllib import quote
    except ImportError:
        from urllib.parse import quote
    return quote(q.encode("utf-8") if isinstance(q, unicode) else q)

def model_label(model, product_type=""):
    model = to_str(model).upper()
    if model in MODEL_NAMES:
        return "%s - %s" % (model, MODEL_NAMES[model])
    if product_type:
        return "Produkttyp %s" % to_str(product_type)
    return "Unbekanntes Modell"


def api_download(path, dest, timeout=5):
    conn = None
    try:
        conn = httplib.HTTPConnection(API_HOST, backend_port(), timeout=timeout)
        conn.request("GET", path, headers={"Connection": "close"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200 or not data.startswith(b"\x89PNG"):
            return False
        f = open(dest, "wb")
        try:
            f.write(data)
        finally:
            f.close()
        return True
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _wiz_skin():
    p = []
    p.append('<screen name="AirPurifierWizard" position="0,0" size="1280,720" flags="wfNoBorder" backgroundColor="#000000" title="AirPurifier Control - Einrichtung">')
    p.append('<eLabel position="0,0" size="1280,84" backgroundColor="#141414" zPosition="-1" />')
    p.append('<eLabel position="0,84" size="1280,4" backgroundColor="#1677d2" zPosition="1" />')
    p.append('<widget name="title" position="50,14" size="900,56" font="Regular;42" foregroundColor="#ffffff" backgroundColor="#141414" valign="center" transparent="1" />')
    p.append('<widget name="step" position="900,22" size="330,44" font="Regular;26" foregroundColor="#9a9a9a" backgroundColor="#141414" halign="right" valign="center" transparent="1" />')
    p.append('<widget name="headline" position="50,120" size="1180,70" font="Regular;50" foregroundColor="#ffffff" backgroundColor="#000000" valign="center" transparent="1" />')
    p.append('<widget name="text" position="50,205" size="1180,250" font="Regular;32" foregroundColor="#d8d8d8" backgroundColor="#000000" transparent="1" />')
    # Geraeteliste (bei mehreren Geraeten)
    for i in range(4):
        y = 330 + i * 62
        p.append('<widget name="dev%d_bg" position="50,%d" size="1180,54" backgroundColor="#1c1c1c" zPosition="0" />' % (i, y))
        p.append('<widget name="dev%d" position="70,%d" size="1140,54" font="Regular;30" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />' % (i, y))
    # QR-Code
    p.append('<widget name="qr_bg" position="830,130" size="400,400" backgroundColor="#ffffff" zPosition="1" />')
    p.append('<widget name="qr" position="840,140" size="380,380" alphatest="off" transparent="0" zPosition="2" />')
    # Eingaben Raum / Ort
    p.append('<widget name="in0_bg" position="50,310" size="1180,58" backgroundColor="#1c1c1c" zPosition="0" />')
    p.append('<widget name="in0_lbl" position="70,310" size="200,58" font="Regular;30" foregroundColor="#b0b0b0" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />')
    p.append('<widget name="in0" position="280,310" size="930,58" font="Regular;34" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />')
    p.append('<widget name="in1_bg" position="50,378" size="1180,170" backgroundColor="#1c1c1c" zPosition="0" />')
    p.append('<widget name="in1_lbl" position="70,378" size="200,170" font="Regular;30" foregroundColor="#b0b0b0" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />')
    p.append('<widget name="in1" position="280,378" size="930,170" font="Regular;26" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />')
    p.append('<widget name="status" position="50,560" size="1180,50" font="Regular;28" foregroundColor="#3fa0f0" backgroundColor="#000000" valign="center" transparent="1" />')
    # Farbtasten
    p.append('<eLabel position="0,640" size="1280,80" backgroundColor="#141414" zPosition="-1" />')
    keys = [("key_red", "#f23d20"), ("key_green", "#389416"), ("key_yellow", "#e5b243"), ("key_blue", "#1677d2")]
    kw = 290
    for i, (name, col) in enumerate(keys):
        x = 35 + i * (kw + 15)
        p.append('<eLabel position="%d,650" size="%d,5" backgroundColor="%s" zPosition="1" />' % (x, kw, col))
        p.append('<widget name="%s" position="%d,658" size="%d,50" font="Regular;26" foregroundColor="#e6e6e6" backgroundColor="#141414" halign="center" valign="center" transparent="1" zPosition="1" />' % (name, x, kw))
    p.append('</screen>')
    return "".join(p)


def _wrap_tv(value, width):
    """Text in Zeilen umbrechen, ohne Umlaute zu zerteilen (Python 2: UTF-8-Bytes)."""
    raw = to_str(value)
    try:
        u = raw.decode("utf-8") if not isinstance(raw, type(u"")) else raw
    except UnicodeDecodeError:
        u = raw.decode("utf-8", "replace")
    return to_str(textwrap.fill(u, width=width, break_long_words=True, break_on_hyphens=False)) if u else ""


def _short_place(value, limit=28):
    raw = to_str(value)
    if not raw:
        return ""
    try:
        u = raw.decode("utf-8") if not isinstance(raw, type(u"")) else raw
    except UnicodeDecodeError:
        u = raw.decode("utf-8", "replace")
    if len(u) <= limit:
        return raw
    parts = [p.strip() for p in u.split(",")]
    short = parts[0]
    if len(parts) > 1 and len(short) + 2 + len(parts[1]) <= limit:
        short += ", " + parts[1]
    if len(short) > limit:
        short = short[:limit - 3].rstrip() + "..."
    return to_str(short)


class AirPurifierWizard(Screen):
    """Ersteinrichtung: Willkommen -> Suchen -> MyDyson (QR) -> Raum/Ort -> Fertig."""

    def __init__(self, session):
        self.skin = _skin_fonts(_wiz_skin())
        Screen.__init__(self, session)
        self.setTitle("AirPurifier Control - Einrichtung")
        self["title"] = Label("AirPurifier Control")
        self["step"] = Label("")
        self["headline"] = Label("")
        self["text"] = Label("")
        self["status"] = Label("")
        for i in range(4):
            self["dev%d_bg" % i] = Label("")
            self["dev%d" % i] = Label("")
        self["qr_bg"] = Label("")
        self["qr"] = Pixmap()
        for i in range(2):
            self["in%d_bg" % i] = Label("")
            self["in%d_lbl" % i] = Label("")
            self["in%d" % i] = Label("")
        self["key_red"] = Label("")
        self["key_green"] = Label("")
        self["key_yellow"] = Label("")
        self["key_blue"] = Label("")
        self["actions"] = ActionMap(
            ["OkCancelActions", "DirectionActions", "ColorActions"],
            {
                "ok": self.on_ok,
                "cancel": self.on_back,
                "up": self.on_up,
                "down": self.on_down,
                "left": self.on_up,
                "right": self.on_down,
                "red": self.on_red,
                "green": self.on_green,
                "yellow": self.on_yellow,
                "blue": self.on_blue,
            },
            -1,
        )
        self.page = "welcome"
        self.devices = []
        self.sel = 0
        self.chosen = None
        self.manual_model = 0
        self.input_sel = 0
        self.room = ""
        self.place = ""
        self.place_pick = None
        self.saved_place = ""
        self.hold_qr = False
        self.auto_on = None
        self.loc_items = []
        self.loc_sel = 0
        self.loc_suggest = None
        self.closed = False
        self.search_started = 0
        self.dots = 0
        self.timer = eTimer()
        self.timer_conn = self.timer.timeout.connect(self.tick)
        self.onLayoutFinish.append(self.layout_done)
        self.onClose.append(self.on_closed)

    def layout_done(self):
        self.show_welcome()
        self.timer.start(1000, False)

    def on_closed(self):
        self.closed = True
        try:
            self.timer.stop()
        except Exception:
            pass
        self.timer_conn = None

    # ---------- Hilfen ----------
    def hide_lists(self):
        self.set_qr_layout(False)
        for i in range(4):
            self["dev%d_bg" % i].hide()
            self["dev%d" % i].hide()
        for i in range(2):
            self["in%d_bg" % i].hide()
            self["in%d_lbl" % i].hide()
            self["in%d" % i].hide()
        self["qr_bg"].hide()
        self["qr"].hide()

    def set_keys(self, red="", green="", yellow="", blue=""):
        self["key_red"].setText(red)
        self["key_green"].setText(green)
        self["key_yellow"].setText(yellow)
        self["key_blue"].setText(blue)

    def set_text_width(self, wide):
        try:
            from enigma import eSize
            self["text"].instance.resize(eSize(1180 if wide else 760, 250))
        except Exception:
            pass

    def set_qr_layout(self, qr):
        """Schritt 3: QR-Code unter die Ueberschrift setzen und den Textbereich hoeher machen,
        damit Ueberschrift, alle Schritte und die volle Adresse sichtbar sind."""
        try:
            from enigma import eSize, ePoint
            if qr:
                self["headline"].instance.resize(eSize(1180, 70))
                self["text"].instance.move(ePoint(50, 200))
                self["text"].instance.resize(eSize(800, 345))
                self["qr_bg"].instance.move(ePoint(870, 198))
                self["qr_bg"].instance.resize(eSize(350, 350))
                self["qr"].instance.move(ePoint(880, 208))
                self["qr"].instance.resize(eSize(330, 330))
            else:
                self["headline"].instance.resize(eSize(1180, 70))
                self["text"].instance.move(ePoint(50, 205))
                self["text"].instance.resize(eSize(1180, 250))
                self["qr_bg"].instance.move(ePoint(830, 130))
                self["qr_bg"].instance.resize(eSize(400, 400))
                self["qr"].instance.move(ePoint(840, 140))
                self["qr"].instance.resize(eSize(380, 380))
        except Exception:
            pass

    # ---------- Seiten ----------
    def show_welcome(self):
        self.page = "welcome"
        self.hide_lists()
        self.set_text_width(True)
        self["step"].setText("Schritt 1 von 4")
        self["headline"].setText("Willkommen bei AirPurifier Control")
        self["text"].setText("Dieser Assistent richtet deinen Luftreiniger in wenigen Schritten ein:\n\n"
                             "1. Luftreiniger im Netzwerk suchen\n"
                             "2. Lokales Passwort per MyDyson holen (mit dem Handy)\n"
                             "3. Optional Raum und Ort angeben")
        self["status"].setText("OK = Einrichtung starten")
        self.set_keys("Beenden", "Starten", "", "Manuell eingeben")

    def start_search(self):
        self.page = "search"
        self.hide_lists()
        self.set_text_width(True)
        self["step"].setText("Schritt 2 von 4")
        self["headline"].setText("Luftreiniger suchen...")
        self["text"].setText("Das Netzwerk wird durchsucht (mDNS, danach Port 1883).\nDas dauert einige Sekunden.")
        self["status"].setText("")
        self.set_keys("Zurueck", "", "", "")
        self.search_started = time.time()
        ok, res = api_request("POST", "/api/discover", {}, timeout=5)
        if not ok:
            self.show_none("Dienst nicht erreichbar: %s" % to_str(res))

    def show_results(self, devices, method):
        self.devices = devices
        self.sel = 0
        if not devices:
            self.show_none("")
            return
        self.page = "results"
        self.hide_lists()
        self.set_text_width(True)
        self["step"].setText("Schritt 2 von 4")
        if len(devices) == 1:
            d = devices[0]
            self["headline"].setText("%s gefunden" % self.dev_name(d))
            lines = ["IP-Adresse: %s" % to_str(d.get("ip"))]
            if d.get("serial"):
                lines.append("Seriennummer: %s" % to_str(d.get("serial")))
            if d.get("product_type"):
                lines.append("Produkttyp: %s" % to_str(d.get("product_type")))
            lines.append("")
            lines.append("Gefunden per %s" % ("Netzwerksuche (mDNS)" if method == "mdns" else "Portscan (Port 1883)"))
            self["text"].setText("\n".join(lines))
            self["status"].setText("OK = dieses Geraet verwenden")
        else:
            self["headline"].setText("%d Geraete gefunden" % len(devices))
            self["text"].setText("Bitte mit Hoch/Runter auswaehlen und OK druecken.")
            self["status"].setText("")
            self.draw_devices()
        self.set_keys("Zurueck", "Uebernehmen", "Erneut suchen", "Manuell eingeben")

    def dev_name(self, d):
        if d.get("source") == "scan" and not d.get("model"):
            return "Geraet mit Port 1883"
        return to_str(d.get("label")) or model_label(d.get("model"), d.get("product_type"))

    def draw_devices(self):
        start = max(0, min(self.sel - 3, len(self.devices) - 4))
        for i in range(4):
            idx = start + i
            if idx < len(self.devices):
                d = self.devices[idx]
                txt = "%s  (%s)" % (self.dev_name(d), to_str(d.get("ip")))
                if d.get("serial"):
                    txt += "  %s" % to_str(d.get("serial"))
                self["dev%d" % i].setText(("> " if idx == self.sel else "   ") + txt)
                self["dev%d" % i].instance.setForegroundColor(parseColor("#3fa0f0" if idx == self.sel else "#ffffff"))
                self["dev%d_bg" % i].show()
                self["dev%d" % i].show()
            else:
                self["dev%d_bg" % i].hide()
                self["dev%d" % i].hide()

    def show_none(self, reason):
        self.page = "none"
        self.hide_lists()
        self.set_text_width(True)
        self["step"].setText("Schritt 2 von 4")
        self["headline"].setText("Kein Luftreiniger gefunden")
        self["text"].setText((reason + "\n\n" if reason else "") +
                             "Bitte pruefen, ob der Luftreiniger eingeschaltet und im selben\n"
                             "Netzwerk (WLAN) wie die Dreambox ist.\n\n"
                             "Du kannst erneut suchen oder die Daten manuell eingeben.")
        self["status"].setText("")
        self.set_keys("Zurueck", "Erneut suchen", "", "Manuell eingeben")

    def choose_device(self, d):
        self.chosen = d
        if d.get("source") == "scan" or not d.get("product_type"):
            self.show_manual_model()
            return
        self.save_device(d, to_str(d.get("model")), to_str(d.get("product_type")))

    def show_manual_model(self):
        self.page = "model"
        self.hide_lists()
        self.set_text_width(True)
        self["step"].setText("Schritt 2 von 4")
        self["headline"].setText("Welches Modell ist es?")
        ip = to_str(self.chosen.get("ip")) if self.chosen else ""
        self["text"].setText("Bei %s konnte das Modell nicht automatisch erkannt werden.\n"
                             "Bitte mit Hoch/Runter waehlen und OK druecken." % (ip or "diesem Geraet"))
        self.manual_model = 0
        self.draw_models()
        self.set_keys("Zurueck", "Uebernehmen", "", "")

    def model_list(self):
        return [m for m, _ in MODEL_CHOICES if m not in ("", "MANUELL")]

    def draw_models(self):
        models = self.model_list()
        start = max(0, min(self.manual_model - 3, len(models) - 4))
        for i in range(4):
            idx = start + i
            if idx < len(models):
                m = models[idx]
                self["dev%d" % i].setText(("> " if idx == self.manual_model else "   ") + model_label(m))
                self["dev%d" % i].instance.setForegroundColor(parseColor("#3fa0f0" if idx == self.manual_model else "#ffffff"))
                self["dev%d_bg" % i].show()
                self["dev%d" % i].show()
            else:
                self["dev%d_bg" % i].hide()
                self["dev%d" % i].hide()

    def save_device(self, d, model, ptype):
        payload = {"host": to_str(d.get("ip"))}
        if d.get("serial"):
            payload["serial"] = to_str(d.get("serial"))
        if model:
            payload["model"] = model
        if ptype:
            payload["product_type"] = ptype
        ok, res = api_request("POST", "/api/config", payload, timeout=20)
        if not ok:
            self["status"].setText("Speichern fehlgeschlagen: %s" % to_str(res))
            return
        if isinstance(res, dict) and res.get("has_password") and res.get("configured"):
            self.show_optional()
        else:
            self.hold_qr = False
            self.show_qr()

    def show_qr(self):
        self.page = "qr"
        self.hide_lists()
        self.set_qr_layout(True)
        self["step"].setText("Schritt 3 von 4")
        self["headline"].setText("MyDyson-Anmeldung mit dem Handy")
        url = "http://%s:%d/setup" % (box_ip(), backend_port())
        self["text"].setText("1. QR-Code mit dem Handy scannen\n"
                             "2. MyDyson-E-Mail eingeben\n"
                             "3. Code aus der E-Mail und\n    Kontopasswort eingeben\n\n"
                             "Oder im Browser oeffnen:\n%s" % url)
        self["status"].setText("Warte auf die Anmeldung am Handy...")
        self.set_keys("Zurueck", "", "Ueberspringen", "Manuell eingeben")
        if api_download("/api/setup/qr.png", WIZ_QR_PATH):
            try:
                self["qr_bg"].show()
                self["qr"].instance.setPixmapFromFile(WIZ_QR_PATH)
                self["qr"].show()
            except Exception:
                pass

    def load_saved_optional(self):
        """Im Web-Setup gespeicherten Raum und Ort uebernehmen, solange hier nichts gewaehlt wurde."""
        ok, data = api_request("GET", "/api/config", timeout=5)
        if not ok or not isinstance(data, dict):
            return
        self.saved_place = to_str(data.get("place") or "").strip()
        if not self.room and data.get("room"):
            self.room = to_str(data.get("room")).strip()
        if not self.place and not self.place_pick and self.saved_place and data.get("location_configured", True):
            self.place = self.saved_place

    def show_optional(self):
        self.page = "optional"
        self.load_saved_optional()
        self.hide_lists()
        self.set_text_width(True)
        self["step"].setText("Schritt 4 von 4")
        self["headline"].setText("Raum und Ort (optional)")
        self["text"].setText("OK = Eintrag bearbeiten. Der Ort ist nur fuer die Aussenluft.")
        self["in0_lbl"].setText("Raumname")
        self["in1_lbl"].setText("Ort")
        for i in range(2):
            self["in%d_bg" % i].show()
            self["in%d_lbl" % i].show()
            self["in%d" % i].show()
        self.input_sel = 0
        self.draw_inputs()
        self["status"].setText("")
        self.set_keys("Zurueck", "Speichern", "Ueberspringen", "")

    def draw_inputs(self):
        self["in0"].setText(self.room or "-")
        self["in1"].setText(_wrap_tv(self.place, 50) or "-")
        for i in range(2):
            sel = (i == self.input_sel)
            self["in%d_bg" % i].instance.setBackgroundColor(parseColor("#1677d2" if sel else "#1c1c1c"))
            self["in%d_lbl" % i].instance.setBackgroundColor(parseColor("#1677d2" if sel else "#1c1c1c"))
            self["in%d" % i].instance.setBackgroundColor(parseColor("#1677d2" if sel else "#1c1c1c"))

    def edit_input(self):
        if self.input_sel == 0:
            self.session.openWithCallback(self.room_entered, AirPurifierVirtualKeyBoard, title="Raumname", text=self.room)
        else:
            self.show_locmenu()

    def room_entered(self, value):
        if value is not None:
            self.room = to_str(value).strip()
        self.draw_inputs()

    def place_entered(self, value):
        if value is not None:
            self.place = to_str(value).strip()
        self.draw_inputs()

    def save_optional(self):
        payload = {}
        if self.room:
            payload["room"] = self.room
        if self.place_pick:
            payload["location_pick"] = self.place_pick
        elif self.place and self.place != self.saved_place:
            payload["location"] = self.place
        if payload:
            self["status"].setText("Speichere...")
            ok, res = api_request("POST", "/api/config", payload, timeout=25)
            if not ok:
                self["status"].setText("Speichern fehlgeschlagen: %s" % to_str(res))
                return
        self.show_done()


    def show_locmenu(self):
        self.page = "locmenu"
        self.hide_lists()
        self.set_text_width(True)
        self["headline"].setText("Ort fuer die Aussenluft")
        self["text"].setText("Vorschlag waehlen oder Ort suchen. Gespeichert wird erst mit Speichern.")
        self.loc_items = []
        if self.loc_suggest is None:
            ok, res = api_request("GET", "/api/location/suggest", timeout=8)
            if ok and isinstance(res, dict) and res.get("ok") and res.get("name"):
                self.loc_suggest = res
            else:
                self.loc_suggest = False
        if self.loc_suggest:
            self.loc_items.append(("pick", "Vorschlag: %s" % to_str(self.loc_suggest.get("label") or self.loc_suggest.get("name")), self.loc_suggest))
        self.loc_items.append(("search", "Ort suchen", None))
        self.loc_sel = 0
        self.draw_loc()
        self["status"].setText("OK = auswaehlen, Zurueck = ohne Uebernahme")
        self.set_keys("Zurueck", "Auswaehlen", "", "")

    def draw_loc(self):
        start = max(0, min(self.loc_sel - 3, len(self.loc_items) - 4))
        for i in range(4):
            idx = start + i
            if idx < len(self.loc_items):
                txt = self.loc_items[idx][1]
                if self.loc_items[idx][0] == "pick":
                    txt = _short_place(txt, 68)
                self["dev%d" % i].setText(("> " if idx == self.loc_sel else "   ") + txt)
                self["dev%d" % i].instance.setForegroundColor(parseColor("#3fa0f0" if idx == self.loc_sel else "#ffffff"))
                self["dev%d_bg" % i].show()
                self["dev%d" % i].show()
            else:
                self["dev%d_bg" % i].hide()
                self["dev%d" % i].hide()

    def choose_loc(self):
        if not self.loc_items:
            return
        kind, _label, data = self.loc_items[self.loc_sel]
        if kind == "search":
            self.session.openWithCallback(self.loc_query_entered, AirPurifierVirtualKeyBoard, title="Ort suchen", text="")
            return
        if data:
            self.place_pick = {
                "name": to_str(data.get("name") or data.get("label")),
                "label": to_str(data.get("label") or data.get("name")),
                "latitude": data.get("latitude"),
                "longitude": data.get("longitude"),
                "postal_code": to_str(data.get("postal_code") or ""),
            }
            self.place = to_str(data.get("label") or data.get("name"))
            self.show_optional()

    def loc_query_entered(self, value):
        if value is None:
            self.show_locmenu()
            return
        q = to_str(value).strip()
        if len(q) < 2:
            self.show_locmenu()
            self["status"].setText("Bitte mindestens zwei Buchstaben eingeben.")
            return
        ok, res = api_request("GET", "/api/location/search?q=%s" % quote_q(q), timeout=10)
        results = res.get("results") if ok and isinstance(res, dict) else []
        self.page = "locresults"
        self.hide_lists()
        self["headline"].setText("Ort auswaehlen")
        self["text"].setText("")
        self.loc_items = []
        for item in results or []:
            self.loc_items.append(("pick", to_str(item.get("label") or item.get("name")), item))
        self.loc_sel = 0
        if not self.loc_items:
            self["status"].setText("Kein Ort gefunden.")
        else:
            self["status"].setText("OK = diesen Ort uebernehmen")
            self.draw_loc()
        self.set_keys("Zurueck", "Auswaehlen", "", "")

    def show_done(self):
        self.page = "done"
        self.hide_lists()
        self.set_text_width(True)
        self["step"].setText("")
        ok, st = api_request("GET", "/api/setup/status", timeout=5)
        configured = isinstance(st, dict) and st.get("configured")
        if configured and not st.get("connected"):
            # "Fertig" erst, wenn die MQTT-Verbindung wirklich steht (max. ca. 15 s warten)
            self.conn_wait = 0
            self["headline"].setText("Verbindung zum Luftreiniger wird geprueft ...")
            self["text"].setText("Die Einrichtung ist gespeichert.\nBitte einen Moment warten.")
            self["status"].setText("")
            self.set_keys("", "", "", "")
            self.page = "connwait"
            return
        self.show_done_result(st)

    def automation_enabled(self):
        ok, data = api_request("GET", "/api/automation", timeout=5)
        if ok and isinstance(data, dict):
            settings = data.get("settings") or {}
            return bool(settings.get("enabled"))
        return None

    def automation_notice(self):
        state = self.automation_enabled()
        self.auto_on = state
        thresholds = "Grenzwerte bestimmen, bei welcher Luft sie ein- und ausschaltet."
        url = "http://%s:%d" % (box_ip(), backend_port())
        if state:
            return (chr(10)+chr(10)+"Hinweis: Die Automatik ist eingeschaltet und schaltet den Luftreiniger selbst ein und aus." + chr(10) +
                    "Gelb = Automatik ausschalten." + chr(10) +
                    "Grenzwerte in der Browser-Steuerung: " + url + "  ->  Automatik" + chr(10) +
                    thresholds)
        if state is False:
            return (chr(10)+chr(10)+"Die Automatik ist ausgeschaltet. Du steuerst den Luftreiniger selbst." + chr(10) +
                    "Am TV einschalten: OK, dann blaue Taste (Automatik Ein/Aus)." + chr(10) +
                    "Am Handy im Browser: " + url + "  ->  Automatik" + chr(10) +
                    "Dort den Schalter 24/7-Schwellenwert-Automatik umlegen, dann Speichern." + chr(10) +
                    thresholds)
        return ""

    def show_done_result(self, st):
        self.page = "done"
        try:
            from enigma import eSize
            self["text"].instance.resize(eSize(1180, 345))
        except Exception:
            pass
        configured = isinstance(st, dict) and st.get("configured")
        self.auto_on = None
        if configured and not st.get("connected"):
            err = to_str(st.get("connection_error"))
            self["headline"].setText("Gespeichert, aber nicht verbunden")
            self["text"].setText("Die Verbindung zum Luftreiniger steht nicht%s\n\n"
                                 "Bitte pruefen, ob der Luftreiniger eingeschaltet und im Netzwerk ist.\n"
                                 "Die Steuerung versucht die Verbindung weiter automatisch." % ((":\n" + err) if err else "."))
            self["status"].setText("OK = weiter zur Steuerung")
            self.set_keys("", "Zur Steuerung", "", "")
            return
        if configured:
            self["headline"].setText("Fertig - Einrichtung abgeschlossen")
            label = to_str(st.get("label"))
            self["text"].setText("%s%s\nDie Steuerung oeffnet sich mit OK.%s" % (
                label, (" (%s)" % to_str(st.get("host"))) if st.get("host") else "", self.automation_notice()))
        else:
            self["headline"].setText("Einrichtung noch nicht abgeschlossen")
            self["text"].setText("Es fehlen noch Angaben (z. B. das lokale Passwort).\n\n"
                                 "Du kannst die Einrichtung spaeter ueber MENU > Erweitert\n"
                                 "erneut starten oder die Daten manuell eingeben.")
        self["status"].setText("OK = weiter zur Steuerung")
        yellow = "Automatik aus" if (configured and self.auto_on) else ""
        self.set_keys("", "Zur Steuerung", yellow, "Manuell eingeben" if not configured else "")

    def disable_automation(self):
        ok, res = api_request("POST", "/api/automation", {"enabled": False}, timeout=10)
        if ok:
            self.auto_on = False
            self["status"].setText("Automatik ist jetzt ausgeschaltet. OK = weiter zur Steuerung")
            self.set_keys("", "Zur Steuerung", "", "")
        else:
            self["status"].setText("Automatik konnte nicht ausgeschaltet werden: %s" % to_str(res))

    def open_manual(self):
        self.session.openWithCallback(self.manual_closed, AirPurifierSetup)

    def manual_closed(self, *args):
        if self.closed:
            return
        ok, st = api_request("GET", "/api/setup/status", timeout=5)
        if isinstance(st, dict) and st.get("configured"):
            self.show_optional()
        elif isinstance(st, dict) and st.get("host") and st.get("serial") and not st.get("has_password"):
            self.show_qr()

    # ---------- Timer ----------
    def tick(self):
        if self.closed:
            return
        if self.page == "search":
            self.dots = (self.dots + 1) % 4
            self["headline"].setText("Luftreiniger suchen" + "." * self.dots)
            ok, res = api_request("GET", "/api/discover", timeout=3)
            if ok and isinstance(res, dict) and not res.get("running") and res.get("finished"):
                if res.get("error"):
                    self.show_none("Suche fehlgeschlagen: %s" % to_str(res.get("error")))
                else:
                    self.show_results(res.get("devices") or [], res.get("method"))
            elif time.time() - self.search_started > 60:
                self.show_none("Zeitueberschreitung bei der Suche.")
        elif self.page == "connwait":
            self.conn_wait += 1
            ok, st = api_request("GET", "/api/setup/status", timeout=3)
            if ok and isinstance(st, dict) and st.get("connected"):
                self.show_done_result(st)
            elif self.conn_wait >= 15:
                self.show_done_result(st if ok and isinstance(st, dict) else {})
        elif self.page == "qr":
            if self.hold_qr:
                return
            ok, st = api_request("GET", "/api/setup/status", timeout=3)
            if ok and isinstance(st, dict) and st.get("has_password"):
                self.show_optional()

    # ---------- Tasten ----------
    def on_ok(self):
        if self.page == "welcome":
            self.start_search()
        elif self.page == "results":
            self.choose_device(self.devices[self.sel])
        elif self.page == "none":
            self.start_search()
        elif self.page == "model":
            m = self.model_list()[self.manual_model]
            self.save_device(self.chosen, m, MODEL_TYPES.get(m, ""))
        elif self.page == "optional":
            self.edit_input()
        elif self.page in ("locmenu", "locresults"):
            self.choose_loc()
        elif self.page == "done":
            self.close(True)

    def on_green(self):
        if self.page == "welcome":
            self.start_search()
        elif self.page == "results":
            self.choose_device(self.devices[self.sel])
        elif self.page == "none":
            self.start_search()
        elif self.page == "model":
            m = self.model_list()[self.manual_model]
            self.save_device(self.chosen, m, MODEL_TYPES.get(m, ""))
        elif self.page == "optional":
            self.save_optional()
        elif self.page in ("locmenu", "locresults"):
            self.choose_loc()
        elif self.page == "done":
            self.close(True)

    def on_yellow(self):
        if self.page == "results":
            self.start_search()
        elif self.page == "qr":
            self.show_optional()
        elif self.page == "optional":
            self.show_done()
        elif self.page == "done" and self.auto_on:
            self.disable_automation()

    def on_blue(self):
        if self.page in ("welcome", "results", "none", "qr", "done"):
            self.open_manual()

    def on_red(self):
        self.on_back()

    def on_back(self):
        if self.page == "welcome":
            self.close(False)
        elif self.page in ("search", "results", "none"):
            self.show_welcome()
        elif self.page == "model":
            self.show_results(self.devices, "scan")
        elif self.page == "qr":
            self.show_welcome()
        elif self.page == "optional":
            self.hold_qr = True
            self.show_qr()
        elif self.page in ("locmenu", "locresults"):
            self.show_optional()
        elif self.page == "done":
            self.close(True)

    def on_up(self):
        if self.page == "results" and len(self.devices) > 1:
            self.sel = (self.sel - 1) % len(self.devices)
            self.draw_devices()
        elif self.page == "model":
            self.manual_model = (self.manual_model - 1) % len(self.model_list())
            self.draw_models()
        elif self.page == "optional":
            self.input_sel = 1 - self.input_sel
            self.draw_inputs()
        elif self.page in ("locmenu", "locresults") and self.loc_items:
            self.loc_sel = (self.loc_sel - 1) % len(self.loc_items)
            self.draw_loc()

    def on_down(self):
        if self.page == "results" and len(self.devices) > 1:
            self.sel = (self.sel + 1) % len(self.devices)
            self.draw_devices()
        elif self.page == "model":
            self.manual_model = (self.manual_model + 1) % len(self.model_list())
            self.draw_models()
        elif self.page == "optional":
            self.input_sel = 1 - self.input_sel
            self.draw_inputs()
        elif self.page in ("locmenu", "locresults") and self.loc_items:
            self.loc_sel = (self.loc_sel + 1) % len(self.loc_items)
            self.draw_loc()


class AirPurifierAdvanced(Screen):
    """MENU -> Erweitert: Einstellungen oder Einrichtung neu starten."""
    skin = """<screen name="AirPurifierAdvanced" position="center,center" size="800,360" flags="wfNoBorder" backgroundColor="#101010" title="AirPurifier Control - Erweitert">
        <eLabel position="0,0" size="800,64" backgroundColor="#181818" zPosition="-1" />
        <eLabel position="0,64" size="800,3" backgroundColor="#1677d2" zPosition="1" />
        <eLabel position="30,10" size="740,44" text="Erweitert" font="Regular;32" foregroundColor="#ffffff" backgroundColor="#181818" valign="center" transparent="1" />
        <widget name="opt0_bg" position="40,100" size="720,60" backgroundColor="#1677d2" zPosition="0" />
        <widget name="opt0" position="60,100" size="680,60" font="Regular;30" foregroundColor="#ffffff" backgroundColor="#1677d2" valign="center" transparent="1" zPosition="1" />
        <widget name="opt1_bg" position="40,175" size="720,60" backgroundColor="#1c1c1c" zPosition="0" />
        <widget name="opt1" position="60,175" size="680,60" font="Regular;30" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />
        <eLabel position="0,290" size="800,70" backgroundColor="#181818" zPosition="-1" />
        <eLabel position="40,298" size="300,4" backgroundColor="#f23d20" zPosition="1" />
        <eLabel position="460,298" size="300,4" backgroundColor="#389416" zPosition="1" />
        <eLabel position="40,306" size="300,44" text="Zurueck" font="Regular;22" foregroundColor="#e6e6e6" backgroundColor="#181818" halign="center" valign="center" transparent="1" />
        <eLabel position="460,306" size="300,44" text="Auswaehlen" font="Regular;22" foregroundColor="#e6e6e6" backgroundColor="#181818" halign="center" valign="center" transparent="1" />
    </screen>"""

    def __init__(self, session):
        Screen.__init__(self, session)
        self.setTitle("AirPurifier Control - Erweitert")
        self["opt0_bg"] = Label("")
        self["opt0"] = Label("Einstellungen")
        self["opt1_bg"] = Label("")
        self["opt1"] = Label("Einrichtung neu starten")
        self.sel = 0
        self["actions"] = ActionMap(["OkCancelActions", "DirectionActions", "ColorActions"], {
            "ok": self.on_ok, "green": self.on_ok, "cancel": self.close, "red": self.close,
            "up": self.toggle, "down": self.toggle,
        }, -1)

    def toggle(self):
        self.sel = 1 - self.sel
        for i in range(2):
            col = "#1677d2" if i == self.sel else "#1c1c1c"
            self["opt%d_bg" % i].instance.setBackgroundColor(parseColor(col))
            self["opt%d" % i].instance.setBackgroundColor(parseColor(col))

    def on_ok(self):
        self.close("settings" if self.sel == 0 else "wizard")


MODEL_CHOICES = [("", "Bitte w\xc3\xa4hlen")] + [
    (m, "%s - %s" % (m, MODEL_NAMES[m])) for m in
    ("BP04", "BP03", "TP04", "HP04", "DP04", "TP07", "TP09", "HP07", "HP09", "PH01", "PH03", "PH04")
] + [("MANUELL", "Manuell (Produkttyp)")]
MODEL_TYPES = {
    "BP04": "664", "BP03": "664", "TP04": "438", "HP04": "527", "DP04": "520", "TP07": "438E",
    "TP09": "438K", "HP07": "527E", "HP09": "527K", "PH01": "358", "PH03": "358E", "PH04": "358K",
}



class NoHelpConfigText(ConfigText):
    """ConfigText ohne das kleine SMS-Hilfefenster (NumericalTextInputHelpDialog)."""
    def onSelect(self, session):
        if not self.enabled:
            self.allmarked = False
            self.marked_pos = -1
            return
        self.selected = True
        self.allmarked = (self.value != "")
        try:
            from enigma import eRCInput
            self._keyboardMode = eRCInput.getInstance().getKeyboardMode()
            eRCInput.getInstance().setKeyboardMode(eRCInput.kmAscii)
        except Exception:
            pass
        self.help_window = None


class NoHelpConfigPassword(ConfigPassword):
    """ConfigPassword ohne das kleine SMS-Hilfefenster."""
    def onSelect(self, session):
        if not self.enabled:
            self.allmarked = False
            self.marked_pos = -1
            return
        self.selected = True
        self.allmarked = (self.value != "")
        try:
            from enigma import eRCInput
            self._keyboardMode = eRCInput.getInstance().getKeyboardMode()
            eRCInput.getInstance().setKeyboardMode(eRCInput.kmAscii)
        except Exception:
            pass
        self.help_window = None


def set_quiet_clock(clock, value, fallback):
    for candidate in (to_str(value).strip(), fallback):
        parts = candidate.split(":")
        if len(parts) == 2 and len(parts[0]) == 2 and len(parts[1]) == 2:
            try:
                h, m = int(parts[0]), int(parts[1])
            except (TypeError, ValueError):
                continue
            if 0 <= h <= 23 and 0 <= m <= 59:
                clock.setValue([h, m])
                return


def quiet_clock_text(clock):
    value = list(clock.value)
    return "%02d:%02d" % (int(value[0]), int(value[1]))


class AirPurifierSetup(ConfigListScreen, Screen):
    skin = """<screen name="AirPurifierSetup" position="center,center" size="1100,700" flags="wfNoBorder" title="AirPurifier Control - Einstellungen" backgroundColor="#101010">
        <eLabel position="0,0" size="1100,64" backgroundColor="#181818" zPosition="-1" />
        <eLabel position="0,64" size="1100,3" backgroundColor="#1677d2" zPosition="1" />
        <widget source="title_text" render="Label" position="30,10" size="1040,44" font="Regular;32" foregroundColor="#ffffff" backgroundColor="#181818" valign="center" transparent="1" />
        <widget name="config" position="30,78" size="1040,410" scrollbarMode="showOnDemand" />
        <widget name="info" position="30,496" size="1040,132" font="RegularLight;20" foregroundColor="#b0b0b0" backgroundColor="#101010" transparent="1" />
        <eLabel position="0,636" size="1100,64" backgroundColor="#181818" zPosition="-1" />
        <eLabel position="30,644" size="300,4" backgroundColor="#f23d20" zPosition="1" />
        <eLabel position="390,644" size="300,4" backgroundColor="#389416" zPosition="1" />
        <widget source="key_red" render="Label" position="30,652" size="300,40" font="Regular;21" foregroundColor="#e6e6e6" backgroundColor="#181818" halign="center" valign="center" transparent="1" />
        <widget source="key_green" render="Label" position="390,652" size="300,40" font="Regular;21" foregroundColor="#e6e6e6" backgroundColor="#181818" halign="center" valign="center" transparent="1" />
    </screen>"""

    def __init__(self, session):
        self.skin = _skin_fonts(self.skin)
        Screen.__init__(self, session)
        self.setTitle("AirPurifier Control - Einstellungen")
        self["title_text"] = StaticText("AirPurifier Control - Einstellungen")
        self["key_red"] = StaticText("Abbrechen")
        self["key_green"] = StaticText("Speichern")
        self["info"] = Label("")
        self.loaded = {}
        # ConfigIP: Zifferntasten direkt, Punkte automatisch, Links/Rechts zwischen den Bloecken,
        # keine Zifferntastatur-Hilfe (wie in den DreamOS-Netzwerk-Einstellungen)
        self.cfg_host = NoSave(ConfigIP(default=[0, 0, 0, 0]))
        self.loaded_host = ""
        self.cfg_serial = NoSave(NoHelpConfigText(default="", fixed_size=False))
        self.cfg_model = NoSave(ConfigSelection(default="", choices=MODEL_CHOICES))
        self.cfg_type = NoSave(NoHelpConfigText(default="", fixed_size=False))
        self.cfg_password = NoSave(NoHelpConfigPassword(default="", fixed_size=False))
        self.cfg_room = NoSave(NoHelpConfigText(default="", fixed_size=False))
        self.cfg_place = NoSave(NoHelpConfigText(default="", fixed_size=False))
        self.cfg_quiet = NoSave(ConfigSelection(default="off", choices=[("off", "Aus"), ("on", "An")]))
        self.cfg_quiet_start = NoSave(ConfigClock(default=time.time()))
        self.cfg_quiet_end = NoSave(ConfigClock(default=time.time()))
        set_quiet_clock(self.cfg_quiet_start, "23:00", "23:00")
        set_quiet_clock(self.cfg_quiet_end, "07:00", "07:00")
        self.loaded_quiet = None
        self.list = []
        ConfigListScreen.__init__(self, self.list, session=session)
        self["setup_actions"] = ActionMap(["SetupActions", "ColorActions"], {
            "save": self.save,
            "green": self.save,
            "cancel": self.keyCancel,
            "red": self.keyCancel,
        }, -2)
        self.place_pick = None
        self.kb_target = None
        self.onLayoutFinish.append(self.load)


    def keyOK(self):
        cur = self["config"].getCurrent()
        if not cur or len(cur) < 2:
            return
        entry = cur[1]
        if entry is self.cfg_quiet:
            self.cfg_quiet.value = "off" if self.cfg_quiet.value == "on" else "on"
            try:
                self["config"].invalidate(cur)
            except Exception:
                pass
            return
        if entry is self.cfg_quiet_start or entry is self.cfg_quiet_end:
            return
        if entry is self.cfg_place:
            self.session.openWithCallback(self.place_chosen, AirPurifierLocationPick)
            return
        if entry in (self.cfg_serial, self.cfg_type, self.cfg_password, self.cfg_room):
            self.kb_target = entry
            title = to_str(cur[0])
            text = to_str(entry.value)
            self.session.openWithCallback(self.keyboard_done, AirPurifierVirtualKeyBoard, title=title, text=text)
            return
        ConfigListScreen.keyOK(self)

    def keyboard_done(self, value):
        entry = self.kb_target
        self.kb_target = None
        if value is None or entry is None:
            return
        entry.value = to_str(value)
        try:
            self["config"].invalidate(self["config"].getCurrent())
        except Exception:
            pass

    def place_chosen(self, item=None):
        if not item or not isinstance(item, dict):
            return
        self.place_pick = {
            "name": to_str(item.get("name") or item.get("label")),
            "label": to_str(item.get("label") or item.get("name")),
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "postal_code": to_str(item.get("postal_code") or ""),
        }
        self.cfg_place.value = self.place_pick["label"]
        try:
            self["config"].invalidate(self["config"].getCurrent())
        except Exception:
            pass

    def build_list(self):
        self.list = [
            getConfigListEntry("IP-Adresse des Luftreinigers", self.cfg_host),
            getConfigListEntry("Seriennummer", self.cfg_serial),
            getConfigListEntry("Modell", self.cfg_model),
        ]
        if self.cfg_model.value == "MANUELL":
            self.list.append(getConfigListEntry("Produkttyp (MQTT)", self.cfg_type))
        self.list.extend([
            getConfigListEntry("Lokales MQTT-Passwort" + (" (gespeichert, leer = behalten)" if self.loaded.get("has_password") else ""), self.cfg_password),
            getConfigListEntry("Raumname", self.cfg_room),
            getConfigListEntry("Ort (Aussenluft)", self.cfg_place),
        ])
        if self.loaded_quiet is not None:
            self.list.extend([
                getConfigListEntry("Ruhezeit", self.cfg_quiet),
                getConfigListEntry("Ruhezeit Beginn", self.cfg_quiet_start),
                getConfigListEntry("Ruhezeit Ende", self.cfg_quiet_end),
            ])
        self["config"].setList(self.list)

    def _changed(self, *args):
        self.build_list()

    def load(self):
        ok, data = api_request("GET", "/api/config")
        if not ok or not isinstance(data, dict):
            self["info"].setText("Dienst nicht erreichbar (Port %d). Laeuft airpurifier-control.service?" % backend_port())
            self.build_list()
            return
        self.loaded = data
        aok, adata = api_request("GET", "/api/automation")
        if aok and isinstance(adata, dict) and isinstance(adata.get("settings"), dict):
            aset = adata["settings"]
            set_quiet_clock(self.cfg_quiet_start, aset.get("quiet_start"), "23:00")
            set_quiet_clock(self.cfg_quiet_end, aset.get("quiet_end"), "07:00")
            self.cfg_quiet.setValue("on" if aset.get("quiet_enabled", False) else "off")
            self.loaded_quiet = self.quiet_values()
        self.loaded_host = to_str(data.get("host")).strip()
        self.cfg_host.setValue(ip_to_list(self.loaded_host))
        self.cfg_serial.setValue(to_str(data.get("serial")))
        model = to_str(data.get("model")).upper()
        ptype = to_str(data.get("product_type")).upper()
        if model in MODEL_TYPES:
            self.cfg_model.setValue(model)
        elif not ptype:
            self.cfg_model.setValue("")
        elif ptype:
            match = None
            for m, t in MODEL_TYPES.items():
                if t == ptype and match is None:
                    match = m
            self.cfg_model.setValue(match if match else "MANUELL")
        self.cfg_type.setValue(ptype)
        self.cfg_room.setValue(to_str(data.get("room")))
        place = to_str(data.get("place"))
        self.cfg_place.setValue(place)
        try:
            self.cfg_model.addNotifier(self._changed, initial_call=False, immediate_feedback=True)
        except Exception:
            pass
        self.build_list()
        self["info"].setText("OK auf Textfeldern oeffnet die Bildschirmtastatur. Ort (Aussenluft): OK oeffnet die Ortssuche.\n"
                             "Passwort bei aelteren Modellen: auf dem Geraete-Aufkleber. Neuere Modelle: MyDyson unter http://%s:%d\n"
                             "IP-Adresse: Zifferntasten direkt eingeben, Links/Rechts wechselt den Block.\n"
                             "Ruhezeit: Links/Rechts oder OK = An/Aus. Uhrzeiten mit Zifferntasten eingeben." % (box_ip(), backend_port())
                             + ("" if self.loaded_quiet is not None else "\nRuhezeit konnte nicht geladen werden - bitte Einstellungen erneut oeffnen."))

    def quiet_values(self):
        return {
            "quiet_enabled": self.cfg_quiet.value == "on",
            "quiet_start": quiet_clock_text(self.cfg_quiet_start),
            "quiet_end": quiet_clock_text(self.cfg_quiet_end),
        }

    def host_value(self):
        ip = list_to_ip(self.cfg_host.value)
        if ip:
            return ip
        # Gespeicherter Hostname (keine IPv4) bleibt erhalten, solange keine IP eingetragen wird
        if self.loaded_host and ip_to_list(self.loaded_host) == [0, 0, 0, 0]:
            return self.loaded_host
        return ""

    def save(self):
        model = self.cfg_model.value
        payload = {
            "host": self.host_value(),
            "serial": to_str(self.cfg_serial.value).strip(),
            "room": to_str(self.cfg_room.value).strip(),
        }
        if model == "":
            self.session.open(MessageBox, "Bitte zuerst ein Modell waehlen.", MessageBox.TYPE_INFO, timeout=5)
            return
        if model == "MANUELL":
            payload["model"] = ""
            payload["product_type"] = to_str(self.cfg_type.value).strip()
        else:
            payload["model"] = model
            payload["product_type"] = MODEL_TYPES.get(model, "")
        pw = to_str(self.cfg_password.value).strip()
        if pw:
            payload["password"] = pw
        if self.place_pick:
            payload["location_pick"] = self.place_pick
        else:
            place = to_str(self.cfg_place.value).strip()
            if place != to_str(self.loaded.get("place")).strip():
                payload["location"] = place
        quiet = self.quiet_values() if self.loaded_quiet is not None else None
        quiet_changed = quiet is not None and quiet != self.loaded_quiet
        if quiet_changed and quiet["quiet_start"] == quiet["quiet_end"]:
            self.session.open(MessageBox, "Ruhezeit: Beginn und Ende muessen unterschiedlich sein.", MessageBox.TYPE_ERROR, timeout=8)
            return
        device_same = (
            payload.get("host") == to_str(self.loaded.get("host")) and
            payload.get("serial") == to_str(self.loaded.get("serial")) and
            payload.get("room") == to_str(self.loaded.get("room")) and
            payload.get("model") == to_str(self.loaded.get("model")).upper() and
            (model != "MANUELL" or payload.get("product_type") == to_str(self.loaded.get("product_type"))) and
            "password" not in payload and "location_pick" not in payload and "location" not in payload
        )
        # Nur Ruhezeit geaendert: Geraetekonfiguration nicht neu schreiben
        if quiet_changed and device_same:
            ok, res = True, self.loaded
        else:
            ok, res = api_request("POST", "/api/config", payload, timeout=20)
        if ok and isinstance(res, dict) and quiet_changed:
            qok, qres = api_request("POST", "/api/automation", quiet, timeout=10)
            if not qok or not isinstance(qres, dict):
                self.session.open(MessageBox, "Ruhezeit konnte nicht gespeichert werden:\n%s" % to_str(qres), MessageBox.TYPE_ERROR, timeout=8)
                return
            self.loaded_quiet = dict(quiet)
        if ok and isinstance(res, dict):
            msg = "Einstellungen gespeichert."
            if not res.get("configured"):
                msg += "\nNoch unvollstaendig: IP, Seriennummer, Modell und Passwort werden benoetigt."
            if res.get("place"):
                msg += "\nAussenluft: %s" % to_str(res.get("place"))
            self.session.openWithCallback(self._saved_closed, MessageBox, msg, MessageBox.TYPE_INFO, timeout=6)
        else:
            self.session.open(MessageBox, "Speichern fehlgeschlagen:\n%s" % to_str(res), MessageBox.TYPE_ERROR, timeout=8)

    def _saved_closed(self, *args):
        self.close(True)



class AirPurifierLocationPick(Screen):
    """Ortssuche fuer die Einstellungen: Vorschlag oder Suche, Auswahl per Liste."""
    skin = """<screen name="AirPurifierLocationPick" position="center,center" size="1000,560" flags="wfNoBorder" backgroundColor="#101010" title="Ort (Aussenluft)">
        <eLabel position="0,0" size="1000,64" backgroundColor="#181818" zPosition="-1" />
        <eLabel position="0,64" size="1000,3" backgroundColor="#1677d2" zPosition="1" />
        <widget name="headline" position="30,10" size="940,44" font="Regular;32" foregroundColor="#ffffff" backgroundColor="#181818" valign="center" transparent="1" />
        <widget name="status" position="30,84" size="940,40" font="Regular;24" foregroundColor="#b0b0b0" backgroundColor="#101010" valign="center" transparent="1" />
        <widget name="row0_bg" position="30,140" size="940,56" backgroundColor="#1c1c1c" zPosition="0" />
        <widget name="row0" position="50,140" size="900,56" font="Regular;28" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />
        <widget name="row1_bg" position="30,204" size="940,56" backgroundColor="#1c1c1c" zPosition="0" />
        <widget name="row1" position="50,204" size="900,56" font="Regular;28" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />
        <widget name="row2_bg" position="30,268" size="940,56" backgroundColor="#1c1c1c" zPosition="0" />
        <widget name="row2" position="50,268" size="900,56" font="Regular;28" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />
        <widget name="row3_bg" position="30,332" size="940,56" backgroundColor="#1c1c1c" zPosition="0" />
        <widget name="row3" position="50,332" size="900,56" font="Regular;28" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />
        <widget name="row4_bg" position="30,396" size="940,56" backgroundColor="#1c1c1c" zPosition="0" />
        <widget name="row4" position="50,396" size="900,56" font="Regular;28" foregroundColor="#ffffff" backgroundColor="#1c1c1c" valign="center" transparent="1" zPosition="1" />
        <eLabel position="0,490" size="1000,70" backgroundColor="#181818" zPosition="-1" />
        <eLabel position="40,498" size="280,4" backgroundColor="#f23d20" zPosition="1" />
        <eLabel position="360,498" size="280,4" backgroundColor="#389416" zPosition="1" />
        <widget name="key_red" position="40,506" size="280,40" font="Regular;22" foregroundColor="#e6e6e6" backgroundColor="#181818" halign="center" valign="center" transparent="1" />
        <widget name="key_green" position="360,506" size="280,40" font="Regular;22" foregroundColor="#e6e6e6" backgroundColor="#181818" halign="center" valign="center" transparent="1" />
    </screen>"""

    def __init__(self, session):
        Screen.__init__(self, session)
        self.setTitle("Ort (Aussenluft)")
        self["headline"] = Label("Ort (Aussenluft)")
        self["status"] = Label("")
        for i in range(5):
            self["row%d_bg" % i] = Label("")
            self["row%d" % i] = Label("")
        self["key_red"] = Label("Zurueck")
        self["key_green"] = Label("Auswaehlen")
        self.loc_rows = []
        self.sel = 0
        self.page = "menu"
        self.suggest = None
        self["actions"] = ActionMap(["OkCancelActions", "DirectionActions", "ColorActions"], {
            "ok": self.on_ok,
            "green": self.on_ok,
            "cancel": self.on_back,
            "red": self.on_back,
            "up": self.on_up,
            "down": self.on_down,
        }, -1)
        self.onLayoutFinish.append(self.layout_done)

    def layout_done(self):
        self.show_menu()

    def show_menu(self):
        self.page = "menu"
        self["headline"].setText("Ort (Aussenluft)")
        self["status"].setText("Vorschlag waehlen oder Ort suchen. Gespeichert wird erst mit Speichern.")
        self.loc_rows = []
        if self.suggest is None:
            ok, res = api_request("GET", "/api/location/suggest", timeout=8)
            if ok and isinstance(res, dict) and res.get("ok") and res.get("name"):
                self.suggest = res
            else:
                self.suggest = False
        if self.suggest:
            self.loc_rows.append(("pick", "Vorschlag: %s" % to_str(self.suggest.get("label") or self.suggest.get("name")), self.suggest))
        self.loc_rows.append(("search", "Ort suchen", None))
        self.sel = 0
        self.draw_rows()

    def draw_rows(self):
        start = max(0, min(self.sel - 4, len(self.loc_rows) - 5))
        for i in range(5):
            idx = start + i
            if idx < len(self.loc_rows):
                txt = self.loc_rows[idx][1]
                selected = idx == self.sel
                self["row%d" % i].setText(("> " if selected else "   ") + txt)
                col = "#1677d2" if selected else "#1c1c1c"
                self["row%d_bg" % i].instance.setBackgroundColor(parseColor(col))
                self["row%d" % i].instance.setBackgroundColor(parseColor(col))
                self["row%d_bg" % i].show()
                self["row%d" % i].show()
            else:
                self["row%d_bg" % i].hide()
                self["row%d" % i].hide()

    def on_ok(self):
        if not self.loc_rows:
            return
        kind, _label, data = self.loc_rows[self.sel]
        if kind == "search":
            self.session.openWithCallback(self.query_entered, AirPurifierVirtualKeyBoard, title="Ort suchen", text="")
            return
        if data:
            self.close(data)

    def query_entered(self, value):
        if value is None:
            return
        q = to_str(value).strip()
        if len(q) < 2:
            self["status"].setText("Bitte mindestens zwei Buchstaben eingeben.")
            return
        ok, res = api_request("GET", "/api/location/search?q=%s" % quote_q(q), timeout=10)
        results = res.get("results") if ok and isinstance(res, dict) else []
        self.page = "results"
        self["headline"].setText("Ort auswaehlen")
        self.loc_rows = []
        for item in results or []:
            self.loc_rows.append(("pick", to_str(item.get("label") or item.get("name")), item))
        self.sel = 0
        if not self.loc_rows:
            self["status"].setText("Kein Ort gefunden.")
            self.draw_rows()
        else:
            self["status"].setText("OK = diesen Ort uebernehmen")
            self.draw_rows()

    def on_back(self):
        if self.page == "results":
            self.show_menu()
            return
        self.close(None)

    def on_up(self):
        if self.loc_rows:
            self.sel = (self.sel - 1) % len(self.loc_rows)
            self.draw_rows()

    def on_down(self):
        if self.loc_rows:
            self.sel = (self.sel + 1) % len(self.loc_rows)
            self.draw_rows()


def main(session, **kwargs):
    session.open(AirPurifierScreen)


def Plugins(**kwargs):
    return [
        PluginDescriptor(
            name="AirPurifier Control",
            description="Inoffizielles Community-Plugin zur lokalen Steuerung von Dyson-Luftreinigern",
            where=[PluginDescriptor.WHERE_PLUGINMENU],
            icon="plugin.png",
            fnc=main,
        )
    ]
