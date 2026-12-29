#!/usr/bin/env python3
"""Attach exactly two disposable stock endpoints; diagnostic output is fixed labels only."""
import json
import os
import re
import subprocess
import sys

SERVICES = (("backend", "backend"), ("broker-owner", "mosquitto"))
SUBNET = "172.31.220.0/24"
PRIMARY_SUBNET = "172.31.219.0/24"

def classify(raw):
    raw = raw.lower()
    for code, pattern in (
        ("not-found", r"no such (container|network)|network .* not found"),
        ("already-attached", r"already exists|already connected"),
        ("permission", r"permission denied|operation not permitted"),
        ("route-address", r"overlap|address already in use|no available ipv4|invalid subnet|invalid address"),
        ("connectivity", r"programming external connectivity|failed to set up|failed to add|endpoint"),
    ):
        if re.search(pattern, raw):
            return code
    return "other"

def fail(service, phase, code="invalid"):
    print(f"FAIL NET {service} {phase} {code}", flush=True)
    raise RuntimeError("fixture network gate failed")

def namespace_matches(project, owner, child):
    owner_id, child_id = owner.get("Id", ""), child.get("Id", "")
    def labeled(x, service):
        labels = x.get("Config", {}).get("Labels", {})
        return (labels.get("com.docker.compose.project") == project and
                labels.get("com.docker.compose.service") == service and
                x.get("State", {}).get("Running") is True)
    return (bool(re.fullmatch(r"[0-9a-f]{64}", owner_id)) and
            bool(re.fullmatch(r"[0-9a-f]{64}", child_id)) and
            owner_id != child_id and labeled(owner, "broker-owner") and labeled(child, "mosquitto") and
            child.get("HostConfig", {}).get("NetworkMode") == "container:" + owner_id)

def connect(project, proc=subprocess.run):
    if not re.fullmatch(r"tp819-ci-[0-9]+-[0-9]+", project):
        fail("fixture", "project")
    primary, fixture = project + "_thingspanel_network", project + "_p063_fixture"
    def call(service, phase, *args):
        try:
            result = proc(["docker", *args], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            fail(service, phase, "transport")
        if result.returncode:
            fail(service, phase, classify(result.stderr))
        return result.stdout
    def inspect(service, phase, *args):
        try:
            rows = json.loads(call(service, phase, *args))
            if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
                fail(service, phase)
            return rows[0]
        except (TypeError, ValueError):
            fail(service, phase)
    def network(name, internal, subnet):
        n = inspect("fixture", "network-inspect", "network", "inspect", name)
        if not (n.get("Name") == name and n.get("Internal") is internal and
                n.get("Driver") == "bridge" and n.get("EnableIPv6") is False and
                n.get("IPAM", {}).get("Config", [{}])[0].get("Subnet") == subnet):
            fail("fixture", "network-policy")
        return n
    network(primary, False, PRIMARY_SUBNET)
    target = network(fixture, True, SUBNET)
    if target.get("Containers"):
        fail("fixture", "network-membership")
    attached = set()
    for service, alias in SERVICES:
        raw_id = call(service, "compose-lookup", "compose", "ps", "-q", service).strip()
        if not re.fullmatch(r"[0-9a-f]{12}|[0-9a-f]{64}", raw_id):
            fail(service, "compose-id")
        x = inspect(service, "container-inspect", "inspect", raw_id)
        cid = x.get("Id", "")
        labels = x.get("Config", {}).get("Labels", {})
        nets = x.get("NetworkSettings", {}).get("Networks", {})
        if not (re.fullmatch(r"[0-9a-f]{64}", cid) and cid.startswith(raw_id) and
                labels.get("com.docker.compose.project") == project and
                labels.get("com.docker.compose.service") == service and
                x.get("State", {}).get("Running") is True and set(nets) == {primary} and
                cid in network(primary, False, PRIMARY_SUBNET).get("Containers", {})):
            fail(service, "container-identity")
        if service == "broker-owner":
            child_id = call("mosquitto", "compose-lookup", "compose", "ps", "-q", "mosquitto").strip()
            if not re.fullmatch(r"[0-9a-f]{12}|[0-9a-f]{64}", child_id):
                fail("mosquitto", "compose-id")
            child = inspect("mosquitto", "container-inspect", "inspect", child_id)
            if not child.get("Id", "").startswith(child_id) or not namespace_matches(project, x, child):
                fail("mosquitto", "shared-namespace")
            print("PASS NET mosquitto shared-namespace", flush=True)
        print(f"PASS NET {service} identity", flush=True)
        call(service, "connect", "network", "connect", "--alias", alias, fixture, cid)
        # Read back same full container ID and target membership; never repeat connect.
        x = inspect(service, "post-inspect", "inspect", cid)
        nets = x.get("NetworkSettings", {}).get("Networks", {})
        attached.add(cid)
        if not (x.get("Id") == cid and x.get("State", {}).get("Running") is True and
                set(nets) == {primary, fixture} and
                alias in (nets[fixture].get("Aliases") or []) and
                set(network(fixture, True, SUBNET).get("Containers", {})) == attached):
            fail(service, "post-membership")
        if service == "broker-owner":
            child = inspect("mosquitto", "post-inspect", "inspect", child["Id"])
            if not namespace_matches(project, x, child):
                fail("mosquitto", "shared-namespace")
        print(f"PASS NET {service} connected", flush=True)

if __name__ == "__main__":
    try:
        connect(os.environ["TP819_PROJECT"])
    except (RuntimeError, KeyError, IndexError, TypeError):
        sys.exit(1)
