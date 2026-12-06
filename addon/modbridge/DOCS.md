# modbridge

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
GitHub-Repositorys eintragen, dann **modbridge** installieren und starten. Updates
erscheinen danach von selbst im App-Store.

## Installation als lokale App (ohne GitHub)

1. Auf dem Entwicklungsrechner im modbridge-Ordner: `python tools/build_app.py`
2. In Home Assistant die App **Samba share** installieren und starten.
3. Im Windows-Explorer `\\homeassistant\addons` öffnen (je nach Version heißt die
   Freigabe auch `local_apps`) und den Ordner `addon\modbridge` dorthin kopieren.
4. **Einstellungen → Apps → App installieren**, oben rechts **⋮ → Nach Updates suchen**.
5. Unter **Lokale Apps** erscheint **modbridge** → **Installieren**. Beim ersten Mal
   baut Home Assistant das Image; das dauert einige Minuten.
6. **Starten**. Im Protokoll erscheint „Als Home-Assistant-App gestartet“.

Update: Schritte 1 und 3 wiederholen, dann in der App **Neu erstellen** (Rebuild).

## Geräte einrichten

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
5. **Profil speichern**, dann **IP-Adresse eintragen** → **Gerät eintragen**.
   Das Gerät wird sofort abgefragt.

**Mit vorhandenem Profil** (z. B. Kostal): in der **Übersicht** unter
„Gerät hinzufügen“ Profil wählen, IP eintragen – oder im **Scanner** das Netz
durchsuchen und beim gefundenen Gerät **Eintragen …** wählen.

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
`.bak` erhalten, Kommentare in der Profildatei gehen dabei verloren. Bits, Auswahltexte
und SunSpec-Angaben lassen sich nur in der Profildatei ändern.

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

In der **Übersicht** unter **Sicherung**: **Sicherung herunterladen** speichert die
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
  Home Assistant oder in der Übersicht der App).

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

## Fehlerbehebung

| Meldung im Protokoll | Ursache |
|---|---|
| Gerätekarte: „Die Verbindung wird immer wieder getrennt“ | Ein zweites Programm (z. B. Node-RED) nutzt dasselbe Gerät; viele Geräte erlauben nur eine Verbindung. Das andere Programm abschalten oder am Gerät eine weitere Verbindung einrichten |
| Punkt zeigt „keine Antwort“ / „Übersprungen“ | Das Gerät beantwortet dieses Register nicht. Adresse prüfen oder den Punkt löschen; nach einem Neustart wird er erneut versucht |
| „Supervisor liefert keinen MQTT-Dienst“ | Mosquitto broker fehlt oder ist gestoppt – oder unter **Konfiguration** einen eigenen MQTT-Server eintragen |
| „Fehlende Umgebungsvariable(n): MQTT_HOST“ | Folge der vorigen Meldung |
| „Kein aktives Gerät“ | `devices.yaml` enthält noch keine Geräte – das Web-UI läuft trotzdem |
| „Modbus-Proxy startet nicht“ | `proxy_port` ist schon belegt – anderen Port wählen |
| Karte zeigt „keine Register“ | Das Profil hat noch keine Punkte mit Adresse (Gerüst) – Registerliste unter **Import** einlesen oder Punkte auf der Geräteseite hinzufügen. Ohne Punkte wird keine Verbindung aufgebaut |
| „keine Antwort auf holding … – lese die Punkte einzeln“ | Das Gerät antwortet nicht auf zusammengefasste Abfragen; modbridge stellt selbst um, nichts zu tun |
| „Punkt … bekommt keine Antwort – wird bis zum Neustart nicht mehr abgefragt“ | Dieses Register gibt es am Gerät nicht (oder nicht unter dieser Adresse) – Punkt auf der Geräteseite prüfen oder löschen |
| Schreiben: „No response received“ | Das Gerät kennt zum Schreiben nur Funktionscode 16 (`0x10`). In der Profildatei unter `defaults:` die Zeile `write_function: fc16` ergänzen. Der Import setzt das selbst, wenn die Herstellerliste nur `0x10` nennt |
| „Gerät … deaktiviert“ | Profil fehlt/fehlerhaft oder Watchdog-Punkt ungültig – Details stehen dahinter |
