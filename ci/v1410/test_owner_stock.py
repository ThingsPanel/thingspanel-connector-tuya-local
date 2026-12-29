#!/usr/bin/env python3
"""One private owner, one fixture account. All identities generated during disposable stock run."""
from lab_api import *
from connect_fixture import namespace_matches
from install_db_gate import read as read_install_db, GateError
import hashlib, math, re, subprocess, sys
PROJECT=os.environ['TP819_PROJECT']
PRIVATE=ROOT.parent/'private'
SECRET_KEYS={'TUYA_OWNER_DEVICE_ID_SECRET','TUYA_OWNER_LOCAL_KEY_SECRET','TUYA_OWNER_REFERENCE_SECRET'}
FIXTURE_KEY='fixtureKey123456'
DEVICE_ID='fixture-device-001'
PRODUCT_ID='fixture-product-001'
EXPECTED={'output':1,'current':.45,'power':105,'voltage':220.5}
UNITS={'output':'','current':'A','power':'W','voltage':'V'}
EXT='tuya-'+hashlib.sha256(('tuya-local\0'+DEVICE_ID+'\0'+PRODUCT_ID).encode()).hexdigest()[:32]
PROTO={'remote_id':EXT,'device_number':EXT}
STATE='p063-stock-private.json'
def gate(name): print('PASS GATE '+name,flush=True)
def run(*args):return subprocess.check_output(args,stderr=subprocess.DEVNULL,text=True,timeout=35)
def stock_endpoint(service):
 target=run('docker','compose','ps','-q',service).strip()
 assert re.fullmatch(r'[0-9a-f]{12}|[0-9a-f]{64}',target)
 x=json.loads(run('docker','inspect','--format','{{json .}}',target))
 assert re.fullmatch(r'[0-9a-f]{64}',x['Id']) and x['Id'].startswith(target)
 labels=x['Config']['Labels'];assert labels['com.docker.compose.project']==PROJECT and labels['com.docker.compose.service']==service and x['State']['Running']
 return x
def stock_broker_endpoint():
 owner=stock_endpoint('broker-owner');child=stock_endpoint('mosquitto')
 assert namespace_matches(PROJECT,owner,child)
 net=owner['NetworkSettings']['Networks']
 assert set(net)=={PROJECT+'_thingspanel_network',PROJECT+'_p063_fixture'} and 'mosquitto' in net[PROJECT+'_p063_fixture']['Aliases']
 return owner
def counters():
 x=int(run('docker','exec',PROJECT+'-simulator','/app','--counts'))
 assert x>=0
 return x
def wait(fn,seconds=180):
 deadline=time.monotonic()+seconds
 while time.monotonic()<deadline:
  try:
   value=fn()
   if value:return value
  except (RuntimeError,TimeoutError,urllib.error.URLError,subprocess.SubprocessError):pass
  time.sleep(3)
 raise RuntimeError('bounded stock gate timeout')
def quiet(before,seconds=23):
 time.sleep(seconds);assert counters()==before,'unexpected upstream action'
def no_values(obj,ref):
 s=json.dumps(obj,ensure_ascii=False)
 for secret in [DEVICE_ID,FIXTURE_KEY,ref]:
  assert secret not in s, 'secret found'
def tid(admin,email):
 rows=api('GET','/api/v1/user',admin,query={'email':email,'page':1,'page_size':10})['list'];hits=[r for r in rows if r.get('email')==email]
 assert len(hits)==1 and hits[0]['authority']=='TENANT_ADMIN';v=hits[0]['tenant_id'];assert re.fullmatch(r'[0-9a-f]{8}',v);return v
def config(tenant,name):
 t=api('POST','/api/v1/device/template',tenant,{'name':name,'description':'isolated synthetic monitoring test'})
 if isinstance(t,dict) and t.get('id'):tid=t['id']
 else:
  rows=api('GET','/api/v1/device/template',tenant,query={'name':name,'page':1,'page_size':10})['list'];hits=[r for r in rows if r.get('name')==name];assert len(hits)==1;tid=hits[0]['id']
 for field in EXPECTED:
  api('POST','/api/v1/device/model/telemetry',tenant,{'device_template_id':tid,'data_identifier':field,'data_name':field,'data_type':'Boolean' if type(EXPECTED[field]) is bool else 'Number','unit':UNITS[field],'read_write_flag':'R','description':''})
 cfg=api('POST','/api/v1/device_config',tenant,{'name':name+' config','device_type':'1','protocol_type':'MQTT','device_conn_type':'B','device_template_id':tid});assert cfg.get('id');return cfg['id']
def access(token,pid,name,voucher):
 encoded=json.dumps(voucher,separators=(',',':'))
 result=api('POST','/api/v1/service/access',token,{'name':name,'service_plugin_id':pid,'voucher':encoded});assert result.get('id')
 rows=api('GET','/api/v1/service/access/list',token,query={'service_plugin_id':pid,'page':1,'page_size':100})['list'];hit=[r for r in rows if r['id']==result['id']];assert len(hit)==1 and json.loads(hit[0]['voucher'])==voucher
 return result['id'],encoded,hit[0]['tenant_id']
def discover(token,encoded):
 try:return api('GET','/api/v1/service/access/device/list',token,query={'voucher':encoded,'page':1,'page_size':10}).get('list',[])
 except RuntimeError:return []
def bind(token,access_id,cfg,name):
 result=api('POST','/api/v1/device/service/access/batch',token,{'service_access_id':access_id,'device_list':[{'device_name':name,'device_number':EXT,'device_config_id':cfg,'protocol_config':json.dumps(PROTO)}]})
 assert isinstance(result,list) and len(result)==1 and result[0].get('id');return result[0]
def numeq(x,y):return x is y if type(y) is bool else type(x) in (int,float) and math.isclose(x,y,rel_tol=0,abs_tol=1e-7)
def actual_current(token,d):
 got=api('GET','/api/v1/telemetry/datas/current/'+d,token)
 if not isinstance(got,list):return False
 data={r.get('key'):r.get('value') for r in got if r.get('device_id')==d and r.get('ts') is not None}
 return all(numeq(data.get(k),v) for k,v in EXPECTED.items())
def actual_history(token,d):
 for k,v in EXPECTED.items():
  now=int(time.time());got=api('GET','/api/v1/telemetry/datas/history',token,query={'device_id':d,'key':k,'start_time':now-600,'end_time':now+2})
  if not isinstance(got,list) or not any(r.get('device_id')==d and r.get('key')==k and r.get('ts') is not None and numeq(r.get('value'),v) for r in got):return False
 return True
def assert_foreign_no_data(token,d):
 try:got=api('GET','/api/v1/telemetry/datas/current/'+d,token)
 except RuntimeError:return
 assert not any(r.get('value') is not None and r.get('ts') is not None for r in (got or []) if isinstance(r,dict)), 'foreign received telemetry'

admin,tenant=init()
if sys.argv[1]=='install':
 ref=secrets.token_hex(32);owner=tid(admin,credentials()['tenant']['email'])
 before=counters();assert before==0
 entries=[v for v in api('GET','/api/v1/plugin/catalog',admin) if v['id']=='tuya-local'];assert len(entries)==1;entry=entries[0]
 fields=entry['fields'];assert {k for k,v in fields.items() if v['secret']}==SECRET_KEYS and all(v['required'] and 'default' not in v for v in fields.values());assert not entry.get('installation')
 values={'TUYA_OWNER_DEVICE_ID_SECRET':DEVICE_ID,'TUYA_OWNER_LOCAL_KEY_SECRET':FIXTURE_KEY,'TUYA_OWNER_REFERENCE_SECRET':ref,'TUYA_OWNER_TENANT_ID':owner,'TUYA_OWNER_HOST':'172.31.220.240','TUYA_OWNER_PRODUCT_ID':PRODUCT_ID,'TUYA_OWNER_MODEL':'Synthetic Metering Socket','TUYA_OWNER_FIRMWARE':'fixture-3.5','TUYA_OWNER_PROFILE':'metering-socket-20240621-dp1-18-19-20-v35','TUYA_OWNER_MODE':'owner-self-hosted'}
 public={k:v for k,v in values.items() if k not in SECRET_KEYS}
 try:api('POST','/api/v1/plugin/installs',admin,{'plugin_id':'tuya-local','config':{'TUYA_OWNER_MODE':'disabled'}})
 except RuntimeError:pass
 else:raise AssertionError('opt-out install incorrectly accepted')
 no_values(entry,ref);gate('signed catalog secret field contract and opt-out installation refused')
 partial=dict(values);partial.pop('TUYA_OWNER_LOCAL_KEY_SECRET')
 row=api('POST','/api/v1/plugin/installs',admin,{'plugin_id':'tuya-local','config':partial},headers={'Idempotency-Key':'tp819-p063-partial'})
 assert row['state']=='pending_config' and 'TUYA_OWNER_LOCAL_KEY_SECRET' not in row['secrets_set'];no_values(row,ref);quiet(before,23);gate('missing secret pending config and zero upstream')
 row=api('PUT','/api/v1/plugin/installs/'+row['id']+'/config',admin,{'config':{'TUYA_OWNER_LOCAL_KEY_SECRET':FIXTURE_KEY}});install_id=row['id'];no_values(row,ref)
 def enabled():
  x=api('GET','/api/v1/plugin/installs/'+install_id,admin);no_values(x,ref)
  if x['state'] in ('failed','disabled','error'):raise AssertionError('installation failed')
  if x['state']=='enabled':return x
 row=wait(enabled,300);assert row['health']=='ok' and set(row['secrets_set'])==SECRET_KEYS and row['config']==public
 no_values(api('GET','/api/v1/plugin/catalog',admin),ref);gate('actual enabled install and secret keys only in API')
 # Exact active container from official Agent private ledger, not a simulator.
 ledger=json.loads(run('docker','exec','tp-agent-'+PROJECT,'cat','/run/agent/state/state.json.activation'));cid=ledger['instances']['tuya-local']['container_id'];assert re.fullmatch(r'[0-9a-f]{64}',cid)
 x=json.loads(run('docker','inspect','--format','{{json .}}',cid));assert x['State']['Running'] and x['Config']['User']=='65534:65534'
 expected_image=run('docker','image','inspect',PROJECT+'-p063:local','--format','{{.Id}}').strip();assert x['Image']==expected_image
 assert expected_image=='sha256:0b002a6965d19cebe9cf84a993c9d060df3a52da9067ad8892b33336a0c51d76'
 assert 'sha256:'+run('docker','exec',cid,'sha256sum','/app').split()[0]=='sha256:3f7bec78a8d99e2900adeedd5b0be4b51a8e10c552286806eb247ff6c06b3b17'
 gate('exact packaged image app verified in actual Agent runtime')

 assert x['HostConfig']['ReadonlyRootfs'] and 'ALL' in x['HostConfig']['CapDrop'] and not x['Mounts'] and x['HostConfig']['LogConfig']['Type']=='none'
 env=dict(v.split('=',1) for v in x['Config']['Env'] if '=' in v)
 assert all(env.get(k)==v for k,v in values.items()) and env['SERVICE_SYNC_INTERVAL']=='10s'
 assert run('docker','exec',cid,'id','-u').strip()=='65534'
 quiet(before,23);gate('actual rootless runtime with secret injection and no pre-access upstream')
 # Use actual Agent-prepared container network and DNS, not only declared catalog config.
 fixture=PROJECT+'_p063_fixture';nets=x['NetworkSettings']['Networks']
 assert set(nets)=={fixture} and 'tuya-local' in nets[fixture]['Aliases']
 assert env['THINGSPANEL_BACKEND_URL']=='http://backend:9999' and env['TP_MQTT_BROKER']=='tcp://mosquitto:1883'
 network=json.loads(run('docker','network','inspect',fixture))[0]
 assert network['Internal'] is True and network['EnableIPv6'] is False
 endpoints={}
 endpoint_ids=set()
 for service,target in (('backend',stock_endpoint('backend')),('mosquitto',stock_broker_endpoint())):
  endpoint_ids.add(target['Id']);endpoint=target['NetworkSettings']['Networks'][fixture]
  endpoints[service]=endpoint['IPAddress']
 sim=json.loads(run('docker','inspect','--format','{{json .}}',PROJECT+'-simulator'));endpoint_ids.add(sim['Id'])
 assert set(network['Containers'])==endpoint_ids|{cid}
 for name,ip in endpoints.items():
  answer=run('docker','exec',cid,'/bin/busybox','nslookup','-type=A',name,'127.0.0.11')
  # Separate DNS server address from answer; require only the inspected target.
  body=answer.split('Name:',1)[1]
  assert set(re.findall(r'(?m)^Address(?: [0-9]+)?:\s+([0-9.]+)\s*$',body))=={ip}
 gate('actual runtime only on internal bridge and exact local DNS endpoints')

 # Read-only exact platform-admin installation row (same ID returned by API).
 try:
  read_install_db(install_id,row['config'],set(row['secrets_set']),
                  [DEVICE_ID,FIXTURE_KEY,ref])
 except GateError as err:
  print('FAIL DB GATE '+str(err),flush=True)
  raise RuntimeError('scoped DB check failed') from None
 gate('scoped installation database row contains names not secret values')
 save_private(STATE,{'ref':ref,'owner':owner,'install_id':install_id,'cid':cid})
elif sys.argv[1]=='bind':
 st=read_private(STATE);ref=st['ref'];owner=st['owner'];before=counters();assert before==0
 other={'email':'tp819-p063-other@example.invalid','password':'Aa9!'+secrets.token_hex(12)}
 api('POST','/api/v1/user',admin,{**other,'name':'P063 foreign synthetic tenant','phone_number':'2025550101','remark':'isolated test'})
 ot=login(other);other_id=tid(admin,other['email']);assert other_id!=owner
 plugin=api('GET','/api/v1/service/plugin/info',tenant,query={'service_identifier':'tuya-local'});pid=plugin['id']
 foreign_plugin=api('GET','/api/v1/service/plugin/info',ot,query={'service_identifier':'tuya-local'});assert foreign_plugin['id']==pid
 form=api('GET','/api/v1/service/access/voucher/form',tenant,query={'service_plugin_id':pid});text=json.dumps(form);assert 'owner_reference' in text and 'owner_metadata_confirmed' in text and not re.search(r'"(?:local_key|device_id|host)"\s*:',text)
 no_values(form,ref);gate('actual tenant voucher form excludes vendor credentials')
 bad=access(tenant,pid,'P063 wrong ref',{'owner_reference':secrets.token_hex(32),'owner_metadata_confirmed':True})
 opt=access(tenant,pid,'P063 optout',{'owner_reference':ref,'owner_metadata_confirmed':False})
 foreign=access(ot,pid,'P063 foreign copied ref',{'owner_reference':ref,'owner_metadata_confirmed':True});assert foreign[2]==other_id
 assert not discover(tenant,bad[1]) and not discover(tenant,opt[1]) and not discover(ot,foreign[1]);quiet(before,23)
 gate('wrong ref opt-out and foreign tenant no discovery or upstream')
 foreign_cfg=config(ot,'P063 foreign model')
 try:d=bind(ot,foreign[0],foreign_cfg,'P063 foreign forged')
 except RuntimeError:
  rows=api('GET','/api/v1/device',ot,query={'service_access_id':foreign[0],'page':1,'page_size':100});assert rows['total']==0
 else:
  assert d.get('tenant_id')==other_id;quiet(before,23);assert_foreign_no_data(ot,d['id']);api('DELETE','/api/v1/device/'+d['id'],ot)
 quiet(before,23);gate('foreign forged binding rejected or no telemetry and zero upstream')
 good=access(tenant,pid,'P063 owned fixture',{'owner_reference':ref,'owner_metadata_confirmed':True});assert good[2]==owner
 found=wait(lambda:next((r for r in discover(tenant,good[1]) if r.get('device_number')==EXT),None),180)
 assert json.loads(found['protocol_config'])==PROTO and not found.get('is_bind');no_values(found,ref)
 count=counters();assert count>=1
 gate('legitimate owner identity cache from actual authenticated LAN fixture')
 # Legacy callback cannot authenticate caller tenant; copied exact ref may reveal only generic cached opaque identity.
 leaked=discover(ot,foreign[1]);assert not leaked or len(leaked)==1
 for hit in leaked:assert hit.get('device_number')==EXT and json.loads(hit['protocol_config'])==PROTO;no_values(hit,ref)
 assert counters()==count
 gate('copied reference cannot trigger upstream or expose vendor secrets')
 cfg=config(tenant,'P063 owned socket model');d=bind(tenant,good[0],cfg,'P063 owned fixture');actual='svc-'+hashlib.sha256((owner+':'+good[0]+':'+EXT).encode()).hexdigest()[:32]
 assert d['tenant_id']==owner and d['service_access_id']==good[0] and d['device_config_id']==cfg and d['device_number']==actual and json.loads(d['protocol_config'])==PROTO and d['is_enabled']=='enabled' and d['activate_flag']=='active'
 detail=api('GET','/api/v1/device/detail/'+d['id'],tenant);assert detail['id']==d['id'] and detail['tenant_id']==owner and detail['device_number']==actual
 try:api('GET','/api/v1/device/detail/'+d['id'],ot)
 except RuntimeError:pass
 else:raise AssertionError('foreign owner detail accessible')
 st.update({'device':d['id'],'access':good[0],'voucher':good[1],'foreign':foreign[0],'other':other,'bad':bad[0],'opt':opt[0]});save_private(STATE,st);gate('actual owner bound identity and foreign detail denied')
elif sys.argv[1]=='readback':
 st=read_private(STATE);device=st['device'];ref=st['ref'];ot=login(st['other'])
 # Original scope sync restarts owner and recreates shared mosquitto; verify the new child still uses exact owner.
 stock_broker_endpoint();gate('actual broker shared namespace preserved after stock scope refresh')
 wait(lambda:actual_current(tenant,device));gate('four fresh actual current measurements')
 wait(lambda:actual_history(tenant,device));gate('four actual history measurements')
 wait(lambda:(lambda x:x.get('is_online')==1 and x.get('device_status')==1)(api('GET','/api/v1/device/online/status/'+device,tenant)));gate('owner online actual status')
 assert_foreign_no_data(ot,device);gate('foreign tenant no current data')
 # No accepted controls and no vendor mutations.
 snapshot=counters();assert snapshot>=2;gate('independent authenticated fixture query count')
 api('DELETE','/api/v1/device/'+device,tenant)
 wait(lambda:any(r.get('device_number')==EXT and not r.get('is_bind') for r in discover(tenant,st['voucher'])),90)
 api('DELETE','/api/v1/service/access/'+st['access'],tenant)
 time.sleep(23);before=counters();quiet(before,23);assert not discover(tenant,st['voucher']);gate('owner unbound access revoked and no later upstream')
 for aid in (st['bad'],st['opt']):api('DELETE','/api/v1/service/access/'+aid,tenant)
 api('DELETE','/api/v1/service/access/'+st['foreign'],ot)
 # No raw output: scan actual backend/agent logs only inside process and require no synthetic secret values.
 for args in [['docker','compose','logs','--no-color','backend'],['docker','logs','tp-agent-'+PROJECT]]:
  text=run(*args)
  no_values(text,ref)
 gate('actual backend Agent logs contain no fixture secrets')
else:raise AssertionError('unknown gate phase')
