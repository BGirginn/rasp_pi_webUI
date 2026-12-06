"""
Pi Agent - Provider Manager

Manages all resource providers and coordinates discovery, actions, and state.
"""

import asyncio
import hashlib
import json
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Dict, List, Optional

import structlog

from .base import BaseProvider, Resource, ActionResult

logger = structlog.get_logger(__name__)


class ProviderManager:
    """Manages all resource providers."""
    
    def __init__(self, config: dict):
        self.config = config
        self._providers: Dict[str, BaseProvider] = {}
        self._resources: Dict[str, Resource] = {}
        self._last_snapshot_hash: Optional[str] = None
        self._lock = asyncio.Lock()
        self._devices_cache: Optional[List[Dict]] = None
        self._devices_cache_expires_at: float = 0.0
        self._devices_cache_ttl: float = float(config.get("discovery", {}).get("devices_cache_ttl", 3))
        self._devices_snapshot_ready: bool = False
        self._devices_cache_lock = asyncio.Lock()
    
    @property
    def is_healthy(self) -> bool:
        """Check if all providers are healthy."""
        if not self._providers:
            return False
        return all(p.is_healthy for p in self._providers.values())
    
    async def start(self) -> None:
        """Initialize and start all configured providers."""
        enabled_providers = self.config.get("discovery", {}).get("providers", [])
        logger.info("Starting providers", providers=enabled_providers)
        
        for provider_name in enabled_providers:
            try:
                provider = self._create_provider(provider_name)
                if provider:
                    await provider.start()
                    self._providers[provider_name] = provider
                    logger.info("Provider started", provider=provider_name)
            except Exception as e:
                logger.exception("Failed to start provider", provider=provider_name, error=str(e))
        
        # Initial discovery
        await self.discover()
    
    async def stop(self) -> None:
        """Stop all providers."""
        logger.info("Stopping providers")
        
        for name, provider in self._providers.items():
            try:
                await provider.stop()
                logger.info("Provider stopped", provider=name)
            except Exception as e:
                logger.exception("Error stopping provider", provider=name, error=str(e))
        
        self._providers.clear()
    
    def _create_provider(self, name: str) -> Optional[BaseProvider]:
        """Create a provider instance by name."""
        # Import providers dynamically to avoid circular imports
        if name == "systemd":
            from .systemd_provider import SystemdProvider
            return SystemdProvider(self.config)
        elif name == "network":
            from .network_provider import NetworkProvider
            return NetworkProvider(self.config)
        elif name == "devices":
            from .devices_provider import DevicesProvider
            return DevicesProvider(self.config)
        else:
            logger.warning("Unknown provider", provider=name)
            return None
    
    async def discover(self) -> List[Resource]:
        """Run discovery on all providers."""
        async with self._lock:
            all_resources = []
            
            for name, provider in self._providers.items():
                try:
                    resources = await provider.discover()
                    all_resources.extend(resources)
                    logger.debug("Provider discovery complete", provider=name, count=len(resources))
                except Exception as e:
                    logger.exception("Discovery failed", provider=name, error=str(e))
            
            # Update resource cache
            self._resources = {r.id: r for r in all_resources}
            self._refresh_devices_cache_from_resources()
            self._devices_snapshot_ready = True
            
            return all_resources
    
    async def refresh(self) -> Dict[str, Any]:
        """Force refresh discovery and return snapshot."""
        await self.discover()
        return await self.get_snapshot()
    
    async def get_snapshot(self) -> Dict[str, Any]:
        """Get current resource snapshot with change detection."""
        resources = [r.to_dict() for r in self._resources.values()]
        
        # Calculate hash for change detection
        content = json.dumps(resources, sort_keys=True)
        current_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
        
        changed = current_hash != self._last_snapshot_hash
        self._last_snapshot_hash = current_hash
        
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "hash": current_hash,
            "changed": changed,
            "resources": resources,
            "counts": {
                "total": len(resources),
                "by_class": self._count_by_class(),
                "by_provider": self._count_by_provider(),
                "by_state": self._count_by_state(),
            }
        }
    
    def _count_by_class(self) -> Dict[str, int]:
        """Count resources by class."""
        counts = {}
        for r in self._resources.values():
            key = r.resource_class.value
            counts[key] = counts.get(key, 0) + 1
        return counts
    
    def _count_by_provider(self) -> Dict[str, int]:
        """Count resources by provider."""
        counts = {}
        for r in self._resources.values():
            counts[r.provider] = counts.get(r.provider, 0) + 1
        return counts
    
    def _count_by_state(self) -> Dict[str, int]:
        """Count resources by state."""
        counts = {}
        for r in self._resources.values():
            key = r.state.value
            counts[key] = counts.get(key, 0) + 1
        return counts
    
    async def execute_action(
        self,
        resource_id: str,
        action: str,
        params: Optional[Dict] = None
    ) -> ActionResult:
        """Execute an action on a resource."""
        resource = self._resources.get(resource_id)
        if not resource and resource_id.endswith(".service"):
            provider = self._providers.get("systemd")
            if provider:
                resource = await provider.get_resource(resource_id)
                if resource:
                    self._resources[resource.id] = resource
        if not resource:
            return ActionResult(
                success=False,
                message=f"Resource not found: {resource_id}",
                error="NOT_FOUND"
            )
        
        # Check if action is allowed for this resource class
        provider = self._providers.get(resource.provider)
        if not provider:
            return ActionResult(
                success=False,
                message=f"Provider not available: {resource.provider}",
                error="PROVIDER_UNAVAILABLE"
            )
        
        allowed_actions = provider.get_allowed_actions(resource.resource_class)
        if action not in allowed_actions:
            return ActionResult(
                success=False,
                message=f"Action '{action}' not allowed for {resource.resource_class.value} resources",
                error="ACTION_NOT_ALLOWED"
            )
        
        # Execute action
        logger.info("Executing action", resource_id=resource_id, action=action)
        result = await provider.execute_action(resource_id, action, params)

        if resource.provider == "systemd" and result.success:
            refreshed = await provider.get_resource(resource_id)
            if refreshed:
                self._resources[resource_id] = refreshed

        if resource.provider == "devices" and result.success:
            self._invalidate_devices_cache()
            invalidate = getattr(provider, "_invalidate_discovery_cache", None)
            if callable(invalidate):
                invalidate()

        return result
    
    async def get_logs(
        self,
        resource_id: str,
        tail: int = 100,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None
    ) -> List[str]:
        """Get logs for a resource."""
        resource = self._resources.get(resource_id)
        if not resource:
            return []
        
        provider = self._providers.get(resource.provider)
        if not provider:
            return []
        
        return await provider.get_logs(resource_id, tail, since, until)
    
    async def get_stats(self, resource_id: str) -> Optional[Dict]:
        """Get stats for a resource."""
        resource = self._resources.get(resource_id)
        if not resource:
            return None
        
        provider = self._providers.get(resource.provider)
        if not provider:
            return None
        
        return await provider.get_stats(resource_id)

    async def get_service_dependencies(self, resource_id: str) -> Dict:
        provider = self._providers.get("systemd")
        if not provider:
            raise RuntimeError("Systemd provider not available")
        return await provider.get_dependency_graph(resource_id)
    
    async def toggle_interface(self, interface: str, enable: bool, rollback_seconds: int = 0) -> Dict:
        """Toggle a network interface."""
        provider = self._providers.get("network")
        if not provider:
            return ActionResult(success=False, message="Network provider not available").to_dict()
        
        action = "enable" if enable else "disable"
        # Pass rollback_seconds in params if needed, though NetworkProvider might not use it yet
        params = {"rollback_seconds": rollback_seconds} if rollback_seconds > 0 else {}
        
        result = await provider.execute_action(interface, action, params)
        return result.to_dict()
    
    async def restart_interface(self, interface: str) -> Dict:
        """Restart a network interface."""
        provider = self._providers.get("network")
        if not provider:
            return ActionResult(success=False, message="Network provider not available").to_dict()
        
        result = await provider.execute_action(interface, "restart")
        return result.to_dict()

    async def get_network_interfaces(self) -> List[Dict]:
        """Get network interfaces from network provider."""
        provider = self._providers.get("network")
        if not provider:
            return []

        # Fast path: use last discovery snapshot if available.
        cached = [r for r in self._resources.values() if r.provider == "network"]
        if cached:
            return [self._network_interface_dict(resource) for resource in cached]

        resources = await provider.discover()
        for resource in resources:
            self._resources[resource.id] = resource
        return [self._network_interface_dict(resource) for resource in resources]

    @staticmethod
    def _network_interface_dict(resource: Resource) -> Dict:
        metadata = resource.metadata or {}
        return {
            "name": resource.name,
            "type": metadata.get("interface_type", "ethernet"),
            "status": metadata.get("status", resource.state.value),
            "mac": metadata.get("mac"),
            "ip": metadata.get("ip"),
            "subnet_mask": metadata.get("subnet_mask"),
            "gateway": metadata.get("gateway"),
            "rx_bytes": metadata.get("rx_bytes", 0),
            "tx_bytes": metadata.get("tx_bytes", 0),
            "speed_mbps": metadata.get("speed_mbps"),
        }

    async def confirm_network_checkpoint(self, checkpoint_id: str) -> Dict:
        provider = self._providers.get("network")
        if not provider:
            return ActionResult(success=False, message="Network provider not available").to_dict()
        result = await provider.execute_action(
            "wlan0", "checkpoint_confirm", {"checkpoint_id": checkpoint_id}
        )
        return result.to_dict()

    async def rollback_network_checkpoint(self, checkpoint_id: str) -> Dict:
        provider = self._providers.get("network")
        if not provider:
            return ActionResult(success=False, message="Network provider not available").to_dict()
        result = await provider.execute_action(
            "wlan0", "checkpoint_rollback", {"checkpoint_id": checkpoint_id}
        )
        return result.to_dict()
    
    async def toggle_wifi(self, enable: bool, rollback_seconds: int = 0) -> Dict:
        """Toggle WiFi interface."""
        provider = self._providers.get("network")
        if not provider:
            return ActionResult(success=False, message="Network provider not available").to_dict()
        
        action = "enable" if enable else "disable"
        params = {"rollback_seconds": rollback_seconds} if rollback_seconds > 0 else {}
        result = await provider.execute_action("wlan0", action, params)
        return result.to_dict()
    
    async def wifi_status(self) -> Dict:
        """Get WiFi status."""
        provider = self._providers.get("network")
        if not provider:
            return {"connected": False, "radio_enabled": False}
        
        result = await provider.execute_action("wlan0", "status")
        return result.data if result.success else {"connected": False, "radio_enabled": False}
    
    async def wifi_connect(self, ssid: str, password: str = None, hidden: bool = False) -> Dict:
        """Connect to WiFi network."""
        provider = self._providers.get("network")
        if not provider:
            return ActionResult(success=False, message="Network provider not available").to_dict()
        
        result = await provider.execute_action("wlan0", "connect", {"ssid": ssid, "password": password, "hidden": hidden})
        return result.to_dict()
    
    async def wifi_disconnect(self) -> Dict:
        """Disconnect from WiFi."""
        provider = self._providers.get("network")
        if not provider:
            return ActionResult(success=False, message="Network provider not available").to_dict()
        
        result = await provider.execute_action("wlan0", "disconnect")
        return result.to_dict()

    async def scan_wifi(self) -> List[Dict]:
        """Scan for WiFi networks."""
        provider = self._providers.get("network")
        if not provider:
            return []
        
        result = await provider.execute_action("wlan0", "scan")
        return result.data.get("networks", []) if result.success else []
    
    async def get_devices(self) -> List[Dict]:
        """Get hardware devices."""
        provider = self._providers.get("devices")
        if not provider:
            return []

        now = monotonic()
        if self._devices_cache is not None and now < self._devices_cache_expires_at:
            return self._devices_cache

        async with self._devices_cache_lock:
            now = monotonic()
            if self._devices_cache is not None and now < self._devices_cache_expires_at:
                return self._devices_cache

            resources = await provider.discover()
            for resource_id in [key for key, item in self._resources.items() if item.provider == "devices"]:
                self._resources.pop(resource_id, None)
            self._resources.update({resource.id: resource for resource in resources})
            self._devices_cache = [self._device_dict(provider, r) for r in resources]
            self._devices_cache_expires_at = monotonic() + self._devices_cache_ttl
            self._devices_snapshot_ready = True
            return self._devices_cache

    def _refresh_devices_cache_from_resources(self) -> None:
        """Keep device cache in sync with latest discovery snapshot."""
        provider = self._providers.get("devices")
        snapshot_devices = [
            self._device_dict(provider, resource)
            for resource in self._resources.values()
            if resource.provider == "devices"
        ]
        self._devices_cache = snapshot_devices
        self._devices_cache_expires_at = monotonic() + self._devices_cache_ttl

    @staticmethod
    def _device_dict(provider: Optional[BaseProvider], resource: Resource) -> Dict:
        payload = resource.to_dict()
        metadata = resource.metadata or {}
        payload["storage"] = metadata.get("storage")
        if metadata.get("is_storage") and metadata.get("storage"):
            disk = metadata["storage"]
            manageable = not disk.get("system") and disk.get("transport", "usb") == "usb" and disk.get("removable", True)
            payload["allowed_actions"] = ["mount", "unmount", "eject"] if manageable else []
        elif resource.type == "esp":
            payload["allowed_actions"] = ["command"]
        else:
            payload["allowed_actions"] = []
        return payload

    def _invalidate_devices_cache(self) -> None:
        """Force device list recomputation on the next request."""
        self._devices_cache_expires_at = 0.0
        self._devices_snapshot_ready = False
