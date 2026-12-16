# modbridge

🇩🇪 [Deutsche Fassung](README.md)

Modbus TCP ↔ MQTT gateway with a device library – as an app (add-on) for Home Assistant
or standalone with Docker.

modbridge polls Modbus TCP devices (inverters, energy meters, heat pumps, small PLCs …),
publishes the values via MQTT – in Home Assistant they show up automatically as devices and
entities – and writes commands back to the devices behind several safety checks. One place
in the network speaks Modbus; Home Assistant, Node-RED, n8n and others only use MQTT.

> **Language:** the web interface (including the setup assistant and the guide) is available
> in English and follows your Home Assistant language. Log messages and the in-app
> documentation are currently German only. Entity names in Home Assistant can be switched to
> English with the app option `language: en`. This page is a translation of the main README.

![Overview with a device card](docs/uebersicht.jpg)

*Overview – shown with the built-in simulator as demo device.*

## ⚠️ Safety notes – read first

modbridge can **write values to devices and plants**. Wrong registers, data types, scaling
or limits can misadjust a plant, damage devices, void warranties or – depending on the
plant – cause damage to property or injury.

- **Use at your own risk.** The software comes without any warranty (see
  [LICENSE](LICENSE)). No liability for damage.
- **Not a safety function.** modbridge is not a protective device and replaces no safety
  equipment (emergency stop, temperature limiter, grid and plant protection …).
- **Always check profiles.** The bundled profiles come from manufacturer documents and
  were verified on single devices and firmware versions only – some not at all. Compare
  addresses, data types and factors with the documentation of your own device. Run
  read-only first and compare the values with the display of the device.
- **Enable writing deliberately.** New devices are always read-only and the default is
  dry-run. Enable writing only when addresses and min/max in the profile are known to fit
  the device. Work on electrical installations is for qualified persons only.
- **Only one system should write.** If several systems (e.g. Node-RED and modbridge) write
  to the same register, they overwrite each other.
- **Modbus TCP is unencrypted and has no login.** Devices, MQTT broker and web interface
  belong in a trusted network – never expose them to the internet. Whoever reaches the
  MQTT broker can send write commands.
- **Not affiliated with the manufacturers.** This is an independent project; all
  trademarks belong to their owners.

## Features

- Cyclic reading with poll classes, automatic merging of registers and reconnecting;
  copes with devices that behave unusually
- MQTT with Home Assistant discovery (sensors, switches, numbers, selects)
- Guarded writing: write lock (emergency off) → per-device enable → `rw` points only →
  min/max or allowed values → rate limit → read-back → audit log; plus dry-run
- Device profiles in YAML, SunSpec detection, import of register lists (Excel/CSV)
- Web interface: overview, live values, register explorer, network scanner, import,
  audit log – devices and registers can be created and edited there
- For beginners: a setup assistant (step by step, with connection test and a trial read
  of the registers – shows a shift by one address) and a guide to IP address, unit ID and
  register addresses right in the web interface
- Backup and restore of the device list and profiles
- Diagnostics download for bug reports with addresses, names and passwords redacted
- Entity names in German or English
- MQTT optionally encrypted (TLS)
- Optional read-only Modbus proxy for other programs
- Built-in simulator for development and tests

## Built to the Home Assistant rules for apps

modbridge follows the [Home Assistant rules for apps](https://contributors.home-assistant.io/apps/):

- Web interface through **ingress** only: no open port, Home Assistant handles the login.
- The ports of the Modbus proxy stay closed until you enter them under "Network" in the app.
- MQTT access comes from the Mosquitto broker automatically; no password to type in.
- Devices appear through **MQTT discovery** – no YAML in Home Assistant.
- Data lives in the app's own folder only. modbridge does not touch the Home Assistant
  configuration.
- No host network, no extended privileges, no access to the Home Assistant API.
- Own **AppArmor profile**: the app can write to its own folders only.
- Prebuilt images for `amd64` and `aarch64`; options in German and English.

modbridge is an independent project and not an official Home Assistant project; it has
not been reviewed by Home Assistant.

## Installation in Home Assistant

Requirements: Home Assistant OS or Supervised, an MQTT broker (usually the app
**Mosquitto broker**) and the **MQTT** integration.

[![Add repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FUlps459%2Fmodbridge)

The button adds the repository with one click. By hand:

1. **Settings → Apps → Install app → ⋮ → Repositories** and add this repository:
   `https://github.com/Ulps459/modbridge`
2. Select **modbridge** and **Install**. Home Assistant pulls the prebuilt
   image (amd64 or aarch64) from GitHub.
3. **Start**. The web interface appears in the sidebar.

## First steps

1. **MQTT.** With Home Assistant's Mosquitto broker there is nothing to set up. For another
   broker enter address, port, user and password under **Configuration** of the app
   (field *MQTT-Server*) and restart the app.
2. **Add a device** – one of three ways:
   - **Profile exists:** on the overview under “Gerät hinzufügen” choose the profile and
     enter the IP address.
   - **Search:** scan your network on the **Scanner** page.
   - **Your own device:** upload the manufacturer's register list (Excel/CSV) on the
     **Import** page, check columns and address counting, save the profile.
3. **Check the values** against the display of the device. If they differ, the **register
   explorer** helps to find address counting (from 0 or 1), data type and byte order.
4. **Writing – only if wanted.** Make the point writable in the profile (access `rw`,
   min/max), enable writing for the device on the overview (a warning must be confirmed)
   and switch off **dry-run** in the app configuration. The **write lock** stops all
   writing at any time.

## Bundled profiles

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

## Development

Python 3.12. Development and tests run against the built-in simulator only – never against
real devices.

```bash
pip install -e ".[dev]"
ruff check src tests
pytest
python -m modbridge.simulator --profile demo_heatpump
python tools/build_app.py     # regenerate addon/modbridge/app after every change
python tools/build_app.py --local   # test copy without `image:` in dist/local/modbridge
```

Home Assistant pulls prebuilt images (`image:` in `addon/modbridge/config.yaml`). Every
version there needs an image with the same number: push the tag `v<version>` together
with the commit and wait for the **Images** workflow. To test on your own Home Assistant
without GitHub, copy `dist/local/modbridge` to the `addons` share; the Supervisor then
builds it from the Dockerfile.

More detail (MQTT topics, write guard, proxy, Docker) is in the German [README](README.md)
and in [addon/modbridge/DOCS.en.md](addon/modbridge/DOCS.en.md) (German: [DOCS.md](addon/modbridge/DOCS.md)).

## License

[MIT](LICENSE). The included SunSpec model definitions have their own license, see
`src/modbridge/modbus/sunspec_models/LICENSE`.
