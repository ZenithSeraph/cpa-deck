"""Pool directory and shared administrator permission helpers."""

import copy

from . import pool_registry


def active_directory(registry):
    return {
        pool["slug"]: {**pool, "id": str(pool["port"]), "name": pool_registry.display_name(pool)}
        for pool in registry["pools"]
        if pool["enabled"]
    }


REGISTRY = pool_registry.runtime_registry()
POOLS = active_directory(REGISTRY)


class PolicyError(ValueError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PolicyError("Duplicate JSON field")
        result[key] = value
    return result


def canonical_pool(value):
    text = str(value or "").strip().casefold()
    return next((slug for slug, cfg in POOLS.items() if text in (slug, cfg["id"])), None)


def can_admin(principal, pool):
    slug = canonical_pool(pool)
    return bool(
        principal
        and principal.get("enabled") is True
        and slug
        and (principal["globalAdmin"] or principal["poolRoles"].get(slug) == "admin")
    )


def admin_pools(principal):
    return [copy.deepcopy(cfg) for slug, cfg in POOLS.items() if can_admin(principal, slug)]
