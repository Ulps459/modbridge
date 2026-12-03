# Änderungen

## 0.9.3

- MQTT-Server einstellbar: In der App unter **Konfiguration** lassen sich Adresse, Port,
  Benutzer und Passwort eines eigenen Brokers eintragen. Bleibt das Feld leer, nutzt
  modbridge wie bisher automatisch den Mosquitto-Broker von Home Assistant.
- Die App lässt sich jetzt auch ohne installierten Mosquitto-Broker installieren.

## 0.9.2

- Weboberfläche überarbeitet: sichtbarer Tastaturfokus, größere Bedienelemente auf
  Touch-Geräten, Gerätekarten nur so hoch wie ihr Inhalt, Zeilen-Hervorhebung in Tabellen,
  Dialoge scrollen auf kleinen Bildschirmen, Meldungen werden von Screenreadern vorgelesen.
- Installation über ein GitHub-Repository vorbereitet; Gefahrenhinweise in der Dokumentation.

## 0.9.1

- Übersicht: Die Knöpfe in der Gerätekarte sind kleiner und stehen nebeneinander, statt
  jeder in einer eigenen Zeile.

## 0.9.0

- Schreiben lässt sich jetzt in der Übersicht am Gerät freigeben („Schreiben freigeben …“) –
  erst nach einer Warnung, die bestätigt werden muss. „Schreiben sperren“ macht das Gerät
  sofort wieder nur lesend. `devices.yaml` von Hand zu ändern ist dafür nicht mehr nötig.

## 0.8.9

- Profil `smartfox` ist jetzt vollständig (Smartfox Pro 2, Herstellerliste v22e, am Gerät
  geprüft): 111 Punkte, Schreiben mit Funktionscode 16. Schreibbar sind „Control via Modbus"
  und die beiden Analogausgänge; alle anderen Register sind nur lesbar.
- Übersicht: Lange Profil- und Gerätenamen werden in der Gerätekarte umbrochen und ragen
  nicht mehr über den Rand.

## 0.8.8

- Schreiben: Bestätigt ein Gerät einen Schreibbefehl nicht (keine oder unlesbare Antwort,
  z. B. Smartfox), liest modbridge den Wert zurück. Stimmt er, gilt das Schreiben als
  erfolgreich; stimmt er nicht, wird es wie bisher als Fehler gemeldet.

## 0.8.7

- Neue Profil-Einstellung `write_function: fc16`: einzelne Register werden mit Funktionscode 16
  statt 6 geschrieben (nötig z. B. beim Smartfox). Der Import setzt sie selbst, wenn die
  Herstellerliste zum Schreiben nur `0x10` nennt.

## 0.8.6

- Import über ein bestehendes Profil: Geräte, die das Profil schon verwenden, übernehmen es
  sofort (bisher erst nach einem Neustart). Die Seite bietet dann kein zweites
  „Gerät eintragen“ mehr an.

## 0.8.5

- Bekommt gleich das erste Register eines Geräts keine Antwort, blieb das ganze Gerät hängen.
  Jetzt werden zuerst die übrigen Register versucht; antwortet das Gerät dort, wird das
  stumme Register ausgelassen.

## 0.8.4

- Geräte, die auf zusammengefasste Abfragen gar nicht antworten (z. B. Smartfox): modbridge
  liest die Punkte nach zwei Fehlversuchen einzeln. Bekommt ein einzelner Punkt dreimal
  keine Antwort, während das Gerät sonst antwortet, wird er bis zum Neustart ausgelassen
  (Meldung im Protokoll).

## 0.8.3

- Register-Explorer: liest auch dann, wenn die Verbindung des eingetragenen Geräts gerade unterbrochen ist (bisher „Nicht verbunden“).

## 0.8.2

- Import: Spalte mit Funktionscodes (z. B. `0x03 0x10`) wird als Registertyp erkannt.
- Import: Datentyp `uint8` wird als `uint16` übernommen (ein Register), mit Hinweis.
- Import: Spalte „Start“ wird automatisch als Adresse vorgeschlagen; klare Meldung bei Feldern wie `uint8[6]`.

## 0.8.1

- Geräte, deren Profil noch keine Register mit Adresse enthält (z. B. `smartfox`), zeigen
  jetzt „keine Register“ mit Hinweis statt dauerhaft „verbindet …“
- Modbus-Proxy: vor der ersten erfolgreichen Abfrage Fehler 11 („Gerät antwortet nicht“)
  statt Fehler 2
- Gerätekarten in der Übersicht behalten ihre Reihenfolge (nach Name)

## 0.8.0

- Modbus-Proxy (nur lesend): andere Programme können ein Gerät über modbridge mitlesen,
  ohne es selbst abzufragen. Je Gerät mit `proxy_port` in `devices.yaml` einschalten und
  den Port in der App unter „Netzwerk“ freigeben (5030–5039). Standardmäßig aus.

## 0.7.1

- Profile teilen (Seite **Import** → „Profile teilen“): Profil als Datei herunterladen und
  eine erhaltene Profildatei übernehmen; auf der Geräteseite „Profil herunterladen“

## 0.7.0

- Neue Geräte sind sofort aktiv – kein Neustart mehr nötig
- Geräte bearbeiten (Übersicht → **Bearbeiten**): Name, Profil, IP-Adresse, Port, Unit-ID,
  Abfrage an/aus; wirkt sofort, die Entitäten in Home Assistant bleiben erhalten
- Register bearbeiten (Geräteseite → **Bearbeiten** / **Punkt hinzufügen**): Bezeichnung,
  Adresse, Datentyp, Faktor, Einheit, Zugriff usw.; Punkte hinzufügen und löschen
- Behoben: Text „null“ in der Statuszeile oben rechts

## 0.6.2

- Geräte in der Übersicht löschen: Eintrag wird aus `devices.yaml` entfernt (Sicherung
  `devices.yaml.bak`), die Abfrage stoppt sofort, die Entitäten verschwinden aus
  Home Assistant – ohne Neustart
- Übersicht zeigt auch Geräte, die eingetragen, aber (noch) nicht aktiv sind

## 0.6.1

- Neues Profil KOSTAL Smart Energy Meter (KSEM): Leistung, Spannung, Strom je Phase,
  Energiezähler, Energiefluss (Hausverbrauch, PV, Batterie)
- Profil Weider-Wärmepumpe (WT08) mit Temperaturen, Einstellungen, Störungszählern
  und Eingängen – nur lesbar

## 0.6.0

- Registerlisten (Excel/CSV) im Web-UI importieren: Spaltenvorschlag, Vorschau je
  Zeile, Profil speichern
- Geräte im Web-UI eintragen (Übersicht, Import, Scanner) – nur IP nötig,
  immer nur lesend; aktiv nach Neustart

## 0.5.0

- Erste Version als Home-Assistant-App
- Lesen, MQTT mit HA-Discovery, abgesichertes Schreiben (Standard: Dry-Run)
- Web-UI über Ingress: Übersicht, Gerät, Register-Explorer, Scanner, Audit-Log
- SunSpec-Erkennung; Profile: Kostal PLENTICORE, Siemens LOGO! 8 (Grundgerüst),
  Weider und Smartfox (Gerüst)
