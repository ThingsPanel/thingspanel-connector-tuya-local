package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	mqtt "github.com/eclipse/paho.mqtt.golang"
	sdk "github.com/thingspanel/device-connector-sdk-go"
	"log/slog"
	"net"
	"strings"
	"sync"
	"time"
)

type binding struct {
	token  string
	client mqtt.Client
}
type handler struct {
	info                 sdk.ConnectorInfo
	owner                ownerConfig
	allowedCIDRs         []*net.IPNet
	mu                   sync.Mutex
	discoveryUntil       time.Time
	boundID, boundAccess string
	bound                *binding
	next                 time.Time // Only the serial reconciler writes this.
	failures             int
	reconcile            chan struct{}
	publishOverride      func(string, string, map[string]any, bool) error
}

func newHandler(info sdk.ConnectorInfo, o ownerConfig, allow []*net.IPNet) *handler {
	return &handler{info: info, owner: o, allowedCIDRs: allow, reconcile: make(chan struct{}, 1)}
}
func value(m map[string]any, k string) string { s, _ := m[k].(string); return strings.TrimSpace(s) }
func marshal(v any) string                    { b, _ := json.Marshal(v); return string(b) }
func clone(m map[string]any) map[string]any {
	var out map[string]any
	_ = json.Unmarshal([]byte(marshal(m)), &out)
	return out
}
func (h *handler) FormConfig(context.Context) (sdk.FormConfig, error) {
	return sdk.FormConfig{Schema: map[string]any{"type": "object", "title": "Tuya owner-local metering socket", "properties": map[string]any{"owner_reference": map[string]any{"type": "string", "title": "Operator-generated random reference", "inputType": "password"}, "owner_metadata_confirmed": map[string]any{"type": "boolean", "title": "Confirm own authorized metering socket, metadata, and usage scope", "default": false}}, "required": []string{"owner_reference", "owner_metadata_confirmed"}}, UISchema: map[string]any{"owner_reference": map[string]any{"ui:widget": "password"}}}, nil
}
func (h *handler) FormConfigFor(ctx context.Context, r sdk.FormConfigRequest) (sdk.FormConfig, error) {
	if r.FormType == "CFG" {
		return sdk.FormConfig{Schema: map[string]any{"type": "object", "properties": map[string]any{"remote_id": map[string]any{"type": "string"}, "device_number": map[string]any{"type": "string"}}, "required": []string{"remote_id", "device_number"}}}, nil
	}
	return h.FormConfig(ctx)
}
func (h *handler) RawFormDataFor(_ context.Context, r sdk.FormConfigRequest) (any, bool, error) {
	if r.FormType == "VCRT" {
		return map[string]any{}, true, nil
	}
	return nil, false, nil
}
func (h *handler) ListDevices(_ context.Context, r sdk.DeviceListRequest) (sdk.DeviceListResponse, error) {
	var v map[string]any
	if json.Unmarshal([]byte(r.Voucher), &v) != nil || !h.owner.validReference(v) {
		return sdk.DeviceListResponse{}, errors.New("owner access unavailable")
	}
	found := []sdk.DiscoveredDevice{}
	h.mu.Lock()
	ready := time.Now().Before(h.discoveryUntil)
	h.mu.Unlock()
	if !ready {
		return sdk.DeviceListResponse{List: found}, nil
	}
	if r.Page <= 1 {
		n := deviceNumber(h.owner.cfg, alias(h.owner.cfg))
		found = append(found, sdk.DiscoveredDevice{DeviceName: "Tuya metering socket", DeviceNumber: n, Description: "Owner-authorized LAN metering", ProtocolConfig: marshal(map[string]any{"remote_id": n, "device_number": n})})
	}
	return sdk.DeviceListResponse{Total: 1, List: found}, nil
}

// SDK callbacks from stock CE cannot prove caller identity. They never grant access.
func (h *handler) signal() {
	select {
	case h.reconcile <- struct{}{}:
	default:
	}
}
func (h *handler) OnDeviceAdd(context.Context, sdk.DeviceAddRequest) error { h.signal(); return nil }
func (h *handler) OnConfigUpdate(context.Context, sdk.ConfigUpdateRequest) error {
	h.signal()
	return nil
}
func (h *handler) OnDeviceDelete(context.Context, sdk.DeviceDeleteRequest) error {
	h.signal()
	return nil
}
func (h *handler) OnEvent(context.Context, sdk.EventNotification) error { h.signal(); return nil }
func (h *handler) clearLocked() {
	if h.bound != nil && h.bound.client != nil {
		h.bound.client.Disconnect(100)
	}
	h.bound = nil
	h.boundID = ""
	h.boundAccess = ""
}
func (h *handler) clear() {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.clearLocked()
	h.discoveryUntil = time.Time{}
}
func (h *handler) invalidateBinding(a accessChoice) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.bound != nil && (a.id != h.boundAccess || a.deviceID != h.boundID || a.token != h.bound.token) {
		h.clearLocked()
	}
	if a.id == "" {
		h.discoveryUntil = time.Time{}
	}
}

// reconcileOnce is serial. Every device query and every telemetry write requires
// a fresh authenticated SDK service-access list. No cache grants authority.
func reconcileOnce(ctx context.Context, p accessLister, h *handler) error {
	before, e := chooseAccess(ctx, p, h.owner)
	if e != nil || before.id == "" {
		h.clear()
		return e
	}
	h.invalidateBinding(before)
	if time.Now().Before(h.next) {
		return nil
	}
	// A sole valid owner access enables discovery; only an exact valid bound
	// device may ever receive that poll's telemetry.
	samples, e := poll(ctx, h.owner.cfg, h.allowedCIDRs, time.Now())
	now := time.Now()
	delay := time.Duration(h.owner.cfg.IntervalSeconds) * time.Second
	if e != nil {
		h.failures++
		n := h.failures
		if n > 6 {
			n = 6
		}
		b := time.Second * time.Duration(1<<n)
		if b > delay {
			delay = b
		}
	} else {
		h.failures = 0
	}
	h.next = now.Add(delay)
	after, aerr := chooseAccess(ctx, p, h.owner)
	if aerr != nil || after.id == "" || after != before {
		h.clear()
		return aerr
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if e == nil && len(samples) == 1 && samples[0].ID == alias(h.owner.cfg) {
		h.discoveryUntil = now.Add(delay + 15*time.Second)
	} else {
		h.discoveryUntil = time.Time{}
	}
	if after.deviceID == "" {
		h.clearLocked()
		return e
	}
	if h.bound == nil {
		h.bound = &binding{token: after.token}
		h.boundID = after.deviceID
		h.boundAccess = after.id
	}
	online := e == nil && len(samples) == 1 && samples[0].ID == alias(h.owner.cfg)
	var payload map[string]any
	if online {
		payload = clone(samples[0].Values)
		payload["observed_at"] = samples[0].Observed.UTC().Format(time.RFC3339Nano)
	}
	if err := h.publishLocked(after.deviceID, h.bound, payload, online); err != nil {
		return errors.New("telemetry publish unavailable")
	}
	return e
}
func startReconciliation(ctx context.Context, p *sdk.PlatformClient, h *handler) {
	ticker := time.NewTicker(10 * time.Second)
	defer ticker.Stop()
	defer h.clear()
	for {
		if e := reconcileOnce(ctx, p, h); e != nil {
			if sdk.IsAuthFailure(e) {
				slog.Warn("managed identity rejected")
				return
			}
			slog.Warn("managed reconciliation or device unavailable")
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		case <-h.reconcile:
		}
	}
}
func (h *handler) publishLocked(id string, b *binding, payload map[string]any, online bool) error {
	if h.publishOverride != nil {
		return h.publishOverride(id, b.token, payload, online)
	}
	if h.info.MQTTBroker == "" || b.token == "" {
		return errors.New("MQTT unavailable")
	}
	if b.client == nil || !b.client.IsConnected() {
		if b.client != nil {
			b.client.Disconnect(100)
			b.client = nil
		}
		opts := mqtt.NewClientOptions().AddBroker(h.info.MQTTBroker).SetClientID("tuya-local-" + id).SetUsername(b.token).SetConnectTimeout(5 * time.Second).SetAutoReconnect(false)
		c := mqtt.NewClient(opts)
		tok := c.Connect()
		if !tok.WaitTimeout(6*time.Second) || tok.Error() != nil {
			c.Disconnect(100)
			return errors.New("MQTT connect failed")
		}
		b.client = c
	}
	send := func(topic string, msg []byte) error {
		t := b.client.Publish(topic, 1, false, msg)
		if !t.WaitTimeout(5*time.Second) || t.Error() != nil {
			b.client.Disconnect(100)
			b.client = nil
			return errors.New("MQTT publish failed")
		}
		return nil
	}
	status := []byte("0")
	if online {
		body, err := json.Marshal(payload)
		if err != nil {
			return fmt.Errorf("invalid telemetry")
		}
		if err := send("devices/telemetry", body); err != nil {
			return err
		}
		status = []byte("1")
	}
	return send("devices/status/"+id, status)
}
