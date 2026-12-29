package main

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
)

type platformDevice struct {
	ID       string          `json:"id"`
	Tenant   string          `json:"tenant_id"`
	Enabled  string          `json:"is_enabled"`
	Active   string          `json:"activate_flag"`
	Protocol json.RawMessage `json:"protocol_config"`
	Voucher  json.RawMessage `json:"voucher"`
}
type platformAccess struct {
	ID      string           `json:"id"`
	Tenant  string           `json:"tenant_id"`
	Voucher json.RawMessage  `json:"voucher"`
	Devices []platformDevice `json:"devices"`
}
type accessChoice struct{ id, deviceID, token string }
type accessLister interface {
	ServiceAccessList(context.Context) (json.RawMessage, error)
}

func object(raw json.RawMessage) map[string]any {
	var s string
	if json.Unmarshal(raw, &s) == nil {
		raw = []byte(s)
	}
	var m map[string]any
	if json.Unmarshal(raw, &m) != nil {
		return nil
	}
	return m
}
func chooseAccess(ctx context.Context, p accessLister, o ownerConfig) (accessChoice, error) {
	raw, e := p.ServiceAccessList(ctx)
	if e != nil {
		return accessChoice{}, e
	}
	var data []platformAccess
	if json.Unmarshal(raw, &data) != nil {
		return accessChoice{}, errors.New("invalid service access list")
	}
	var chosen *platformAccess
	for i := range data {
		a := &data[i]
		if a.ID == "" || a.Tenant != o.tenant || !o.validReference(object(a.Voucher)) {
			continue
		}
		if chosen != nil {
			return accessChoice{}, errors.New("ambiguous owner access")
		}
		chosen = a
	}
	if chosen == nil {
		return accessChoice{}, nil
	}
	result := accessChoice{id: chosen.ID}
	n := deviceNumber(o.cfg, alias(o.cfg))
	for i := range chosen.Devices {
		d := &chosen.Devices[i]
		if d.ID == "" || d.Tenant != o.tenant || d.Enabled != "enabled" || d.Active != "active" || strings.ContainsAny(d.ID, "/# +\x00\r\n") {
			continue
		}
		proto := object(d.Protocol)
		token := value(object(d.Voucher), "username")
		if len(proto) != 2 || value(proto, "remote_id") != n || value(proto, "device_number") != n || token == "" {
			continue
		}
		if result.deviceID != "" {
			return accessChoice{}, errors.New("ambiguous owner binding")
		}
		result.deviceID = d.ID
		result.token = token
	}
	return result, nil
}
