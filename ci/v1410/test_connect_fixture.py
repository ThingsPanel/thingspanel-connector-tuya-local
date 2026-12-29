"""Pure mocked CLI contract tests. Never calls Docker or accesses a live service."""
import contextlib
import io
import json
import subprocess
import unittest
from connect_fixture import connect

P = "tp819-ci-1234-1"
MAIN = P + "_thingspanel_network"
NET = P + "_p063_fixture"
ID = {"backend": "a" * 64, "broker-owner": "b" * 64, "mosquitto": "c" * 64}

class Fixture:
    def __init__(self, short=False, wrong_label=False, fail_connect=False, wrong_post=False, wrong_owner=False, wrong_child_label=False):
        self.short, self.wrong_label, self.fail_connect, self.wrong_post = short, wrong_label, fail_connect, wrong_post
        self.wrong_owner, self.wrong_child_label = wrong_owner, wrong_child_label
        self.attached = []
        self.calls = []
    def __call__(self, args, **kwargs):
        assert args[0] == "docker"
        cmd = args[1:]
        self.calls.append(cmd)
        if cmd[:2] == ["network", "inspect"]:
            name = cmd[2]
            assert name in (MAIN, NET)
            fixture = name == NET
            val = [{"Name": name, "Driver": "bridge", "Internal": fixture,
                    "EnableIPv6": False, "IPAM": {"Config": [{"Subnet": "172.31.220.0/24" if fixture else "172.31.219.0/24"}]},
                    "Containers": {i: {} for i in (self.attached if fixture else (ID["backend"], ID["broker-owner"]))}}]
            out = json.dumps(val)
        elif cmd[:3] == ["compose", "ps", "-q"]:
            service = cmd[3]
            out = ID[service][:12] if self.short else ID[service]
        elif cmd[0] == "inspect":
            service = next(k for k, v in ID.items() if v.startswith(cmd[1]))
            cid = ID[service]
            alias = "mosquitto" if service == "broker-owner" else service
            nets = {} if service=="mosquitto" else {MAIN: {"Aliases": [alias]}}
            if cid in self.attached:
                nets[NET] = {"Aliases": ["wrong"] if self.wrong_post else [alias]}
            mode = "container:" + ("d"*64 if self.wrong_owner else ID["broker-owner"]) if service=="mosquitto" else MAIN
            val = [{"Id": cid, "State": {"Running": True}, "Config": {"Labels": {
                "com.docker.compose.project": "other" if self.wrong_label else P,
                "com.docker.compose.service": "wrong" if service=="mosquitto" and self.wrong_child_label else service}}, "HostConfig": {"NetworkMode": mode}, "NetworkSettings": {"Networks": nets}}]
            out = json.dumps(val)
        elif cmd[:2] == ["network", "connect"]:
            assert cmd[2] == "--alias" and cmd[4] == NET and cmd[5] == ID["broker-owner" if cmd[3]=="mosquitto" else cmd[3]]
            if self.fail_connect:
                return subprocess.CompletedProcess(args, 1, "", "failed to set up endpoint: private diagnostic must never appear")
            self.attached.append(cmd[5])
            out = ""
        else:
            raise AssertionError("unexpected command")
        return subprocess.CompletedProcess(args, 0, out, "")
    def writes(self):
        return [x for x in self.calls if x[:2] == ["network", "connect"]]

class Tests(unittest.TestCase):
    def invoke(self, fixture, should_fail=False):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            if should_fail:
                with self.assertRaises(RuntimeError):
                    connect(P, fixture)
            else:
                connect(P, fixture)
        return buf.getvalue()
    def test_exact_full_and_short_identity(self):
        for short in (False, True):
            f = Fixture(short=short)
            out = self.invoke(f)
            self.assertEqual(len(f.writes()), 2)
            self.assertIn("PASS NET mosquitto shared-namespace", out)
            self.assertIn("PASS NET broker-owner connected", out)
            self.assertEqual(f.writes()[1][-1],ID["broker-owner"])
            self.assertNotIn(ID["mosquitto"], [w[-1] for w in f.writes()])
    def test_wrong_namespace_owner_denies_broker_attach(self):
        f = Fixture(wrong_owner=True)
        out = self.invoke(f, True)
        self.assertIn("FAIL NET mosquitto shared-namespace invalid", out)
        self.assertEqual(len(f.writes()), 1)
    def test_wrong_child_label_denies_broker_attach(self):
        f = Fixture(wrong_child_label=True)
        out = self.invoke(f, True)
        self.assertIn("FAIL NET mosquitto shared-namespace invalid", out)
        self.assertEqual(len(f.writes()), 1)
    def test_foreign_label_denied_without_connect(self):
        f = Fixture(wrong_label=True)
        out = self.invoke(f, True)
        self.assertIn("FAIL NET backend container-identity invalid", out)
        self.assertEqual(f.writes(), [])
    def test_connect_failure_no_retry_no_raw_output(self):
        f = Fixture(fail_connect=True)
        out = self.invoke(f, True)
        self.assertEqual(len(f.writes()), 1)
        self.assertIn("FAIL NET backend connect connectivity", out)
        self.assertNotIn("private diagnostic", out)
    def test_alias_mismatch_stops_no_retry(self):
        f = Fixture(wrong_post=True)
        out = self.invoke(f, True)
        self.assertEqual(len(f.writes()), 1)
        self.assertIn("FAIL NET backend post-membership invalid", out)

if __name__ == "__main__":
    unittest.main()
