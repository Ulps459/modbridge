# Änderungen

## 0.22.0

- Neue Option `connect_delay`: Manche Geräte beantworten eine Abfrage nicht, die gleich
  nach dem Verbindungsaufbau kommt. modbridge wartet dann nach jedem Verbinden so lange
  mit der ersten Abfrage. Einstellbar je Gerät in `devices.yaml` (z. B.
  `connect_delay: 2s`) oder als Vorgabe im Profil.
- Huawei SUN2000: Das Profil wartet nach dem Verbinden 2 Sekunden. Damit antwortet der
  SDongle, der bisher stumm blieb („erreichbar, antwortet aber nicht auf Unit-ID 1“).
  Von einem Nutzer am SDongleA-05 gemessen; die Änderung selbst ist nur gegen ein
  nachgebautes Gerät geprüft.
- Verbindungstest und Register-Explorer: Bleibt ein erreichbares Gerät stumm, folgt ein
  zweiter Versuch mit 2 Sekunden Wartezeit. Klappt er, steht ein Hinweis auf
  `connect_delay` dabei. Der Scanner wartet nicht.
- Punkt-Dialog: Die Geräteklasse (HA) ist jetzt eine Auswahlliste statt eines
  Textfelds. Eine Klasse aus dem Profil, die nicht in der Liste steht, bleibt erhalten.
- Anleitung: neuer Abschnitt 7 „Alle Felder eines Punkts“ erklärt jedes Feld des
  Punkt-Dialogs; unter dem Dialog führt ein Link dorthin. Die bisherigen Abschnitte 7
  bis 9 sind jetzt 8 bis 10.

## 0.21.1

- Schneller beim Hinzufügen und Ändern eines Geräts: Die mitgelieferten Profile werden
  etwa zehnmal so schnell eingelesen. Bisher stand die Abfrage aller Geräte in dieser
  Zeit kurz still, und mit jedem neuen Profil wurde es länger.

## 0.21.0

- Oberfläche: neues Logo mit den zwei Pfeilen neben dem Schriftzug, Schriftzug in Grau,
  hellerer Hintergrund. Karten und Kopfzeile heben sich durch Rand und Schatten ab.
- Übersicht: Jede Gerätekarte hat links einen Streifen in der Farbe des Zustands (grün
  online, rot offline, gelb ohne Register). Zugeklappte Karten sind alle gleich groß:
  Name (höchstens zwei Zeilen, längere werden abgeschnitten), eine Zeile mit Zustand
  und Latenz, eine Zeile für „Schreiben erlaubt“.
- Neue Profile, nur lesend, nach Herstellerunterlage und nicht am Gerät geprüft:
  `carlo_gavazzi_em340` (Carlo Gavazzi EM340) und `helios_kwl_easycontrols` (Helios KWL
  mit easyControls 3.0). Beide sprechen Modbus RTU und brauchen einen RS485-Wandler mit
  „RTU über TCP“. Das Helios-Profil gilt nicht für easyControls 2.x.

## 0.20.0

- Import: Unter „Vor dem Speichern am Gerät prüfen“ liest modbridge die ersten Werte der
  Registerliste einmal vom Gerät – an der Adresse aus der Liste und je eine daneben. So
  zeigt sich vor dem Speichern, ob Zählung, Datentyp und Faktor passen. Es wird nur
  gelesen und nichts gespeichert.
- Scanner: findet auch Geräte hinter einem RS485-Wandler, der die Telegramme nur
  durchreicht („RTU über TCP“). Antwortet an einem offenen Port niemand auf Modbus TCP,
  fragt der Scanner dort zusätzlich mit RTU-Telegrammen. Beim Eintragen und im Explorer
  ist die Übertragung dann vorgewählt. Der Port des Wandlers muss bei „Ports“ stehen.
  Gegen den Simulator geprüft, nicht an einem echten Wandler.
- Neue Profile, nur lesend, nach Herstellerunterlage und nicht am Gerät geprüft:
  `siemens_pac2200` (Siemens SENTRON PAC2200), `dimplex_wpm` (Dimplex Wärmepumpe mit
  WPM, Software L/M) und `oekofen_pelletronic` (ÖkoFEN Pelletronic Touch, ModBUS-Variante
  „Home Auto“). Was die Unterlagen offen lassen, steht im Kopf des jeweiligen Profils.
- Dokumentation jetzt auch auf Englisch (`DOCS.en.md`, verlinkt am Anfang der
  Dokumentation und in der englischen README).

## 0.19.0

- Punkt-Dialog: neuer Knopf „Jetzt lesen“. Er liest das Register mit den gerade
  eingetragenen Angaben einmal vom Gerät und zeigt Wert und Rohwert, bevor gespeichert
  wird. So lassen sich Adresse, Datentyp und Faktor sofort prüfen. Es wird nur gelesen.
- Geräteseite: Suchfeld über der Tabelle (Name, ID, Adresse, Typ, Einheit).
- Geräteseite und Übersicht: Punkte, auf die das Gerät mit einem Fehler antwortet, sind
  als „nicht lesbar“ markiert, mit der Meldung des Geräts. Ein Hinweis nennt die Anzahl
  der Punkte ohne Wert; „Nur diese zeigen“ blendet alle anderen aus.
- Englische Oberfläche: Auch die Meldungen, die vom Server kommen (Fehler, Hinweise,
  Ergebnisse von Import und Verbindungstest), erscheinen auf Englisch. Protokoll und
  Audit-Log bleiben deutsch.
- Protokoll: Die Hinweise zu Profilen („überschreibt …“, „Punkt(e) ohne Adresse“) stehen
  nur noch beim Start im Protokoll, nicht mehr bei jedem Seitenaufruf.
- Neue Profile, nur lesend, nach Herstellerunterlage und nicht am Gerät geprüft:
  `idm_navigator` (iDM Wärmepumpe mit Navigatorregelung 2.0) und `eastron_sdm630`
  (Eastron SDM630-Modbus, dreiphasiger Zähler über einen Umsetzer RS485 → Netzwerk).
  Was die Unterlagen offen lassen, steht im Kopf des jeweiligen Profils.

## 0.18.2

- SunSpec-Geräte: Eine Entität entsteht erst, wenn modbridge das Gerät gelesen hat und
  es den Wert wirklich gibt. Bisher blieben Entitäten dauerhaft „unbekannt“, wenn dem
  Gerät ein SunSpec-Modell fehlt (z. B. beim KOSTAL PLENTICORE ohne Zähler-Modell 203
  die drei Netzwerte). Solche leeren Entitäten werden jetzt aus Home Assistant entfernt.
- Liefert ein Gerät bei einem Punkt mit Auswahltexten einen Wert ohne Text, zeigt
  Home Assistant „unbekannt“, statt die Zahl abzulehnen.
- `chint_dtsu666`: Baudrate und Modbus-Adresse ergänzt, vom Einsender am Gerät bestätigt.
- `chint_ddsu666`: Zuordnung der Energiezähler vom Einsender bestätigt (Gesamt und
  Bezug; die Einspeisung stand bei ihm auf 0). Vom DDSU666 und DTSU666 gibt es mehrere
  Ausführungen mit anderer Registerbelegung – siehe Profilkopf.

## 0.18.1

- Nach einem Neustart gilt ein Gerät erst als verfügbar, wenn alle seine Werte einmal
  frisch gelesen wurden. Vorher zeigte Home Assistant bis zur ersten Abfrage kurz die
  gespeicherten Werte von vor dem Neustart als aktuell an. Die Entitäten sind dafür
  nach einem Neustart wenige Sekunden „nicht verfügbar“.
- Neue Profile, von einem Nutzer eingereicht und am Gerät geprüft: `chint_ddsu666`
  (CHINT DDSU666, einphasiger Zähler) und `chint_dtsu666` (CHINT DTSU666, dreiphasiger
  Zähler). Nur für die Originalzähler von CHINT, nicht für die Huawei- oder
  Sungrow-Ausführungen. Beim DDSU666 ist die Zuordnung der Energiezähler noch offen
  (siehe Profilkopf); beim DTSU666 fehlen Baudrate und Modbus-Adresse bis zur Klärung.
- Neues Profil nach der Huawei-Unterlage (nicht am Gerät geprüft): `huawei_sun2000`
  (Huawei SUN2000 mit Netzzähler und Speicher LUNA2000), nur lesbar.

## 0.18.0

- Neue Seite „Einstellungen“ (eigener Reiter): Sicherung, Diagnose und Schreibschutz
  stehen jetzt dort statt in der Übersicht. Die Anzeige „Schreibschutz aus/AN“ in der
  Kopfzeile führt von jeder Seite direkt zum Schalter.
- Übersicht aufgeräumt: „Wartende Freigaben“ erscheint nur noch, wenn es welche gibt;
  das Formular „alles auf einmal eintragen“ unter „Gerät hinzufügen“ ist eingeklappt.
- Gerätekarten sind einklappbar (Pfeil vor dem Namen). Eingeklappt stehen nur Name,
  Zustand und Latenz da; Warnungen und der Hinweis „Schreiben erlaubt“ bleiben sichtbar.
  Die Karten sind anfangs eingeklappt; welche offen sind, merkt sich der Browser.

## 0.17.0

- Neue Seite „Anleitung“ in der Oberfläche, deutsch und englisch: Schritt für Schritt
  vom Gerät im Netzwerk bis zum Messwert – wo man IP-Adresse, Port und Unit-ID findet
  und einträgt, wie Registeradressen einzutragen sind (Zählung ab 0 oder 1,
  4xxxx-Schreibweise, Registertyp), Datentyp/Faktor/Reihenfolge und häufige Fehler.
  Verweise darauf stehen bei „Gerät hinzufügen“, im Import und im Register-Explorer.
- Ohne Registerliste starten: Auf der Seite „Import“ lässt sich ein leeres Profil anlegen
  (Hersteller, Modell, Zählung der Adressen). Danach das Gerät eintragen und die Register
  auf der Geräteseite einzeln mit „Punkt hinzufügen“ eingeben. Die Geräteseite weist
  darauf hin, solange noch kein Register eingetragen ist, und der Dialog nennt die
  Zählung der Adressen des Profils.
- Einrichtungsassistent (Übersicht → „Einrichtungsassistent starten“): führt in sieben
  Schritten durch Vorbereitung am Gerät, Auswahl des Profils, IP-Adresse, Port und
  Unit-ID, Verbindungstest, Name – mit Erklärung zu jedem Feld.
- Werte prüfen im Assistenten: liest vor dem Eintragen einige Register des Profils live
  vom Gerät (nur lesend), jeweils an der Adresse des Profils, eine tiefer und eine höher.
  So fällt die Verschiebung um eine Adresse (Zählung ab 0 oder 1) sofort auf; die Zählung
  des Profils lässt sich dort mit einem Klick umstellen.
- Der Verbindungstest im Assistenten unterscheidet: „kein Gerät erreichbar“ (IP-Adresse
  oder Port prüfen) und „erreichbar, aber keine Antwort auf diese Unit-ID“ (Unit-ID
  prüfen). Die eingegebene IP-Adresse steht im Schritt dabei.
- Oberfläche farbiger: kräftigere Akzentfarbe, deutlichere Links, Schaltflächen, Rahmen
  und Hinweiskästen; im Assistenten sind erledigte Schritte grün markiert.
- Behoben: Nach einem Neubau mit gleicher Versionsnummer (lokale Testkopie) zeigte der
  Browser weiter die alten Skripte. Die Verweise tragen jetzt zusätzlich eine Prüfsumme.

## 0.16.1

- Neue Profile nach dem „Sigenergy Modbus Protocol“ V2.10 (nicht am Gerät geprüft,
  nur lesend): `sigenergy_plant` (Gesamtwerte der Anlage über Unit-ID 247: Netz, PV,
  Speicher, Verbrauch, Energiezähler), `sigenergy_inverter` (einzelner Wechselrichter)
  und `sigenergy_ac_charger` (Wallbox Sigen EVAC, erreichbar über die IP-Adresse des
  Wechselrichters).

## 0.16.0

- Oberfläche auch auf Englisch. Die Sprache richtet sich nach dem Benutzer in Home
  Assistant, sonst nach dem Browser; oben rechts gibt es einen Umschalter (DE/EN).
  Punkte zeigen dann ihren englischen Namen, wenn das Profil einen hat. Fehlermeldungen
  vom Server und das Protokoll sind noch deutsch.
- Neue Profile nach der Shelly-API-Doku (nicht am Gerät geprüft): `shelly_pro_em`
  (Pro EM / Pro EM-50), `shelly_pro_3em_mono` (Pro 3EM im Messprofil „monophase“),
  `shelly_gen4_1pm` (1 / 1PM Gen4, auch Mini) und `shelly_gen4_2pm` (2PM Gen4).
  Für andere Shelly-Geräte (Pro 1/2/3/4PM, Dimmer, RGBWW, Batteriegeräte) nennt die
  Doku keine Modbus-Register.

## 0.15.0

- Berechnete Punkte: ein Wert aus anderen Punkten des Geräts, z. B. die Summe dreier
  Phasen oder die Spreizung aus Vor- und Rücklauf. Auf der Geräteseite
  „Berechneten Punkt hinzufügen“; erlaubt sind Punkt-IDs, Zahlen, + - * /, Klammern,
  min, max, abs und round. Der Wert erscheint in MQTT und Home Assistant wie ein Messwert.
- Modbus RTU über TCP: für RS485-Wandler, die die seriellen Telegramme nur durchreichen
  („transparent“). Einstellung „Übertragung“ beim Hinzufügen und Bearbeiten eines Geräts
  und im Register-Explorer. Gegen den Simulator geprüft, noch nicht an einem echten
  Wandler – Rückmeldungen sind willkommen.
- Dunkles Farbschema aufgehellt; Buttons und Eingabefelder heben sich besser ab.
- Behoben: Die Namen und Beschreibungen der Einstellungen fehlten in Home Assistant,
  weil die Übersetzungsdateien ungültiges YAML enthielten (Issue #2).

## 0.14.0

- Auswahltexte (z. B. 0 = Aus, 1 = Ein, 2 = Auto) und die Bits eines Bitfelds lassen
  sich jetzt im Dialog „Bearbeiten“ auf der Geräteseite eintragen – bisher ging das nur
  in der Profildatei. Ein schreibbarer Punkt mit Auswahltexten wird in Home Assistant
  zur Auswahlliste.
- Die Geräteseite zeigt am Punkt einen Hinweis, wenn Home Assistant ihn ablehnen würde:
  unbekannte oder unpassende Geräteklasse, Geräteklasse ohne Einheit, ein Wert, der in
  den Auswahltexten fehlt.
- Poll-Klasse im Dialog mit Vorschlägen (fast, normal, slow).
- Neuer Link „Profil für alle einreichen (GitHub)“ neben „Profil herunterladen“.

## 0.13.8

- Schalter und andere Punkte mit unpassender Geräteklasse (z. B. „bool“ im Feld
  „Geräteklasse (HA)“) erschienen nicht in Home Assistant, weil Home Assistant die
  Meldung ablehnte. modbridge lässt eine unpassende Geräteklasse jetzt weg, und beim
  Speichern eines Registers gibt es eine klare Fehlermeldung.

## 0.13.7

- Register lassen sich jetzt auch bei abgeschalteten Geräten bearbeiten: Der Gerätename
  in der Übersicht führt zur Geräteseite, dort stehen die Punkte ohne Werte und lassen
  sich ändern, hinzufügen und löschen. Gelesen und geschrieben wird dabei nichts.

## 0.13.6

- Weboberfläche: Nach längerer Pause erschien „401: Unauthorized“, bis man in der
  Seitenleiste weg- und zurückwechselte. Ursache war die abgelaufene Sitzung von Home
  Assistant; modbridge leitete dann auf eine Anmeldeseite um, die es als App nicht gibt.
  Jetzt wird die Anfrage einmal wiederholt und sonst die Home-Assistant-Seite neu geladen.

## 0.13.5

- Den MQTT-Zugang holt modbridge jetzt über den Unix-Socket des Supervisors statt über
  das Netzwerk. Home Assistant kündigt den alten Weg ab („called the Supervisor API over
  TCP“); die Warnung im Supervisor-Protokoll entfällt damit. Auf älteren
  Home-Assistant-Versionen ohne Socket bleibt der bisherige Weg erhalten.

## 0.13.4

- Eigenes AppArmor-Profil: die App darf nur noch in ihre eigenen Ordner schreiben und
  nur TCP/IP-Verbindungen aufbauen. Am Verhalten ändert sich nichts.
- Doku: Abschnitt „Aufbau und Sicherheit“ – was modbridge nach den Vorgaben von
  Home Assistant für Apps umsetzt.

## 0.13.3

- Neues Profil `stiebel_eltron_wpm3`: Stiebel Eltron / Tecalor Wärmepumpen mit WPM 3 / WPM 3i
  über das ISG web (Temperaturen, Drücke, Betriebsstatus, Wärmemengen, Leistungsaufnahme,
  SG Ready). Nur lesend; aus der Software-Dokumentation des Herstellers, nicht am Gerät
  geprüft. Hinweise zur Zählweise der Adressen stehen im Kopf der Profildatei.
- Neues Profil `sma_sunspec`: SMA Sunny Tripower über SunSpec (Unit-ID 126), mit Netzwerten,
  Energie und zwei DC-Eingängen. Nur lesend, nicht am Gerät geprüft.
- Neues Profil `solaredge_sunspec`: SolarEdge Wechselrichter (dreiphasig) über SunSpec, Port 1502,
  mit Netzwerten, Energie, DC-Werten und dem ersten angeschlossenen Zähler. Nur lesend, nicht
  am Gerät geprüft. Der Wechselrichter erlaubt nur eine Modbus-TCP-Verbindung gleichzeitig.

## 0.13.2

- Home Assistant lädt jetzt fertige Images von GitHub (amd64, aarch64), statt das Image
  bei Installation und Update selbst zu bauen. Das geht schneller und braucht auf dem
  Gerät weniger Speicher. Am Verhalten der App ändert sich nichts.
- Für Entwickler: `python tools/build_app.py --local` erzeugt in `dist/local/modbridge`
  eine Testkopie ohne Image-Zeile für die Installation als lokale App.

## 0.13.1

- Profil Weider WT08 an einer Luft-Wärmepumpe (L200) abgeglichen:
  - Heizkurvenfaktoren werden jetzt richtig skaliert (Rohwert 60 = 0,60).
  - Codes 28–31, 33 und 38–44 ergänzt (Expansionsventil-Parameter, Schaltwerte,
    Heizkurvenfaktor Mischerkreis 2, Sonderfunktionen) – alle Codes 1–75 sind lesbar.
  - Namen nennen die abweichende Bedeutung bei Luft-Wärmepumpen (z. B. Code 21 =
    Bivalenztemperatur E-Heizung, Störungszähler S5/S6/W5/W7/F6–F9).
  - „Quellenbetrieb“ zeigt die Zahl statt „unbekannt“.
  - Weiterhin nur lesend. Die Digital-Eingänge (Code 76) beantwortet das Gateway der
    geprüften Anlage nicht; die Relais-Ausgänge (Code 77) bleiben offen.

## 0.13.0

- **Diagnose herunterladen** (Übersicht): Zustand und Einrichtung als Datei für
  Fehlermeldungen. Adressen, Namen, Benutzer und Passwörter sind geschwärzt, Messwerte
  sind nicht enthalten.
- **Entitätsnamen auf Englisch:** neue Option `language` (`de`/`en`). Punkte können einen
  englischen Namen bekommen (`name_en`, auf der Geräteseite „Bezeichnung englisch“); die
  mitgelieferten Profile bringen ihn mit. Kennungen und Topics ändern sich nicht.
- Intern: strenge Typprüfung und Testabdeckung von 95 %, beides wird auf GitHub bei jedem
  Hochladen geprüft.

## 0.12.0

Angleichung an die Qualitätsregeln von Home Assistant (soweit sie auf eine App passen).

- **Kategorie je Punkt:** „Diagnose“ oder „Konfiguration“ – die Entität steht in Home
  Assistant im passenden Abschnitt. Einstellbar auf der Geräteseite (`entity_category`).
- **Entität standardmäßig aus:** selten gebrauchte Punkte lassen sich so markieren; sie
  erscheinen in Home Assistant deaktiviert (`enabled_by_default: false`). Wirkt nur für
  Entitäten, die Home Assistant noch nicht kennt.
- **Geräteinfo:** Geräte stehen in Home Assistant als „verbunden über modbridge“. Liefert
  das Profil Firmware oder Seriennummer als Text, erscheinen sie in der Geräteinfo
  (`device_info`).
- Mitgelieferte Profile: Hersteller, Modell, Firmware, Seriennummer und Protokollversion
  sind als Diagnose markiert.
- Die App hat ein Symbol und ein Logo.
- Dokumentation: unterstützte Geräte, Entitäten, Abfrageintervalle, Beispiel-Automation,
  bekannte Einschränkungen, App entfernen.

## 0.11.1

- **SunSpec-Wiederholblöcke**: Profile können mit `sunspec_index` einen Block eines
  Modells ansprechen, z. B. die einzelnen MPP-Tracker in Modell 160.
- `fronius_gen24`: Leistung, Spannung, Strom und Energie je MPP-Tracker sowie Lade- und
  Entladeleistung der Batterie.

## 0.11.0

- **Nur schreibbare Register** (`access: w` im Profil): für Geräte, deren Stellregister
  sich nicht lesen lassen. Solche Punkte werden nie abgefragt; ein Rücklesen nach dem
  Schreiben gibt es dort nicht. Alle anderen Prüfungen (Freigabe, Grenzen, Rate-Limit,
  Audit-Log) gelten unverändert.
- `keba_p30`: Ladestrom-Vorgabe (6–63 A) und Ladefreigabe sind jetzt steuerbar.
- Import: Einträge, die laut Liste nur schreibbar sind, werden als solche übernommen.

## 0.10.5

Neue Geräteprofile aus Herstellerunterlagen (nicht am Gerät geprüft – Werte vor der
Nutzung vergleichen):

- `mennekes_ecu` – MENNEKES AMTRON Professional / Charge Control / AMEDIO Professional
  (Ladecontroller baugleich Bender CC612/CC613). Schreibbar nur die Stromvorgabe des
  Energiemanagers (0–32 A, 0 = Pause).
- `komfovent_c6` – Komfovent C6 / C6M Lüftungsgerät, nur lesend.

## 0.10.4

Neue Geräteprofile aus Herstellerunterlagen (nicht am Gerät geprüft – Werte vor der
Nutzung vergleichen), alle nur lesend:

- `shelly_pro_3em` – Shelly Pro 3EM (dreiphasig): Leistung, Strom, Spannung, Energie.
- `nibe_s1155_s1255` – NIBE S1155 / S1255: Temperaturen, Verdichter, Pumpen, Einstellwerte.
- `fronius_gen24` – Fronius GEN24 / GEN24 Plus (dreiphasig) über SunSpec, mit Speicherwerten.
- `fronius_smart_meter` – Fronius Smart Meter am GEN24 (gleiche IP, Unit-ID 200).

SunSpec kennt jetzt auch die Zählermodelle mit Gleitkommawerten (211–214).

## 0.10.3

Neue Geräteprofile aus Herstellerunterlagen (nicht am Gerät geprüft – Werte vor der
Nutzung vergleichen):

- `goe_charger` – go-e Charger. Schreibbar nur die flüchtige Stromvorgabe und die
  Ladefreigabe; das dauerhaft gespeicherte Stromregister bleibt nur lesbar.
- `keba_p30` – KEBA KeContact P30, nur lesend.
- `victron_gx` – Victron GX-Gerät, Systemwerte (Unit-ID 100), nur lesend.

## 0.10.2

- Nach einem Update lädt der Browser Aussehen und Skripte sicher neu (bisher konnte die
  alte Fassung aus dem Zwischenspeicher kommen – z. B. blieben die Karten ungleich hoch).

## 0.10.1

- Übersicht: Gerätekarten einer Zeile sind gleich hoch, die Knöpfe stehen unten.

## 0.10.0

**Import von Registerlisten**

- Spalte „Wertebereich“ (z. B. `0…1000`, `0 bis 100`) wird als Schreibgrenze übernommen.
  Neue Einstellung, ob die Grenzen der Liste fertige Werte oder Rohwerte vor dem Faktor sind.
- Spalte mit der Bedeutung der Werte (z. B. `0=Off, 1=Auto, 2=Man. On`) wird als Auswahlfeld
  übernommen; solche Punkte sind schreibbar, wenn die Liste sie als R/W führt.
- Neue Datentypen `int8` (nur lesbar) und `float64`.
- Hinweis, wenn die Länge in der Liste nicht zum Datentyp passt.

**Betrieb**

- Punkte, auf die ein Gerät nicht antwortet, erscheinen als „übersprungen“ bzw. „keine
  Antwort“; der „Letzte Fehler“ verschwindet nach einigen fehlerfreien Abfragen wieder.
- Hinweis in der Gerätekarte, wenn die Verbindung immer wieder getrennt wird (meist greift
  ein zweites Programm auf das Gerät zu).
- **Sicherung:** Geräteliste und eigene Profile in der Übersicht herunterladen und wieder
  einspielen.
- **Verbindung testen** beim Anlegen eines Geräts.
- Freigeben und Sperren des Schreibens steht im Audit-Log.
- MQTT verschlüsselt (TLS) für eigene Broker: Optionen in der App-Konfiguration bzw.
  `tls: true` in `devices.yaml`.

**Projekt**

- Automatische Tests auf GitHub; Prüfung, dass der App-Ordner zum Quellcode passt.
- README auf Englisch (`README.en.md`).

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
