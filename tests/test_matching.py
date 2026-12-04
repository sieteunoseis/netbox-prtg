import importlib.util
from pathlib import Path

# Load matching.py directly so the test needs neither Django nor NetBox (the package __init__ imports both).
_spec = importlib.util.spec_from_file_location(
    "matching", Path(__file__).resolve().parents[1] / "netbox_prtg" / "matching.py"
)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

OPTS = m.Options(strip_domains=[".example.com"], cluster_node_names=["CORE01", "CORE02"], endpoint_roles=["Badge"])


def dev(objid, device, host="", group="g", probe="p", tags=""):
    return {"objid": objid, "device": device, "host": host, "group": group, "probe": probe, "tags": tags}


def ping(objid, parentid, status_raw, device=""):
    return {
        "objid": objid,
        "parentid": parentid,
        "status_raw": status_raw,
        "status": "x",
        "type_raw": m.PING_SENSOR_TYPE,
        "device": device,
        "lastup_raw": 46000.5,
    }


def rec(t, i, name, status="active", role="", pid=None):
    return m.Record(t, i, name, status, role, pid)


def test_device_diff_both_directions():
    prtg = [
        dev(1, "sw1.example.com"),
        dev(2, "ghost"),
        dev(3, "vip-web", host="web.example.com"),
        dev(4, "gw", "10.0.0.1"),
    ]
    records = [rec(m.DEVICE, 1, "SW1"), rec(m.VM, 2, "lonely"), rec(m.DEVICE, 3, "badge1", role="Badge")]
    ips = [m.IpRow(9, "10.9.9.9", "web.example.com", "vip", "active"), m.IpRow(8, "10.0.0.1", "", "", "active")]
    plan = m.build_plan(prtg, [], None, records, ips, OPTS)
    assert [d["device"] for d in plan.prtg_missing_from_netbox] == ["ghost"]
    assert [r.name for r in plan.netbox_missing_from_prtg] == ["lonely"]
    assert plan.counts["netbox_endpoints_skipped"] == 1


def test_ignore_tag_and_self_devices():
    prtg = [
        dev(1, "Probe Device", "127.0.0.1", probe="REMOTEPROBE01"),
        dev(2, "Cluster Probe Device", "", probe="Cluster Probe"),
        dev(3, "bookkeeping", tags="foo netbox-ignore"),
    ]
    records = [rec(m.VM, 1, "remoteprobe01"), rec(m.VM, 2, "core02")]
    plan = m.build_plan(prtg, [], "CORE01", records, [], OPTS)
    assert plan.prtg_missing_from_netbox == []
    assert plan.netbox_missing_from_prtg == []
    assert plan.counts["prtg_ignore_tagged"] == 1


def test_prtg_device_id_updates_and_conflicts():
    prtg = [dev(10, "a"), dev(11, "b"), dev(12, "c"), dev(13, "c-mgmt", host="c.example.com")]
    records = [rec(m.DEVICE, 1, "a"), rec(m.DEVICE, 2, "b", pid=11), rec(m.DEVICE, 3, "c", pid=99)]
    plan = m.build_plan(prtg, [], None, records, [], OPTS)
    assert [(u.record.name, u.new_id, u.fingerprint) for u in plan.id_updates] == [("a", 10, ">10")]
    assert [(r.name, sorted(d["objid"] for d in ds)) for r, ds in plan.id_conflicts] == [("c", [12, 13])]


def test_name_match_beats_vip_matches():
    # NetScaler: its own PRTG device by name, plus VIP monitors whose host is a VIP assigned to it.
    prtg = [dev(20, "ns1"), dev(21, "vip-a.example.com", host="10.5.5.1"), dev(22, "vip-b", host="vip-b.example.com")]
    records = [rec(m.DEVICE, 1, "ns1")]
    ips = [
        m.IpRow(5, "10.5.5.1", "", "vip", "active", (m.DEVICE, 1)),
        m.IpRow(6, "10.5.5.2", "vip-b.example.com", "vip", "active", (m.DEVICE, 1)),
    ]
    plan = m.build_plan(prtg, [], None, records, ips, OPTS)
    assert [(u.record.name, u.new_id, u.via) for u in plan.id_updates] == [("ns1", 20, "device name")]
    assert plan.id_conflicts == []

    # Only IP/VIP matches and no name match: still ambiguous.
    plan = m.build_plan(prtg[1:], [], None, records, ips, OPTS)
    assert [(r.name, sorted(d["objid"] for d in ds)) for r, ds in plan.id_conflicts] == [("ns1", [21, 22])]


def test_status_changes():
    prtg = [dev(1, "up-off"), dev(2, "down-act"), dev(3, "fine"), dev(4, "paused"), dev(5, "ip-only", "10.1.1.1")]
    records = [rec(m.DEVICE, 1, "up-off", "offline"), rec(m.VM, 2, "down-act"), rec(m.DEVICE, 3, "fine")]
    records.append(rec(m.DEVICE, 4, "paused", "offline"))
    ips = [m.IpRow(7, "10.1.1.1", "", "", "active")]
    sensors = [ping(101, 1, 3), ping(102, 2, 5), ping(103, 3, 3), ping(104, 4, 7), ping(105, 5, 13)]
    sensors.append({"objid": 200, "parentid": 1, "status_raw": 5, "type_raw": "snmp"})  # not a ping sensor
    plan = m.build_plan(prtg, sensors, None, records, ips, OPTS)
    got = {c.record.name: (c.new_status, c.applicable) for c in plan.status_changes}
    assert got == {"up-off": ("active", True), "down-act": ("offline", True), "10.1.1.1": ("offline", False)}
    assert plan.counts["skipped_paused_or_unknown"] == 1
    assert plan.counts["in_sync"] == 1
    assert {k for k in plan.rows() if k.startswith("status:")} == {
        "status:dcim.device:1",
        "status:virtualization.virtualmachine:2",
    }
    assert plan.status_changes[0].last_up.year == 2025


def test_not_offline_while_any_sensor_up():
    prtg = [dev(1, "box"), dev(2, "box-vip", "box.example.com")]
    records = [rec(m.DEVICE, 1, "box", "active")]
    plan = m.build_plan(prtg, [ping(1, 1, 3), ping(2, 2, 5)], None, records, [], OPTS)
    assert plan.status_changes == []
    plan = m.build_plan(prtg, [ping(1, 1, 5), ping(2, 2, 14)], None, records, [], OPTS)
    assert [(c.record.name, c.new_status) for c in plan.status_changes] == [("box", "offline")]


def test_device_wins_over_vm_name_collision():
    plan = m.build_plan(
        [dev(1, "dup")], [ping(1, 1, 5)], None, [rec(m.VM, 5, "dup"), rec(m.DEVICE, 6, "dup")], [], OPTS
    )
    assert plan.status_changes[0].record.object_type == m.DEVICE
