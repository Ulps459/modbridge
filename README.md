# modbridge

🇬🇧 [English version](README.en.md)

Modbus-TCP-↔-MQTT-Gateway mit Geräte-Bibliothek – als App (Add-on) für Home Assistant
oder eigenständig mit Docker.

modbridge liest Modbus-TCP-Geräte (Wechselrichter, Energiezähler, Wärmepumpen,
Kleinsteuerungen …) zyklisch aus, stellt die Werte per MQTT bereit – in Home Assistant
erscheinen sie automatisch als Geräte und Entitäten – und schreibt Befehle abgesichert
auf die Geräte zurück. Eine einzige Stelle im Netz spricht Modbus; Home Assistant,
Node-RED, n8n & Co. lesen und schreiben nur noch über MQTT.

![Übersicht mit Gerätekarte](docs/uebersicht.jpg)

*Übersicht – hier mit dem eingebauten Simulator als Demo-Gerät.*

## ⚠️ Gefahrenhinweise – bitte zuerst lesen

modbridge kann **Werte in Geräte und Anlagen schreiben**. Falsche Register, Datentypen,
Skalierungen oder Grenzwerte können Anlagen verstellen, Geräte beschädigen, Garantien
gefährden oder – je nach Anlage – Sach- und Personenschäden verursachen.

- **Benutzung auf eigene Gefahr.** Die Software wird ohne jede Gewährleistung
  bereitgestellt (siehe [LICENSE](LICENSE)). Für Schäden wird nicht gehaftet.
- **Keine Sicherheitsfunktion.** modbridge ist kein Schutzgerät und ersetzt keine
  Sicherheitseinrichtung (Not-Aus, Temperaturbegrenzer, Netz- und Anlagenschutz …).
  Sicherheitsrelevante Funktionen gehören in das Gerät bzw. in dafür zugelassene Technik.
- **Profile immer prüfen.** Die mitgelieferten Profile stammen aus Herstellerunterlagen
  und wurden nur an einzelnen Geräten und Firmwareständen geprüft – manche gar nicht.
  Adressen, Datentypen und Faktoren vor der Nutzung mit der Dokumentation des eigenen
  Geräts vergleichen. Zuerst nur lesend betreiben und die Werte mit der Anzeige am Gerät
  vergleichen.
- **Schreiben bewusst freigeben.** Neue Geräte sind immer nur lesend, der Standard ist
  Dry-Run. Schreiben erst freigeben, wenn Adressen und Min/Max im Profil sicher zum Gerät
  passen. Arbeiten an elektrischen Anlagen nur durch dafür qualifizierte Personen.
- **Nur eine Stelle sollte schreiben.** Schreiben mehrere Systeme (z. B. Node-RED und
  modbridge) auf dasselbe Register, überschreiben sie sich gegenseitig.
- **Modbus TCP ist unverschlüsselt und kennt keine Anmeldung.** Geräte, MQTT-Broker und
  die Weboberfläche gehören in ein vertrauenswürdiges Netz – niemals ins Internet
  freigeben. Wer den MQTT-Broker erreicht, kann Schreibbefehle senden.
- **Kein Zusammenhang mit den Herstellern.** Dieses Projekt ist unabhängig und steht in
  keiner Verbindung zu den Herstellern der unterstützten Geräte; alle Marken gehören
  ihren Inhabern.

## Funktionen

- Zyklisches Lesen mit Poll-Klassen, automatischem Zusammenfassen von Registern und
  Wiederverbinden; kommt auch mit eigenwilligen Geräten zurecht
- MQTT mit Home-Assistant-Discovery (Sensoren, Schalter, Zahlen, Auswahlfelder)
- Abgesichertes Schreiben: Schreibschutz (Not-Aus) → Gerätefreigabe → nur `rw`-Punkte →
  Min/Max bzw. erlaubte Werte → Rate-Limit → Read-back → Audit-Log; dazu Dry-Run
- Geräteprofile in YAML, SunSpec-Erkennung, Import von Registerlisten (Excel/CSV)
- Weboberfläche: Übersicht, Live-Werte, Register-Explorer, Netzwerk-Scanner, Import,
  Audit-Log – Geräte und Register lassen sich dort anlegen und bearbeiten
- Für Einsteiger: Einrichtungsassistent (Schritt für Schritt, mit Verbindungstest und
  Probelesen der Register – zeigt die Verschiebung um eine Adresse) und eine Anleitung
  zu IP-Adresse, Unit-ID und Registeradressen direkt in der Oberfläche
- Sicherung und Wiederherstellung von Geräteliste und Profilen
- Diagnose-Download für Fehlermeldungen, Adressen, Namen und Passwörter geschwärzt
- Entitätsnamen deutsch oder englisch
- MQTT wahlweise verschlüsselt (TLS)
- Optionaler Modbus-Proxy (nur lesend) für weitere Programme
- Eingebauter Simulator für Entwicklung und Tests

## Aufbau nach den Home-Assistant-Vorgaben für Apps

modbridge hält sich an die [Vorgaben von Home Assistant für Apps](https://contributors.home-assistant.io/apps/):

- Weboberfläche nur über **Ingress**: kein offener Port, die Anmeldung übernimmt Home Assistant.
- Die Ports des Modbus-Proxys sind zu, bis man sie in der App unter „Netzwerk“ selbst einträgt.
- Den MQTT-Zugang liefert der Mosquitto-Broker automatisch; Passwörter muss man dafür nicht eintragen.
- Geräte erscheinen über **MQTT-Discovery** – ohne YAML in Home Assistant.
- Daten liegen nur im eigenen Ordner der App. Auf die Konfiguration von Home Assistant
  greift modbridge nicht zu.
- Kein Host-Netzwerk, keine erweiterten Rechte, kein Zugriff auf die Home-Assistant-API.
- Eigenes **AppArmor-Profil**: die App darf nur in ihre eigenen Ordner schreiben.
- Fertige Images für `amd64` und `aarch64`; Optionen auf Deutsch und Englisch.

modbridge ist ein unabhängiges Projekt und kein offizielles Home-Assistant-Projekt; es
wurde nicht von Home Assistant geprüft.

## Bilder

| Geräteseite mit Live-Werten | Register-Explorer |
|---|---|
| ![Geräteseite](docs/geraet.jpg) | ![Register-Explorer](docs/explorer.jpg) |

## Installation in Home Assistant

Voraussetzung: Home Assistant OS oder Supervised, ein MQTT-Broker (üblich ist die App
**Mosquitto broker**) und die Integration **MQTT**.

[![Repository in Home Assistant hinzufügen](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FUlps459%2Fmodbridge)

Der Knopf trägt das Repository mit einem Klick ein. Von Hand geht es so:

1. **Einstellungen → Apps → App installieren → ⋮ → Repositorys** und die Adresse dieses
   GitHub-Repositorys eintragen: `https://github.com/Ulps459/modbridge`
2. **modbridge** auswählen und **Installieren**. Home Assistant lädt das fertige
   Image (amd64 oder aarch64) von GitHub.
3. **Starten**. Die Weboberfläche erscheint in der Seitenleiste.

## Einrichtung – erste Schritte

1. **MQTT.** Mit dem Mosquitto-Broker von Home Assistant ist nichts einzustellen, modbridge
   holt sich den Zugang selbst. Für einen anderen Broker in der App unter **Konfiguration**
   bei **MQTT-Server** Adresse, Port, Benutzer und Passwort eintragen und die App neu
   starten.
2. **Gerät anlegen** – einer von drei Wegen:
   - **Profil vorhanden:** in der **Übersicht** unter „Gerät hinzufügen“ das Profil wählen
     und die IP-Adresse eintragen.
   - **Gerät suchen:** auf der Seite **Scanner** das eigene Netz durchsuchen und beim
     gefundenen Gerät **Eintragen …** wählen.
   - **Eigenes Gerät:** auf der Seite **Import** die Registerliste des Herstellers
     (Excel/CSV) hochladen, Spalten und Adresszählung prüfen, Profil speichern und die
     IP-Adresse eintragen.
3. **Werte prüfen.** Das Gerät erscheint in der Übersicht als „online“ und in Home
   Assistant unter **Einstellungen → Geräte & Dienste → MQTT**. Die Werte mit der Anzeige
   am Gerät vergleichen. Stimmen sie nicht, hilft der **Register-Explorer**: einzelne
   Register lesen und Adresszählung (ab 0 oder 1), Datentyp und Byte-Reihenfolge klären.
4. **Schreiben – nur wenn gewünscht.** Erst wenn die Werte stimmen und die Grenzen im
   Profil geprüft sind:
   - Punkt im Profil schreibbar machen (Geräteseite → **Bearbeiten**: Zugriff `rw`,
     Min/Max),
   - in der Übersicht am Gerät **Schreiben freigeben …** und die Warnung bestätigen,
   - in der App unter **Konfiguration** den **Dry-Run** ausschalten.

   Der **Schreibschutz** (Einstellungen oder Schalter in Home Assistant) stoppt jederzeit
   alles Schreiben.

Neue Geräte sind immer nur lesend, und solange der Dry-Run an ist, wird nichts geschrieben.

Die ausführliche Anleitung (Geräte einrichten, Schreiben, Fehlersuche) steht in
[addon/modbridge/DOCS.md](addon/modbridge/DOCS.md) und in der App im Reiter
**Dokumentation**. Änderungen: [CHANGELOG](addon/modbridge/CHANGELOG.md).

## Profile

| Profil | Gerät | Stand |
|---|---|---|
| `demo_heatpump` | Demo für den Simulator | fertig (erfundene Adressen) |
| `kostal_plenticore` | KOSTAL PLENTICORE | SunSpec, am Gerät prüfen |
| `siemens_logo8` | Siemens LOGO! 8 | Adressschema + I/Q; VM-Belegung TODO |
| `kostal_ksem` | KOSTAL Smart Energy Meter | interne Register + Energiefluss, nur lesbar |
| `weider_wp` | Weider Wärmepumpe (WT08) | nur lesbar; Adresszählung am Gerät prüfen |
| `smartfox` | Smartfox Pro 2 | Herstellerliste v22e, am Gerät geprüft; 3 Punkte schreibbar |
| `goe_charger` | go-e Charger | Herstellerdoku, nicht am Gerät geprüft; 2 Punkte schreibbar |
| `keba_p30` | KEBA KeContact P30 | Programmers Guide V1.07, nicht am Gerät geprüft; 2 Punkte nur schreibbar (Ladestrom, Freigabe) |
| `victron_gx` | Victron GX (Cerbo, Venus OS) | Registerliste 3.81, Systemwerte, nicht am Gerät geprüft; nur lesbar |
| `shelly_pro_3em` | Shelly Pro 3EM | Shelly-API-Doku, nicht am Gerät geprüft; nur lesbar |
| `shelly_pro_3em_mono` | Shelly Pro 3EM im Messprofil „monophase“ | Shelly-API-Doku, nicht am Gerät geprüft; nur lesbar |
| `shelly_pro_em` | Shelly Pro EM (Pro EM-50) | Shelly-API-Doku, nicht am Gerät geprüft; Relais schreibbar |
| `shelly_gen4_1pm` | Shelly 1 / 1PM Gen4 (auch Mini) | Shelly-API-Doku, nicht am Gerät geprüft; nur lesbar |
| `shelly_gen4_2pm` | Shelly 2PM Gen4 | Shelly-API-Doku, nicht am Gerät geprüft; nur lesbar |
| `chint_ddsu666` | CHINT DDSU666 (einphasiger Zähler, Original CHINT) | Von einem Nutzer eingereicht und am Gerät geprüft; nur lesbar. Nicht für DDSU666-H (Huawei) oder Sungrow-Ausführungen |
| `chint_dtsu666` | CHINT DTSU666 (dreiphasiger Zähler, Original CHINT) | Von einem Nutzer eingereicht und am Gerät geprüft; nur lesbar. Nicht für DTSU666-H (Huawei) oder Sungrow-Ausführungen |
| `huawei_sun2000` | Huawei SUN2000 mit Netzzähler und Speicher LUNA2000 | Huawei „Solar Inverter Modbus Interface Definitions“, nicht am Gerät geprüft; nur lesbar. Modbus TCP in der FusionSolar-App einschalten |
| `idm_navigator` | iDM Wärmepumpe mit Navigatorregelung 2.0 (Heizkreis A, Speicher, Warmwasser, Wärmemengen) | iDM „Modbus TCP Navigatorregelung 2.0“ (812170, Stand 2017), nicht am Gerät geprüft; nur lesbar. Modbus TCP unter „Gebäudeleittechnik“ einschalten; Unit-ID steht nicht in der Unterlage |
| `eastron_sdm630` | Eastron SDM630-Modbus (dreiphasiger Zähler, RS485) | Eastron „SDM630Modbus Protocol Implementation V1.8“, nicht am Gerät geprüft; nur lesbar. Braucht einen Umsetzer RS485 → Netzwerk (Modbus-Gateway oder „RTU über TCP“) |
| `siemens_pac2200` | Siemens SENTRON PAC2200 (dreiphasiges Messgerät mit Netzwerkanschluss) | Siemens Gerätehandbuch 7KM PAC2200 (12/2022), nicht am Gerät geprüft; nur lesbar. Zählung, Wortreihenfolge und Unit-ID stehen nicht im Handbuch (übliche Werte eingetragen) |
| `dimplex_wpm` | Dimplex Wärmepumpe mit Wärmepumpenmanager WPM (Software L/M, NWPM Touch) | Dimplex-Wiki „Modbus TCP – Datenpunktliste“, nicht am Gerät geprüft; nur lesbar. Ältere Software (H, J) hat andere Adressen |
| `oekofen_pelletronic` | ÖkoFEN Pelletkessel mit Pelletronic Touch, ModBUS-Variante „Home Auto“ | ÖkoFEN „HomeAutomation Interface V2.08“, nicht am Gerät geprüft; nur lesbar. Zeigt Heizkreis, Warmwasser und Puffer, auf die die Index-Register am Gerät gerade stehen – siehe Profilkopf |
| `carlo_gavazzi_em340` | Carlo Gavazzi EM340 (dreiphasiger Zähler, RS485) | Carlo Gavazzi „EM300 Series Communication Protocol“ V2 R17, nicht am Gerät geprüft; nur lesbar. Spricht RTU – Umsetzer auf Netzwerk und Rahmen „RTU über TCP“ nötig |
| `helios_kwl_easycontrols` | Helios KWL mit easyControls 3.0 (Lüftungsgerät, RS485) | Helios „easyControls 3.0 – Modbus RTU“ (25483-001, 03/25; Kopie vom Dokumentenserver eines Händlers), nicht am Gerät geprüft; nur lesbar. Nicht für easyControls 2.x (KWL EC … W über Netzwerk): dort muss vor jedem Lesen geschrieben werden |
| `sigenergy_plant` | Sigenergy Anlage (SigenStor, Sigen Hybrid, Sigen PV) – Gesamtwerte, Unit-ID 247 | Sigenergy Modbus Protocol V2.10, nicht am Gerät geprüft; nur lesbar |
| `sigenergy_inverter` | Sigenergy Wechselrichter (Einzelgerät, Unit-ID aus der mySigen-App) | Sigenergy Modbus Protocol V2.10, nicht am Gerät geprüft; nur lesbar |
| `sigenergy_ac_charger` | Sigen EVAC (AC-Wallbox, über die IP des Wechselrichters) | Sigenergy Modbus Protocol V2.10, nicht am Gerät geprüft; nur lesbar |
| `nibe_s1155_s1255` | NIBE S1155 / S1255 | NIBE M12676, nicht am Gerät geprüft; nur lesbar |
| `fronius_gen24` | Fronius GEN24 / GEN24 Plus (dreiphasig) | SunSpec (float) mit MPP-Trackern und Batterieleistung, nicht am Gerät geprüft; nur lesbar |
| `fronius_smart_meter` | Fronius Smart Meter am GEN24 | SunSpec (float), Unit-ID 200, nicht am Gerät geprüft; nur lesbar |
| `mennekes_ecu` | MENNEKES AMTRON Professional / Charge Control (Bender CC612/CC613) | Spezifikation Rev. 1.07, nicht am Gerät geprüft; 1 Punkt schreibbar |
| `komfovent_c6` | Komfovent C6 / C6M | Herstelleranleitung, nicht am Gerät geprüft; nur lesbar |
| `stiebel_eltron_wpm3` | Stiebel Eltron / Tecalor Wärmepumpe mit WPM 3 / WPM 3i (ISG web) | Software-Dokumentation Modbus TCP/IP, nicht am Gerät geprüft; nur lesbar |
| `sma_sunspec` | SMA Sunny Tripower (dreiphasig) | SunSpec, Unit-ID 126, nicht am Gerät geprüft; nur lesbar |
| `solaredge_sunspec` | SolarEdge Wechselrichter (dreiphasig) mit Zähler | SunSpec, Port 1502, nicht am Gerät geprüft; nur lesbar |

Geräteprofile liegen in `profiles/`. Vorlage: `profiles/_template.yaml`.
Eigene Profile in `/config/profiles/` überschreiben mitgelieferte mit gleicher `id`.
Unbekannte Register-Adressen als `TODO` eintragen – sie werden übersprungen.
Für Home Assistant kann ein Punkt als Diagnose/Konfiguration markiert (`entity_category`),
standardmäßig ausgeschaltet (`enabled_by_default: false`) oder als Firmware/Seriennummer
in die Geräteinfo übernommen werden (`device_info`) – siehe Vorlage.

Fehlt ein Gerät? Auf der Seite **Import** lässt sich aus der Registerliste des Herstellers
ein eigenes Profil erzeugen. Geprüfte Profile sind als Beitrag willkommen.

## Web-UI

Läuft mit dem Gateway auf `http://127.0.0.1:8080/` (Port: `WEB_PORT`).

- **Übersicht:** Geräte, Status, Fehler, wartende Freigaben; Geräte hinzufügen,
  bearbeiten und löschen (wirkt sofort)
- **Einstellungen:** Sicherung, Diagnose-Download, Schreibschutz
- **Gerät:** Live-Werte, Eingabefelder für schreibbare Punkte; Register (Punkte) bearbeiten
- **Register-Explorer:** beliebige Register lesen (nur lesend), alle Decodierungen
  nebeneinander, per Klick einen Profil-Punkt als YAML erzeugen
- **Import:** Registerliste (Excel/CSV) hochladen → Profil; Gerät nur mit IP eintragen
- **Scanner:** Subnetz (privat, höchstens /24) nach Modbus-Geräten durchsuchen,
  Unit-IDs prüfen, SunSpec erkennen, Profilvorschlag und `devices.yaml`-Eintrag
- **Audit-Log:** alle Schreibversuche

Ohne `WEB_PASSWORD` nur vom selben Rechner erreichbar. Für Zugriff aus dem LAN
`WEB_PASSWORD` in der `.env` setzen.

## MQTT-Topics

```
modbridge/bridge/status            online|offline (LWT, retained)
modbridge/bridge/write_lock        ON|OFF
modbridge/<gerät>/availability     online|offline (retained)
modbridge/<gerät>/<punkt>          Wert (retained; bool = ON/OFF, Auswahl = Text)
modbridge/<gerät>/diag             JSON: connected, polls, errors, latency_ms, …
modbridge/<gerät>/<punkt>/set      Schreibbefehl (z. B. 21.5, Heizen, ON)
modbridge/<gerät>/<punkt>/result   JSON: {ok, value, error, ts}
modbridge/bridge/write_lock/set    ON/OFF = Schreibschutz an/aus
```

## Schreiben

Jeder Befehl läuft durch den Write-Guard: Schreibschutz → `write_enabled` des Geräts →
`access: rw` oder `w` → erlaubter Wert/Bereich → Rate-Limit → Schreiben → Read-back.
Nur schreibbare Register (`access: w`) werden nie abgefragt und nicht zurückgelesen.
Ergebnis auf `.../result` und im Audit-Log (`<config>/audit.log`).

- **Dry-Run** (Standard): alles wird geprüft, aber nichts geschrieben. Echt schreiben
  nur mit `DRY_RUN=0` in der `.env` **und** `write_enabled: true` am Gerät.
- **Schreibschutz:** in HA Schalter „Schreibschutz" am Gerät „modbridge". Bleibt über
  Neustarts erhalten (`<config>/state.json`).
- **Watchdog:** optional pro Gerät in `devices.yaml`, siehe Beispiel dort.

Bits eines Bitfelds erscheinen als eigene Punkte (`modbridge/<gerät>/<bit_id>`).

## Modbus-Proxy (nur lesend)

Mit `proxy_port: <Port>` an einem Gerät in `devices.yaml` öffnet modbridge einen
Modbus-TCP-Server, über den andere Programme die abgefragten Register mitlesen (Unit-ID
und Adressen wie am Gerät). Schreiben und nicht abgefragte Register werden abgelehnt,
veraltete Werte nicht ausgeliefert. Standardmäßig aus. Bind-Adresse: `PROXY_HOST`
(Standard `0.0.0.0`). Details: `addon/modbridge/DOCS.md`.

## Entwicklung

Python 3.12. Entwicklung und Tests laufen ausschließlich gegen den eingebauten Simulator –
nie gegen echte Geräte.

### Einrichten (Windows, PowerShell)

```powershell
uv venv --python 3.12 .venv
.venv\Scripts\activate
uv pip install -e ".[dev]"
```

### Tests & Linting

```powershell
pytest                          # alle Tests
pytest --cov=modbridge          # mit Abdeckung
ruff check .                    # Linting
ruff format .                   # Formatierung
```

### Simulator

```powershell
python -m modbridge.simulator --profile demo_heatpump
# Optionen: --port 5020  --host 127.0.0.1  --unit-id 1  --seed 42  --profile-dir <ordner>
```

Stellt das Demo-Profil als Modbus-TCP-Server auf Port 5020 bereit. Messwerte ändern
sich langsam, Schreibzugriffe auf `rw`-Punkte werden innerhalb von `allowed`/`min`/`max`
angenommen, alles andere mit einer Modbus-Exception abgelehnt.

SunSpec-Gerät simulieren (z. B. zum Testen des Kostal-Profils):

```powershell
python -m modbridge.simulator --sunspec 1,103,203,802 --port 5021 --unit-id 71
```

### Gateway starten (lokal)

```powershell
copy .env.example .env                  # darin MQTT_HOST=127.0.0.1 (bzw. deinen Broker) setzen
copy config\devices.example.yaml config\devices.yaml
python -m modbridge.simulator --profile demo_heatpump    # Fenster 1
python -m modbridge.main                                 # Fenster 2, Ende mit Strg+C
python -m modbridge.main --check                         # nur Konfiguration prüfen
```

`.env` wird beim Start aus dem aktuellen Ordner gelesen; bereits gesetzte
Umgebungsvariablen haben Vorrang.

### App-Ordner für Home Assistant

```powershell
python tools/build_app.py           # Code + Profile nach addon\modbridge\app kopieren
python tools/build_app.py --local   # zusätzlich Testkopie in dist\local\modbridge
```

`addon/modbridge/app` ist eine erzeugte Kopie von `src/` und `profiles/` (das Image
entsteht aus dem Ordner `addon/modbridge`). Nach jeder Änderung neu erzeugen und mit
einchecken.

Home Assistant lädt fertige Images (`image:` in `addon/modbridge/config.yaml`). Zum
Testen ohne GitHub erzeugt `--local` eine Kopie ohne diese Zeile: den Ordner
`dist\local\modbridge` auf die HA-Freigabe `addons` kopieren, dann baut Home Assistant
das Image selbst.

### Neue Version veröffentlichen

Zu jeder Version in `config.yaml` muss es das Image mit derselben Nummer geben, sonst
schlägt das Update bei den Nutzern fehl. Reihenfolge:

1. Version an den drei Stellen erhöhen, `CHANGELOG.md` ergänzen, `python tools/build_app.py`,
   Tests, Commit.
2. Tag `v<Version>` auf diesen Commit setzen (z. B. `git tag -a v0.13.2 -m "0.13.2"`).
3. Commit **und Tag** zusammen pushen. Der Workflow **Images** baut beide Images und
   legt das Release an (rund 10 Minuten). In dieser Zeit zeigt Home Assistant das Update
   schon an, das Laden klappt aber erst, wenn der Workflow grün ist.
4. Unter **Actions → Images** prüfen, dass der Lauf grün ist.

Commits ohne neue Versionsnummer (Doku, Tests) brauchen keinen Tag.

### Docker

```bash
cp .env.example .env
cp config/devices.example.yaml config/devices.yaml
docker compose --profile dev up --build
```

Startet Simulator (`127.0.0.1:5020`), Mosquitto (`127.0.0.1:1883`, anonym, nur Dev)
und modbridge.

## Lizenz

[MIT](LICENSE). Die enthaltenen SunSpec-Modelldefinitionen stehen unter eigener Lizenz,
siehe `src/modbridge/modbus/sunspec_models/LICENSE`.
