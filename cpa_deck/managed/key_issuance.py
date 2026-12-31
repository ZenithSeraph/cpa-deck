"""Typed managed key operations. Internal state never enters pool JSON by default."""

from . import member_identity, ops_runtime
from .. import issuance
from ..native import key_id
from ..state import Problem, version


def reference(cfg):
    return ops_runtime.pool_ref(cfg)


def template(cfg, meta):
    return issuance.template(reference(cfg), meta.get("_issueTemplates", {}))


def versions(cfg, meta, native_keys):
    # Ignore traffic and unrelated members. Every affected profile edit, even
    # a rename followed by a rename back, changes its revision.
    pid = cfg["id"]
    people = {
        mid: meta.get("_members", {}).get(mid, {}).get("version")
        for mid in member_identity.linked_ids(meta, pid)
    }
    notes = meta.get(pid, {})
    keys = [(kid, member_identity.link_id(notes.get(kid))) for kid in map(key_id, native_keys)]
    return dict(
        templateVersion=template(cfg, meta)["templateVersion"],
        configVersion=version([reference(cfg), people, keys, member_identity.idle_ids(meta, pid)]),
    )


def provision(
    cfg, meta, cmd, before, target, enabled, read, write, *, replace=None, prior=(), rights
):
    ref = reference(cfg)
    rows = meta.get("_issueTemplates", {})
    replacement = bool(replace or prior)
    policy = issuance.authorize_issue(ref, rows, cmd, rights, replacement=replacement)
    if not replacement:
        chosen = dict(cmd, override=policy) if "override" in cmd else cmd
        policy = issuance.choose(ref, rows, chosen, enabled)
    if not enabled or "templateVersion" not in cmd:
        return None

    pinned = []

    def snapshot():
        result = read(cfg)
        if policy["amount"] is not None and result.get("usdBudgets") is False:
            raise Problem("billing-cycle")
        current = result.get("_api")
        if not pinned:
            if current:
                current.issuance(policy)
            pinned.append(current)
        elif getattr(current, "identity", None) != getattr(pinned[0], "identity", None):
            raise Problem("changed")
        return result["records"], result["plans"]

    def post(path, body):
        api = pinned[0]
        if api:
            return write(cfg, "POST", path, body, api=api)
        return write(cfg, "POST", path, body)

    return issuance.Provision(
        str(cfg["id"]),
        before,
        target,
        policy,
        snapshot,
        post,
        replace=replace,
        prior=prior,
    )


def update_template(cfg, meta, data):
    ref = reference(cfg)
    rows = meta.setdefault("_issueTemplates", {})
    updated = issuance.revised(ref, rows, data["templateVersion"], data["template"])
    if updated:
        rows[ref] = updated
    return bool(updated)


def rotate_member(cfg, meta, kid):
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
