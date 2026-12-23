"""Entry point: load configuration and profiles, start all device tasks.

    modbridge            run the gateway (poll devices, publish to MQTT)
    modbridge --check    only validate devices.yaml and profiles, then exit

A device with a broken/missing profile is disabled; the rest keeps running.
Stops cleanly on Ctrl+C / SIGTERM (bridge status "offline" is published).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from modbridge import addon
from modbridge.config import AppConfig, ConfigError, DeviceConfig, load_config
from modbridge.modbus.client import DeviceClient
from modbridge.modbus.poller import DevicePoller, StateSink
from modbridge.modbus.proxy import ProxyServer, RegisterCache
from modbridge.modbus.sunspec import check_profile
from modbridge.mqtt.commands import CommandHandler
from modbridge.mqtt.publisher import MqttPublisher
from modbridge.profiles.loader import BUNDLED_PROFILE_DIR, ProfileLibrary, load_profiles
from modbridge.profiles.model import Profile
from modbridge.safety.watchdog import Watchdog, watchdog_problem
from modbridge.safety.write_guard import AuditLog, DeviceContext, WriteGuard, WriteLock
from modbridge.web.app import WebState, serve_web

log = logging.getLogger("modbridge")

SHUTDOWN_TIMEOUT = 10.0


@dataclass
class WebSettings:
    host: str
    port: int
    password: str | None
    ingress: bool = False


def web_from_env() -> WebSettings | None:
    """WEB_PORT=0 disables the web UI. Without WEB_PASSWORD it listens on 127.0.0.1 only."""
    try:
        port = int(os.environ.get("WEB_PORT", "8080"))
    except ValueError:
        log.error("WEB_PORT ist keine Zahl – Web-UI deaktiviert")
        return None
    if port == 0:
        return None
    if os.environ.get("WEB_MODE") == "ingress":  # HA app: the Supervisor proxies and authenticates
        return WebSettings(os.environ.get("WEB_HOST") or "0.0.0.0", port, None, ingress=True)
    password = os.environ.get("WEB_PASSWORD") or None
    if password is None:
        host = "127.0.0.1"
        if os.environ.get("WEB_HOST") not in (None, "", "127.0.0.1", "localhost"):
            log.warning("WEB_HOST ignoriert: ohne WEB_PASSWORD ist das Web-UI nur lokal erreichbar")
    else:
        host = os.environ.get("WEB_HOST") or "0.0.0.0"
    return WebSettings(host, port, password)


def dry_run_from_env() -> bool:
    """Dry-run is the default; only DRY_RUN=0/false/no/aus enables real writes."""
    value = os.environ.get("DRY_RUN", "1").strip().lower()
    return value not in ("0", "false", "no", "nein", "aus", "off")


def config_dir() -> Path:
    return Path(os.environ.get("MODBRIDGE_CONFIG_DIR", "/config"))


def load_env_file(path: Path | None = None) -> bool:
    """Load .env (default: current directory). Variables already set in the environment win."""
    return load_dotenv(path or Path.cwd() / ".env", override=False)


def check_devices(cfg: AppConfig, lib: ProfileLibrary) -> dict[str, str]:
    """Problems per device id; a broken device is disabled, the app keeps running."""
    problems: dict[str, str] = {}
    for dev in cfg.devices:
        profile = lib.get(dev.profile)
        if profile is None:
            problems[dev.id] = f"Profil {dev.profile!r} nicht gefunden oder fehlerhaft"
            continue
        unknown = sorted(
            {
                p.poll
                for p in profile.points
                if not p.is_todo and cfg.poll_interval(dev, p.poll) is None
            }
        )
        if unknown:
            problems[dev.id] = f"Unbekannte Poll-Klasse(n): {', '.join(unknown)}"
            continue
        if sunspec_problems := check_profile(profile):
            problems[dev.id] = "; ".join(sunspec_problems)
            continue
        if dev.watchdog is not None:
            target = next((p for p in profile.points if p.id == dev.watchdog.point), None)
            if problem := watchdog_problem(target, dev.watchdog):
                problems[dev.id] = problem
    return problems


def active_devices(cfg: AppConfig, lib: ProfileLibrary) -> list[tuple[DeviceConfig, Profile]]:
    """Enabled devices without configuration problems; logs the status of every device."""
    problems = check_devices(cfg, lib)
    result = []
    for dev in cfg.devices:
        if dev.id in problems:
            log.error("Gerät %r deaktiviert: %s", dev.id, problems[dev.id])
            continue
        if not dev.enabled:
            log.info("Gerät %r (%s) ist abgeschaltet (enabled: false)", dev.id, dev.name)
            continue
        write = "Schreiben erlaubt" if dev.write_enabled else "nur lesen"
        log.info("Gerät %r (%s): Profil %r, %s", dev.id, dev.name, dev.profile, write)
        profile = lib.get(dev.profile)
        assert profile is not None
        result.append((dev, profile))
    return result


def build_poller(
    cfg: AppConfig, dev: DeviceConfig, profile: Profile, sink: StateSink
) -> DevicePoller:
    client = DeviceClient(
        dev.host,
        dev.port or profile.defaults.port,
        dev.unit_id if dev.unit_id is not None else profile.defaults.unit_id,
        timeout=dev.timeout,
        request_gap=dev.request_gap,
        framer=dev.framer,
        connect_delay=dev.connect_delay_for(profile.defaults.connect_delay),
    )
    intervals = {**cfg.poll_classes, **dev.poll_classes}
    return DevicePoller(dev.id, profile, client, intervals, sink)


def build_pollers(
    cfg: AppConfig, devices: list[tuple[DeviceConfig, Profile]], publisher: MqttPublisher
) -> list[DevicePoller]:
    return [build_poller(cfg, dev, profile, publisher) for dev, profile in devices]


class DeviceRuntime:
    """The running devices: start, stop and reload single devices while the gateway runs.

    `contexts` is shared with the write guard and the web UI; a device that is not in
    it is not polled and cannot be written to.
    """

    def __init__(
        self,
        publisher: MqttPublisher,
        guard: WriteGuard,
        contexts: dict[str, DeviceContext],
        stop: asyncio.Event,
        state_dir: Path | None,
    ) -> None:
        self.publisher = publisher
        self.guard = guard
        self.contexts = contexts
        self.stop = stop
        self.state_dir = state_dir
        self.tasks: dict[str, list[asyncio.Task[Any]]] = {}

    def start(
        self, cfg: AppConfig, dev: DeviceConfig, profile: Profile, announce: bool = True
    ) -> None:
        """Start polling one device. announce=False: discovery follows with the MQTT connect."""
        self.publisher.set_device(dev, profile, announce=announce)
        poller = build_poller(cfg, dev, profile, self.publisher)
        if not poller.plan and not poller.needs_sunspec:
            log.warning(
                "%s: Profil %r hat keine Punkte mit Adresse – das Gerät wird nicht abgefragt",
                dev.id,
                profile.id,
            )
        proxy = None
        if dev.proxy_port is not None:
            poller.cache = RegisterCache()
            host = os.environ.get("PROXY_HOST") or "0.0.0.0"
            proxy = ProxyServer(dev.id, poller.client.unit_id, poller.cache, host, dev.proxy_port)
            if os.environ.get("WEB_MODE") == "ingress" and dev.proxy_port not in addon.PROXY_PORTS:
                log.warning(
                    "%s: proxy_port %d liegt außerhalb von %d–%d – in Home Assistant sind "
                    "nur diese Ports von außen erreichbar",
                    dev.id,
                    dev.proxy_port,
                    addon.PROXY_PORTS[0],
                    addon.PROXY_PORTS[-1],
                )
        self.contexts[dev.id] = DeviceContext(dev, profile, poller.client, poller, proxy)
        tasks = [asyncio.create_task(poller.run(self.stop), name=f"poll:{dev.id}")]
        if proxy is not None:
            tasks.append(asyncio.create_task(proxy.run(self.stop), name=f"proxy:{dev.id}"))
        if dev.watchdog is not None:
            point = next(p for p in profile.points if p.id == dev.watchdog.point)
            watchdog = Watchdog(dev.id, point, dev.watchdog, self.guard)
            tasks.append(asyncio.create_task(watchdog.run(self.stop), name=f"watchdog:{dev.id}"))
        self.tasks[dev.id] = tasks

    async def halt(self, device_id: str) -> bool:
        """Stop polling/watchdog of a device; MQTT entries stay. True if it was running."""
        tasks = self.tasks.pop(device_id, [])
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self.contexts.pop(device_id, None)
        for pid in [k for k, v in self.guard.pending.items() if v.device == device_id]:
            del self.guard.pending[pid]
        return bool(tasks)

    async def remove(self, device_id: str) -> None:
        """Device deleted in the web UI: stop it and delete its MQTT entries."""
        await self.halt(device_id)
        self.publisher.remove_device(device_id)
        log.info("Gerät %r entfernt: Abfrage gestoppt, MQTT-Einträge gelöscht", device_id)

    async def sync(self, device_id: str) -> str | None:
        """Apply the current devices.yaml and profiles to one device (added or changed).

        Returns None if the device runs (or is switched off on purpose), else the reason
        why it could not be started. Existing HA entities are kept and updated in place.
        """
        if self.state_dir is None:
            return "Kein Konfigurationsordner – Neustart nötig"
        try:
            cfg = load_config(self.state_dir / "devices.yaml")
        except ConfigError as err:
            return str(err)
        lib = load_profiles([BUNDLED_PROFILE_DIR, self.state_dir / "profiles"], quiet=True)
        dev = next((d for d in cfg.devices if d.id == device_id), None)
        was_running = await self.halt(device_id)
        if dev is None:
            self.publisher.remove_device(device_id)
            return None
        problem = check_devices(cfg, lib).get(device_id)
        profile = lib.get(dev.profile)
        if problem is not None or not dev.enabled or profile is None:
            if was_running:
                self.publisher.publish_availability(device_id, False)
            if problem is not None:
                log.error("Gerät %r deaktiviert: %s", device_id, problem)
            else:
                log.info("Gerät %r ist abgeschaltet (enabled: false)", device_id)
            return problem
        self.start(cfg, dev, profile)
        log.info("Gerät %r (%s) neu geladen: Profil %r", dev.id, dev.name, dev.profile)
        return None

    def all_tasks(self) -> list[asyncio.Task[Any]]:
        return [t for group in self.tasks.values() for t in group]


async def run_gateway(
    cfg: AppConfig,
    devices: list[tuple[DeviceConfig, Profile]],
    stop: asyncio.Event,
    state_dir: Path | None = None,
    dry_run: bool = True,
    web: WebSettings | None = None,
    library: ProfileLibrary | None = None,
) -> None:
    """Run pollers, MQTT publisher, command handling and watchdogs until `stop` is set.

    state_dir holds state.json (write lock) and audit.log; None = nothing on disk.
    """
    lock = WriteLock(state_dir / "state.json" if state_dir else None, configured=cfg.write_lock)
    audit = AuditLog(state_dir / "audit.log" if state_dir else None)
    publisher = MqttPublisher(cfg.mqtt, [], write_lock=lock.active, dry_run=dry_run)
    contexts: dict[str, DeviceContext] = {}
    guard = WriteGuard(
        contexts,
        lock,
        audit,
        publisher,
        dry_run=dry_run,
        on_result=lambda r: publisher.publish_result(r.device, r.point, r.as_payload()),
    )
    CommandHandler(publisher, guard, lock)
    runtime = DeviceRuntime(publisher, guard, contexts, stop, state_dir)

    if dry_run:
        log.info("DRY-RUN aktiv: Schreibbefehle werden geprüft, aber NICHT geschrieben")
    else:
        log.warning("ACHTUNG: DRY_RUN=0 – Schreibbefehle werden auf die Geräte geschrieben")
    if lock.active:
        log.warning("Schreibschutz ist aktiv – alle Schreibbefehle werden abgelehnt")

    tasks = [asyncio.create_task(publisher.run(stop), name="mqtt")]
    for dev, profile in devices:
        runtime.start(cfg, dev, profile, announce=False)
    if web is not None:
        web_state = WebState(
            devices=contexts,
            guard=guard,
            lock=lock,
            dry_run=dry_run,
            audit_path=audit.path,
            password=web.password,
            mqtt_connected=lambda: publisher.connected,
            library=library,
            ingress=web.ingress,
            config_dir=state_dir,
            remove_device=runtime.remove,
            sync_device=runtime.sync,
        )
        tasks.append(
            asyncio.create_task(serve_web(web_state, web.host, web.port, stop), name="web")
        )
    log.info(
        "modbridge läuft: %d Gerät(e), MQTT %s:%d", len(contexts), cfg.mqtt.host, cfg.mqtt.port
    )
    try:
        await stop.wait()
    except asyncio.CancelledError:  # Ctrl+C on Windows cancels the main task
        stop.set()
    log.info("modbridge wird beendet …")
    tasks += runtime.all_tasks()
    _, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_TIMEOUT)
    for task in pending:
        task.cancel()
    for task in tasks:
        if task.done() and not task.cancelled() and task.exception():
            log.error("Task %s beendet mit Fehler: %r", task.get_name(), task.exception())
    audit.close()


async def _main_async(
    cfg: AppConfig,
    devices: list[tuple[DeviceConfig, Profile]],
    state_dir: Path,
    dry_run: bool,
    web: WebSettings | None,
    library: ProfileLibrary | None = None,
) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, AttributeError):  # not on Windows
            loop.add_signal_handler(sig, stop.set)
    await run_gateway(
        cfg, devices, stop, state_dir=state_dir, dry_run=dry_run, web=web, library=library
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="modbridge", description="Modbus-TCP-↔-MQTT-Gateway")
    parser.add_argument("--check", action="store_true", help="Nur Konfiguration und Profile prüfen")
    args = parser.parse_args(argv)

    load_env_file()
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if addon.is_app():
        addon.prepare_environment()
        logging.getLogger().setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    logging.getLogger("pymodbus").setLevel(logging.CRITICAL)  # we log connection problems ourselves

    cdir = config_dir()
    try:
        cfg = load_config(cdir / "devices.yaml")
    except ConfigError as err:
        log.error("%s", err)
        if not (cdir / "devices.yaml").exists():
            log.error("Tipp: config/devices.example.yaml nach %s/devices.yaml kopieren", cdir)
        return 1

    lib = load_profiles([BUNDLED_PROFILE_DIR, cdir / "profiles"])
    log.info("%d Profil(e) geladen, %d fehlerhaft", len(lib.profiles), len(lib.errors))
    devices = active_devices(cfg, lib)

    if args.check:
        log.info("Konfiguration geprüft.")
        return 0
    if not devices:
        # keep running: web UI (scanner, explorer) is useful to set up the first device
        log.warning("Kein aktives Gerät – modbridge läuft nur mit Web-UI (Geräte in devices.yaml)")

    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None  # for aiomqtt
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(
            _main_async(cfg, devices, cdir, dry_run_from_env(), web_from_env(), lib),
            loop_factory=loop_factory,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
