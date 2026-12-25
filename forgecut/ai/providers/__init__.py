"""Every file in this folder is one AI service. It is found by itself."""

import importlib
import pkgutil
from functools import cache

from ..provider import Provider


@cache
def all_providers() -> dict[str, type[Provider]]:
    found: list[type[Provider]] = []
    for module in pkgutil.iter_modules(__path__):
        parts = vars(importlib.import_module(f"{__name__}.{module.name}")).values()
        found += [p for p in parts if isinstance(p, type) and issubclass(p, Provider) and p.id and p.__module__.endswith(f".{module.name}")]
    return {p.id: p for p in sorted(found, key=lambda p: (p.order, p.name))}
