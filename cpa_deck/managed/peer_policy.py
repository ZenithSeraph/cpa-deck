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
    if text in POOLS:
        return text
    return next((slug for slug, cfg in POOLS.items() if text == cfg["id"]), None)


def can_admin(principal, pool):
    slug = canonical_pool(pool)
    return bool(
        principal
        and principal.get("enabled") is True
        and slug
        and (principal["globalAdmin"] or principal["poolRoles"].get(slug) == "admin")
    )


def admin_slugs(principal, *, directory=None):
    """Only enabled directory keys, in directory order. No configuration copies for routing."""
    if not principal or principal.get("enabled") is not True:
        return ()
    if directory is None:
        directory = POOLS
    if principal["globalAdmin"]:
        return tuple(directory)
    roles = principal["poolRoles"]
    return tuple(slug for slug in directory if roles.get(slug) == "admin")


def admin_pools(principal):
    directory = POOLS
    return [copy.deepcopy(directory[slug]) for slug in admin_slugs(principal, directory=directory)]


def access_pools(principal):
    """Copy only the four scalar fields needed by the signed-in picker."""
    directory = POOLS
    items = (directory[slug] for slug in admin_slugs(principal, directory=directory))
    return [
        {key: item[key] for key in ("id", "slug", "name", "code") if key in item}
        | {"role": "admin"}
        for item in items
    ]
