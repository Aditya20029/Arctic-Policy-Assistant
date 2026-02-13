"""
Plugin / Extension System
Registry for dynamically loading pipeline components.
"""

import logging
from typing import Dict, Any, Callable, Optional, Type

logger = logging.getLogger(__name__)


class PluginRegistry:
    """Registry for pipeline plugins and extensions."""

    def __init__(self):
        self._plugins: Dict[str, Dict[str, Any]] = {}

    def register(self, name: str, plugin_class: Type, description: str = "") -> None:
        """Register a plugin by name."""
        if name in self._plugins:
            logger.warning(f"Plugin '{name}' already registered — overwriting")
        self._plugins[name] = {
            "class": plugin_class,
            "description": description,
        }
        logger.info(f"Registered plugin: {name}")

    def get(self, name: str) -> Optional[Type]:
        """Get a registered plugin class by name."""
        entry = self._plugins.get(name)
        return entry["class"] if entry else None

    def list_plugins(self) -> Dict[str, str]:
        """List all registered plugins."""
        return {name: info["description"] for name, info in self._plugins.items()}

    def create(self, name: str, **kwargs) -> Any:
        """Instantiate a registered plugin."""
        cls = self.get(name)
        if cls is None:
            raise KeyError(f"Plugin '{name}' not found in registry")
        return cls(**kwargs)


# Global registry singleton
registry = PluginRegistry()
