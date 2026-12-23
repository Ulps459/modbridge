# modbridge

*English version: [DOCS.en.md](https://github.com/Ulps459/modbridge/blob/main/addon/modbridge/DOCS.en.md)*

modbridge liest Modbus-TCP-Geräte zyklisch aus, stellt die Werte per MQTT bereit
(mit automatischer Erkennung in Home Assistant) und schreibt Befehle aus Home
Assistant abgesichert auf die Geräte zurück.

> **Achtung:** modbridge kann Werte in Geräte und Anlagen schreiben. Falsche Adressen
> oder Grenzwerte können Anlagen verstellen oder beschädigen. Benutzung auf eigene Gefahr,
> ohne Gewährleistung. modbridge ist keine Sicherheitseinrichtung. Profile vor der Nutzung
> mit der Herstellerdokumentation vergleichen, zuerst nur lesend betreiben und Schreiben
> erst danach bewusst freigeben.

## Voraussetzungen

- Ein MQTT-Broker: üblich ist die App **Mosquitto broker** (installiert und gestartet).
- Die Integration **MQTT** ist in Home Assistant eingerichtet.

Den Zugang zum Mosquitto-Broker holt sich modbridge automatisch – dafür ist nichts
einzutragen.

**Anderer MQTT-Server:** in der App unter **Konfiguration** bei **MQTT-Server** die
IP-Adresse oder den Namen des Brokers eintragen, dazu Port, Benutzer und Passwort, dann
speichern und die App neu starten. Ist das Feld leer, gilt wieder der Mosquitto-Broker.
Für eine verschlüsselte Verbindung **MQTT verschlüsselt (TLS)** einschalten (üblicher Port
dann 8883). Bei einem selbst ausgestellten Zertifikat im eigenen Netz zusätzlich
**MQTT-Zertifikat nicht prüfen**. Damit die Geräte in Home Assistant erscheinen, muss die
MQTT-Integration denselben Broker nutzen.

## Installation über GitHub

**Einstellungen → Apps → App installieren → ⋮ → Repositorys**, die Adresse des
GitHub-Repositorys eintragen, dann **modbridge** installieren und starten. Home
Assistant lädt dabei das fertige Image. Updates erscheinen danach von selbst im
App-Store.

## Installation als lokale App (ohne GitHub)

1. Auf dem Entwicklungsrechner im modbridge-Ordner: `python tools/build_app.py --local`.
   Das erzeugt `dist\local\modbridge` – eine Kopie des App-Ordners ohne die Zeile
   `image:`, damit Home Assistant das Image selbst baut.
2. In Home Assistant die App **Samba share** installieren und starten.
3. Im Windows-Explorer `\\homeassistant\addons` öffnen (je nach Version heißt die
   Freigabe auch `local_apps`) und den Ordner `dist\local\modbridge` dorthin kopieren.
4. **Einstellungen → Apps → App installieren**, oben rechts **⋮ → Nach Updates suchen**.
5. Unter **Lokale Apps** erscheint **modbridge** → **Installieren**. Beim ersten Mal
   baut Home Assistant das Image; das dauert einige Minuten.
6. **Starten**. Im Protokoll erscheint „Als Home-Assistant-App gestartet“.

Update: Schritte 1 und 3 wiederholen, dann in der App **Neu erstellen** (Rebuild).

## Geräte einrichten

Neu bei Modbus? In der Oberfläche führt der Menüpunkt **Anleitung** (englisch: *Guide*)
Schritt für Schritt durch IP-Adresse, Port, Unit-ID und Registeradressen. Der
**Einrichtungsassistent** (Übersicht → „Einrichtungsassistent starten“) fragt alles der Reihe
nach ab, testet die Verbindung und liest einige Werte zur Probe – auch eine Adresse tiefer
und höher, damit eine Verschiebung um eins sofort auffällt.

**Ohne Registerliste:** auf der Seite **Import** unter „Ohne Registerliste: leeres Profil
anlegen“ ein Profil anlegen, das Gerät eintragen und die Register auf der Geräteseite
einzeln mit „Punkt hinzufügen“ eingeben.

**Mit Registerliste des Herstellers** (Seite **Import**):

1. Excel- (.xlsx) oder CSV-Datei hochladen.
2. Spalten prüfen – modbridge schlägt die Zuordnung vor (Adresse, Bezeichnung,
   Datentyp, Faktor, Einheit, R/W, Min, Max).
3. Aus der Herstellerdoku einstellen: Zählt die Liste ab 0 oder 1? 4xxxx-Schreibweise?
   Byte-/Word-Order? Port und Unit-ID.
4. **Vorschau**: jede Zeile mit Status. Fehlerhafte Zeilen werden nicht übernommen.
   Schreibbar wird ein Punkt nur, wenn die Liste Grenzen enthält (Min/Max oder eine Spalte
   „Wertebereich“ wie `0…1000`) oder die Bedeutung der Werte (`0=Aus, 1=Ein`). Bei Punkten
   mit Faktor einstellen, ob die Grenzen der Liste fertige Werte oder Rohwerte sind, und die
   Grenzen in der Vorschau prüfen.
   Unter „Vor dem Speichern am Gerät prüfen“ liest modbridge auf Wunsch die ersten Werte
   der Liste einmal vom Gerät (nur lesend) – so zeigt sich vor dem Speichern, ob Zählung,
   Datentyp und Faktor passen.
5. **Profil speichern**, dann **IP-Adresse eintragen** → **Gerät eintragen**.
   Das Gerät wird sofort abgefragt.

**Mit vorhandenem Profil** (z. B. Kostal): in der **Übersicht** unter
„Gerät hinzufügen“ Profil wählen, IP eintragen – oder im **Scanner** das Netz
durchsuchen und beim gefundenen Gerät **Eintragen …** wählen. Der Scanner findet auch
Geräte hinter einem RS485-Wandler, der die Telegramme nur durchreicht, wenn der Port des
Wandlers bei „Ports“ und die Busadresse des Geräts bei „Unit-IDs“ steht.

Vor dem Eintragen prüft **Verbindung testen**, ob unter IP-Adresse, Port und Unit-ID ein
Gerät antwortet (nur lesend).

**Gerät bearbeiten:** in der **Übersicht** am Gerät **Bearbeiten** wählen. Änderbar sind
Name, Profil, IP-Adresse, Port, Unit-ID und ob das Gerät abgefragt wird. Die Änderung
wirkt sofort; die Entitäten in Home Assistant bleiben erhalten. Die ID lässt sich nur in
`devices.yaml` ändern.

**Schreiben freigeben:** in der **Übersicht** am Gerät **Schreiben freigeben …** wählen, die
Warnung lesen und bestätigen. Mit **Schreiben sperren** ist das Gerät sofort wieder nur
lesend. Die Freigabe steht in `devices.yaml` als `write_enabled`.

**Register bearbeiten:** auf der Geräteseite an einem Punkt **Bearbeiten** wählen oder
unten **Punkt hinzufügen**. Die Register gehören zum Profil – eine Änderung gilt für alle
Geräte mit diesem Profil. Bei einem mitgelieferten Profil entsteht beim ersten Speichern
eine eigene Kopie im Unterordner `profiles/`; die vorige Fassung bleibt jeweils als
`.bak` erhalten, Kommentare in der Profildatei gehen dabei verloren. Auswahltexte
(je Zeile `0 = Aus`) und Bits (je Zeile `0 = Name ; Geräteklasse`) trägt man im selben Dialog ein;
SunSpec-Angaben lassen sich nur in der Profildatei ändern. **Jetzt lesen** im Dialog liest
das Register mit den gerade eingetragenen Angaben einmal vom Gerät, bevor gespeichert wird.
Das Suchfeld über der Tabelle sucht in Name, ID, Adresse, Typ und Einheit; „nur Punkte mit
Problem“ zeigt die Punkte, auf die das Gerät mit einem Fehler oder gar nicht antwortet.

**Berechnete Punkte:** mit **Berechneten Punkt hinzufügen** entsteht ein Wert, der nach
jeder Abfrage aus anderen Punkten desselben Geräts berechnet wird, zum Beispiel
`leistung_l1 + leistung_l2 + leistung_l3` oder `vorlauf_temp - ruecklauf_temp`. In der
Formel stehen die IDs der Punkte (die kleine graue Zeile unter dem Namen), Zahlen,
`+ - * /`, Klammern sowie `min(a, b)`, `max(a, b)`, `abs(a)` und `round(a, 1)`. Der Wert
ist nur lesbar und erscheint in MQTT und Home Assistant wie ein Messwert. Hat einer der
verwendeten Punkte keinen Wert, gibt es kein Ergebnis.

**RS485-Geräte über einen Wandler:** Spricht der Wandler selbst Modbus TCP („Modbus
Gateway“), ist nichts weiter einzustellen. Reicht er die seriellen Telegramme nur durch
(„transparent“, „TCP Server“), beim Gerät unter **Bearbeiten** die **Übertragung** auf
„RTU über TCP (Wandler)“ stellen; IP-Adresse und Port sind die des Wandlers, die Unit-ID
die Busadresse des Geräts. Hängen mehrere Geräte an einem Wandler, bekommt jedes einen
eigenen Eintrag mit derselben IP-Adresse – der Wandler muss dann mehrere Verbindungen
zulassen. Diese Betriebsart ist gegen den Simulator geprüft, aber noch nicht an einem
echten Wandler.

**Profile teilen:** auf der Seite **Import** unter „Profile teilen“ lässt sich jedes Profil
als `.yaml`-Datei herunterladen (auch auf der Geräteseite: „Profil herunterladen“). Ein
Profil enthält nur die Registerbeschreibung – keine IP-Adressen, keine Zugangsdaten.
Eine erhaltene Profildatei dort mit **Profil übernehmen** einspielen; sie wird vorher
geprüft. Ein vorhandenes Profil wird nur mit dem Haken „ersetzen“ überschrieben (vorige
Fassung als `.bak`). Schreibbare Punkte aus fremden Profilen bleiben wirkungslos, solange
das Gerät nicht von Hand zum Schreiben freigegeben ist – fremde Profile trotzdem erst
lesend prüfen.

**Gerät löschen:** in der **Übersicht** am Gerät **Gerät löschen** wählen. Der Eintrag
wird aus `devices.yaml` entfernt (die vorige Fassung bleibt als `devices.yaml.bak`),
die Abfrage stoppt sofort und die Entitäten verschwinden aus Home Assistant – ein
Neustart ist nicht nötig. Geräte, die nicht laufen (abgeschaltet oder Profil fehlerhaft),
erscheinen in der Übersicht als „nicht aktiv“ und lassen sich dort bearbeiten und löschen.

Neue Geräte sind immer nur lesend (`write_enabled: false`). Alles steht in
`devices.yaml` im Konfigurationsordner der App (Samba-Freigabe `addon_configs`
bzw. `app_configs`, Ordner `…_modbridge`); dort lässt sich auch von Hand ändern.
Eigene und importierte Profile liegen im Unterordner `profiles/` und ersetzen
mitgelieferte Profile mit gleicher `id`.

## Optionen

| Option | Bedeutung |
|---|---|
| `log_level` | Detailgrad des Protokolls (`debug`, `info`, `warning`, `error`) |
| `dry_run` | **Standard: an.** Schreibbefehle werden geprüft und protokolliert, aber nicht auf Geräte geschrieben. |
| `language` | Sprache der Entitätsnamen in Home Assistant: `de` (Standard) oder `en`. Englisch gilt für Punkte, die im Profil einen englischen Namen haben (`name_en`, auf der Geräteseite „Bezeichnung englisch“); sonst bleibt der deutsche Name. Kennungen, Topics und Auswahltexte ändern sich nicht. Ein Wechsel benennt in Home Assistant nur Entitäten um, deren Namen man dort nicht selbst geändert hat. |

## Modbus-Proxy: andere Programme lesen mit

Viele Geräte lassen nur wenige Modbus-Verbindungen zu. Mit dem Proxy fragt nur modbridge
das Gerät ab; andere Programme lesen die Werte bei modbridge – das Gerät merkt davon nichts.

Einschalten (standardmäßig aus):

1. In `devices.yaml` beim Gerät eine Zeile ergänzen, z. B. `proxy_port: 5030`
   (jedes Gerät braucht einen eigenen Port aus 5030–5039), App neu starten.
2. In Home Assistant bei der App unter **Konfiguration → Netzwerk** denselben Port
   eintragen und speichern.
3. Im anderen Programm eintragen: IP-Adresse von Home Assistant, dieser Port und die
   **Unit-ID des echten Geräts**. Register und Adressen sind dieselben wie am Gerät.

Was der Proxy tut und was nicht:

- **Nur lesen.** Jeder Schreibversuch wird abgelehnt (Modbus-Fehler 1).
- **Nur Register, die modbridge selbst abfragt** (die Punkte des Profils). Alles andere
  wird abgelehnt (Fehler 2) und nicht ans Gerät durchgereicht.
- **Keine veralteten Werte.** Ist das Gerät offline oder ein Wert zu alt, kommt ein
  Fehler (11) statt einer alten Zahl. Die Werte sind so aktuell wie die Abfrage des Punkts
  (`fast`/`normal`/`slow`).
- Modbus kennt kein Passwort: wer den Port im Netz erreicht, kann diese Werte lesen.
  Ports deshalb nur bei Bedarf freigeben.

In der **Übersicht** zeigt die Gerätekarte unter „Modbus-Proxy“, ob der Port offen ist und
wie viele Programme verbunden sind.

## Sicherung

Unter **Einstellungen** → **Sicherung**: **Sicherung herunterladen** speichert die
Geräteliste (`devices.yaml`) und alle eigenen Profile als eine Zip-Datei. **Sicherung
einspielen …** zeigt zuerst, was die Datei enthält, ersetzt nach Bestätigung Geräteliste und
gleichnamige Profile (vorige Fassung als `.bak`) und verlangt danach einen Neustart der App.
Steht in `devices.yaml` ein Passwort im Klartext, ist es auch in der Sicherung.

## Schreiben auf Geräte

Geschrieben wird nur, wenn **alle** Bedingungen erfüllt sind:

- Option `dry_run` ist **aus**,
- das Schreiben ist für das Gerät freigegeben (Knopf in der Übersicht, `write_enabled: true`),
- der Punkt ist im Profil schreibbar (`access: rw` oder `w`) und der Wert liegt im
  erlaubten Bereich,
- der **Schreibschutz** ist aus (Schalter „Schreibschutz“ am Gerät „modbridge“ in
  Home Assistant oder unter **Einstellungen** in der App).

Jeder Schreibversuch steht im **Audit-Log** (Web-UI), mit dem angemeldeten
Home-Assistant-Benutzer. Der Schreibschutz bleibt über Neustarts erhalten.
Manche Geräte haben Register, die sich nur schreiben, aber nicht lesen lassen (im Profil
`access: w`, in der Punktliste als „w“ markiert). Solche Punkte fragt modbridge nie ab,
und es kann nicht zurücklesen, ob der Wert angekommen ist. Home Assistant zeigt dann nur
den zuletzt gesendeten Wert – zur Kontrolle einen passenden Messwert des Geräts ansehen.

Punkte mit `confirm: true` warten nach einem Befehl aus Home Assistant fünf Minuten
auf eine Freigabe in der Übersicht der App.

Empfehlung beim Umstieg (z. B. von Node-RED): zuerst nur lesend betreiben und die
Werte vergleichen, erst danach Schreiben aktivieren.

## Umzug zwischen App und Proxmox

Alles Veränderliche liegt im Konfigurationsordner der App (`devices.yaml`,
`profiles/`, `state.json`, `audit.log`). Für den Umzug genügt es, diesen Ordner
zu kopieren.

## Unterstützte Geräte

Mitgelieferte Profile – der Stand sagt, woher die Register stammen und was am Gerät
geprüft wurde. „Nicht am Gerät geprüft“ heißt: aus der Herstellerunterlage übernommen;
zuerst nur lesend betreiben und die Werte mit der Anzeige am Gerät vergleichen.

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

Jedes andere Modbus-TCP-Gerät lässt sich über **Import** (Registerliste des Herstellers)
oder von Hand auf der Geräteseite einrichten. SunSpec-Geräte erkennt der Scanner selbst.

## Was in Home Assistant erscheint

Jedes Gerät aus modbridge wird ein Gerät in Home Assistant („verbunden über modbridge“),
jeder Punkt des Profils eine Entität:

| Punkt im Profil | Entität |
|---|---|
| nur lesbar, Zahl oder Text | Sensor |
| nur lesbar, Ja/Nein oder einzelnes Bit | Binärsensor |
| schreibbar, Zahl mit Grenzen | Zahl |
| schreibbar, mit Auswahltexten | Auswahl |
| schreibbar, Ja/Nein | Schalter |

Dazu je Gerät drei Diagnose-Entitäten: **Verbindung**, **Fehlerzähler**, **Latenz**. Das
Gerät „modbridge“ selbst hat den Schalter **Schreibschutz** und die Anzeige **Dry-Run**.

Auf der Geräteseite lässt sich je Punkt einstellen:

- **Kategorie (HA):** „Diagnose“ oder „Konfiguration“ – die Entität steht dann in Home
  Assistant im passenden Abschnitt der Geräteseite und nicht bei den Messwerten.
- **Entität in HA:** „aus, bis man sie in HA einschaltet“ – für Punkte, die kaum jemand
  braucht. Sie werden weiter abgefragt und stehen in modbridge; in Home Assistant schaltet
  man sie bei Bedarf unter *Einstellungen → Geräte → Entität → aktivieren* ein. Die
  Einstellung wirkt nur für Entitäten, die Home Assistant noch nicht kennt.
- **Bezeichnung englisch (HA):** Name der Entität, wenn die Option `language` auf `en` steht.
- In der Profildatei zusätzlich `device_info:` (`sw_version`, `hw_version`,
  `serial_number`) bei Textpunkten: Der gelesene Wert erscheint in der Geräteinfo.

## Wie oft werden die Werte abgefragt?

modbridge fragt die Geräte selbst zyklisch ab (Polling); die Geräte melden nichts von
sich aus. Jeder Punkt gehört zu einer Poll-Klasse:

| Poll-Klasse | Standard | gedacht für |
|---|---|---|
| `fast` | 2 s | Leistungen, schnelle Zustände |
| `normal` | 10 s | die meisten Messwerte |
| `slow` | 60 s | Zähler, Seriennummer, Firmware |

Die Zeiten stehen in `devices.yaml` unter `poll_classes:` und lassen sich dort ändern; die
Klasse eines Punkts auf der Geräteseite. An MQTT geht ein Wert nur, wenn er sich geändert
hat, und zusätzlich alle 5 Minuten. Nach dem Schreiben wird der Wert zurückgelesen.
Antwortet ein Gerät nicht, werden seine Entitäten in Home Assistant „nicht verfügbar“.

## Beispiel: Meldung, wenn ein Gerät ausfällt

Die Entität **Verbindung** jedes Geräts eignet sich für eine Benachrichtigung. Die Namen
der Entitäten hängen vom Gerätenamen ab – hier ein Gerät „Wärmepumpe“:

```yaml
automation:
  - alias: "Wärmepumpe nicht erreichbar"
    triggers:
      - trigger: state
        entity_id: binary_sensor.warmepumpe_verbindung
        to: "off"
        for: "00:05:00"
    actions:
      - action: notify.notify
        data:
          message: "Die Wärmepumpe antwortet seit 5 Minuten nicht mehr auf Modbus."
```

Messwerte lassen sich wie jeder andere Sensor im Energie-Dashboard, in Karten und in
Automationen verwenden; schreibbare Punkte über die üblichen Aktionen (`number.set_value`,
`select.select_option`, `switch.turn_on`).

## Aufbau und Sicherheit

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

## Bekannte Einschränkungen

- Nur **Modbus TCP**. Serielle Geräte (Modbus RTU) brauchen einen Umsetzer ins Netzwerk:
  ein Modbus-Gateway oder einen durchreichenden Wandler mit der Übertragung „RTU über TCP“.
- Modbus TCP ist unverschlüsselt und kennt keine Anmeldung – nur im eigenen Netz betreiben.
- Viele Geräte erlauben nur **eine** Modbus-Verbindung. Andere Programme müssen dann über
  den Modbus-Proxy von modbridge lesen; der Proxy schreibt nicht.
- Die Oberfläche gibt es **deutsch und englisch**. Sie richtet sich nach der Sprache des
  Benutzers in Home Assistant (außerhalb davon nach dem Browser); oben rechts lässt sie
  sich umschalten. Protokoll und Audit-Log sind deutsch. Entitätsnamen gibt es über die Option `language` auch englisch; Auswahltexte
  (z. B. Betriebsarten) bleiben deutsch.
- Unterstützt werden `amd64` und `aarch64` (z. B. Raspberry Pi 4/5 mit 64 Bit).
- Geschrieben werden nur einzelne Punkte mit Grenzen oder erlaubten Werten; Bitfelder und
  `int8` sind nur lesbar.
- Profile, die „nicht am Gerät geprüft“ sind, können je nach Firmware abweichen.

## App entfernen

1. Wer die Einrichtung behalten will: unter **Einstellungen** die **Sicherung** herunterladen.
2. In der Übersicht von modbridge die Geräte **löschen** – dabei verschwinden ihre
   Entitäten aus Home Assistant.
3. **Einstellungen → Apps → modbridge → Deinstallieren**.
4. Bleibt in Home Assistant unter **Einstellungen → Geräte & Dienste → MQTT** noch ein
   Gerät „modbridge“ (oder ein nicht gelöschtes Gerät) stehen: dort öffnen und
   **Gerät löschen**.
5. Das Repository unter **Apps → ⋮ → Repositorys** bei Bedarf wieder austragen.

## Diagnose für Fehlermeldungen

Unter **Einstellungen** → **Diagnose** lässt sich eine Datei mit Zustand und Einrichtung
herunterladen. Adressen (IP, Hostname, MAC), Namen, Benutzer und Passwörter sind darin
geschwärzt, Messwerte sind nicht enthalten. Eigene Profile stehen mit ihren Registern
drin, weil eine Fehlermeldung sie braucht. Vor dem Weitergeben trotzdem kurz durchsehen.

## Fehlerbehebung

| Meldung im Protokoll | Ursache |
|---|---|
| Gerätekarte: „Die Verbindung wird immer wieder getrennt“ | Ein zweites Programm (z. B. Node-RED) nutzt dasselbe Gerät; viele Geräte erlauben nur eine Verbindung. Das andere Programm abschalten oder am Gerät eine weitere Verbindung einrichten |
| Punkt zeigt „nicht lesbar“ | Das Gerät antwortet auf dieses Register mit einem Fehler (meist Modbus-Exception 2: Register gibt es nicht). Adresse, Registertyp und Datentyp prüfen („Bearbeiten“ → „Jetzt lesen“) oder den Punkt löschen |
| Punkt zeigt „keine Antwort“ / „Übersprungen“ | Das Gerät beantwortet dieses Register nicht. Adresse prüfen oder den Punkt löschen; nach einem Neustart wird er erneut versucht |
| Gerät bleibt „offline“, obwohl der Verbindungstest klappt und andere Programme Werte bekommen | Manche Geräte (z. B. Huawei SDongle) beantworten eine Abfrage nicht, die gleich nach dem Verbindungsaufbau kommt. In `devices.yaml` beim Gerät `connect_delay: 2s` eintragen; modbridge wartet dann nach jedem Verbinden so lange. Im Profil `huawei_sun2000` ist das schon enthalten |
| „Supervisor liefert keinen MQTT-Dienst“ | Mosquitto broker fehlt oder ist gestoppt – oder unter **Konfiguration** einen eigenen MQTT-Server eintragen |
| „Fehlende Umgebungsvariable(n): MQTT_HOST“ | Folge der vorigen Meldung |
| „Kein aktives Gerät“ | `devices.yaml` enthält noch keine Geräte – das Web-UI läuft trotzdem |
| „Modbus-Proxy startet nicht“ | `proxy_port` ist schon belegt – anderen Port wählen |
| Karte zeigt „keine Register“ | Das Profil hat noch keine Punkte mit Adresse (Gerüst) – Registerliste unter **Import** einlesen oder Punkte auf der Geräteseite hinzufügen. Ohne Punkte wird keine Verbindung aufgebaut |
| „keine Antwort auf holding … – lese die Punkte einzeln“ | Das Gerät antwortet nicht auf zusammengefasste Abfragen; modbridge stellt selbst um, nichts zu tun |
| „Punkt … bekommt keine Antwort – wird bis zum Neustart nicht mehr abgefragt“ | Dieses Register gibt es am Gerät nicht (oder nicht unter dieser Adresse) – Punkt auf der Geräteseite prüfen oder löschen |
| Schreiben: „No response received“ | Das Gerät kennt zum Schreiben nur Funktionscode 16 (`0x10`). In der Profildatei unter `defaults:` die Zeile `write_function: fc16` ergänzen. Der Import setzt das selbst, wenn die Herstellerliste nur `0x10` nennt |
| „Gerät … deaktiviert“ | Profil fehlt/fehlerhaft oder Watchdog-Punkt ungültig – Details stehen dahinter |
