#!/usr/bin/env python3
"""
Pi Control Panel - Agent

The Pi Agent runs as a systemd service on the Raspberry Pi and provides:
- Resource discovery (systemd, network, devices)
- Telemetry collection (CPU, memory, disk, network, temperature)
- Job execution (backup, restore, update, cleanup)
- MQTT bridge for ESP devices
- Unix socket RPC for Panel API communication

Usage:
    python3 pi-agent.py [--config CONFIG_PATH]
"""

import asyncio
import argparse
import signal
import sys
import shlex
import time
from pathlib import Path

import structlog
import yaml

from rpc.socket_server import SocketServer
from providers import ProviderManager
from telemetry.collector import TelemetryCollector
from jobs.runner import JobRunner
from jobs.handlers import register_builtin_handlers
from mqtt.bridge import MQTTBridge
from mqtt.provisioning import MQTTProvisioner
from bluetooth_manager import BluetoothManager
from event_monitor import EventMonitor

# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer()
    ],
    wrapper_class=structlog.stdlib.BoundLogger,
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger(__name__)


class PiAgent:
    """Main Pi Agent application."""
    
    def __init__(self, config_path: str = "config.yaml"):
        self.config = self._load_config(config_path)
        self.running = False
        self._shutdown_event = asyncio.Event()
        self._background_tasks = []
        
        # Initialize components
        self.provider_manager = ProviderManager(self.config)
        self.telemetry_collector = TelemetryCollector(self.config)
        self.job_runner = JobRunner(self.config)
        self.job_handlers = register_builtin_handlers(self.job_runner, self.config)
        self.mqtt_bridge = MQTTBridge(self.config) if self.config.get("mqtt", {}).get("enabled") else None
        self.mqtt_provisioner = MQTTProvisioner(self.config)
        self.bluetooth_manager = BluetoothManager()
        self.event_monitor = EventMonitor(self.provider_manager.discover)
        # Initialize components
        socket_config = self.config.get("socket", {})
        self.socket_server = SocketServer(
            socket_path=socket_config.get("path"),
            handler=self._handle_rpc,
            permissions=socket_config.get("permissions", "0660"),
            group=socket_config.get("group")
        )
    
    def _load_config(self, config_path: str) -> dict:
        """Load configuration from YAML file."""
        path = Path(config_path)
        if not path.exists():
            logger.warning("Config file not found, using defaults", path=config_path)
            return self._default_config()
        
        with open(path, "r") as f:
            config = yaml.safe_load(f)
        
        logger.info("Configuration loaded", path=config_path)
        return config
    
    def _default_config(self) -> dict:
        """Return default configuration."""
        return {
            "agent": {"name": "pi-agent", "version": "1.0.0"},
            "socket": {"path": "/run/pi-agent/agent.sock", "permissions": "0660"},
            "discovery": {"interval": 30, "providers": ["systemd"]},
            "telemetry": {"interval": 30, "db_path": "/var/lib/pi-control/telemetry.db"},
            "health": {"interval": 10},
            "jobs": {"max_concurrent": 2, "default_timeout": 600},
            "mqtt": {"enabled": False},
            "logging": {"level": "INFO"},
        }
    
    async def _storage_inventory(self):
        from storage import discover_block_devices
        return await asyncio.to_thread(discover_block_devices)

    async def _handle_rpc(self, method: str, params: dict) -> dict:
        """Handle RPC requests from Panel API."""
        logger.debug("RPC request received", method=method)
        
        handlers = {
            # Discovery
            "discovery.snapshot": self.provider_manager.get_snapshot,
            "discovery.refresh": self.provider_manager.refresh,
            
            # Resource actions
            "resource.action": self.provider_manager.execute_action,
            "resource.logs": self.provider_manager.get_logs,
            "resource.stats": self.provider_manager.get_stats,
            "resource.dependencies": self.provider_manager.get_service_dependencies,
            
            # Telemetry
            "telemetry.current": self.telemetry_collector.get_current,
            "telemetry.query": self.telemetry_collector.query,
            
            # Jobs
            "job.run": self.job_runner.run_job,
            "job.status": self.job_runner.get_status,
            "job.list": self.job_runner.list_jobs,
            "job.cancel": self.job_runner.cancel_job,
            "job.logs": self.job_runner.get_logs,
            "backup.inspect": self._inspect_backup,
            "backup.key.export": self._export_backup_key,
            "backup.key.import": self._import_backup_key,
            "mqtt.status": self._mqtt_status,
            "mqtt.ensure": self._mqtt_ensure,
            "mqtt.provision": self._mqtt_provision,
            "mqtt.rotate": self._mqtt_rotate,
            "mqtt.revoke": self._mqtt_revoke,
            
            # System
            "system.info": self._get_system_info,
            "system.health": self._get_health,
            
            # Network
            "network.interfaces": self.provider_manager.get_network_interfaces,
            "network.wifi.toggle": self.provider_manager.toggle_wifi,
            "network.wifi.scan": self.provider_manager.scan_wifi,
            "network.wifi.status": self.provider_manager.wifi_status,
            "network.wifi.connect": self.provider_manager.wifi_connect,
            "network.wifi.disconnect": self.provider_manager.wifi_disconnect,
            "network.interface.enable": self._interface_enable,
            "network.interface.disable": self._interface_disable,
            "network.interface.restart": self._interface_restart,
            "network.checkpoint.confirm": self.provider_manager.confirm_network_checkpoint,
            "network.checkpoint.rollback": self.provider_manager.rollback_network_checkpoint,
            "network.bluetooth.status": self.bluetooth_manager.status,
            "network.bluetooth.scan": self.bluetooth_manager.scan,
            "network.bluetooth.enable": self._bluetooth_enable,
            "network.bluetooth.disable": self._bluetooth_disable,
            "network.bluetooth.pair": self.bluetooth_manager.pair,
            "network.bluetooth.trust": self.bluetooth_manager.trust,
            "network.bluetooth.connect": self.bluetooth_manager.connect,
            "network.bluetooth.disconnect": self.bluetooth_manager.disconnect,
            "network.bluetooth.remove": self.bluetooth_manager.remove,
            "network.connectivity.check": self._check_connectivity,
            "network.dns.get": self._get_dns_config,
            "system.execute": self._execute_command,
            
            # Devices
            "storage.list": self._storage_inventory,
            "devices.list": self.provider_manager.get_devices,
            "devices.command": self._send_device_command,
        }
        
        handler = handlers.get(method)
        if not handler:
            return {"error": f"Unknown method: {method}"}
        
        try:
            result = await handler(**params) if params else await handler()
            if hasattr(result, "to_dict") and callable(result.to_dict):
                result = result.to_dict()
            return {"result": result}
        except Exception as e:
            logger.exception("RPC handler error", method=method, error=str(e))
            return {"error": str(e)}

    async def _inspect_backup(self, backup_path: str) -> dict:
        bundle = self.job_handlers["backup"].bundle
        return await asyncio.to_thread(bundle.inspect, Path(backup_path))

    async def _export_backup_key(self) -> dict:
        bundle = self.job_handlers["backup"].bundle
        return {"key": bundle.export_key()}

    async def _import_backup_key(self, key: str, replace: bool = False) -> dict:
        bundle = self.job_handlers["backup"].bundle
        bundle.import_key(key, replace=replace)
        return {"imported": True}

    async def _mqtt_status(self) -> dict:
        return await asyncio.to_thread(self.mqtt_provisioner.status)

    async def _mqtt_ensure(self) -> dict:
        return await asyncio.to_thread(self.mqtt_provisioner.ensure_broker)

    async def _mqtt_provision(self, device_id: str, name: str = "") -> dict:
        return await asyncio.to_thread(self.mqtt_provisioner.provision, device_id, name)

    async def _mqtt_rotate(self, device_id: str) -> dict:
        return await asyncio.to_thread(self.mqtt_provisioner.rotate, device_id)

    async def _mqtt_revoke(self, device_id: str) -> dict:
        return await asyncio.to_thread(self.mqtt_provisioner.revoke, device_id)
    
    async def _get_system_info(self) -> dict:
        """Get system information."""
        import platform
        import psutil
        
        return {
            "hostname": platform.node(),
            "platform": platform.platform(),
            "python_version": platform.python_version(),
            "agent_version": self.config["agent"]["version"],
            "uptime_seconds": int(time.time() - psutil.boot_time()),
            "cpu_count": psutil.cpu_count(),
            "memory_total_mb": psutil.virtual_memory().total // (1024 * 1024),
        }
    
    async def _get_health(self) -> dict:
        """Get agent health status."""
        return {
            "status": "healthy",
            "components": {
                "socket_server": self.socket_server.is_running,
                "provider_manager": self.provider_manager.is_healthy,
                "telemetry_collector": self.telemetry_collector.is_running,
                "job_runner": self.job_runner.is_healthy,
                "mqtt_bridge": self.mqtt_bridge.is_connected if self.mqtt_bridge else None,
            }
        }
    
    async def _send_device_command(self, device_id: str, command: str, payload: dict = None) -> dict:
        """Send command to device via MQTT."""
        if not self.mqtt_bridge:
            return {"error": "MQTT bridge not enabled"}
        
        return await self.mqtt_bridge.send_command(device_id, command, payload)

    async def _execute_command(self, command: str, timeout: int = 30) -> dict:
        """Execute a command on the host (used by admin console)."""
        if not command or not command.strip():
            return {"exit_code": 1, "output": "", "error": "Empty command"}

        args = shlex.split(command)
        if not args:
            return {"exit_code": 1, "output": "", "error": "Invalid command"}

        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT
            )
            try:
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                return {"exit_code": 124, "output": "", "error": "Command timed out"}

            output = stdout.decode("utf-8", errors="replace") if stdout else ""
            return {"exit_code": proc.returncode or 0, "output": output}
        except Exception as e:
            return {"exit_code": 1, "output": "", "error": str(e)}

    async def _interface_enable(self, interface: str) -> dict:
        """Enable a network interface."""
        return await self.provider_manager.toggle_interface(interface, True)

    async def _interface_disable(self, interface: str, rollback_seconds: int = 0) -> dict:
        """Disable a network interface with optional rollback."""
        return await self.provider_manager.toggle_interface(interface, False, rollback_seconds=rollback_seconds)

    async def _interface_restart(self, interface: str) -> dict:
        """Restart a network interface."""
        return await self.provider_manager.restart_interface(interface)

    async def _bluetooth_enable(self) -> dict:
        return await self.bluetooth_manager.power(True)

    async def _bluetooth_disable(self) -> dict:
        return await self.bluetooth_manager.power(False)

    async def _check_connectivity(self) -> dict:
        """Check LAN/internet/DNS connectivity."""
        async def _run(cmd: list) -> tuple[int, str]:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT
            )
            stdout, _ = await proc.communicate()
            return proc.returncode, stdout.decode("utf-8", errors="replace") if stdout else ""

        internet = False
        dns = False
        latency_ms = None

        rc, out = await _run(["ping", "-c", "1", "-W", "2", "1.1.1.1"])
        if rc == 0:
            internet = True
            for part in out.split():
                if part.startswith("time="):
                    try:
                        latency_ms = float(part.replace("time=", "").replace("ms", ""))
                    except ValueError:
                        pass

        rc, _ = await _run(["getent", "hosts", "example.com"])
        if rc == 0:
            dns = True

        rc, _ = await _run(["ip", "link", "show", "tailscale0"])
        tailscale = rc == 0

        return {
            "lan": True,
            "internet": internet,
            "dns": dns,
            "tailscale": tailscale,
            "latency_ms": latency_ms or 0
        }

    async def _get_dns_config(self) -> dict:
        """Read DNS configuration from resolv.conf."""
        servers = []
        search = []
        try:
            with open("/etc/resolv.conf", "r") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("nameserver"):
                        parts = line.split()
                        if len(parts) >= 2:
                            servers.append(parts[1])
                    elif line.startswith("search"):
                        parts = line.split()
                        search.extend(parts[1:])
        except Exception:
            pass

        return {
            "primary": servers[0] if servers else None,
            "secondary": servers[1] if len(servers) > 1 else None,
            "search_domains": search
        }
    
    async def _discovery_loop(self):
        """Run discovery at configured interval."""
        interval = self.config["discovery"]["interval"]
        
        while self.running:
            try:
                await self.provider_manager.discover()
                logger.debug("Discovery completed")
            except Exception as e:
                logger.exception("Discovery error", error=str(e))
            
            await asyncio.sleep(interval)
    
    async def _health_beacon_loop(self):
        """Send health beacons at configured interval."""
        interval = self.config["health"]["interval"]
        
        while self.running:
            try:
                health = await self._get_health()
                logger.debug("Health beacon", status=health["status"])
                # TODO: POST to Panel API health endpoint
            except Exception as e:
                logger.exception("Health beacon error", error=str(e))
            
            await asyncio.sleep(interval)
    
    async def start(self):
        """Start the Pi Agent."""
        logger.info("Starting Pi Agent", version=self.config["agent"]["version"])
        self.running = True
        
        # Start components
        await self.socket_server.start()
        await self.provider_manager.start()
        await self.telemetry_collector.start()
        await self.job_runner.start()
        await self.event_monitor.start()

        mqtt_ready = not self.config.get("mqtt", {}).get("provisioning_enabled", True)
        if self.config.get("mqtt", {}).get("provisioning_enabled", True):
            try:
                await asyncio.to_thread(self.mqtt_provisioner.ensure_broker)
                mqtt_ready = True
            except Exception as exc:
                logger.warning("MQTT broker provisioning unavailable", error=str(exc))
        
        if self.mqtt_bridge and mqtt_ready:
            await self.mqtt_bridge.start()
        
        # Start background loops
        self._background_tasks = [
            asyncio.create_task(self._discovery_loop()),
            asyncio.create_task(self._health_beacon_loop()),
        ]
        
        logger.info("Pi Agent started successfully")
        
        # Wait for shutdown signal
        await self._shutdown_event.wait()
    
    async def stop(self):
        """Stop the Pi Agent gracefully."""
        logger.info("Stopping Pi Agent")
        self.running = False

        for task in self._background_tasks:
            task.cancel()
        await asyncio.gather(*self._background_tasks, return_exceptions=True)
        self._background_tasks.clear()

        # Stop components
        if self.mqtt_bridge:
            try:
                await asyncio.wait_for(self.mqtt_bridge.stop(), timeout=3)
            except asyncio.TimeoutError:
                logger.warning("Component shutdown timed out", component="MQTTBridge")

        for component in (
            self.event_monitor,
            self.job_runner,
            self.telemetry_collector,
            self.provider_manager,
            self.socket_server,
        ):
            try:
                await asyncio.wait_for(component.stop(), timeout=3)
            except asyncio.TimeoutError:
                logger.warning("Component shutdown timed out", component=type(component).__name__)
        
        self._shutdown_event.set()
        logger.info("Pi Agent stopped")
    
    def handle_signal(self, signum, frame):
        """Handle shutdown signals."""
        logger.info("Received signal", signal=signum)
        self._shutdown_event.set()


async def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Pi Control Panel Agent")
    parser.add_argument(
        "--config", "-c",
        default="config.yaml",
        help="Path to configuration file"
    )
    args = parser.parse_args()
    
    agent = PiAgent(config_path=args.config)
    
    # Register signal handlers on the active event loop.
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, agent._shutdown_event.set)
    loop.add_signal_handler(signal.SIGINT, agent._shutdown_event.set)
    
    try:
        await agent.start()
    except Exception as e:
        logger.exception("Agent failed", error=str(e))
        sys.exit(1)
    finally:
        await agent.stop()


if __name__ == "__main__":
    asyncio.run(main())
