package main

import (
	"context"
	"encoding/json"
	"errors"
	sdk "github.com/thingspanel/device-connector-sdk-go"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

const ref = "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789"

func ownerFixture(t *testing.T) ownerConfig {
	t.Helper()
	c, e := parseConfig(config())
	if e != nil {
		t.Fatal(e)
	}
	return ownerConfig{cfg: c, tenant: "owner-tenant", reference: ref}
}
func voucher(o ownerConfig) map[string]any {
	return map[string]any{"owner_reference": o.reference, "owner_metadata_confirmed": true}
}
func pdevice(o ownerConfig, tenant string) map[string]any {
	num := deviceNumber(o.cfg, alias(o.cfg))
	return map[string]any{"id": "device-one", "tenant_id": tenant, "is_enabled": "enabled", "activate_flag": "active", "protocol_config": marshal(map[string]any{"remote_id": num, "device_number": num}), "voucher": marshal(map[string]any{"username": "fixture-platform-token"})}
}
func access(o ownerConfig, tenant string, d ...map[string]any) map[string]any {
	return map[string]any{"id": "access-one", "tenant_id": tenant, "voucher": marshal(voucher(o)), "devices": d}
}

type accessFake struct {
	rows  []map[string]any
	next  []map[string]any
	calls int
	err   error
}

func (f *accessFake) ServiceAccessList(context.Context) (json.RawMessage, error) {
	f.calls++
	r := f.rows
	if f.calls > 1 && f.next != nil {
		r = f.next
	}
	return json.RawMessage(marshal(r)), f.err
}
func TestStrictOwnerConfig(t *testing.T) {
	o := ownerFixture(t)
	if !o.validReference(voucher(o)) {
		t.Fatal("owner ref refused")
	}
	for _, key := range []string{"local_key", "device_id", "host", "remote_id"} {
		v := voucher(o)
		v[key] = "x"
		if o.validReference(v) {
			t.Fatal("accepted additional config")
		}
	}
	v := voucher(o)
	v["owner_reference"] = "wrong"
	if o.validReference(v) {
		t.Fatal("wrong ref accepted")
	}
	e := map[string]string{"TUYA_OWNER_HOST": "127.0.0.1", "TUYA_OWNER_DEVICE_ID_SECRET": "mock-device-001", "TUYA_OWNER_LOCAL_KEY_SECRET": testKey, "TUYA_OWNER_PRODUCT_ID": "fake-product", "TUYA_OWNER_MODEL": "Synthetic Metering Socket", "TUYA_OWNER_FIRMWARE": "fixture-3.5", "TUYA_OWNER_PROFILE": "metering-socket-20240621-dp1-18-19-20-v35", "TUYA_OWNER_MODE": "owner-self-hosted", "TUYA_OWNER_TENANT_ID": "owner-tenant", "TUYA_OWNER_REFERENCE_SECRET": ref}
	get := func(k string) string { return e[k] }
	if _, err := loadOwner(get); err != nil {
		t.Fatal(err)
	}
	delete(e, "TUYA_OWNER_LOCAL_KEY_SECRET")
	if _, err := loadOwner(get); err == nil {
		t.Fatal("missing operator secret accepted")
	}
}
func TestAccessScope(t *testing.T) {
	o := ownerFixture(t)
	valid := access(o, o.tenant, pdevice(o, o.tenant))
	ctx := context.Background()
	for name, rows := range map[string][]map[string]any{"owner": {valid}, "foreign": {access(o, "other", pdevice(o, "other"))}, "wrong-ref": {func() map[string]any {
		a := clone(valid)
		a["voucher"] = marshal(map[string]any{"owner_reference": "wrong", "owner_metadata_confirmed": true})
		return a
	}()}, "double": {valid, valid}, "foreign-device": {access(o, o.tenant, pdevice(o, "other"))}, "double-device": {access(o, o.tenant, pdevice(o, o.tenant), pdevice(o, o.tenant))}} {
		t.Run(name, func(t *testing.T) {
			x, e := chooseAccess(ctx, &accessFake{rows: rows}, o)
			switch name {
			case "owner":
				if e != nil || x.deviceID != "device-one" {
					t.Fatal("owner failed")
				}
			case "double", "double-device":
				if e == nil || x.deviceID != "" {
					t.Fatal("ambiguous accepted")
				}
			default:
				if e != nil || x.deviceID != "" {
					t.Fatal("foreign accepted")
				}
			}
		})
	}
}
func TestOwnerScopeDiscoveryReadbackAndRevocation(t *testing.T) {
	o := ownerFixture(t)
	allow, _ := parseAllowCIDRs("127.0.0.1/32")
	h := newHandler(sdk.ConnectorInfo{}, o, allow)
	ctx := context.Background()
	f, _ := h.FormConfig(ctx)
	s := marshal(f)
	for _, forbidden := range []string{"local_key", "device_id", testKey, ref} {
		if strings.Contains(s, forbidden) {
			t.Fatal("secret field/value in voucher form")
		}
	}
	before, e := h.ListDevices(ctx, sdk.DeviceListRequest{Voucher: marshal(voucher(o))})
	if e != nil || before.Total != 0 {
		t.Fatal("pre-access discovery")
	}
	_ = h.OnDeviceAdd(ctx, sdk.DeviceAddRequest{DeviceID: "forged", AccessToken: "foreign", DeviceConfig: voucher(o)})
	if h.bound != nil {
		t.Fatal("callback granted access")
	}
	fake := &accessFake{rows: []map[string]any{access(o, "foreign", pdevice(o, "foreign"))}}
	if e = reconcileOnce(ctx, fake, h); e != nil || h.bound != nil || !h.next.IsZero() {
		t.Fatal("foreign connected")
	}
	l, e := net.Listen("tcp", "127.0.0.1:6668")
	if e != nil {
		t.Fatal(e)
	}
	defer l.Close()
	calls := 0
	h.publishOverride = func(id, token string, p map[string]any, online bool) error {
		calls++
		if id != "device-one" || token != "fixture-platform-token" || p["power"] != 105.0 || p["output"] != 1.0 || !online {
			return errors.New("unexpected payload")
		}
		return nil
	}
	runFixture := func() {
		done := make(chan error, 1)
		go fakeFixture(l, "ok", done)
		if err := reconcileOnce(ctx, fake, h); err != nil {
			t.Fatal(err)
		}
		if err := <-done; err != nil {
			t.Fatal(err)
		}
	}
	valid := access(o, o.tenant, pdevice(o, o.tenant))
	fake.rows = []map[string]any{valid}
	fake.calls = 0
	runFixture()
	if fake.calls != 2 || calls != 1 || h.boundID != "device-one" {
		t.Fatal("fresh list gates absent")
	}
	found, e := h.ListDevices(ctx, sdk.DeviceListRequest{Voucher: marshal(voucher(o))})
	if e != nil || found.Total != 1 {
		t.Fatal("owner discovery not cached")
	}
	for _, forbidden := range []string{testKey, ref, o.cfg.DeviceID} {
		if strings.Contains(marshal(found), forbidden) {
			t.Fatal("discovery leak")
		}
	}
	// Revoke during the next wire sample. No stale publish.
	h.next = time.Time{}
	fake.calls = 0
	fake.next = []map[string]any{}
	runFixture()
	if calls != 1 || h.bound != nil {
		t.Fatal("revoked sample published")
	}
	found, _ = h.ListDevices(ctx, sdk.DeviceListRequest{Voucher: marshal(voucher(o))})
	if found.Total != 0 {
		t.Fatal("revoked discovery remains")
	}
}

func TestActualSDKAuthenticatedEntry(t *testing.T) {
	o := ownerFixture(t)
	allow, _ := parseAllowCIDRs("127.0.0.1/32")
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer runtime-fixture" || r.Method != "POST" || r.URL.Path != "/api/v1/plugin/service/access/list" {
			t.Errorf("unexpected SDK authorization or entrypoint: %s", r.URL.Path)
			w.WriteHeader(403)
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"data": []map[string]any{access(o, "foreign", pdevice(o, "foreign"))}})
	}))
	defer backend.Close()
	info := sdk.ConnectorInfo{ServiceIdentifier: "tuya-local", InstanceID: "fixture", BackendURL: backend.URL, RuntimeToken: "runtime-fixture"}
	h := newHandler(info, o, allow)
	server := sdk.NewServer(info, h)
	req := httptest.NewRequest("GET", "/api/v1/plugin/device/list?voucher="+url.QueryEscape(marshal(voucher(o))), nil)
	w := httptest.NewRecorder()
	server.ServeHTTP(w, req)
	if strings.Contains(w.Body.String(), deviceNumber(o.cfg, alias(o.cfg))) || strings.Contains(w.Body.String(), testKey) {
		t.Fatal("pre-access discovery")
	}
	if e := reconcileOnce(context.Background(), server.Platform(), h); e != nil || !h.next.IsZero() {
		t.Fatal("foreign SDK access triggered poll")
	}
}
