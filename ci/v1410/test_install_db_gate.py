"""Pure DB gate parsing and fail-closed query contract tests; no live user DB."""
import json
import subprocess
import unittest
from install_db_gate import check, query, read, GateError

ID = "11111111-2222-4333-8444-555555555555"
PUBLIC = {"TUYA_OWNER_PROFILE":"kia", "TUYA_OWNER_TENANT_ID":"abcd1234", "TUYA_OWNER_MODE":"owner-self-hosted"}
KEYS = {"TUYA_OWNER_DEVICE_ID_SECRET","TUYA_OWNER_LOCAL_KEY_SECRET","TUYA_OWNER_REFERENCE_SECRET","TUYA_OWNER_REFERENCE_SECRET"}
FORBIDDEN = ["synthetic-owner-client-value","synthetic-owner-password-value","TST0123456789ABCD","0123456789abcdef"*4]
ROW = {"id":ID,"tenant_id":"","plugin_id":"tuya-local","state":"enabled",
       "config":json.dumps(PUBLIC),"keys":json.dumps(sorted(KEYS))}

class Tests(unittest.TestCase):
    def verify(self, row):
        check(json.dumps(row),ID,PUBLIC,KEYS,FORBIDDEN)
    def test_exact_text_pass(self):
        self.verify(ROW)
    def test_identity_and_query_scoped(self):
        begin, select, commit = query(ID)
        self.assertEqual((begin,commit),("BEGIN READ ONLY","COMMIT"))
        self.assertIn("WHERE id='"+ID+"' AND tenant_id='' AND plugin_id='tuya-local'",select)
        with self.assertRaisesRegex(GateError,"invalid-install-id"):
            query(ID+"'; DELETE FROM plugin_installations;")
        with self.assertRaisesRegex(GateError,"row-identity"):
            self.verify(dict(ROW,tenant_id="abcd1234"))
    def test_secret_value_fails_without_echo(self):
        with self.assertRaises(GateError) as caught:
            self.verify(dict(ROW,config=json.dumps({**PUBLIC,"extra":FORBIDDEN[1]})))
        self.assertEqual(str(caught.exception),"forbidden-value")
    def test_row_count_and_json(self):
        for raw, expected in (("", "row-count"),(json.dumps(ROW)+"\n"+json.dumps(ROW),"row-count"),("{","row-json")):
            with self.assertRaisesRegex(GateError,expected):
                check(raw,ID,PUBLIC,KEYS,FORBIDDEN)
    def test_keys_and_public_mismatch(self):
        for row, expected in [(dict(ROW,keys=json.dumps([*KEYS,"extra"])), "key-set"),
                              (dict(ROW,keys=json.dumps([*KEYS,*KEYS])), "key-set"),
                              (dict(ROW,config=json.dumps(dict(PUBLIC,TUYA_OWNER_PROFILE="hyundai"))), "public-config"),
                              (dict(ROW,keys=[],config=PUBLIC),"text-json-shape")]:
            with self.assertRaisesRegex(GateError,expected):
                self.verify(row)
    def test_query_failure_only_category(self):
        def proc(args,**kwargs):
            self.assertIn("-w",args[-8])
            self.assertEqual(args[-6:],["-c",query(ID)[0],"-c",query(ID)[1],"-c",query(ID)[2]])
            return subprocess.CompletedProcess(args,1,"",'ERROR relation "plugin_installations" does not exist')
        with self.assertRaisesRegex(GateError,"query-relation"):
            read(ID,PUBLIC,KEYS,FORBIDDEN,proc)
    def test_successful_query_contract(self):
        def proc(args,**kwargs):
            self.assertEqual(args[:5],["docker","compose","exec","-T","postgres"])
            self.assertEqual(args[-6:],["-c",query(ID)[0],"-c",query(ID)[1],"-c",query(ID)[2]])
            return subprocess.CompletedProcess(args,0,json.dumps(ROW)+"\n","")
        read(ID,PUBLIC,KEYS,FORBIDDEN,proc)

if __name__=="__main__":
    unittest.main()
