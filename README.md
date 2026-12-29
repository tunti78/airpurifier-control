# AirPurifier Control

**Inoffizielles Open-Source-Community-Plugin zur lokalen Steuerung von Dyson-Luftreinigern (keine Verbindung zu Dyson).**

AirPurifier Control bringt eine Steuerung im MetrixStyleHD-Look auf den Fernseher (Enigma2-Plugin für DreamOS) und eine lokale Web-App für Smartphone, Tablet und PC. Die Kommunikation mit dem Luftreiniger läuft ausschließlich lokal per MQTT im Heimnetz. Zusätzlich gibt es eine Schwellenwert-Automatik und die Außenluft am eigenen Ort.

## Funktionen

- **Enigma2-Plugin (MetrixStyleHD-Look):** 8 Sensorkacheln (Temperatur, Luftfeuchte, CO2, VOC, PM2.5, PM10, NO2, HCHO), Innenluft-Bewertung, Außenluft-Badge, Filter- und Automatik-Zeile.
- **Steuerung per Fernbedienung:** Lüfterstufe (AUTO, 1–10), Winkel (0°, 25°, 50°, Breeze), Ein/Aus, Nachtmodus, Automatik.
- **Hintergrund wählbar:** Zeile „Hintergrund“ mit Schwarz (blickdicht) oder Transparent, dauerhaft gespeichert.
- **Ersteinrichtungs-Assistent:** Beim ersten Öffnen startet automatisch ein großer Vollbild-Assistent: Luftreiniger im Netzwerk suchen (mDNS, ersatzweise Portscan), lokales Passwort per MyDyson über einen QR-Code mit dem Handy holen, optional Raum und Ort angeben.
- **Einstellungen versteckt:** Nach der Einrichtung öffnet das Plugin direkt die Steuerung. Die manuellen Einstellungen liegen nur noch unter MENU → „Erweitert“ (Einstellungen, Einrichtung neu starten).
- **Modellauswahl mit Verkaufsnamen:** z. B. „BP04 - Purifier Big+Quiet Formaldehyde“, Start mit „Bitte wählen“.
- **Lokale Web-App** auf Port 8099 (konfigurierbar) mit Einrichtungsdialog und optionalem MyDyson-Einmal-Abruf.
- **Ruhezeit:** Tägliches automatisches Ausschalten zu festen Uhrzeiten; manuelles Einschalten bleibt möglich.
- **Außenluft** am konfigurierten Ort (EU-AQI, PM2.5, PM10, NO2, Pollen). Ohne Ort wird die Außenluft ausgeblendet.
- **Setup-Modus:** Ohne Konfiguration startet der Dienst trotzdem und zeigt „Nicht konfiguriert“ statt eines Fehlers.
- **Unterstützte Modelle (Presets):** BP04, BP03, TP04, HP04, DP04, TP07, TP09, HP07, HP09, PH01, PH03, PH04 – andere Modelle über manuelle Eingabe des Produkttyps.

## Voraussetzungen

- Dreambox mit **DreamOS OE 2.5** (Python 2.7), systemd
- Luftreiniger und Dreambox im selben Heimnetz; die IP-Adresse des Luftreinigers (am besten fest per DHCP-Reservierung im Router)
- Seriennummer des Geräts
- Lokales MQTT-Passwort (siehe Ersteinrichtung)

Das Plugin ist für den Skin MetrixStyleHD gestaltet, funktioniert aber auch mit anderen Skins.

## Installation

Das Paket `enigma2-plugin-extensions-airpurifiercontrol_1.0.9_all.deb` per FTP/SCP auf die Dreambox kopieren (z. B. nach `/tmp`) und per SSH als root installieren:

```sh
dpkg -i /tmp/enigma2-plugin-extensions-airpurifiercontrol_1.0.9_all.deb
```

Das Installationsskript aktiviert und startet `airpurifier-control.service` und kompiliert die Python-Dateien. Das Plugin erscheint nach einem Neustart der Oberfläche (Enigma2) nur unter **Erweiterungen** (PluginBrowser).

Falls `dpkg -i` mit `expected program not found in PATH or not executable` (ldconfig) abbricht, fehlt `/sbin` im Suchpfad der SSH-Sitzung. Dann so installieren:

```sh
PATH=/sbin:/usr/sbin:$PATH dpkg -i /tmp/enigma2-plugin-extensions-airpurifiercontrol_1.0.9_all.deb
```

Ein Update über eine bestehende Installation behält die Konfiguration in `/etc/airpurifier-control/`.

Installierte Dateien:

| Pfad | Inhalt |
| --- | --- |
| `/usr/lib/enigma2/python/Plugins/Extensions/AirPurifierControl/` | Enigma2-Plugin |
| `/opt/airpurifier-control/` | lokaler Dienst und Web-App (inkl. Netzwerksuche und QR-Code-Erzeugung) |
| `/lib/systemd/system/airpurifier-control.service` | systemd-Dienst |
| `/etc/airpurifier-control/config.json` | Geräte-Konfiguration (wird beim Erststart angelegt, Rechte 600) |
| `/etc/airpurifier-control/automation.json` | Einstellungen der Automatik (wird beim Erststart angelegt) |

Deinstallation: `dpkg -r enigma2-plugin-extensions-airpurifiercontrol` (behält die Konfiguration) oder `dpkg -P ...` (löscht auch `/etc/airpurifier-control`).

## Ersteinrichtung

Solange kein Gerät eingerichtet ist, öffnet das Plugin beim Start automatisch den **Ersteinrichtungs-Assistenten** (Vollbild, große Schrift).

1. **Willkommen:** OK oder Grün startet die Einrichtung. Blau öffnet die manuelle Eingabe.
2. **Luftreiniger suchen:** Der Dienst sucht per mDNS/DNS-SD nach `_dyson_mqtt._tcp.local` (eigene Abfrage über UDP 5353). Wird nichts gefunden, folgt ein Scan auf Port 1883 im eigenen /24-Netz. Das Ergebnis wird groß angezeigt, z. B. „BP04 - Purifier Big+Quiet Formaldehyde gefunden (IP)“. Seriennummer und Produkttyp werden aus dem mDNS-Namen abgeleitet (meist `<typ>_<seriennummer>`), das Modell wird daraus vorbelegt. Bei mehreren Geräten mit Hoch/Runter auswählen und OK drücken. Wird nichts gefunden, kann man erneut suchen oder „Manuell eingeben“ wählen.
3. **MyDyson-Anmeldung:** Auf dem Fernseher erscheint ein QR-Code mit der Adresse `http://<dreambox-ip>:8099/setup`. Mit dem Handy scannen und dort die MyDyson-Anmeldung durchführen:
   - MyDyson-E-Mail eingeben → ein Einmal-Code wird per E-Mail gesendet.
   - Einmal-Code und MyDyson-Kontopasswort eingeben.
   - Der Dienst speichert nur das lokale MQTT-Passwort in `config.json` und verwirft die Cloud-Anmeldung sofort. E-Mail, Kontopasswort und Code werden nicht gespeichert.

   Der Fernseher prüft den Status und springt danach weiter. Bei älteren Modellen (z. B. TP04, HP04, DP04) steht das lokale MQTT-Passwort auf dem Aufkleber; dann „Manuell eingeben“ nutzen oder mit Gelb überspringen.
4. **Raum und Ort (optional):** Raumname und Ort oder PLZ für die Außenluft eintragen (OK öffnet die Bildschirmtastatur) oder mit Gelb überspringen.
5. **Fertig:** OK öffnet direkt die Steuerung.

Benötigt werden IP-Adresse, Seriennummer, Modell und das **lokale MQTT-Passwort**.

**Manuelle Einrichtung:** MENU → „Erweitert“ → „Einstellungen“ oder in der Web-App „Einrichtung / Gerät verbinden“. Die Felder ausfüllen und speichern. Der Dienst verbindet sich sofort neu, ein Neustart ist nicht nötig. Das Passwort wird nie an die Oberfläche zurückgegeben. Die Modellauswahl beginnt mit „Bitte wählen“ und zeigt die Verkaufsnamen.

Für die Außenluft Ort oder PLZ eintragen (z. B. „Köln“ oder eine PLZ). Die Koordinaten werden automatisch ermittelt.

## Fernbedienung im Plugin

| Taste | Funktion |
| --- | --- |
| Hoch / Runter | Steuerzeile wählen (Lüfterstufe, Winkel, Hintergrund) |
| Links / Rechts | Wert der gewählten Zeile ändern |
| OK | Wert der gewählten Zeile senden bzw. Hintergrund umschalten |
| Grün | Ein / Aus |
| Gelb | AUTO / Nachtmodus |
| Blau | Automatik Ein / Aus |
| MENU | Erweitert: Einstellungen oder Einrichtung neu starten |
| Rot / Exit | Schließen |

## Ruhezeit

Die **Ruhezeit** schaltet den Luftreiniger täglich zu einer festen Uhrzeit komplett aus. Der Hintergrunddienst führt sie aus, auch wenn Fernseher und Plugin aus sind und auch wenn die Automatik deaktiviert ist.

- Einstellbar in der Web-App unter **Automatik > Ruhezeit** oder im Plugin unter **MENU > Erweitert > Einstellungen**.
- Standard: ausgeschaltet, 23:00 bis 07:00 Uhr. Das Zeitfenster darf über Mitternacht gehen. Beginn und Ende müssen unterschiedlich sein.
- Es gilt die lokale Systemzeit der Dreambox. Der Beginn ist eingeschlossen; zur Endzeit ist die Ruhezeit beendet.
- Zu Beginn wird einmalig ein Ausschaltbefehl gesendet.
- Während der Ruhezeit pausiert die gesamte Automatik, auch bei schlechter Luft. Manuelles Einschalten über die Web-App, das Plugin oder das Gerät bleibt möglich; der Dienst schaltet dann nicht erneut aus.
- Am Ende wird der Luftreiniger nicht zwangsweise eingeschaltet. Ist die Automatik aktiv, entscheidet sie ab dann wieder anhand der Messwerte.
- Startet der Dienst mitten in einer Ruhezeit neu, schaltet er das Gerät nicht erneut aus. So bleibt ein manuelles Einschalten erhalten. Die Automatik bleibt bis zum Ende der Ruhezeit gesperrt.
- Wird die Ruhezeit aktiviert oder werden ihre Uhrzeiten geändert, während die aktuelle Uhrzeit bereits im neuen Zeitfenster liegt, bleibt das Gerät ebenfalls zunächst unverändert. Ausgeschaltet wird beim nächsten regulären Beginn. Die Automatik ist bis dahin gesperrt.
- Ist der Luftreiniger zu Beginn nicht verbunden, wird der Ausschaltbefehl einmalig gesendet, sobald die Verbindung innerhalb derselben Ruhezeit wieder besteht.
- Bestehende automation.json-Dateien ohne Ruhezeit-Felder funktionieren weiter mit den Standardwerten. Die neuen Felder werden erst beim Speichern der Automatik-Einstellungen geschrieben.

## Dienst steuern

```sh
systemctl status airpurifier-control.service
systemctl restart airpurifier-control.service
journalctl -u airpurifier-control.service -n 50
```

Der HTTP-Port steht in `/etc/airpurifier-control/config.json` (`http_port`, Standard 8099). Nach einer Änderung den Dienst neu starten.

Die Web-App und die API haben keine eigene Anmeldung und sind für das Heimnetz gedacht. Port 8099 nicht ins Internet weiterleiten.

## Datenquellen und Datenschutz

- Außenluft und Ortssuche: **Outdoor air quality data by [Open-Meteo.com](https://open-meteo.com/)** (CC BY 4.0).
- Postleitzahlen, die Open-Meteo nicht findet, werden über Nominatim von OpenStreetMap aufgelöst: © OpenStreetMap-Mitwirkende, [ODbL](https://www.openstreetmap.org/copyright).
- Der MyDyson-Einmal-Abruf kontaktiert nur auf ausdrückliche Anfrage die MyDyson-Cloud. Sonst verlässt nur die Abfrage der Außenluft (Koordinaten des Orts) das Heimnetz.

## Marken- und Haftungshinweis

AirPurifier Control ist ein **inoffizielles Community-Plugin und steht in keiner Verbindung zu Dyson**. „Dyson“ sowie die Modellbezeichnungen sind Marken bzw. Produktbezeichnungen der jeweiligen Inhaber und werden hier nur beschreibend verwendet, um die Kompatibilität zu nennen. Es werden keine Herstellerbilder oder -logos mitgeliefert; das Icon ist eigens gezeichnet.

Die Nutzung erfolgt auf eigene Gefahr. Das Projekt ist nicht mit dem Hersteller verbunden und wird von diesem nicht unterstützt. Änderungen an der Firmware oder Cloud des Herstellers können die Funktion beeinträchtigen.

## Lizenz

GPLv3 – siehe [LICENSE](LICENSE).

---

## English quickstart

**Unofficial open-source community plugin for local control of Dyson air purifiers (not affiliated with Dyson).**

1. Requirements: Dreambox with DreamOS OE 2.5, purifier on the same LAN.
2. Copy the `.deb` to the box and install as root: `dpkg -i enigma2-plugin-extensions-airpurifiercontrol_1.0.9_all.deb`
3. Restart the GUI (Enigma2). Open **AirPurifier Control** from the plugin browser (Erweiterungen).
4. Setup: on first open the fullscreen setup wizard starts automatically (network discovery, QR code for the MyDyson login at `http://<dreambox-ip>:8099/setup`, optional room and place). Afterwards settings are under **MENU → Erweitert**. Manual setup is also possible in the web UI at `http://<dreambox-ip>:8099`. Enter IP address, serial number, model, local MQTT password, room and place/postal code.
   Older models: the local MQTT password is printed on the device sticker. Newer models (e.g. BP04, TP07, TP09): use the one-time MyDyson assistant in the web UI (email → one-time code + account password). Only the local MQTT password is stored; the cloud session is discarded immediately.
5. Remote: Up/Down select row (fan, angle, background), Left/Right change value, OK confirm, Green power, Yellow auto/night, Blue automation, MENU advanced, Red/Exit close.

Outdoor air quality data by [Open-Meteo.com](https://open-meteo.com/). License: GPLv3.

## Änderungen

### 1.0.9
- Neues Icon für AirPurifier Control im Plugin Browser (Erweiterungen). Das Plugin erscheint weiterhin nur dort.

### 1.0.8
- Neue tägliche Ruhezeit: Der Hintergrunddienst schaltet den Luftreiniger zu einer festen Uhrzeit komplett aus und sperrt die Automatik bis zum Ende, auch über Mitternacht. Am Ende wird nicht zwangsweise eingeschaltet.
- Einstellbar in der Web-App (Automatik) und im Plugin (MENU > Erweitert > Einstellungen). Standardmäßig aus, vorbereitet mit 23:00 bis 07:00 Uhr. Bestehende Einstellungen bleiben erhalten.

### 1.0.7
- Alle Bildschirmtastaturen in AirPurifier Control (Einstellungen, Ortssuche und Einrichtungs-Assistent) zeigen keine Laenderfahne mehr. Das Eingabefeld nutzt die frei gewordene Breite. Die Tastenbelegung folgt weiterhin der Systemsprache, Gelb wechselt weiterhin die Sprache. Die systemweite Tastatur von Enigma2 bleibt unveraendert.
- Das Plugin erscheint nur noch unter Erweiterungen (PluginBrowser) und nicht mehr im Erweiterungsmenue.

### 1.0.6
- In MENU > Erweitert > Einstellungen oeffnet OK auf Seriennummer, Produkttyp, Passwort und Raumname die grosse Bildschirmtastatur (VirtualKeyBoard). Das kleine SMS-Hilfefenster erscheint dort nicht mehr.
- "Ort (Aussenluft)" oeffnet bei OK dieselbe Ortssuche wie im Assistenten: Vorschlag, Tastatur und Trefferliste. Gespeichert wird erst mit Gruen bzw. Speichern.
- Die IP-Adresse bleibt die direkte Zahleneingabe.

### 1.0.5
- Die Seite /setup kennzeichnet das Code-Feld als Einmal-Code (autocomplete="one-time-code", Zifferneingabe). Leerzeichen im Code werden entfernt. Steht dort eine E-Mail-Adresse oder kein Zahlencode, erscheint: "Bitte den Zahlencode aus der Dyson-E-Mail eingeben (nicht die E-Mail-Adresse)".
- Bei einer Sperre durch Dyson erklaert die Meldung, dass ca. 10-15 Minuten gewartet werden soll und ein bereits erhaltener Code weiter gilt. Nach einer erfolgreichen Code-Anforderung ist der Button 60 Sekunden gesperrt.
- Die mDNS-Suche sendet nicht mehr vom Port 5353, den avahi-daemon belegt. Sie nutzt einen eigenen Quellport, das QU-Bit und mehrere Abfragen. Findet nur der Portscan einen Host, folgt eine gezielte Unicast-mDNS-Anfrage an diese IP, um Modell und Seriennummer zu holen.
- Im Assistenten fuehrte "Zurueck" nach der Raum-Eingabe scheinbar nicht weg: Die QR-Seite sprang bei bereits gespeichertem Passwort sofort wieder auf Raum und Ort. Nach einem bewussten Zurueck bleibt die vorherige Seite stehen.
- Ort fuer die Aussenluft: Vorschlag per IP-Geolocation und Suche ueber Open-Meteo, auf /setup und im TV-Assistenten. Ein Vorschlag wird erst nach Bestaetigung gespeichert. Manuelle PLZ oder Koordinaten bleiben unter Erweitert.

### 1.0.4
- Behoben: Die MQTT-Verbindung zum Luftreiniger wurde mit „CONNACK abgelehnt, Code 2“ abgewiesen, weil die Client-ID „airpurifier-control-<PID>“ länger als 23 Zeichen war. Die Client-ID ist jetzt kurz („apc-<PID>“).
- Die Setup-Seite und der TV-Assistent zeigen „Fertig“ erst, wenn die Verbindung zum Luftreiniger wirklich steht (bis zu ca. 15 Sekunden Wartezeit). Sonst erscheint eine deutsche Meldung mit der Ursache.
- Die Netzwerksuche versucht mDNS zweimal, bevor sie auf den Portscan ausweicht.

### 1.0.3
- Behoben: Die Seite /setup (QR-Code-Einrichtung) blieb bei „wird geladen“ stehen und der Button „Einmal-Code anfordern“ sendete nichts, weil ein Zeilenumbruch im Seiten-Script falsch kodiert war und das Script dadurch nicht lief.
- Die Seite /setup zeigt jetzt bei jedem Fehler eine klare deutsche Meldung und bricht nach spätestens 20 Sekunden mit einer Zeitüberschreitungs-Meldung ab.
- Jeder Schritt des MyDyson-Abrufs wird ohne E-Mail, Passwort oder Code im Journal protokolliert.

### 1.0.2
- Neuer Ersteinrichtungs-Assistent als Vollbild im MetrixStyleHD-Look. Er startet automatisch, solange kein Gerät eingerichtet ist.
- Netzwerksuche im Dienst: mDNS/DNS-SD (`_dyson_mqtt._tcp.local`, eigene Abfrage über UDP 5353), ersatzweise Scan auf Port 1883 im eigenen /24-Netz. Seriennummer, Produkttyp und Modell werden aus dem mDNS-Namen abgeleitet; bei mehreren Geräten gibt es eine Auswahl.
- MyDyson-Anmeldung per QR-Code auf dem Fernseher (`http://<dreambox-ip>:8099/setup`). Der QR-Code wird im Dienst als PNG erzeugt (eigener Encoder, nur Standardbibliothek). Die Seite `/setup` führt durch E-Mail, Code und Passwort; der Assistent prüft den Status und geht danach weiter.
- Optionaler Schritt für Raumname und Ort/PLZ mit „Überspringen“, danach direkt die Steuerung.
- „Manuell eingeben“ als Ausweg, wenn nichts gefunden wird.
- Nach der Einrichtung öffnet das Plugin direkt die Steuerung. Die bisherigen Einstellungen liegen unter MENU → „Erweitert“ (Einstellungen, Einrichtung neu starten).
- Modellauswahl startet mit „Bitte wählen“ und zeigt Verkaufsnamen.
- Neue API: `GET/POST /api/discover`, `GET /api/setup/status`, `GET /api/setup/qr.png`, Seite `/setup`.

### 1.0.1
- IP-Adresse im Einstellungs-Screen (MENU) als IP-Feld mit reiner Zifferneingabe (wie in den DreamOS-Netzwerk-Einstellungen): Zifferntasten direkt, Punkte automatisch, Links/Rechts wechselt zwischen den Blöcken, keine Zifferntastatur-Hilfe.
- Doppelte Überschrift im Einstellungs-Screen entfernt.
- Hilfetext im Einstellungs-Screen direkt unter die Eingabezeilen verschoben, damit die Zifferntastatur-Hilfe ihn nicht verdeckt.

### 1.0.0
- Erste Veröffentlichung.
