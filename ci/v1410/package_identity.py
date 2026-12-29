"""Strict immutable P063 AMD64 identity verification across Docker image stores.

Store selection uses the same marker as official ThingsPanel installer
config/native/update.py:1149 at 788417a4b77429a224cb1d66232bd0d454861b51.
The two IDs are the exact matching classic/containerd candidate catalog
variant identities for this one independently verified registry image.
Do not treat a store's identifier as the raw config digest.
"""
import hashlib
import json
import pathlib
import subprocess
import sys
import tarfile

REF = "ghcr.io/thingspanel/thingspanel-connector-tuya-local@sha256:ef32a74ed5e48b88573d22ebc1c201ccdfdb4c80728cbf368cb2d1abd0f3a552"
CHILD = REF.rsplit("@", 1)[1]
CONFIG = "sha256:0b002a6965d19cebe9cf84a993c9d060df3a52da9067ad8892b33336a0c51d76"
APP = "sha256:3f7bec78a8d99e2900adeedd5b0be4b51a8e10c552286806eb247ff6c06b3b17"
MARKER = ["driver-type", "io.containerd.snapshotter.v1"]
CLASSIC = {"overlay2", "overlay", "btrfs", "zfs", "vfs", "devicemapper", "aufs"}
PATH = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def choose(driver, status, config=CONFIG, child=CHILD):
    assert isinstance(driver, str) and isinstance(status, list)
    assert all(isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x) for x in status)
    types = [x for x in status if x[0] == "driver-type"]
    if MARKER in status:
        assert types == [MARKER]
        return "containerd", child
    assert not types and driver in CLASSIC
    return "classic", config


def store():
    raw = subprocess.check_output(["docker", "info", "--format", "{{json .Driver}}\n{{json .DriverStatus}}"], stderr=subprocess.DEVNULL, timeout=30, text=True).splitlines()
    assert len(raw)==2
    return choose(json.loads(raw[0]), json.loads(raw[1]))


def policy(c):
    assert isinstance(c, dict)
    assert c["User"] == "65534:65534" and c["Entrypoint"] == ["/app"]
    assert not c.get("Labels") and not c.get("Volumes") and not c.get("OnBuild")
    assert set(c.get("ExposedPorts", {})) == {"9001/tcp"}
    assert c.get("Env") == [PATH]


def check_inspect(x, variant, image_id):
    assert variant in ("classic", "containerd")
    assert image_id == {"classic": CONFIG, "containerd": CHILD}[variant]
    assert x["Id"] == image_id and x["Os"] == "linux" and x["Architecture"] == "amd64"
    assert REF in (x.get("RepoDigests") or [])
    descriptor = x.get("Descriptor")
    if variant == "containerd":
        assert isinstance(descriptor, dict) and descriptor.get("digest") == CHILD
    elif descriptor:
        assert descriptor.get("digest") == CHILD
    policy(x["Config"])


def inspect(ref, variant, image_id):
    rows = json.loads(subprocess.check_output(["docker", "image", "inspect", ref], stderr=subprocess.DEVNULL, timeout=30))
    assert isinstance(rows, list) and len(rows) == 1
    check_inspect(rows[0], variant, image_id)
    return rows[0]


def check_archive(raw, manifest, expected_config=CONFIG):
    assert isinstance(manifest, list) and len(manifest) == 1
    assert "Config" in manifest[0] and isinstance(manifest[0]["Layers"], list)
    assert "sha256:" + hashlib.sha256(raw).hexdigest() == expected_config
    cfg = json.loads(raw)
    assert cfg["os"] == "linux" and cfg["architecture"] == "amd64"
    policy(cfg["config"])
    diff_ids = cfg["rootfs"]["diff_ids"]
    assert isinstance(diff_ids, list) and len(diff_ids) == len(manifest[0]["Layers"])
    return diff_ids


def archive(path, x):
    with tarfile.open(path, "r:*") as t:
        m = json.load(t.extractfile("manifest.json"))
        assert isinstance(m, list) and len(m) == 1
        f = t.extractfile(m[0]["Config"])
        assert f is not None
        raw = f.read(2**20 + 1)
        assert len(raw) <= 2**20
        assert check_archive(raw, m) == x["RootFS"]["Layers"]


def check_runtime(x, variant, image_id):
    assert image_id == {"classic": CONFIG, "containerd": CHILD}[variant]
    assert x["Image"] == image_id
    desc = x.get("ImageManifestDescriptor")
    if variant == "containerd":
        assert isinstance(desc, dict) and desc.get("digest") == CHILD
    elif desc:
        assert desc.get("digest") == CHILD


def self_test():
    import copy
    def rejects(fn):
        try:
            fn()
        except (AssertionError, KeyError, TypeError, ValueError):
            return
        raise AssertionError("unknown identity/metadata accepted")

    cfg = dict(User="65534:65534", Entrypoint=["/app"], Env=[PATH], ExposedPorts={"9001/tcp": {}})
    for mode, ident in (("classic", CONFIG), ("containerd", CHILD)):
        status = [MARKER] if mode == "containerd" else [["Backing Filesystem", "extfs"]]
        driver = "overlayfs" if mode == "containerd" else "overlay2"
        assert choose(driver, status) == (mode, ident)
        x = {"Id": ident, "Architecture": "amd64", "Os": "linux", "RepoDigests": [REF], "Config": cfg}
        d = {"Image": ident}
        if mode == "containerd":
            x["Descriptor"] = {"digest": CHILD}
            d["ImageManifestDescriptor"] = {"digest": CHILD}
        check_inspect(x, mode, ident)
        check_runtime(d, mode, ident)
        wrong_id = CHILD if mode == "classic" else CONFIG
        rejects(lambda: check_inspect(dict(x, Id=wrong_id), mode, ident))
        rejects(lambda: check_inspect(dict(x, RepoDigests=[]), mode, ident))
        rejects(lambda: check_inspect(dict(x, Architecture="arm64"), mode, ident))
        rejects(lambda: check_inspect(dict(x, Id="sha256:" + "f"*64), mode, ident))
        rejects(lambda: check_runtime(dict(d, Image=wrong_id), mode, ident))
        if mode == "containerd":
            rejects(lambda: check_inspect(dict(x, Descriptor=None), mode, ident))
            rejects(lambda: check_runtime(dict(d, ImageManifestDescriptor={"digest":CONFIG}), mode, ident))
    rejects(lambda: choose("overlayfs", [["driver-type", "unknown"]]))
    rejects(lambda: choose("overlayfs", [MARKER, MARKER]))
    rejects(lambda: choose("unrecognized", []))
    raw = json.dumps({"os":"linux","architecture":"amd64","config":cfg,"rootfs":{"diff_ids":["sha256:"+"1"*64]}}).encode()
    m=[{"Config":"fixture","Layers":["layer"]}]
    assert check_archive(raw, m, "sha256:"+hashlib.sha256(raw).hexdigest()) == ["sha256:"+"1"*64]
    rejects(lambda: check_archive(raw+b" ", m, "sha256:"+hashlib.sha256(raw).hexdigest()))
    rejects(lambda: check_archive(raw, [], "sha256:"+hashlib.sha256(raw).hexdigest()))
    bad=copy.deepcopy(json.loads(raw));bad["architecture"]="arm64";bad=json.dumps(bad).encode()
    rejects(lambda: check_archive(bad, m, "sha256:"+hashlib.sha256(bad).hexdigest()))
    print("PASS exact classic/containerd identities, mismatches, repo digest, raw config and runtime descriptor tests")


if __name__ == "__main__":
    if sys.argv[1:] == ["self-test"]:
        self_test()
    elif sys.argv[1:] == ["store"]:
        print(*store())
    elif len(sys.argv) == 3 and sys.argv[1] == "inspect":
        variant, image_id = store()
        inspect(sys.argv[2], variant, image_id)
        print(variant, image_id)
    elif len(sys.argv) == 4 and sys.argv[1] == "verify":
        ref, out = sys.argv[2:]
        variant, image_id = store()
        x = inspect(ref, variant, image_id)
        subprocess.run(["docker", "save", "-o", out, ref], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
        archive(out, x)
        print(variant, image_id)
    else:
        raise AssertionError("unknown package verification command")
