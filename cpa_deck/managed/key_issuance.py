"""Typed managed key operations. Internal state never enters pool JSON by default."""

from . import member_identity, ops_runtime
from .. import issuance
from ..state import Problem, version


def reference(cfg):
    return ops_runtime.pool_ref(cfg)


def template(cfg, meta):
    return issuance.template(reference(cfg), meta.get("_issueTemplates", {}))


def versions(cfg, meta):
    # Ignore traffic and unrelated members. Every affected profile edit, even
    # a rename followed by a rename back, changes its revision.
    pid = cfg["id"]
    people = {
        mid: meta.get("_members", {}).get(mid, {}).get("version")
        for mid in member_identity.linked_ids(meta, pid)
    }
    keys = {
        kid: member_identity.link_id(note)
        for kid, note in meta.get(pid, {}).items()
        if member_identity.link_id(note)
    }
    return dict(
        templateVersion=template(cfg, meta)["templateVersion"],
        configVersion=version([reference(cfg), people, keys, member_identity.idle_ids(meta, pid)]),
    )


def provision(cfg, meta, cmd, before, target, enabled, read, write):
    policy = issuance.choose(reference(cfg), meta.get("_issueTemplates", {}), cmd, enabled)
    if not enabled or "templateVersion" not in cmd:
        return None

    def snapshot():
        result = read(cfg)
        return result["records"], result["plans"]

    return issuance.Provision(
        str(cfg["id"]),
        before,
        target,
        policy,
        snapshot,
        lambda path, body: write(cfg, "POST", path, body),
    )


def update_template(cfg, meta, data):
    ref = reference(cfg)
    rows = meta.setdefault("_issueTemplates", {})
    updated = issuance.revised(ref, rows, data["templateVersion"], data["template"])
    if updated:
        rows[ref] = updated
    return bool(updated)


def rotate_member(cfg, meta, cmd, kid):
    if cmd.get("configVersion") != versions(cfg, meta)["configVersion"]:
        raise Problem("changed")
    mid = member_identity.link_id(meta.get(cfg["id"], {}).get(kid))
    member = member_identity.active_member(meta, mid)
    if not member:
        raise Problem("changed")
    return member


def receipt(cfg, meta, actor, action, request):
    if action not in ("create", "rotate", "revoke", "budget", "concurrency") or not actor:
        raise ValueError("invalid receipt")
    value = dict(
        ok=True, pool=cfg["id"], action=action, requestId=request, operationStatus="unknown"
    )
    matches = [meta.get(k, {}).get(request) for k in ("_operations", "_limitOperations")]
    found = [item for item in matches if isinstance(item, dict)]
    if len(found) == 1:
        row = found[0]
        kind = {"delete": "revoke", "limits": row.get("action")}.get(
            row.get("kind"), row.get("kind")
        )
        if (
            row.get("actor") == actor
            and row.get("pool") == cfg["id"]
            and kind == action
            and row.get("poolRef", reference(cfg)) == reference(cfg)
            and row.get("status")
            in ("running", "reconcile_required", "succeeded", "failed", "conflict")
        ):
            value.update(operationStatus=row["status"], keyId=row.get("keyId"))
    return value
