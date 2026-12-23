# modbridge

*Deutsche Fassung: [DOCS.md](https://github.com/Ulps459/modbridge/blob/main/addon/modbridge/DOCS.md)*

modbridge polls Modbus TCP devices cyclically, provides the values via MQTT (with
automatic discovery in Home Assistant) and writes commands from Home Assistant back to
the devices behind several safeguards.

> **Warning:** modbridge can write values to devices and installations. Wrong addresses
> or limits can misadjust or damage them. Use at your own risk, without warranty.
> modbridge is not a safety device. Compare profiles with the manufacturer's
> documentation before use, run read-only first and allow writing on purpose only
> afterwards.

The labels in this document are those of the English interface. The web interface
follows the language of the Home Assistant user and can be switched at the top right.

## Requirements

- An MQTT broker: usually the app **Mosquitto broker** (installed and started).
- The **MQTT** integration is set up in Home Assistant.

modbridge gets the access to the Mosquitto broker automatically – nothing has to be
entered for it.

**Another MQTT server:** in the app under **Configuration**, enter the broker's IP address
or name at **MQTT server**, plus port, user and password, then save and restart the app.
If the field is empty, the Mosquitto broker is used again. For an encrypted connection
switch on **MQTT encrypted (TLS)** (usual port then 8883). For a self-signed certificate
in your own network also switch on **Do not verify the MQTT certificate**. For the devices
to appear in Home Assistant, the MQTT integration must use the same broker.

## Installation via GitHub

**Settings → Apps → Install app → ⋮ → Repositories**, enter the address of the GitHub
repository, then install and start **modbridge**. Home Assistant downloads the finished
image. Updates then appear in the app store by themselves.

## Installation as a local app (without GitHub)

1. On the development computer in the modbridge folder: `python tools/build_app.py --local`.
   This creates `dist\local\modbridge` – a copy of the app folder without the line
   `image:`, so that Home Assistant builds the image itself.
2. In Home Assistant install and start the app **Samba share**.
3. Open `\\homeassistant\addons` in Windows Explorer (depending on the version the share
   is also called `local_apps`) and copy the folder `dist\local\modbridge` there.
4. **Settings → Apps → Install app**, top right **⋮ → Check for updates**.
5. **modbridge** appears under **Local apps** → **Install**. The first time Home Assistant
   builds the image; this takes a few minutes.
6. **Start**. The log shows „Als Home-Assistant-App gestartet“ (the log is in German).

Update: repeat steps 1 and 3, then **Rebuild** in the app.

## Setting up devices

New to Modbus? In the interface the menu item **Guide** leads step by step through IP
address, port, unit ID and register addresses. The **setup assistant** (Overview → "Start
the setup assistant") asks for everything in turn, tests the connection and reads a few
values as a test – also one address lower and higher, so that a shift by one shows at once.

**Without a register list:** on the **Import** page under "Without a register list: create
an empty profile", create a profile, add the device and enter the registers one by one on
the device page with "Add point".

**With the manufacturer's register list** (page **Import**):

1. Upload the Excel (.xlsx) or CSV file.
2. Check the columns – modbridge suggests the assignment (address, name, data type,
   factor, unit, R/W, min, max).
3. Set from the manufacturer's documentation: does the list count from 0 or 1? 4xxxx
   notation? Byte/word order? Port and unit ID.
4. **Preview**: every row with its status. Faulty rows are not taken over. A point becomes
   writable only if the list contains limits (min/max or a "value range" column such as
   `0…1000`) or the meaning of the values (`0=Off, 1=On`). For points with a factor, set
   whether the limits of the list are finished values or raw values, and check the limits
   in the preview.
   Under "Check on the device before saving", modbridge reads the first values of the list
   once from the device if you wish (read only) – this shows before saving whether
   counting, data type and factor fit.
5. **Save profile**, then enter the **IP address** → **Add device**. The device is polled
   right away.

**With an existing profile** (e.g. Kostal): in the **Overview** under "Add a device" choose
the profile and enter the IP – or search the network in the **Scanner** and choose
**Add …** at the device found. The scanner also finds devices behind an RS485 converter
that only passes the frames through, if the converter's port is listed under "Ports" and
the bus address of the device under "Unit IDs".

Before adding, **Test connection** checks whether a device answers at the IP address, port
and unit ID (read only).

**Editing a device:** choose **Edit** at the device in the **Overview**. Name, profile, IP
address, port, unit ID and whether the device is polled can be changed. The change takes
effect at once; the entities in Home Assistant are kept. The ID can only be changed in
`devices.yaml`.

**Allowing writing:** choose **Allow writing …** at the device in the **Overview**, read the
warning and confirm. With **Forbid writing** the device is read-only again at once. The
permission is stored in `devices.yaml` as `write_enabled`.

**Editing registers:** on the device page choose **Edit** at a point, or **Add point** at
the bottom. The registers belong to the profile – a change applies to all devices with
this profile. For a bundled profile the first save creates an own copy in the subfolder
`profiles/`; the previous version is kept as `.bak` each time, comments in the profile
file are lost. Option texts (one per line, `0 = Off`) and bits (one per line,
`0 = Name ; device class`) are entered in the same dialog; SunSpec details can only be
changed in the profile file. **Read now** in the dialog reads the register once from the
device with the details just entered, before saving. The search field above the table
searches name, ID, address, type and unit; "only points with a problem" shows the points
the device answers with an error or not at all.

**Calculated points:** **Add calculated point** creates a value that is calculated from
other points of the same device after every poll, for example
`leistung_l1 + leistung_l2 + leistung_l3` or `vorlauf_temp - ruecklauf_temp`. The formula
contains the IDs of the points (the small grey line below the name), numbers, `+ - * /`,
brackets and `min(a, b)`, `max(a, b)`, `abs(a)` and `round(a, 1)`. The value is read-only
and appears in MQTT and Home Assistant like a measured value. If one of the points used
has no value, there is no result.

**RS485 devices via a converter:** if the converter itself speaks Modbus TCP ("Modbus
gateway"), nothing else has to be set. If it only passes the serial frames through
("transparent", "TCP server"), set the **Transport** of the device under **Edit** to "RTU
over TCP (converter)"; IP address and port are those of the converter, the unit ID is the
bus address of the device. If several devices hang on one converter, each gets its own
entry with the same IP address – the converter must then allow several connections. This
mode is tested against the simulator, but not yet on a real converter.

**Sharing profiles:** on the **Import** page under "Share profiles" every profile can be
downloaded as a `.yaml` file (also on the device page: "Download profile"). A profile
contains only the register description – no IP addresses, no credentials. Load a profile
file you received there with **Take over profile**; it is checked first. An existing
profile is only overwritten with the box "replace the existing profile" ticked (previous
version as `.bak`). Writable points from other people's profiles have no effect as long as
the device is not allowed to write by hand – check such profiles read-only first anyway.

**Deleting a device:** choose **Delete device** at the device in the **Overview**. The
entry is removed from `devices.yaml` (the previous version stays as `devices.yaml.bak`),
polling stops at once and the entities disappear from Home Assistant – no restart needed.
Devices that are not running (switched off or faulty profile) appear in the overview as
"not active" and can be edited and deleted there.

New devices are always read-only (`write_enabled: false`). Everything is stored in
`devices.yaml` in the configuration folder of the app (Samba share `addon_configs` or
`app_configs`, folder `…_modbridge`); it can also be changed by hand there. Own and
imported profiles are in the subfolder `profiles/` and replace bundled profiles with the
same `id`.

## Options

| Option | Meaning |
|---|---|
| `log_level` | Level of detail of the log (`debug`, `info`, `warning`, `error`) |
| `dry_run` | **Default: on.** Write commands are checked and logged, but not written to devices. |
| `language` | Language of the entity names in Home Assistant: `de` (default) or `en`. English applies to points that have an English name in the profile (`name_en`, on the device page "English name (HA)"); otherwise the German name stays. IDs, topics and option texts do not change. A change only renames entities in Home Assistant whose names you have not changed there yourself. |

## Modbus proxy: other programs read along

Many devices allow only a few Modbus connections. With the proxy only modbridge polls the
device; other programs read the values from modbridge – the device does not notice.

Switching on (off by default):

1. In `devices.yaml` add a line at the device, e.g. `proxy_port: 5030` (every device needs
   its own port from 5030–5039), restart the app.
2. In Home Assistant enter the same port at the app under **Configuration → Network** and
   save.
3. In the other program enter: the IP address of Home Assistant, this port and the **unit
   ID of the real device**. Registers and addresses are the same as on the device.

What the proxy does and does not do:

- **Read only.** Every write attempt is rejected (Modbus error 1).
- **Only registers that modbridge polls itself** (the points of the profile). Everything
  else is rejected (error 2) and not passed on to the device.
- **No stale values.** If the device is offline or a value too old, an error (11) comes
  instead of an old number. The values are as fresh as the polling of the point
  (`fast`/`normal`/`slow`).
- Modbus knows no password: whoever reaches the port in the network can read these values.
  So open ports only when needed.

In the **Overview** the device card shows under "Modbus proxy" whether the port is open and
how many programs are connected.

## Backup

Under **Settings** → **Backup**: **Download backup** saves the device list (`devices.yaml`)
and all own profiles as one zip file. **Restore backup …** first shows what the file
contains, replaces the device list and profiles of the same name after confirmation
(previous version as `.bak`) and then requires a restart of the app. If `devices.yaml`
contains a password in plain text, it is in the backup too.

## Writing to devices

A value is written only if **all** conditions are met:

- the option `dry_run` is **off**,
- writing is allowed for the device (button in the overview, `write_enabled: true`),
- the point is writable in the profile (`access: rw` or `w`) and the value is within the
  allowed range,
- the **write lock** is off (switch "Write lock" / "Schreibschutz" at the device
  "modbridge" in Home Assistant, or under **Settings** in the app).

Every write attempt is recorded in the **Audit-Log** (web UI), with the logged-in Home
Assistant user. The write lock survives restarts. Some devices have registers that can
only be written but not read (`access: w` in the profile, marked "w" in the point list).
modbridge never polls such points and cannot read back whether the value arrived. Home
Assistant then only shows the value sent last – check a matching measured value of the
device.

Points with `confirm: true` wait five minutes after a command from Home Assistant for a
confirmation in the overview of the app.

Recommendation when switching (e.g. from Node-RED): run read-only first and compare the
values, activate writing only afterwards.

## Moving between app and Proxmox

Everything that changes is in the configuration folder of the app (`devices.yaml`,
`profiles/`, `state.json`, `audit.log`). Copying this folder is enough for a move.

## Supported devices

Bundled profiles – the state says where the registers come from and what was verified on
a device. "Not verified on a device" means: taken from the manufacturer's document; run
read-only first and compare the values with the display on the device.

| Profile | Device | State |
|---|---|---|
| `demo_heatpump` | Demo for the simulator | complete (invented addresses) |
| `kostal_plenticore` | KOSTAL PLENTICORE | SunSpec, verify on the device |
| `siemens_logo8` | Siemens LOGO! 8 | address scheme + I/Q; VM mapping TODO |
| `kostal_ksem` | KOSTAL Smart Energy Meter | internal registers + energy flow, read-only |
| `weider_wp` | Weider heat pump (WT08) | read-only; verify address counting |
| `smartfox` | Smartfox Pro 2 | manufacturer list v22e, verified on a device; 3 writable points |
| `goe_charger` | go-e Charger | manufacturer docs, not verified on a device; 2 writable points |
| `keba_p30` | KEBA KeContact P30 | Programmers Guide V1.07, not verified on a device; 2 write-only points (current, enable) |
| `victron_gx` | Victron GX (Cerbo, Venus OS) | register list 3.81, system values, not verified on a device; read-only |
| `shelly_pro_3em` | Shelly Pro 3EM | Shelly API docs, not verified on a device; read-only |
| `shelly_pro_3em_mono` | Shelly Pro 3EM in the "monophase" profile | Shelly API docs, not verified on a device; read-only |
| `shelly_pro_em` | Shelly Pro EM (Pro EM-50) | Shelly API docs, not verified on a device; relay writable |
| `shelly_gen4_1pm` | Shelly 1 / 1PM Gen4 (also Mini) | Shelly API docs, not verified on a device; read-only |
| `shelly_gen4_2pm` | Shelly 2PM Gen4 | Shelly API docs, not verified on a device; read-only |
| `chint_ddsu666` | CHINT DDSU666 (single-phase meter, original CHINT) | Submitted by a user and verified on the device; read-only. Not for DDSU666-H (Huawei) or Sungrow variants |
| `chint_dtsu666` | CHINT DTSU666 (three-phase meter, original CHINT) | Submitted by a user and verified on the device; read-only. Not for DTSU666-H (Huawei) or Sungrow variants |
| `huawei_sun2000` | Huawei SUN2000 with grid meter and LUNA2000 storage | Huawei "Solar Inverter Modbus Interface Definitions", not verified on a device; read-only. Enable Modbus TCP in the FusionSolar app |
| `idm_navigator` | iDM heat pump with Navigator 2.0 control (heating circuit A, storage, hot water, heat quantities) | iDM "Modbus TCP Navigatorregelung 2.0" (812170, as of 2017), not verified on a device; read-only. Enable Modbus TCP under "Gebäudeleittechnik"; the unit ID is not in the document |
| `eastron_sdm630` | Eastron SDM630-Modbus (three-phase meter, RS485) | Eastron "SDM630Modbus Protocol Implementation V1.8", not verified on a device; read-only. Needs an RS485-to-network converter (Modbus gateway or "RTU over TCP") |
| `siemens_pac2200` | Siemens SENTRON PAC2200 (three-phase measuring device with Ethernet) | Siemens equipment manual 7KM PAC2200 (12/2022), not verified on a device; read-only. Counting, word order and unit ID are not in the manual (usual values entered) |
| `dimplex_wpm` | Dimplex heat pump with heat pump manager WPM (software L/M, NWPM Touch) | Dimplex wiki "Modbus TCP – Datenpunktliste", not verified on a device; read-only. Older software (H, J) uses other addresses |
| `oekofen_pelletronic` | ÖkoFEN pellet boiler with Pelletronic Touch, ModBUS variant "Home Auto" | ÖkoFEN "HomeAutomation Interface V2.08", not verified on a device; read-only. Shows the heating circuit, hot water and buffer the index registers on the device currently point to – see the profile header |
| `carlo_gavazzi_em340` | Carlo Gavazzi EM340 (three-phase meter, RS485) | Carlo Gavazzi "EM300 Series Communication Protocol" V2 R17, not verified on a device; read-only. Speaks RTU – needs a converter to the network and the frame "RTU over TCP" |
| `helios_kwl_easycontrols` | Helios KWL with easyControls 3.0 (ventilation unit, RS485) | Helios "easyControls 3.0 – Modbus RTU" (25483-001, 03/25; copy from a dealer's document server), not verified on a device; read-only. Not for easyControls 2.x (KWL EC … W over the network): there every read needs a write first |
| `sigenergy_plant` | Sigenergy plant (SigenStor, Sigen Hybrid, Sigen PV) – totals, unit ID 247 | Sigenergy Modbus Protocol V2.10, not verified on a device; read-only |
| `sigenergy_inverter` | Sigenergy inverter (single device, unit ID from the mySigen app) | Sigenergy Modbus Protocol V2.10, not verified on a device; read-only |
| `sigenergy_ac_charger` | Sigen EVAC (AC wallbox, via the inverter's IP) | Sigenergy Modbus Protocol V2.10, not verified on a device; read-only |
| `nibe_s1155_s1255` | NIBE S1155 / S1255 | NIBE M12676, not verified on a device; read-only |
| `fronius_gen24` | Fronius GEN24 / GEN24 Plus (three-phase) | SunSpec (float) with MPP trackers and battery power, not verified on a device; read-only |
| `fronius_smart_meter` | Fronius Smart Meter behind a GEN24 | SunSpec (float), unit ID 200, not verified on a device; read-only |
| `mennekes_ecu` | MENNEKES AMTRON Professional / Charge Control (Bender CC612/CC613) | specification rev. 1.07, not verified on a device; 1 writable point |
| `komfovent_c6` | Komfovent C6 / C6M | manufacturer manual, not verified on a device; read-only |
| `stiebel_eltron_wpm3` | Stiebel Eltron / Tecalor heat pump with WPM 3 / WPM 3i (ISG web) | Modbus TCP/IP software documentation, not verified on a device; read-only |
| `sma_sunspec` | SMA Sunny Tripower (three-phase) | SunSpec, unit ID 126, not verified on a device; read-only |
| `solaredge_sunspec` | SolarEdge inverter (three-phase) with meter | SunSpec, port 1502, not verified on a device; read-only |

Any other Modbus TCP device can be set up via **Import** (the manufacturer's register
list) or by hand on the device page. The scanner recognises SunSpec devices by itself.

## What appears in Home Assistant

Every device from modbridge becomes a device in Home Assistant ("connected via
modbridge"), every point of the profile an entity:

| Point in the profile | Entity |
|---|---|
| read-only, number or text | Sensor |
| read-only, yes/no or a single bit | Binary sensor |
| writable, number with limits | Number |
| writable, with option texts | Select |
| writable, yes/no | Switch |

In addition three diagnostic entities per device: **Connection**, **Error count**,
**Latency** (with the option `language: de`: Verbindung, Fehlerzähler, Latenz). The device
"modbridge" itself has the switch **Write lock** and the indicator **Dry run**.

On the device page the following can be set per point:

- **Category (HA):** "Diagnostic" or "Configuration" – the entity then appears in Home
  Assistant in the matching section of the device page and not among the measured values.
- **Entity in HA:** "off until it is enabled in HA" – for points hardly anyone needs.
  They are still polled and shown in modbridge; in Home Assistant you enable them when
  needed under *Settings → Devices → Entity → Enable*. The setting only affects entities
  that Home Assistant does not know yet.
- **English name (HA):** name of the entity when the option `language` is set to `en`.
- In the profile file also `device_info:` (`sw_version`, `hw_version`, `serial_number`)
  for text points: the value read appears in the device info.

## How often are the values polled?

modbridge polls the devices itself cyclically; the devices report nothing by themselves.
Every point belongs to a poll class:

| Poll class | Default | meant for |
|---|---|---|
| `fast` | 2 s | powers, fast states |
| `normal` | 10 s | most measured values |
| `slow` | 60 s | counters, serial number, firmware |

The times are in `devices.yaml` under `poll_classes:` and can be changed there; the class
of a point on the device page. A value goes to MQTT only when it has changed, and in
addition every 5 minutes. After writing, the value is read back. If a device does not
answer, its entities become "unavailable" in Home Assistant.

## Example: notification when a device fails

The **Connection** entity of every device is suitable for a notification. The entity
names depend on the device name – here a device "Wärmepumpe":

```yaml
automation:
  - alias: "Heat pump not reachable"
    triggers:
      - trigger: state
        entity_id: binary_sensor.warmepumpe_verbindung
        to: "off"
        for: "00:05:00"
    actions:
      - action: notify.notify
        data:
          message: "The heat pump has not answered on Modbus for 5 minutes."
```

Measured values can be used like any other sensor in the energy dashboard, in cards and
in automations; writable points via the usual actions (`number.set_value`,
`select.select_option`, `switch.turn_on`).

## Design and security

modbridge follows the [Home Assistant rules for apps](https://contributors.home-assistant.io/apps/):

- Web interface only via **ingress**: no open port, Home Assistant handles the login.
- The ports of the Modbus proxy are closed until you enter them yourself in the app under
  "Network".
- The Mosquitto broker supplies the MQTT access automatically; no passwords have to be
  entered for it.
- Devices appear via **MQTT discovery** – without YAML in Home Assistant.
- Data is only in the app's own folder. modbridge does not access the configuration of
  Home Assistant.
- No host network, no extended privileges, no access to the Home Assistant API.
- Own **AppArmor profile**: the app may only write to its own folders.
- Finished images for `amd64` and `aarch64`; options in German and English.

modbridge is an independent project and not an official Home Assistant project; it has
not been reviewed by Home Assistant.

## Known limitations

- **Modbus TCP** only. Serial devices (Modbus RTU) need a converter to the network: a
  Modbus gateway, or a transparent converter with the transport "RTU over TCP".
- Modbus TCP is unencrypted and knows no login – operate it in your own network only.
- Many devices allow only **one** Modbus connection. Other programs then have to read via
  the Modbus proxy of modbridge; the proxy does not write.
- The interface is available in **German and English**. It follows the language of the
  user in Home Assistant (outside of it the browser); it can be switched at the top right.
  The log and the audit log are German. Entity names are also available in English via the
  option `language`; option texts (e.g. operating modes) stay German.
- `amd64` and `aarch64` are supported (e.g. Raspberry Pi 4/5 with 64 bit).
- Only single points with limits or allowed values are written; bit fields and `int8` are
  read-only.
- Profiles that are "not verified on a device" can differ depending on the firmware.

## Removing the app

1. If you want to keep the setup: download the **backup** under **Settings**.
2. **Delete** the devices in the overview of modbridge – their entities disappear from
   Home Assistant.
3. **Settings → Apps → modbridge → Uninstall**.
4. If a device "modbridge" (or a device that was not deleted) is still listed in Home
   Assistant under **Settings → Devices & services → MQTT**: open it there and choose
   **Delete device**.
5. Remove the repository again under **Apps → ⋮ → Repositories** if you wish.

## Diagnostics for bug reports

Under **Settings** → **Diagnostics** a file with state and setup can be downloaded.
Addresses (IP, host name, MAC), names, users and passwords are blacked out in it, measured
values are not included. Own profiles are included with their registers, because a bug
report needs them. Look through it briefly before passing it on anyway.

## Troubleshooting

The log is written in German; the messages are quoted here as they appear.

| Message | Cause |
|---|---|
| Device card: "The connection is cut again and again" | A second program (e.g. Node-RED) uses the same device; many devices allow only one connection. Switch off the other program or set up another connection on the device |
| Point shows "not readable" | The device answers this register with an error (mostly Modbus exception 2: the register does not exist). Check address, register type and data type ("Edit" → "Read now") or delete the point |
| Point shows "no answer" / "Skipped" | The device does not answer this register. Check the address or delete the point; after a restart it is tried again |
| Device stays "offline" although the connection test works and other programs get values | Some devices (e.g. Huawei SDongle) do not answer a request that arrives right after the connection is made. In `devices.yaml` add `connect_delay: 2s` at the device; modbridge then waits that long after every connect. The profile `huawei_sun2000` already contains it |
| „Supervisor liefert keinen MQTT-Dienst“ | Mosquitto broker is missing or stopped – or enter your own MQTT server under **Configuration** |
| „Fehlende Umgebungsvariable(n): MQTT_HOST“ | Consequence of the previous message |
| „Kein aktives Gerät“ | `devices.yaml` contains no devices yet – the web UI runs anyway |
| „Modbus-Proxy startet nicht“ | `proxy_port` is already in use – choose another port |
| Card shows "no registers" | The profile has no points with an address yet (skeleton) – read in a register list under **Import** or add points on the device page. Without points no connection is made |
| „keine Antwort auf holding … – lese die Punkte einzeln“ | The device does not answer combined requests; modbridge switches over by itself, nothing to do |
| „Punkt … bekommt keine Antwort – wird bis zum Neustart nicht mehr abgefragt“ | The device does not have this register (or not at this address) – check or delete the point on the device page |
| Writing: "No response received" | The device only knows function code 16 (`0x10`) for writing. Add the line `write_function: fc16` under `defaults:` in the profile file. The import sets this itself if the manufacturer's list only names `0x10` |
| „Gerät … deaktiviert“ | Profile missing/faulty or watchdog point invalid – details follow the message |
