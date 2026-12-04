"""
Pure PRTG <-> NetBox matching and sync planning (no Django or network imports, so it unit-tests standalone).

Ported from the Windmill scripts f/PRTG/prtg_netbox_device_diff and f/PRTG/prtg_netbox_status_check:

* Device diff: PRTG devices with no NetBox device/VM/IP match, and NetBox records PRTG does not monitor.
* prtg_device_id: NetBox devices/VMs matched to exactly one PRTG device whose custom field is unset or stale.
* Status: each PRTG Ping v2 sensor's live state against its matched NetBox status (PRTG is the source of truth).
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

PING_SENSOR_TYPE = "paessler.icmp.ping_sensor.48"  # Ping v2
PRTG_UP = {3, 4, 10}  # Up, Warning, Unusual: host answers ping
PRTG_DOWN = {5, 13, 14}  # Down, Down (Acknowledged), Down (Partial)

# PRTG auto-creates one generic "this machine" device per probe (and for the core server); its device/host
# fields never carry the real hostname, which lives in `probe` (or, for a cluster, the cluster node name).
PRTG_SELF_DEVICE_NAMES = {"probe device", "cluster probe device", "prtg core server"}
PRTG_SELF_DEVICE_HOSTS = {"", "127.0.0.1"}

DEVICE = "dcim.device"
VM = "virtualization.virtualmachine"
IP = "ipam.ipaddress"
URL_NAMES = {DEVICE: "dcim:device", VM: "virtualization:virtualmachine", IP: "ipam:ipaddress"}
TYPE_LABELS = {DEVICE: "Device", VM: "VM", IP: "IP address"}


@dataclass
class Options:
    strip_domains: list = field(default_factory=list)  # e.g. [".example.com"], removed before comparing names
    ignore_groups: list = field(default_factory=list)  # PRTG group names dropped entirely
    ignore_tags: list = field(default_factory=lambda: ["netbox-ignore"])  # PRTG device tags dropped entirely
    cluster_node_names: list = field(default_factory=list)  # every PRTG cluster member (API reports master only)
    endpoint_roles: list = field(default_factory=list)  # NetBox device roles PRTG never monitors
    status_filter: str = "active"  # only NetBox records with this status count as "missing from PRTG"
    inactive_statuses: list = field(default_factory=lambda: ["offline", "decommissioning", "planned", "failed"])


@dataclass
class Record:
    """A NetBox device, VM or (unassigned) IP address."""

    object_type: str
    id: int
    name: str
    status: str
    role: str = ""
    prtg_device_id: Optional[int] = None

    @property
    def key(self) -> str:
        return f"{self.object_type}:{self.id}"

    @property
    def url_name(self) -> str:
        return URL_NAMES[self.object_type]

    @property
    def type_label(self) -> str:
        return TYPE_LABELS[self.object_type]


@dataclass
class IpRow:
    id: int
    address: str  # host part, no prefix length
    dns_name: str
    role: str
    status: str
    parent: Optional[tuple] = None  # (object_type, id) of the assigned device/VM, if any


@dataclass
class StatusChange:
    record: Record
    prtg: dict
    sensor: dict
    via: str
    new_status: str
    last_up: Optional[datetime]
    last_down: Optional[datetime]

    @property
    def row(self) -> str:
        return f"status:{self.record.key}"

    @property
    def fingerprint(self) -> str:
        return f"{self.record.status}>{self.new_status}"

    @property
    def applicable(self) -> bool:
        return self.record.object_type in (DEVICE, VM)


@dataclass
class IdUpdate:
    record: Record
    prtg: dict
    via: str

    @property
    def row(self) -> str:
        return f"prtgid:{self.record.key}"

    @property
    def new_id(self) -> int:
        return int(self.prtg["objid"])

    @property
    def fingerprint(self) -> str:
        return f"{self.record.prtg_device_id or ''}>{self.new_id}"


@dataclass
class Plan:
    prtg_missing_from_netbox: list = field(default_factory=list)  # PRTG device dicts
    netbox_missing_from_prtg: list = field(default_factory=list)  # Records
    status_changes: list = field(default_factory=list)  # StatusChange
    id_updates: list = field(default_factory=list)  # IdUpdate
    id_conflicts: list = field(default_factory=list)  # (Record, [PRTG device dicts])
    counts: dict = field(default_factory=dict)

    def rows(self) -> dict:
        """Every applicable row key -> (fingerprint, change)."""
        out = {c.row: (c.fingerprint, c) for c in self.status_changes if c.applicable}
        out.update({u.row: (u.fingerprint, u) for u in self.id_updates})
        return out


# ──────────────────────────────────────────────────────────── helpers


def normalize(raw, strip_domains=()) -> str:
    name = (raw or "").strip().lower()
    for suffix in strip_domains:
        suffix = suffix.lower()
        if suffix and name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def tags_of(device: dict) -> set:
    return {t.lower() for t in (device.get("tags") or "").split() if t}


def is_self_device(device: dict) -> bool:
    return (device.get("host") or "").strip() in PRTG_SELF_DEVICE_HOSTS and (
        device.get("device") or ""
    ).strip().lower() in PRTG_SELF_DEVICE_NAMES


def ole_to_datetime(raw) -> Optional[datetime]:
    """PRTG *_raw timestamps are OLE Automation dates (days since 1899-12-30, UTC)."""
    try:
        n = float(raw)
    except (TypeError, ValueError):
        return None
    if not n:
        return None
    return datetime(1899, 12, 30, tzinfo=timezone.utc) + timedelta(days=n)


def filter_prtg_devices(devices: list, opts: Options) -> tuple:
    """Drop ignored groups/tags. Returns (kept, ignore_tagged_count)."""
    groups = {g.strip().lower() for g in opts.ignore_groups}
    tags = {t.strip().lower() for t in opts.ignore_tags}
    kept, tagged = [], 0
    for d in devices:
        if groups and (d.get("group") or "").strip().lower() in groups:
            continue
        if tags and tags_of(d) & tags:
            tagged += 1
            continue
        kept.append(d)
    return kept, tagged


class Index:
    """NetBox lookups keyed by normalized name, IP address and VIP DNS name."""

    def __init__(self, records: list, ips: list, opts: Options):
        self.opts = opts
        self.records = records
        self.by_name_all = {}  # name -> [Record], for the device diff (any match counts)
        self.by_name = {}  # name -> Record, devices win over VMs on a collision
        by_obj = {}
        for r in records:
            k = self.norm(r.name)
            self.by_name_all.setdefault(k, []).append(r)
            if k not in self.by_name or (self.by_name[k].object_type == VM and r.object_type == DEVICE):
                self.by_name[k] = r
            by_obj[(r.object_type, r.id)] = r

        self.ip_keys = set()  # bare addresses and VIP DNS names that exist in NetBox
        self.by_ip = {}  # address / VIP DNS name -> assigned device/VM, else the IP itself
        for ip in ips:
            rec = by_obj.get(ip.parent) if ip.parent else None
            if rec is None:
                status = "offline" if ip.status == "deprecated" else ip.status
                rec = Record(IP, ip.id, ip.dns_name or ip.address, status)
            keys = [self.norm(ip.address)]
            if ip.role == "vip" and ip.dns_name:
                keys.append(self.norm(ip.dns_name))
            for k in keys:
                self.ip_keys.add(k)
                self.by_ip[k] = rec

    def norm(self, raw) -> str:
        return normalize(raw, self.opts.strip_domains)

    def known(self, raw) -> bool:
        k = self.norm(raw)
        return bool(k) and (k in self.by_name_all or k in self.ip_keys)

    def resolve(self, device: str, host: str) -> Optional[tuple]:
        d, h = self.norm(device), self.norm(host)
        if d and d in self.by_name:
            return self.by_name[d], "device name"
        if h and h in self.by_name:
            return self.by_name[h], "host name"
        if h and h in self.by_ip:
            return self.by_ip[h], "host IP/VIP"
        if d and d in self.by_ip:
            return self.by_ip[d], "device IP/VIP"
        return None


# ──────────────────────────────────────────────────────────── planning


def build_plan(
    prtg_devices: list,
    ping_sensors: list,
    cluster_master: Optional[str],
    records: list,
    ips: list,
    opts: Optional[Options] = None,
) -> Plan:
    opts = opts or Options()
    plan = Plan()
    index = Index(records, ips, opts)
    devices, tagged = filter_prtg_devices(prtg_devices, opts)
    cluster_names = {index.norm(n) for n in opts.cluster_node_names}
    if cluster_master:
        cluster_names.add(index.norm(cluster_master))
    plan.counts = {
        "prtg_devices": len(devices),
        "prtg_ignore_tagged": tagged,
        "netbox_records": len(records),
    }

    _diff(plan, index, devices, cluster_names)
    _id_updates(plan, index, devices)
    _status(plan, index, devices, ping_sensors, opts)
    return plan


def _diff(plan: Plan, index: Index, devices: list, cluster_names: set):
    opts = index.opts
    cluster_known = any(index.known(n) for n in cluster_names)
    for d in devices:
        if index.known(d.get("device")) or index.known(d.get("host")):
            continue
        if is_self_device(d) and (index.known(d.get("probe")) or cluster_known):
            continue
        plan.prtg_missing_from_netbox.append(d)
    plan.prtg_missing_from_netbox.sort(key=lambda d: (d.get("device") or "").lower())

    prtg_names = set()
    for d in devices:
        prtg_names.add(index.norm(d.get("device") or d.get("host")))
        prtg_names.add(index.norm(d.get("host")))
        if is_self_device(d):
            prtg_names.add(index.norm(d.get("probe")))
            prtg_names |= cluster_names
    endpoint_roles = {r.strip().lower() for r in opts.endpoint_roles}
    skipped = 0
    for r in index.records:
        if opts.status_filter and r.status != opts.status_filter:
            continue
        if endpoint_roles and r.role.strip().lower() in endpoint_roles:
            skipped += 1
            continue
        if index.norm(r.name) not in prtg_names:
            plan.netbox_missing_from_prtg.append(r)
    plan.netbox_missing_from_prtg.sort(key=lambda r: r.name.lower())
    plan.counts["netbox_endpoints_skipped"] = skipped


NAME_VIAS = ("device name", "host name")


def _id_updates(plan: Plan, index: Index, devices: list):
    matches = {}  # record key -> (Record, {objid: (device, via)})
    for d in devices:
        if is_self_device(d):
            continue
        hit = index.resolve(d.get("device"), d.get("host"))
        if not hit or hit[0].object_type == IP:
            continue
        rec, via = hit
        matches.setdefault(rec.key, (rec, {}))[1][int(d["objid"])] = (d, via)

    for rec, by_objid in matches.values():
        if rec.prtg_device_id in by_objid:
            continue  # already points at one of its PRTG devices
        if len(by_objid) > 1:
            # A name match beats IP/VIP matches (e.g. a NetScaler's own PRTG device vs. the
            # monitors of VIPs assigned to it); only a tie between names is ambiguous.
            by_name = {k: v for k, v in by_objid.items() if v[1] in NAME_VIAS}
            if by_name:
                by_objid = by_name
        if len(by_objid) > 1:
            plan.id_conflicts.append((rec, [d for d, _ in by_objid.values()]))
            continue
        d, via = next(iter(by_objid.values()))
        plan.id_updates.append(IdUpdate(rec, d, via))
    plan.id_updates.sort(key=lambda u: u.record.name.lower())
    plan.id_conflicts.sort(key=lambda c: c[0].name.lower())


def _status(plan: Plan, index: Index, devices: list, sensors: list, opts: Options):
    by_id = {int(d["objid"]): d for d in devices}
    inactive = {s.strip().lower() for s in opts.inactive_statuses}
    counts = {"ping_sensors": 0, "skipped_ignored": 0, "skipped_paused_or_unknown": 0, "not_in_netbox": 0}
    hits = {}  # record key -> [(Record, device, sensor, via, is_up)]
    for s in sorted(sensors, key=lambda s: int(s.get("objid") or 0)):
        if s.get("type_raw") != PING_SENSOR_TYPE:
            continue
        counts["ping_sensors"] += 1
        dev = by_id.get(int(s.get("parentid") or 0))
        if dev is None:  # parent was filtered out (ignored group/tag)
            counts["skipped_ignored"] += 1
            continue
        raw = int(s.get("status_raw") or 0)
        if raw not in PRTG_UP and raw not in PRTG_DOWN:
            counts["skipped_paused_or_unknown"] += 1
            continue
        hit = index.resolve(dev.get("device") or s.get("device"), dev.get("host"))
        if not hit:
            counts["not_in_netbox"] += 1
            continue
        rec, via = hit
        hits.setdefault(rec.key, []).append((rec, dev, s, via, raw in PRTG_UP))

    # A record can carry several ping sensors (e.g. its own name plus a VIP). Any sensor up means the host
    # answers, so it is only marked offline when every one of its sensors is down.
    counts["in_sync"] = 0
    for entries in hits.values():
        rec = entries[0][0]
        ups = [e for e in entries if e[4]]
        current = rec.status.lower()
        if ups and current in inactive:
            new, (_, dev, s, via, _) = "active", ups[0]
        elif not ups and current == "active":
            new, (_, dev, s, via, _) = "offline", entries[0]
        else:
            counts["in_sync"] += 1
            continue
        last_up, last_down = ole_to_datetime(s.get("lastup_raw")), ole_to_datetime(s.get("lastdown_raw"))
        plan.status_changes.append(StatusChange(rec, dev, s, via, new, last_up, last_down))
    plan.status_changes.sort(key=lambda c: c.record.name.lower())
    plan.counts.update(counts)
