# AirPurifier Control

**Inoffizielles Open-Source-Community-Plugin zur lokalen Steuerung von Dyson-Luftreinigern. Keine Verbindung zu Dyson, kein Produkt von Dyson.**

AirPurifier Control steuert einen Dyson-Luftreiniger direkt im Heimnetz – ohne Cloud. Es gibt zwei Bedienoberflächen:

- ein **Plugin auf dem Fernseher** (Enigma2), bedient mit der Fernbedienung der Dreambox,
- eine **Web-App** (Browser-Steuerung von AirPurifier Control) für Handy, Tablet und PC, erreichbar im Browser unter `http://<IP-der-Dreambox>:8099`. Die Web-App ist im Plugin enthalten und nicht die MyDyson-App von Dyson. Die Steuerung öffnet sich direkt im Browser deines Handys – auch in Chrome unter Android. Du musst dafür nichts installieren.

Zusätzlich kann eine **Automatik** den Luftreiniger anhand der Luftwerte selbst ein- und ausschalten, und eine **Ruhezeit** schaltet ihn nachts zu festen Uhrzeiten aus.

Version dieser Anleitung: 1.0.11

---

## Inhalt

1. Voraussetzungen
2. Kompatibilität
3. Das Paket herunterladen
4. Die IP-Adresse der Dreambox herausfinden
5. Das Paket auf die Dreambox bringen (FTP oder USB-Stick)
6. Installation ohne SSH über die Softwareverwaltung (empfohlen für Einsteiger)
7. Mit Gemini (GP4): Installation und Plugin im Blue Panel eintragen
8. Installation per SSH oder Telnet (Alternative)
9. Enigma2 neu starten
10. Das Plugin öffnen
11. Einrichtung Schritt für Schritt (Fernseher und Handy)
12. Automatik, Grenzwerte und Ruhezeit
13. Bedienung mit der Fernbedienung
14. Web-App auf den Handy-Homescreen legen
15. Update
16. Deinstallation
17. Häufige Fragen und Fehlerbehebung
18. Datenquellen, Marken, Lizenz
19. Änderungen

---

## 1. Voraussetzungen

Bitte vor der Installation prüfen:

- **Eine Dreambox mit DreamOS OE 2.5.** Das ist das Betriebssystem der Dreambox. Details siehe „Kompatibilität“.
- **Ein Dyson-Luftreiniger mit WLAN.**
  - **Getestet:** Dyson Purifier Big+Quiet BP04.
  - **Sollte laufen (ungetestet, Rückmeldungen willkommen):** TP07, TP09, HP07, HP09, PH01, PH03, PH04, BP03.
  - **Manuell:** TP04, HP04, DP04. Bei diesen steht das lokale Gerätepasswort meist auf einem Aufkleber am Gerät.
  - **Nicht unterstützt:** alte Link-Modelle (TP02, HP02, DP01 …), andere Marken.
- **Ein MyDyson-Konto**, in dem der Luftreiniger bereits eingetragen ist. Das ist das Konto der MyDyson-App auf dem Handy.
- **Luftreiniger, Dreambox und Handy im selben Heimnetz** (gleicher Router, gleiches WLAN). Ein Gast-WLAN funktioniert in der Regel nicht.
- **Der Luftreiniger ist eingeschaltet** (er darf im Standby sein, muss aber mit dem WLAN verbunden sein) und wurde vorher mit der MyDyson-App im WLAN eingerichtet.
- **Zugang zum E-Mail-Postfach** des MyDyson-Kontos, weil Dyson den Einmal-Code per E-Mail schickt.
- Für die Übertragung des Pakets: ein Computer mit FTP-Programm (zum Beispiel FileZilla) oder ein iPad/Handy mit FTP-Programm (zum Beispiel FTPManager) – oder ein USB-Stick.

Nicht benötigt: Programmierkenntnisse. Die Einrichtung führt Schritt für Schritt durch einen Assistenten.

---

## 2. Kompatibilität

| System | Unterstützt? |
| --- | --- |
| Dreambox mit **DreamOS OE 2.5** (zum Beispiel DM520, DM820, DM7080, DM900, DM920), Original-Dream-Image | Ja |
| Original-Dream-Image **mit Gemini Project 4 (GP4 / GP4.2)** | Ja |
| DreamOS **OE 2.6** (Dreambox One / Two) | **Nein** |
| Images mit **Python 3** | **Nein** |

- Technisch setzt das Plugin voraus: DreamOS OE 2.5, Python 2.7, Enigma2 4.3.x, Paketverwaltung dpkg/apt und systemd.
- Getestet wurde auf einer **DM920** mit DreamOS OE 2.5 und dem Skin MetrixStyleHD.
- Das Plugin ist im Stil von MetrixStyleHD gestaltet, läuft aber auch mit dem Standard-Skin und anderen Skins. Fehlt eine Schrift des MetrixStyleHD-Skins, wird automatisch die Standardschrift verwendet.
- Das Plugin erscheint unter **Erweiterungen** (Plugin Browser). Es verändert keine Menüs der Dreambox.

---

## 3. Das Paket herunterladen

1. Die Release-Seite des Projekts öffnen (GitHub, Bereich „Releases“).
2. Die Datei **`enigma2-plugin-extensions-airpurifiercontrol_1.0.11_all.deb`** herunterladen.
3. Die Datei nicht entpacken und nicht umbenennen. Die Dreambox braucht genau diese `.deb`-Datei.

[Screenshot: Download-Seite – `screenshot-01-download.png`]

---

## 4. Die IP-Adresse der Dreambox herausfinden

Die IP-Adresse ist die „Hausnummer“ der Dreambox im Heimnetz, zum Beispiel `<IP-der-Dreambox>`. Sie wird für FTP, SSH und die Web-App gebraucht.

Möglichkeiten:

- **An der Dreambox:** MENU → Einstellungen → System → Netzwerk → Geräteeinstellungen (je nach Image heißt der Punkt etwas anders). Dort steht „IP-Adresse“.
- **Im Router:** In der Geräteliste des Routers nach „dm900“, „dm920“ oder „dreambox“ suchen.
- Tipp: Im Router eine feste IP-Adresse (DHCP-Reservierung) für die Dreambox einrichten. Dann ändert sich die Adresse nicht.

[Screenshot: Netzwerkinformationen der Dreambox – `screenshot-02-ip-adresse.png`]

---

## 5. Das Paket auf die Dreambox bringen (FTP oder USB-Stick)

Das Ziel ist immer der Ordner **`/tmp`** auf der Dreambox.

### Variante A: FTP mit FileZilla (Windows, Mac, Linux)

1. FileZilla starten.
2. Oben in der Leiste eintragen:
   - **Server:** die IP-Adresse der Dreambox
   - **Benutzername:** `root`
   - **Passwort:** das Root-Passwort der Dreambox (falls nie geändert, im Handbuch des Images nachsehen)
   - **Port:** `21`
3. Auf „Verbinden“ klicken.
4. Rechts (Server) in den Ordner `/tmp` wechseln.
5. Links (lokaler Computer) die heruntergeladene `.deb`-Datei suchen.
6. Die Datei per Doppelklick oder Ziehen nach rechts in `/tmp` kopieren.
7. Warten, bis unten „Übertragung abgeschlossen“ steht.

[Screenshot: FileZilla mit Datei in /tmp – `screenshot-03-ftp-filezilla.png`]

### Variante B: FTP mit FTPManager (iPad/iPhone)

1. In FTPManager eine neue Verbindung anlegen: Host = IP-Adresse der Dreambox, Benutzer `root`, Passwort, Port 21, Protokoll FTP.
2. Verbinden und den Ordner `/tmp` öffnen.
3. Die `.deb`-Datei aus der Dateien-App hochladen.

### Variante C: USB-Stick

1. Die `.deb`-Datei auf einen USB-Stick kopieren (FAT32 formatiert).
2. Den Stick in die Dreambox stecken.
3. Mit einem Dateimanager auf der Dreambox (zum Beispiel dem Datei-Browser des Images) die Datei vom Stick nach `/tmp` kopieren.

   Ohne Dateimanager geht es per SSH/Telnet (siehe Abschnitt 8):
   ```sh
   cp /media/usb/enigma2-plugin-extensions-airpurifiercontrol_1.0.11_all.deb /tmp/
   ```
   Der Pfad des USB-Sticks kann je nach Image anders heißen (zum Beispiel `/media/sda1`).

---

## 6. Installation ohne SSH über die Softwareverwaltung (empfohlen für Einsteiger)

Voraussetzung: Die `.deb`-Datei direkt nach `/tmp` oder direkt nach `/media/hdd` kopieren (Abschnitt 5). Für die Installation über dieses Menü muss das Plugin **MediaScanner** installiert sein.

Dieser Weg wurde auf der DM920 mit Version 1.0.11 geprüft: **MENU → Einstellungen → Softwareverwaltung → Lokale Erweiterungen installieren**.

1. Auf der Fernbedienung **MENU** drücken.
2. **Einstellungen → Softwareverwaltung → Lokale Erweiterungen installieren** öffnen.
3. Bei „Bitte Medium zum Scannen auswählen“ den Speicherort wählen:
   - **Internal Flash**, wenn die Datei in `/tmp` liegt,
   - **Hard disk**, wenn die Datei in `/media/hdd` liegt.
4. **Erweiterungen installieren.** mit OK bestätigen.
5. Prüfen, dass nur `enigma2-plugin-extensions-airpurifiercontrol_1.0.11_all.deb` markiert ist. Alle gefundenen Pakete sind automatisch markiert. Mit OK lässt sich die Markierung ändern.
6. Die **grüne Taste** (**Installiere**) drücken.
7. Warten, bis **„Beendet – 1 Pakete mit 0 Fehlern installiert, aktualisiert oder entfernt“** erscheint, und die Meldung mit **OK** schließen.

Die Dreambox hat das Paket sowohl in `/tmp` als auch in `/media/hdd` gefunden. Die eigentliche Testinstallation erfolgte aus `/tmp`.

[Screenshot: Softwareverwaltung – Lokale Erweiterungen – `screenshot-04-softwareverwaltung.png`]

**Hinweis:** Auf Images ohne MediaScanner meldet das Menü „Lokale Erweiterungen“: **„MediaScanner ist nicht installiert“**. In diesem Fall gibt es zwei Möglichkeiten:

1. MediaScanner über die Softwareverwaltung bzw. den Software-Feed der Dreambox installieren. Alternativ per SSH oder Telnet aus dem offiziellen Dream-Feed:
   
   ```sh
   PATH=/sbin:/usr/sbin:$PATH apt-get install enigma2-plugin-extensions-mediascanner
   ```

   Danach die Schritte oben wiederholen. Im Test funktionierte das Menü direkt nach der Installation von MediaScanner, ohne Enigma2 neu zu starten.
2. Oder AirPurifier Control direkt per SSH oder Telnet installieren (siehe Abschnitt 8):

```sh
PATH=/sbin:/usr/sbin:$PATH dpkg -i /tmp/enigma2-plugin-extensions-airpurifiercontrol_1.0.11_all.deb
```

Danach weiter mit Abschnitt 9 (Enigma2 neu starten).

---

## 7. Mit Gemini (GP4): Installation und Plugin im Blue Panel eintragen

Beim Gemini Project 4 (GP4.2) mit Blue Panel und Addon-Manager funktioniert die Installation ebenfalls ohne SSH:

1. Die `.deb`-Datei per FTP nach `/tmp` kopieren (Abschnitt 5).
2. Über den **Addon-Manager** installieren **oder** über **MENU → Einstellungen → Softwareverwaltung → Lokale Erweiterungen installieren**.
3. Dort den Speicherort wählen (Interner Flash), die Datei markieren und mit der **grünen Taste** installieren.
4. Enigma2 neu starten (Abschnitt 9).

**Wichtig beim GP4 Blue Panel:** Das Blue Panel zeigt nur Plugins an, die dort eingetragen sind. Nach der Installation das Plugin manuell hinzufügen:

1. Das **Blue Panel** mit der blauen Taste öffnen.
2. **MENU** drücken.
3. **„Plugin hinzufügen“** wählen.
4. **AirPurifier Control** aus der Liste auswählen und bestätigen.

Danach lässt sich AirPurifier Control auch aus dem Blue Panel starten. Unabhängig davon ist es immer unter **Erweiterungen** (Plugin Browser) zu finden.

Quellen: [GP4 Erweiterungen](https://wiki.ihad.tv/index.php/GP4_Erweiterungen), [GP4 Installation (en)](https://wiki.ihad.tv/index.php/GP4_Installation_(en))

[Screenshot: GP4 Blue Panel – Plugin hinzufügen – `screenshot-05-gp4-bluepanel.png`]

---

## 8. Installation per SSH oder Telnet (Alternative)

1. Ein Terminal-Programm öffnen, zum Beispiel **PuTTY** (Windows), **Terminal** (Mac) oder eine SSH-App auf dem Handy.
2. Mit der Dreambox verbinden: SSH auf Port 22 (oder Telnet auf Port 23).
3. Anmelden als Benutzer `root` mit dem Root-Passwort.
4. Diesen Befehl eingeben und mit Enter bestätigen:

```sh
PATH=/sbin:/usr/sbin:$PATH dpkg -i /tmp/enigma2-plugin-extensions-airpurifiercontrol_1.0.11_all.deb
```

Warum `PATH=/sbin:/usr/sbin:$PATH` davor steht: In manchen SSH-Sitzungen fehlen die Systemordner `/sbin` und `/usr/sbin` im Suchpfad. Dann bricht das einfache `dpkg -i` mit der Meldung `expected program not found in PATH or not executable` (ldconfig) ab, bevor überhaupt etwas installiert wird. Mit dem Vorsatz klappt es immer. Das Installationsskript selbst setzt diesen Suchpfad zusätzlich.

5. Am Ende muss sinngemäß „AirPurifier Control installiert.“ erscheinen.

[Screenshot: Installation per SSH – `screenshot-06-ssh-installation.png`]

Das Installationsskript startet den Hintergrunddienst `airpurifier-control.service` automatisch.

---

## 9. Enigma2 neu starten

Das Plugin erscheint erst nach einem Neustart der Oberfläche (Enigma2). Die Dreambox muss dafür nicht komplett neu booten.

1. MENU → **Standby / Neustart** (je nach Image „Ausschalten“).
2. **Neustart der Oberfläche** wählen (auch „GUI neu starten“).
3. Bestätigen und warten, bis das Fernsehbild wieder da ist.

Vorher prüfen, dass gerade keine Aufnahme läuft.

---

## 10. Das Plugin öffnen

1. Die Taste für **Erweiterungen** drücken (Plugin Browser). Je nach Image: MENU → Erweiterungen, oder eine eigene Taste.
2. **AirPurifier Control** auswählen und OK drücken.

Beim ersten Start öffnet sich automatisch der **Einrichtungs-Assistent**.

[Screenshot: Plugin Browser mit AirPurifier Control – `screenshot-07-pluginbrowser.png`]

---

## 11. Einrichtung Schritt für Schritt (Fernseher und Handy)

Das Handy bereitlegen und das E-Mail-Postfach des MyDyson-Kontos erreichbar haben.

### Schritt 1 von 4: Willkommen

- **OK** oder **Grün** startet die Einrichtung.
- Blau öffnet die manuelle Eingabe (nur für Fortgeschrittene).

[Screenshot: Willkommen – `screenshot-08-assistent-willkommen.png`]

### Schritt 2 von 4: Luftreiniger suchen

- Die Dreambox sucht den Luftreiniger im Netzwerk. Das dauert einige Sekunden.
- Wird ein Gerät gefunden, zeigt der Fernseher es an. Mit **OK** oder **Grün** übernehmen.
- Bei mehreren Geräten mit Hoch/Runter auswählen.
- Wird nichts gefunden, siehe „Fehlerbehebung: Luftreiniger wird nicht gefunden“.

[Screenshot: Gerät gefunden – `screenshot-09-assistent-gefunden.png`]

### Schritt 3 von 4: MyDyson-Anmeldung mit dem Handy

Auf dem Fernseher erscheint ein QR-Code und darunter die Adresse der Einrichtungsseite.

1. Den **QR-Code mit der Kamera des Handys** scannen und den angezeigten Link öffnen.
   Alternativ im Browser des Handys die Adresse eintippen: `http://<IP-der-Dreambox>:8099/setup`
2. Auf der Seite die **E-Mail-Adresse des MyDyson-Kontos** eingeben und **„Einmal-Code anfordern“** antippen.
3. Im E-Mail-Postfach nachsehen. Dyson schickt einen **Zahlencode**. Bitte immer den **neuesten** Code verwenden.
4. Auf der Seite den **Code** und das **Passwort des MyDyson-Kontos** eingeben (das Passwort, mit dem man sich in der MyDyson-App anmeldet). Dann **„Anmeldung abschließen“** antippen.
5. Die Seite meldet „Fertig“, sobald die Dreambox mit dem Luftreiniger verbunden ist.

Gut zu wissen:

- Wird die Seite neu geladen oder auf einem anderen Gerät geöffnet, zeigt sie die Code-Eingabe wieder an, solange die Anmeldung gültig ist (etwa 15 Minuten). Ein bereits erhaltener Code kann weiter verwendet werden.
- Nicht mehrfach hintereinander einen neuen Code anfordern. Dyson sperrt neue Codes dann für etwa 15 Minuten.
- Die Dreambox speichert nur das lokale Gerätepasswort. E-Mail, Kontopasswort und Code werden nicht gespeichert.
- Der Fernseher springt automatisch weiter, sobald die Anmeldung geklappt hat.

[Screenshot: QR-Code am Fernseher – `screenshot-10-assistent-qr.png`]
[Screenshot: Einrichtungsseite am Handy – `screenshot-11-web-setup.png`]

### Schritt 4 von 4: Raum und Ort (optional)

- **Raumname**: OK drücken und den Namen eingeben (zum Beispiel „Wohnzimmer“).
- **Ort**: OK drücken, den Ort suchen oder den Vorschlag wählen. Der Ort wird nur für die Anzeige der Außenluft gebraucht.
- Wurde der Ort schon auf der Handy-Seite gewählt, steht er hier bereits.
- Mit **Grün** speichern oder mit **Gelb** überspringen.

### Fertig

- Der Fernseher zeigt „Fertig – Einrichtung abgeschlossen“.
- **Hinweis zur Automatik:** Nach einer Neuinstallation ist die **Automatik ausgeschaltet**. Du schaltest den Luftreiniger selbst ein und aus. Die Automatik schaltest du am Fernseher mit der **blauen Taste** („Automatik Ein/Aus“) ein. Am Handy öffnest du die Browser-Steuerung → **Automatik**, aktivierst den Schalter **„24/7-Schwellenwert-Automatik“** und tippst unten auf **„Speichern“**. Bei einem Update bleibt deine bisherige Einstellung erhalten.
- **OK** öffnet die Steuerung.

[Screenshot: Fertig mit Automatik-Hinweis – `screenshot-12-assistent-fertig.png`]

---

## 12. Automatik, Grenzwerte und Ruhezeit

### Automatik

Nach einer Neuinstallation ist die Automatik **ausgeschaltet**. Bei einem Update bleibt die vorhandene Einstellung unverändert.

Die Automatik prüft laufend die Luftwerte im Raum:

- Wird die Luft schlecht (ein Wert über seiner **Einschalt-Schwelle**), schaltet sie den Luftreiniger ein.
- Ist die Luft wieder gut (alle Werte unter ihren **Ausschalt-Schwellen** für eine gewisse Zeit), schaltet sie ihn aus.

Standard-Grenzwerte nach einer Neuinstallation:

| Wert | Einschalten ab | Ausschalten unter |
| --- | --- | --- |
| VOC | 40 | 25 |
| PM2.5 | 25 µg/m³ | 12 µg/m³ |
| CO2 | 1200 ppm | 900 ppm |

- Einschalten nach 2 Minuten über der Schwelle, Ausschalten nach 15 Minuten unter den Schwellen.
- Nach einer manuellen Bedienung pausiert die Automatik eine Weile (Standard 30 Minuten).

**Ein- und ausschalten:**

- Fernbedienung im Plugin: **blaue Taste**.
- Web-App: Bereich **Automatik**, Schalter „24/7-Schwellenwert-Automatik“.

**Grenzwerte ändern:** Web-App → **Automatik**. Dort lassen sich alle Schwellen und Zeiten einstellen und mit „Speichern“ übernehmen. Die Ausschalt-Schwelle muss kleiner sein als die Einschalt-Schwelle.

### Ruhezeit

Die Ruhezeit schaltet den Luftreiniger täglich zu einer festen Uhrzeit komplett aus, zum Beispiel nachts. Bis zum Ende der Ruhezeit schaltet die Automatik ihn nicht wieder ein. Manuelles Einschalten bleibt möglich.

- Standard: ausgeschaltet, vorbereitet für 23:00 bis 07:00 Uhr.
- Einstellen in der Web-App unter **Automatik → Ruhezeit** oder im Plugin unter **MENU → Erweitert → Einstellungen**.

### TV-Hinweis „Lüften“

Bei dauerhaft hohem CO2 kann das Plugin einen Hinweis auf dem Fernseher einblenden. Einstellbar in der Web-App unter Automatik.

---

## 13. Bedienung mit der Fernbedienung

| Taste | Funktion |
| --- | --- |
| Hoch / Runter | Zeile wählen (Lüfterstufe, Winkel, Hintergrund) |
| Links / Rechts | Wert der gewählten Zeile ändern |
| OK | Wert übernehmen bzw. Hintergrund umschalten |
| Grün | Ein / Aus |
| Gelb | AUTO / Nachtmodus |
| Blau | Automatik Ein / Aus |
| MENU | Erweitert: Einstellungen oder Einrichtung neu starten |
| Rot / Exit | Plugin schließen |

Hintergrund: Schwarz (blickdicht) oder Transparent, wird gespeichert.

---

## 14. Web-App auf den Handy-Homescreen legen

Die Steuerung öffnet sich direkt im Browser deines Handys – auch in Chrome unter Android. Du musst dafür nichts installieren. Das Symbol auf dem Homescreen ist nur eine freiwillige Verknüpfung.

1. Im Browser des Handys `http://<IP-der-Dreambox>:8099` öffnen.
2. **iPhone/iPad (Safari):** Teilen-Symbol → **„Zum Home-Bildschirm“**.
3. **Android (Chrome):** Menü (drei Punkte) → **„Zum Startbildschirm hinzufügen“** bzw. **„App installieren“**.

Danach startet die Web-App wie eine normale App. Das funktioniert nur im Heimnetz.

[Screenshot: Web-App auf dem Handy – `screenshot-13-webapp.png`]

---

## 15. Update

1. Die neue `.deb`-Datei herunterladen und nach `/tmp` kopieren.
2. Genau wie bei der ersten Installation installieren (Softwareverwaltung oder SSH-Befehl aus Abschnitt 8).
3. Enigma2 neu starten.

Die Einstellungen in `/etc/airpurifier-control/` bleiben beim Update erhalten. Die Einrichtung muss nicht wiederholt werden.

---

## 16. Deinstallation

**Über die Softwareverwaltung:** MENU → Einstellungen → Softwareverwaltung → Paketverwaltung → installierte Pakete → `enigma2-plugin-extensions-airpurifiercontrol` → entfernen.

**Per SSH/Telnet:**

```sh
PATH=/sbin:/usr/sbin:$PATH dpkg -r enigma2-plugin-extensions-airpurifiercontrol
```

Das behält die Einstellungen. Sollen auch die Einstellungen gelöscht werden:

```sh
PATH=/sbin:/usr/sbin:$PATH dpkg -P enigma2-plugin-extensions-airpurifiercontrol
```

Danach Enigma2 neu starten.

---

## 17. Häufige Fragen und Fehlerbehebung

**Die Installation meldet „expected program not found in PATH or not executable“ (ldconfig).**
Den Befehl mit dem Vorsatz verwenden: `PATH=/sbin:/usr/sbin:$PATH dpkg -i /tmp/enigma2-plugin-extensions-airpurifiercontrol_1.0.11_all.deb`

**Das Plugin erscheint nicht unter Erweiterungen.**
Enigma2 neu starten (Abschnitt 9). Prüfen, ob die Installation ohne Fehlermeldung abgeschlossen wurde.

**„Dyson hat weitere Code-Anfragen vorübergehend gesperrt“.**
Es wurden zu viele Codes angefordert. Etwa 15 Minuten warten und keinen neuen Code anfordern. Ein bereits per E-Mail erhaltener Code kann weiter verwendet werden: Die Einrichtungsseite zeigt die Code-Eingabe weiterhin an.

**„Der Einmal-Code oder das Kontopasswort ist falsch“.**
- Den **neuesten** Code aus der Dyson-E-Mail verwenden. Ältere Codes gelten nicht mehr.
- Das **Passwort der MyDyson-App** eingeben, nicht das WLAN-Passwort.
- Nicht zu oft einen neuen Code anfordern, sonst sperrt Dyson neue Codes für etwa 15 Minuten.

**Die Code-Eingabe fehlt nach dem Neuladen der Seite.**
In Version 1.0.11 zeigt die Seite die Code-Eingabe nach dem Neuladen wieder an, solange die Anmeldung gültig ist (etwa 15 Minuten). Ist sie abgelaufen, einfach erneut einen Code anfordern.

**Keine E-Mail mit Code kommt an.**
Spam-Ordner prüfen, ein paar Minuten warten, die E-Mail-Adresse kontrollieren.

**Der Luftreiniger wird nicht gefunden.**
- Ist der Luftreiniger mit dem WLAN verbunden und eingeschaltet?
- Sind Dreambox und Luftreiniger im selben Netz (kein Gast-WLAN)?
- Erneut suchen (gelbe Taste) oder „Manuell eingeben“ und die IP-Adresse des Luftreinigers eintragen (steht im Router).

**Die Web-App oder die Einrichtungsseite öffnet sich nicht (Port 8099).**
- Richtige IP-Adresse der Dreambox verwenden: `http://<IP-der-Dreambox>:8099`
- Handy im selben WLAN wie die Dreambox?
- Per SSH prüfen, ob der Dienst läuft: `systemctl status airpurifier-control.service`. Neu starten mit `systemctl restart airpurifier-control.service`.

**„Gespeichert, aber nicht verbunden“.**
Prüfen, ob der Luftreiniger Strom hat und im WLAN ist. Die Dreambox versucht die Verbindung automatisch weiter.

**Der Luftreiniger schaltet sich von selbst ein.**
Das ist die Automatik. Sie ist nach einer Neuinstallation ausgeschaltet und arbeitet nur, wenn du sie eingeschaltet hast. Ausschalten mit der blauen Taste im Plugin oder in der Web-App unter Automatik.

**Die Außenluft wird nicht angezeigt.**
Es ist noch kein Ort gespeichert. Ort im Plugin unter MENU → Erweitert → Einstellungen oder auf der Einrichtungsseite wählen.

**Sicherheit:** Web-App und Einrichtungsseite haben kein eigenes Passwort und sind für das Heimnetz gedacht. Port 8099 nicht ins Internet freigeben.

---

## 18. Datenquellen, Marken, Lizenz

- Außenluft und Ortssuche: Outdoor air quality data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0).
- Postleitzahlen, die Open-Meteo nicht findet: © OpenStreetMap-Mitwirkende, [ODbL](https://www.openstreetmap.org/copyright).
- Im Betrieb läuft alles lokal. Nur die Außenluft-Abfrage (Koordinaten des Orts) und – einmalig auf Wunsch – die MyDyson-Anmeldung verlassen das Heimnetz.

**Marken- und Haftungshinweis:** AirPurifier Control ist ein inoffizielles Community-Plugin und steht in keiner Verbindung zu Dyson. „Dyson“ und die Modellnamen sind Marken der jeweiligen Inhaber und werden nur zur Beschreibung der Kompatibilität genannt. Nutzung auf eigene Gefahr.

**Lizenz:** GPLv3 – siehe LICENSE.

---

## 19. Änderungen

### 1.0.11
- Neuinstallation: Die Automatik ist anfangs ausgeschaltet. Die Abschlussseiten am Fernseher und am Handy erklären, wie man sie einschaltet und was die Grenzwerte bedeuten. Bei einem Update bleiben vorhandene Einstellungen unverändert.
- Klarere Unterscheidung zwischen der Browser-Steuerung von AirPurifier Control und der MyDyson-App.
- Fernseher: Lange Ortsangaben werden vollständig umbrochen bzw. auf dem Hauptbildschirm lesbar gekürzt.
- Anleitung: getestete und ungetestete Gerätemodelle getrennt aufgeführt, Installation über die Softwareverwaltung mit MediaScanner geprüft und den Menüweg ergänzt.

### 1.0.10
- TV-Assistent Schritt 3: Der QR-Code steht jetzt unter der Überschrift. Überschrift, alle Schritte und die vollständige Adresse sind sichtbar.
- Web-Einrichtung: Eine laufende Anmeldung bleibt nach Neuladen oder auf einem anderen Gerät erhalten. Die Seite zeigt dann direkt Code- und Passwortfeld mit Hinweis zur Gültigkeit (etwa 15 Minuten) und dass ein bereits erhaltener Code weiter gilt. Die Meldung zur Code-Sperre erklärt das ebenfalls.
- Ort: Ein gewählter Ort wird sichtbar als „Gespeicherter Ort: …“ übernommen, Trefferliste und Vorschlag werden ausgeblendet. Nach dem Neuladen wird der gespeicherte Ort angezeigt. Der TV-Assistent übernimmt einen im Web gespeicherten Ort und Raum. Suchtreffer zeigen zusätzlich Landkreis und Postleitzahl bzw. Koordinaten, echte Duplikate werden zusammengefasst. Ein Ort lässt sich auch speichern, bevor ein Gerät ausgewählt ist.
- Nach Abschluss der Einrichtung weisen Web-Seite und TV-Assistent darauf hin, wenn die Automatik eingeschaltet ist, und bieten das Ausschalten bzw. den Weg zu den Grenzwerten an. Die Standard-Einstellung der Automatik wurde nicht geändert.
- Falscher Code oder falsches Passwort: verständliche Meldung mit Tipps.
- Texte der Web-Einrichtung mit echten Umlauten.
- Kompatibilität: Schrift-Fallback, wenn der Skin kein „RegularLight“ kennt. Der TV-Hinweis nutzt den eingestellten Port des Webinterfaces statt fest 2380. Die Installationsskripte setzen den Suchpfad selbst.
- Neue Anleitung für Einsteiger mit Abschnitten für Softwareverwaltung und Gemini GP4.

### 1.0.9
- Neues Icon für AirPurifier Control im Plugin Browser (Erweiterungen).

### 1.0.8
- Neue tägliche Ruhezeit.

### 1.0.7
- Bildschirmtastaturen ohne Länderfahne. Plugin nur noch unter Erweiterungen.

### 1.0.6
- Große Bildschirmtastatur in den Einstellungen, Ortssuche in den Einstellungen.

### 1.0.5
- Verbesserungen an Code-Eingabe, Code-Sperre, Netzwerksuche und Ortssuche.

### 1.0.4
- Fehlerbehebung MQTT-Client-ID, „Fertig“ erst bei bestehender Verbindung.

### 1.0.3
- Fehlerbehebung der Einrichtungsseite.

### 1.0.2
- Ersteinrichtungs-Assistent mit Netzwerksuche und QR-Code.

### 1.0.1
- IP-Eingabe in den Einstellungen verbessert.

### 1.0.0
- Erste Veröffentlichung.
