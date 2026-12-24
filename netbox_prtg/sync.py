"""
Load PRTG and NetBox data for the sync page, and apply selected rows to NetBox. PRTG is never written to.

Planning itself lives in the pure `matching` module.
"""

import logging

from dcim.models import Device
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from extras.models import JournalEntry
from ipam.models import IPAddress
from virtualization.models import VirtualMachine

from .matching import DEVICE, VM, IpRow, Options, Record, build_plan
from .prtg_client import RedactFilter, get_client, redact

logger = logging.getLogger(__name__)
logger.addFilter(RedactFilter())

CACHE_KEY = "netbox_prtg_sync_prtg_data"
MODELS = {DEVICE: Device, VM: VirtualMachine}


def options() -> Options:
    cfg = settings.PLUGINS_CONFIG.get("netbox_prtg", {})
    defaults = Options()
    return Options(
        strip_domains=cfg.get("sync_strip_domains", defaults.strip_domains),
        ignore_groups=cfg.get("sync_ignore_groups", defaults.ignore_groups),
        ignore_tags=cfg.get("sync_ignore_tags", defaults.ignore_tags),
        cluster_node_names=cfg.get("sync_cluster_node_names", defaults.cluster_node_names),
        endpoint_roles=cfg.get("sync_endpoint_roles", defaults.endpoint_roles),
        status_filter=cfg.get("sync_status_filter", defaults.status_filter),
        inactive_statuses=cfg.get("sync_inactive_statuses", defaults.inactive_statuses),
    )


def load_prtg(refresh: bool = False) -> dict:
    """PRTG devices, sensors and cluster master, cached for `sync_cache_timeout` seconds (default 300)."""
    if not refresh:
        cached = cache.get(CACHE_KEY)
        if cached is not None:
            return cached
    client = get_client()
    if client is None:
        raise RuntimeError("PRTG is not configured (prtg_url / prtg_api_token).")
    data = {
        "devices": client.get_table("devices", "objid,device,host,group,probe,tags"),
        "sensors": client.get_table("sensors", "objid,type,device,parentid,status,lastup,lastdown"),
        "cluster_master": client.get_cluster_master_name(),
        "base_url": client.base_url,
    }
    timeout = settings.PLUGINS_CONFIG.get("netbox_prtg", {}).get("sync_cache_timeout", 300)
    cache.set(CACHE_KEY, data, timeout)
    return data


def _cf_id(obj):
    value = (obj.custom_field_data or {}).get("prtg_device_id")
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def load_netbox() -> tuple:
    """(records, ips) for matching: every named device and VM, plus every IP address."""
    records = []
    for object_type, model in MODELS.items():
        for obj in (
            model.objects.filter(name__isnull=False)
            .select_related("role")
            .only("id", "name", "status", "role__name", "custom_field_data")
        ):
            if obj.name:
                role = obj.role.name if obj.role else ""
                records.append(Record(object_type, obj.pk, obj.name, obj.status, role, _cf_id(obj)))

    ips = []
    for ip in IPAddress.objects.select_related("assigned_object_type").only(
        "id", "address", "dns_name", "role", "status", "assigned_object_type", "assigned_object_id"
    ):
        parent = None
        if ip.assigned_object_type_id and ip.assigned_object_id:
            # The interface's parent, without loading each interface: resolved in bulk below.
            parent = (ip.assigned_object_type.model, ip.assigned_object_id)
        ips.append(IpRow(ip.pk, str(ip.address.ip), ip.dns_name or "", ip.role or "", ip.status, parent))
    _resolve_ip_parents(ips)
    return records, ips


def _resolve_ip_parents(ips: list):
    """Replace (interface model, interface id) with (DEVICE|VM, parent id) in two queries."""
    from dcim.models import Interface
    from virtualization.models import VMInterface

    wanted = {"interface": set(), "vminterface": set()}
    for ip in ips:
        if ip.parent and ip.parent[0] in wanted:
            wanted[ip.parent[0]].add(ip.parent[1])
    device_of = dict(Interface.objects.filter(pk__in=wanted["interface"]).values_list("pk", "device_id"))
    vm_of = dict(VMInterface.objects.filter(pk__in=wanted["vminterface"]).values_list("pk", "virtual_machine_id"))
    for ip in ips:
        kind, pk = ip.parent or (None, None)
        if kind == "interface" and pk in device_of:
            ip.parent = (DEVICE, device_of[pk])
        elif kind == "vminterface" and pk in vm_of:
            ip.parent = (VM, vm_of[pk])
        else:
            ip.parent = None


def build(refresh: bool = False):
    prtg = load_prtg(refresh)
    records, ips = load_netbox()
    plan = build_plan(prtg["devices"], prtg["sensors"], prtg["cluster_master"], records, ips, options())
    plan.prtg_base_url = prtg["base_url"]
    return plan


def can_apply(user, row: str) -> bool:
    object_type = row.split(":", 1)[1].rsplit(":", 1)[0]
    app, model = MODELS[object_type]._meta.app_label, MODELS[object_type]._meta.model_name
    return user.has_perm(f"{app}.change_{model}")


def apply(selected: set, fingerprints: dict, user) -> dict:
    """Re-plan from current data and apply each selected row whose fingerprint still matches what was shown."""
    rows = build().rows()
    result = {"status": [], "prtg_id": [], "skipped": []}
    for row in sorted(selected):
        if row not in rows:
            result["skipped"].append((row, "no longer needed"))
            continue
        fingerprint, change = rows[row]
        if fingerprints.get(row) != fingerprint:
            result["skipped"].append((row, "changed since the page was loaded"))
            continue
        if not can_apply(user, row):
            result["skipped"].append((row, "permission denied"))
            continue
        try:
            with transaction.atomic():
                name = _apply_one(row, change, user)
        except Exception as e:  # one bad row must not stop the rest
            logger.exception("PRTG sync row %s failed", row)
            result["skipped"].append((row, redact(e)))
            continue
        result["status" if row.startswith("status:") else "prtg_id"].append(name)
    return result


def _apply_one(row: str, change, user) -> str:
    rec = change.record
    obj = MODELS[rec.object_type].objects.select_for_update().get(pk=rec.id)
    obj.snapshot()
    if row.startswith("status:"):
        old = obj.status
        obj.status = change.new_status
        obj.full_clean()
        obj.save()
        comments = (
            f"PRTG sync: status {old} → {change.new_status}. PRTG ping sensor on "
            f"\"{change.prtg.get('device')}\" (objid {change.prtg.get('objid')}) is {change.sensor.get('status')}."
        )
    else:
        old = _cf_id(obj)
        obj.custom_field_data["prtg_device_id"] = change.new_id
        obj.full_clean()
        obj.save()
        comments = f"PRTG sync: prtg_device_id {old or 'unset'} → {change.new_id} (matched by {change.via})."
    JournalEntry.objects.create(assigned_object=obj, created_by=user, kind="info", comments=comments)
    return obj.name
