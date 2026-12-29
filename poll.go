package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	tuya "github.com/cB-Sigma/tuyalan"
	"math"
	"net"
	"regexp"
	"strconv"
	"strings"
	"time"
)

type pollConfig struct {
	Host, DeviceID, LocalKey, ProductID, Model, Firmware, Profile string
	IntervalSeconds, TimeoutSeconds                               int
}
type sample struct {
	ID, Name string
	Values   map[string]any
	Observed time.Time
	Err      error
}
type pollError struct {
	reason     string
	retryAfter time.Duration
}

func (e *pollError) Error() string { return e.reason }

var label = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_. -]{0,95}$`)
var deviceID = regexp.MustCompile(`^[A-Za-z0-9_-]{8,64}$`)

func seconds(m map[string]any, k string, d, min, max int) (int, error) {
	v, ok := m[k]
	if !ok {
		return d, nil
	}
	var n int
	switch x := v.(type) {
	case int:
		n = x
	case float64:
		if math.Trunc(x) != x || x < float64(min) || x > float64(max) {
			return 0, errors.New("invalid interval")
		}
		n = int(x)
	case string:
		var e error
		n, e = strconv.Atoi(x)
		if e != nil {
			return 0, errors.New("invalid interval")
		}
	default:
		return 0, errors.New("invalid interval")
	}
	if n < min || n > max {
		return 0, errors.New("invalid interval")
	}
	return n, nil
}
func parseConfig(v map[string]any) (pollConfig, error) {
	var c pollConfig
	c.Host = value(v, "host")
	c.DeviceID = value(v, "device_id")
	c.LocalKey, _ = v["local_key"].(string)
	c.ProductID = value(v, "product_id")
	c.Model = value(v, "model")
	c.Firmware = value(v, "firmware")
	c.Profile = value(v, "profile")
	if yes, _ := v["owner_metadata_confirmed"].(bool); !yes {
		return c, errors.New("owner verified device and DP mapping required")
	}
	ip := net.ParseIP(c.Host)
	if ip == nil || blockedAddress(ip) || (!ip.IsPrivate() && !ip.IsLoopback()) {
		return c, errors.New("literal private LAN device IP required")
	}
	if !deviceID.MatchString(c.DeviceID) || !deviceID.MatchString(c.ProductID) || !label.MatchString(c.Model) || !label.MatchString(c.Firmware) || len(c.LocalKey) != 16 || strings.ContainsAny(c.LocalKey, "\x00\r\n") {
		return c, errors.New("device owner metadata or local key invalid")
	}
	if c.Profile != "metering-socket-20240621-dp1-18-19-20-v35" {
		return c, errors.New("verified standard metering socket profile required")
	}
	var e error
	if c.IntervalSeconds, e = seconds(v, "interval_seconds", 60, 30, 86400); e != nil {
		return c, e
	}
	c.TimeoutSeconds, e = seconds(v, "timeout_seconds", 10, 1, 15)
	return c, e
}
func blockedAddress(ip net.IP) bool {
	return ip.IsUnspecified() || ip.IsMulticast() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast()
}
func parseAllowCIDRs(raw string) ([]*net.IPNet, error) {
	var out []*net.IPNet
	for _, v := range strings.FieldsFunc(raw, func(r rune) bool { return r == ',' || r == ' ' || r == '\t' || r == '\n' }) {
		_, n, e := net.ParseCIDR(v)
		if e != nil {
			return nil, errors.New("invalid allowed CIDR")
		}
		bits, _ := n.Mask.Size()
		if bits == 0 {
			return nil, errors.New("universal CIDR not allowed")
		}
		out = append(out, n)
	}
	return out, nil
}
func destinationAllowed(ip net.IP, nets []*net.IPNet) bool {
	if ip == nil || blockedAddress(ip) || (!ip.IsPrivate() && !ip.IsLoopback()) {
		return false
	}
	for _, n := range nets {
		if n.Contains(ip) {
			return true
		}
	}
	return false
}
func groupKey(c pollConfig) string {
	b, _ := json.Marshal(c)
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}
func alias(c pollConfig) string {
	h := sha256.Sum256([]byte("tuya-local\x00" + c.DeviceID + "\x00" + c.ProductID))
	return hex.EncodeToString(h[:16])
}
func deviceNumber(_ pollConfig, id string) string { return "tuya-" + id }
func numericDP(v any, max float64) (float64, bool) {
	n, ok := v.(float64)
	return n, ok && !math.IsNaN(n) && !math.IsInf(n, 0) && math.Trunc(n) == n && n >= 0 && n <= max
}
func decodeDPS(d map[string]any) (map[string]any, error) {
	on, ok := d["1"].(bool)
	if !ok {
		return nil, errors.New("verified switch state missing")
	}
	a, aok := numericDP(d["18"], 30000)
	w, wok := numericDP(d["19"], 80000)
	v, vok := numericDP(d["20"], 5000)
	if !aok || !wok || !vok {
		return nil, errors.New("verified measurement DP missing or malformed")
	}
	// DP17 is incremental and must not be presented as total energy.
	output := float64(0)
	if on {
		output = 1
	}
	return map[string]any{"output": output, "current": a / 1000, "power": w / 10, "voltage": v / 10}, nil
}
func poll(ctx context.Context, c pollConfig, allowed []*net.IPNet, now time.Time) ([]sample, error) {
	if !destinationAllowed(net.ParseIP(c.Host), allowed) {
		return nil, errors.New("device outside operator approved LAN")
	}
	values, e := readSocket(ctx, c, net.JoinHostPort(c.Host, "6668"))
	if e != nil {
		return nil, e
	}
	return []sample{{ID: alias(c), Name: "Tuya metering socket", Values: values, Observed: time.Now().UTC()}}, nil
}
func readSocket(ctx context.Context, c pollConfig, addr string) (map[string]any, error) {
	ctx, cancel := context.WithTimeout(ctx, time.Duration(c.TimeoutSeconds)*time.Second)
	defer cancel()
	deadline, _ := ctx.Deadline()
	remain := time.Until(deadline)
	if remain <= 0 {
		return nil, errors.New("device timeout")
	}
	conn, e := tuya.Dial(ctx, addr, "3.5", c.DeviceID, []byte(c.LocalKey), remain)
	if e != nil {
		return nil, errors.New("device secure authentication failed")
	}
	defer conn.Close()
	stop := context.AfterFunc(ctx, func() { _ = conn.Close() })
	defer stop()
	if e = conn.SetReadDeadline(deadline); e != nil {
		return nil, errors.New("device session unavailable")
	}
	if e = conn.Query(); e != nil {
		return nil, errors.New("device query failed")
	}
	// Only query response accepted; unsolicited state changes are not a fresh poll.
	resp, e := conn.Recv()
	if e != nil || resp.Cmd != tuya.CmdDPQueryNew || (resp.HasRet && resp.Ret != 0) {
		return nil, errors.New("device query response invalid")
	}
	dps, ok := tuya.DPS(resp.Payload)
	if !ok {
		return nil, errors.New("invalid device data")
	}
	return decodeDPS(dps)
}
