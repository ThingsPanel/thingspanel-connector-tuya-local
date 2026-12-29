#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
# Do not run on a workstation. This job uses a disposable GitHub-hosted runner.
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_OS:-}" == Linux && "${RUNNER_ARCH:-}" == X64 ]]
[[ "$(id -u)" == 0 ]]
[[ "$TP819_PROJECT" =~ ^tp819-ci-[0-9]+-[0-9]+$ ]]
[[ "$TP819_LAB_DIR" == "$RUNNER_TEMP/$TP819_PROJECT/stack" && "$TP819_EVIDENCE" == "$RUNNER_TEMP/$TP819_PROJECT/evidence" ]]
REPO=$(pwd -P)
CI="$REPO/ci/v1410"
BASE=$(dirname "$TP819_LAB_DIR")
mkdir -m 700 -p "$TP819_LAB_DIR" "$TP819_EVIDENCE" "$BASE/private"
# Only fixed stage statements and validated identifiers reach the uploaded artifact.
E="$TP819_EVIDENCE/acceptance.txt"
: > "$E"
STAGE=initialization
note(){ printf '%s\n' "$*" | tee -a "$E"; }
step(){ STAGE="$1"; shift; note "START $STAGE"; "$@" > "$BASE/private/$STAGE.log" 2>&1; note "PASS $STAGE"; }
finish(){
  rc=$?; set +e
  if ((rc)); then note "FAIL $STAGE exit=$rc (private logs withheld; no later acceptance gates claimed)"; fi
  if [[ -f "$TP819_LAB_DIR/docker-compose.yml" && -f "$TP819_LAB_DIR/.env" ]]; then
    if [[ "$STAGE" == start-official-stack ]]; then
      (cd "$TP819_LAB_DIR" && python3 - <<'PYDIAG'
import subprocess,re
# Classify only fixed error categories. Do not echo log lines or payloads.
for service in ('broker-owner','notification-core','notification-smtp','notification-gateway','encore-api','backend','mosquitto','thingsvis-studio'):
 p=subprocess.run(['docker','compose','logs','--no-color','--tail','100',service],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,timeout=12)
 for category,pattern in [('file-permission-denied',r'permission denied|operation not permitted'),('file-missing',r'no such file or directory'),('db-auth-failure',r'password authentication failed'),('connection-refused',r'connection refused'),('tls-error',r'x509:|tls:')]:
  if re.search(pattern,p.stdout,re.I): print(f'DIAG {service} {category}')
PYDIAG
      ) 2>/dev/null >> "$E" || true
    fi
    (cd "$TP819_LAB_DIR" && docker compose ps --format '{{.Service}} {{.State}} {{.Health}}') 2>/dev/null >> "$E"
  fi
  # Only fixed, nonsecret, predetermined gates can enter evidence.
  if [[ -f "$BASE/private/actual-owner-install.log" ]]; then
    grep -E '^FAIL DB GATE (invalid-install-id|query-transport|query-relation|query-column|query-auth|query-exit|row-count|row-json|row-shape|row-identity|text-json-shape|text-json-parse|forbidden-value|key-set|public-config)$' "$BASE/private/actual-owner-install.log" >> "$E" || true
  fi
  if [[ -f "$BASE/private/fixture-bridge-endpoints.log" ]]; then
    grep -E '^(PASS NET (backend|broker-owner) (identity|connected)|PASS NET mosquitto shared-namespace|FAIL NET (fixture|backend|broker-owner|mosquitto) (project|network-inspect|network-policy|network-membership|compose-lookup|compose-id|container-inspect|container-identity|shared-namespace|connect|post-inspect|post-membership) (invalid|transport|not-found|already-attached|permission|route-address|connectivity|other))$' "$BASE/private/fixture-bridge-endpoints.log" >> "$E" || true
  fi
  for log in "$BASE/private/actual-owner-install.log" "$BASE/private/actual-owner-discovery-bind.log" "$BASE/private/actual-current-history-online-unbind.log"; do
    if [[ -f "$log" ]]; then grep -E '^PASS GATE (signed catalog secret field contract and opt-out installation refused|missing secret pending config and zero upstream|actual enabled install and secret keys only in API|actual rootless runtime with secret injection and no pre-access upstream|actual runtime only on internal bridge and exact local DNS endpoints|exact packaged image app verified in actual Agent runtime|actual broker shared namespace preserved after stock scope refresh|scoped installation database row contains names not secret values|actual tenant voucher form excludes vendor credentials|wrong ref opt-out and foreign tenant no discovery or upstream|foreign forged binding rejected or no telemetry and zero upstream|legitimate owner identity cache from actual authenticated LAN fixture|copied reference cannot trigger upstream or expose vendor secrets|actual owner bound identity and foreign detail denied|four fresh actual current measurements|four actual history measurements|owner online actual status|foreign tenant no current data|independent authenticated fixture query count|owner unbound access revoked and no later upstream|actual backend Agent logs contain no fixture secrets|exact raw packaged image healthy and zero upstream without fixture trust|exact packaged app digest in actual runtime)$' "$log" >> "$E" || true; fi
  done
  # Stop any Agent-prepared container matching the test-only image and this unique network before removing fixture DNS.
  python3 - <<'PYCLEAN' >/dev/null 2>&1
import json,os,re,subprocess
p=os.environ['TP819_PROJECT']; net=p+'_p063_fixture'
try:
 expected=subprocess.check_output(['docker','image','inspect',p+'-p063:local','--format','{{.Id}}'],text=True).strip()
 n=json.loads(subprocess.check_output(['docker','network','inspect',net]))[0]
 assert n['Name']==net and n['Internal'] is True and n['IPAM']['Config'][0]['Subnet']=='172.31.220.0/24'
 for cid,meta in n.get('Containers',{}).items():
  if not re.fullmatch('[0-9a-f]{64}',cid):continue
  x=json.loads(subprocess.check_output(['docker','inspect',cid]))[0]
  if x['Image']==expected and re.fullmatch('tp-agent-prepared-[0-9a-f]{40}',x['Name'].lstrip('/')):
   subprocess.run(['docker','rm','-f',cid],check=True,stdout=subprocess.DEVNULL)
except Exception:pass
PYCLEAN
  if [[ "${PACKAGE_CT:-}" =~ ^[0-9a-f]{64}$ ]]; then docker rm "$PACKAGE_CT" >/dev/null 2>&1 || true; fi
  # Runner is ephemeral; stopping only this uniquely named disposable stack.
  docker rm -f "$TP819_PROJECT-simulator" > /dev/null 2>&1 || true
  docker rm -f "tp-agent-$TP819_PROJECT" > /dev/null 2>&1 || true
  if [[ -f "$TP819_LAB_DIR/docker-compose.yml" && -f "$TP819_LAB_DIR/.env" ]]; then
    (cd "$TP819_LAB_DIR" && docker compose down --volumes --remove-orphans) > /dev/null 2>&1 || true
  fi
  # Remove only the exact isolated internal bridge after all network endpoints stopped.
  if [[ -f "$BASE/private/fixture-network-created" ]]; then
    if running=$(docker ps -q --filter "network=${TP819_PROJECT}_p063_fixture" 2>/dev/null) && [[ -z "$running" ]]; then
      if docker network rm "${TP819_PROJECT}_p063_fixture" >/dev/null 2>&1; then
        if [[ -f "$BASE/private/egress-deny-installed" ]]; then
          iptables -D DOCKER-USER -s 172.31.220.0/24 ! -d 172.31.220.0/24 -m comment --comment "$TP819_PROJECT-p063-only" -j REJECT >/dev/null 2>&1 || true
        fi
      fi
    fi
  fi
  rm -rf -- "$BASE/private" "$TP819_LAB_DIR"
  exit "$rc"
}
trap finish EXIT
note "P063 exact packaged platform acceptance: Linux x86_64 GitHub-hosted Docker Engine, no registry/market publication, synthetic fixtures only"
note "source $(git rev-parse HEAD)"
note "installer v1.4.10 commit a2c8b50b8caea78b704056494ee2a0445151c03b (frontend 1.4.10; backend/encore/broker 1.4.9)"
# codeload gzip bytes can differ across regions; verify the actual immutable Git
# object and release tag, then archive just the verified tree.
STAGE=release-source
git init -q "$BASE/private/installer-source"
git -C "$BASE/private/installer-source" remote add origin https://github.com/ThingsPanel/thingspanel-installer.git
step fetch-official-release git -C "$BASE/private/installer-source" fetch --depth=1 origin refs/tags/v1.4.10
STAGE=release-commit
actual=$(git -C "$BASE/private/installer-source" rev-parse 'FETCH_HEAD^{commit}')
[[ "$actual" == 'a2c8b50b8caea78b704056494ee2a0445151c03b' ]]
git -C "$BASE/private/installer-source" archive --format=tar "$actual" | tar -xf - -C "$TP819_LAB_DIR"
note "PASS pinned release tag/commit $actual"
cd "$TP819_LAB_DIR"
step prepare-isolated-stack python3 "$CI/prepare_stack.py" "$PWD"
step native-prepare python3 config/native/prepare.py
# Rendered Compose includes credentials, never write it into evidence.
STAGE=compose-isolation
python3 - <<'PY' > "$BASE/private/compose-isolation.log" 2>&1
import json,subprocess
x=json.loads(subprocess.check_output(['docker','compose','config','--format','json']))
assert not x['services']['postgres'].get('ports') and not x['services']['redis'].get('ports')
for service in x['services'].values():
 for p in service.get('ports',[]): assert p.get('host_ip')=='127.0.0.1'
assert x['networks']['thingspanel_network']['ipam']['config'][0]['subnet']=='172.31.219.0/24'
PY
note 'PASS Compose isolation (loopback only; private DB/Redis/network)'
STAGE=native-private-file-ownership
python3 - <<'PYOWN' > "$BASE/private/native-private-file-ownership.log" 2>&1
import pathlib, stat
root=pathlib.Path('config/native')
b=root/'broker'
s=b.stat()
assert s.st_uid==0 and s.st_gid==1883 and stat.S_IMODE(s.st_mode)==0o750
for name in ('owner.pem','plugin-token','services.json','owner-tokens.json'):
 s=(b/name).stat()
 assert (s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode))==(1883,1883,0o440), name
for p in [*root.glob('notification-*.pem'),root/'internal.key']:
 s=p.stat()
 assert s.st_uid==0 and stat.S_IMODE(s.st_mode)==0o600,p.name
PYOWN
note 'PASS native Linux private file ownership (broker 1883:1883; root-only notification identities)' 
step pull-official-images docker compose pull
step native-bootstrap python3 config/native/prepare.py --bootstrap
step start-official-stack docker compose up -d --pull never --wait --wait-timeout 360
step verify-official-platform python3 config/native/prepare.py --verify
STAGE=platform-version
python3 - <<'PY' > "$BASE/private/platform-version.log" 2>&1
import json,urllib.request
p='http://127.0.0.1:58140'
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
with op.open(p+'/api/v1/sys_version',timeout=15) as r: v=json.load(r)
assert v.get('data',v).get('version')=='v1.4.9'
with op.open(p+'/automation-core/v1/health',timeout=15) as r: h=json.load(r)
assert h['status']=='ok' and h['database']=='ok'
PY
note 'PASS actual platform Web/native APIs, scheduler, notification authentication, backend API v1.4.9'
# Validate the exact official AMD64 Agent binary against the signed release catalog, not a patched candidate.
mkdir -m 700 "$BASE/private/trust" "$BASE/private/catalog"
STAGE=official-agent-verification
python3 - <<'PY' > "$BASE/private/trust-material.log" 2>&1
import pathlib,sys
sys.path.insert(0,str(pathlib.Path('config/native').resolve()))
import update
p=pathlib.Path('../private/trust/official.pem').resolve(); p.write_bytes(update.PLUGIN_TRUST_PEM)
PY
OFFICIAL_CATALOG="$PWD/plugins/connectors/catalog-linux-amd64.json"
step official-signed-catalog python3 tools/plugin_catalog.py verify --trust-root "$BASE/private/trust/official.pem" --catalog "$OFFICIAL_CATALOG"
STAGE=official-catalog-pin
python3 - "$OFFICIAL_CATALOG" <<'PY' > "$BASE/private/catalog-pin.log" 2>&1
import json,sys
c=json.load(open(sys.argv[1])); assert c['release_tag']=='plugin-connectors-v1.0.2' and c['target_platform']=='linux/amd64'
assert c['agent_sha256']=='baf9c6f92c012e97fe4797d029ffd16b3484ccbbcb097ff580699ccd08473656'
PY
step official-agent-download curl --proto '=https' --tlsv1.2 -fLsS --retry 3 --max-time 180 'https://github.com/ThingsPanel/thingspanel-installer/releases/download/plugin-connectors-v1.0.2/tp-agent-linux-amd64' -o "$BASE/private/tp-agent-linux-amd64"
STAGE=official-agent-checksum
printf '%s  %s\n' 'baf9c6f92c012e97fe4797d029ffd16b3484ccbbcb097ff580699ccd08473656' "$BASE/private/tp-agent-linux-amd64" | sha256sum -c --status
chmod 700 "$BASE/private/tp-agent-linux-amd64"
note 'PASS official unmodified linux/amd64 Agent SHA256 baf9c6f92c012e97fe4797d029ffd16b3484ccbbcb097ff580699ccd08473656 (release plugin-connectors-v1.0.2; architecture-specific binary, no embedded VCS revision)'
# Verify and pull exactly the previously reviewed published candidate child.
# Do not build or modify the application image. No login/registry push/tag mutation.
CANDIDATE_REF='ghcr.io/thingspanel/thingspanel-connector-tuya-local@sha256:ef32a74ed5e48b88573d22ebc1c201ccdfdb4c80728cbf368cb2d1abd0f3a552'
CANDIDATE_CONFIG='sha256:0b002a6965d19cebe9cf84a993c9d060df3a52da9067ad8892b33336a0c51d76'
CANDIDATE_APP='sha256:3f7bec78a8d99e2900adeedd5b0be4b51a8e10c552286806eb247ff6c06b3b17'
step pull-exact-package docker pull --platform linux/amd64 "$CANDIDATE_REF"
STAGE=exact-package-config-id
IMAGE=$(docker image inspect "$CANDIDATE_REF" --format '{{.Id}}')
[[ "$IMAGE" == "$CANDIDATE_CONFIG" ]]
note "PASS exact-package-config-id"
STAGE=exact-package-config-policy
python3 - "$CANDIDATE_REF" "$IMAGE" <<'PYIMAGE' > "$BASE/private/image-policy.log" 2>&1
import json,subprocess,sys
x=json.loads(subprocess.check_output(['docker','image','inspect',sys.argv[1]]))[0]
assert x['Id']==sys.argv[2] and x['Os']=='linux' and x['Architecture']=='amd64'
c=x['Config'];assert c['User']=='65534:65534' and c['Entrypoint']==['/app'] and not c.get('Labels') and not c.get('Volumes') and not c.get('OnBuild') and set(c.get('ExposedPorts',{}))=={'9001/tcp'}
assert c.get('Env')==['PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin']
PYIMAGE
note "PASS exact-package-config-policy"
# Copy only executable bytes from a stopped container and remove it before installation.
STAGE=exact-package-create-stopped
PACKAGE_CT=$(docker create --platform linux/amd64 "$CANDIDATE_REF")
[[ "$PACKAGE_CT" =~ ^[0-9a-f]{64}$ ]]
note "PASS exact-package-create-stopped"
STAGE=exact-package-copy-app
docker cp "$PACKAGE_CT:/app" "$BASE/private/packaged-app" > "$BASE/private/package-app.log" 2>&1
note "PASS exact-package-copy-app"
STAGE=exact-package-remove-stopped
docker rm "$PACKAGE_CT" >/dev/null
PACKAGE_CT=""
note "PASS exact-package-remove-stopped"
STAGE=exact-package-app-digest
[[ "sha256:$(sha256sum "$BASE/private/packaged-app" | cut -d' ' -f1)" == "$CANDIDATE_APP" ]]
note "PASS exact-package-app-digest"
# Local-only alias for the isolated Agent; both addresses point to the same image config.
STAGE=exact-package-local-tag
docker tag "$CANDIDATE_REF" "$TP819_PROJECT-p063:local"
note "PASS exact-package-local-tag"
STAGE=exact-package-local-tag-config-id
[[ "$(docker image inspect "$TP819_PROJECT-p063:local" --format '{{.Id}}')" == "$CANDIDATE_CONFIG" ]]
note "PASS exact-package-local-tag-config-id"
note "PASS immutable package AMD64 child ef32a74ed5e48b88573d22ebc1c201ccdfdb4c80728cbf368cb2d1abd0f3a552 config $CANDIDATE_CONFIG app $CANDIDATE_APP"
# Signed operator catalog with a unique key for this disposable runner only.
step lab-signing-key openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$BASE/private/trust/lab-only-key.pem"
step lab-public-root openssl pkey -in "$BASE/private/trust/lab-only-key.pem" -pubout -out "$BASE/private/trust/lab-only-root.pem"
python3 - "$CI/catalog-entry.json" "$BASE/private/catalog-entry.json" "$IMAGE" <<'PY'
import json,sys
p=json.load(open(sys.argv[1])); p['image_id']=sys.argv[3]; json.dump(p,open(sys.argv[2],'w'))
PY
step lab-sign-catalog python3 tools/plugin_catalog.py publish --key "$BASE/private/trust/lab-only-key.pem" --out "$BASE/private/catalog" --version "$TP819_PROJECT" --plugin-file "$BASE/private/catalog-entry.json"
step lab-verify-catalog python3 tools/plugin_catalog.py verify --trust-root "$BASE/private/trust/lab-only-root.pem" --catalog "$BASE/private/catalog/plugin-catalog.json"
# Simulator has no exposed port; P063's egress allowlist is this one /32 fixture.
step build-simulator bash -c 'cd "$1" && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -o "$2" ./cmd/mock-service' _ "$REPO" "$BASE/private/simulator"
# Container runs nonroot, so make only binary and synthetic fixture directory readable. Mount the binary itself, not private root.
chmod 755 "$BASE/private/simulator"
# Preserve the exact stock private subnet and original notification SSRF policy.
# TEST-NET is rejected by the stock notification runtime; do not move notification/front
# services to it. A separate internal bridge is used only by the synthetic candidate
# and fixture, with two actual stock integration endpoints dual-attached after readiness.
FIXTURE_NET="${TP819_PROJECT}_p063_fixture"
STAGE=fixture-network-create
if docker network inspect "$FIXTURE_NET" >/dev/null 2>&1; then exit 1; fi
docker network create --driver bridge --internal --subnet 172.31.220.0/24 --ipv6=false "$FIXTURE_NET" > "$BASE/private/fixture-network-create.log" 2>&1
touch "$BASE/private/fixture-network-created"
iptables -I DOCKER-USER -s 172.31.220.0/24 ! -d 172.31.220.0/24 -m comment --comment "$TP819_PROJECT-p063-only" -j REJECT
touch "$BASE/private/egress-deny-installed"
iptables -C DOCKER-USER -s 172.31.220.0/24 ! -d 172.31.220.0/24 -m comment --comment "$TP819_PROJECT-p063-only" -j REJECT
step fixture-bridge-endpoints python3 "$CI/connect_fixture.py"
# The synthetic server has no published host ports. Only it owns private DNS alias tuya-fixture.
step start-simulator docker run -d --name "$TP819_PROJECT-simulator" --network "$FIXTURE_NET" --network-alias tuya-fixture --ip 172.31.220.240 --user 65534:65534 --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev,mode=1777 --cap-drop ALL --security-opt no-new-privileges --mount "type=bind,source=$BASE/private/simulator,target=/app,readonly" -e TP819_SYNTHETIC_FIXTURE=1 --entrypoint /app alpine@sha256:bc21487101ae47172509130ee1092cc273a831968d64b617776d1f69c81e42ab
STAGE=fixture-no-egress
# Inspect both bridges and exact endpoint set; the notification/frontend remain stock.
PYTHONPATH="$CI" python3 - <<'PY' > "$BASE/private/fixture-no-egress.log" 2>&1
import os,subprocess,json
from connect_fixture import namespace_matches
p=os.environ['TP819_PROJECT']; main=p+'_thingspanel_network'; fixture=p+'_p063_fixture'
def inspect_net(name):return json.loads(subprocess.check_output(['docker','network','inspect',name]))[0]
def inspect_container(name):return json.loads(subprocess.check_output(['docker','inspect',name]))[0]
n=inspect_net(main);f=inspect_net(fixture)
assert n['IPAM']['Config'][0]['Subnet']=='172.31.219.0/24'
assert f['Internal'] is True and f['EnableIPv6'] is False and f['IPAM']['Config'][0]['Subnet']=='172.31.220.0/24'
ids={}
for name,alias in (('backend','backend'),('broker-owner','mosquitto')):
 cid=subprocess.check_output(['docker','compose','ps','-q',name],text=True).strip()
 x=inspect_container(cid); cid=x['Id']; nets=x['NetworkSettings']['Networks']
 assert set(nets)=={main,fixture} and alias in nets[fixture]['Aliases']
 assert cid in n['Containers'] and cid in f['Containers']
 if name=='broker-owner':
  child=inspect_container(subprocess.check_output(['docker','compose','ps','-q','mosquitto'],text=True).strip())
  assert namespace_matches(p,x,child)
 ids[cid]=name
x=inspect_container(p+'-simulator');nets=x['NetworkSettings']['Networks']
assert set(nets)=={fixture} and nets[fixture]['IPAddress']=='172.31.220.240'
assert 'tuya-fixture' in nets[fixture]['Aliases']
assert not x['HostConfig'].get('PortBindings')
assert set(f['Containers'])==set(ids)|{x['Id']}
for service in ('frontend','notification-core','notification-smtp','notification-unipush','notification-webhook'):
 cid=subprocess.check_output(['docker','compose','ps','-q',service],text=True).strip()
 x=inspect_container(cid);assert x['State']['Running'] and set(x['NetworkSettings']['Networks'])=={main}
PY
iptables -C DOCKER-USER -s 172.31.220.0/24 ! -d 172.31.220.0/24 -m comment --comment "$TP819_PROJECT-p063-only" -j REJECT
note 'PASS stock private network preserved; only backend/broker-owner (shared mosquitto namespace) dual-attached to internal fixture bridge; fixture LAN and IPv4 outbound reject'
# Re-run the unmodified readiness gate after dual attachment, before any candidate starts.
step verify-stock-after-fixture-network python3 config/native/prepare.py --verify
step start-official-agent python3 tools/agent_host.py up --stack-dir "$PWD" --agent-dir "$PWD/.tp-agent" --agent-bin "$BASE/private/tp-agent-linux-amd64" --catalog "$BASE/private/catalog/plugin-catalog.json" --trust-root "$BASE/private/trust/lab-only-root.pem" --agent-image 'registry.cn-hangzhou.aliyuncs.com/thingspanel/thingspanel-go@sha256:eb1409e8804845420f634a74c314ffc6debd580e52c19d4e6ce8cb8d8e7b0281' --network "$FIXTURE_NET" --defer-scope-watcher
step actual-owner-install python3 "$CI/test_owner_stock.py" install
step actual-owner-discovery-bind python3 "$CI/test_owner_stock.py" bind
step refresh-broker-scope python3 tools/scope_sync.py once --stack-dir "$PWD"
step actual-current-history-online-unbind python3 "$CI/test_owner_stock.py" readback
note 'PASS all fixed exact packaged stock synthetic gates; no real Tuya hardware or market release'
