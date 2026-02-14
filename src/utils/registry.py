"""
Plugin / Extension Registry
Simple category-based registry for pipeline components.
"""

from typing import Dict, Any, Optional, Type, List


class Registry:
    """
    Category-based plugin registry.

    Usage:
        registry = Registry()

        @registry.register("extractor", "llm_openai")
        class OpenAIExtractor:
            ...

        cls = registry.get("extractor", "llm_openai")
    """

    def __init__(self):
        self._store: Dict[str, Dict[str, Type]] = {}

    def register(self, category: str, name: str):
        """
        Decorator that registers a class under category/name.

        Args:
            category: The plugin category (e.g., "extractor", "embedder").
            name: The plugin name within the category.

        Returns:
            Decorator that registers the class and returns it unchanged.
        """
        def decorator(cls):
            self._store.setdefault(category, {})[name] = cls
            return cls
        return decorator

    def get(self, category: str, name: str) -> Optional[Type]:
        """Retrieve a registered class by category and name."""
        return self._store.get(category, {}).get(name)

    def list_category(self, category: str) -> List[str]:
        """List all registered names within a category."""
        return list(self._store.get(category, {}).keys())

    def list_categories(self) -> List[str]:
        """List all registered categories."""
        return list(self._store.keys())

    def create(self, category: str, name: str, *args, **kwargs) -> Any:
        """Instantiate a registered class by category and name."""
        cls = self.get(category, name)
        if cls is None:
            raise KeyError(f"No plugin '{name}' in category '{category}'")
        return cls(*args, **kwargs)


# Singleton instance used across the pipeline
registry = Registry()
