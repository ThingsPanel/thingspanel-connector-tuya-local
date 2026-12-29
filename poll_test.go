package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/json"
	"errors"
	tuya "github.com/cB-Sigma/tuyalan"

	"io"
	"net"
	"testing"
	"time"
)

const testKey = "fixtureKey123456"

func fakeFixture(l net.Listener, mode string, done chan<- error) {
	defer close(done)
	c, e := l.Accept()
	if e != nil {
		done <- e
		return
	}
	defer c.Close()
	_ = c.SetDeadline(time.Now().Add(2 * time.Second))
	read := func(key []byte) (tuya.Message, error) {
		b, e := tuya.ReadFrame(c)
		if e != nil {
			return tuya.Message{}, e
		}
		return tuya.Decode6699(b, key, false)
	}
	send := func(key []byte, seq, cmd uint32, p []byte, tamper bool) error {
		b, e := tuya.Encode6699(tuya.Message{Seq: seq, Cmd: cmd, HasRet: true, Payload: p}, key)
		if e != nil {
			return e
		}
		if tamper {
			b[len(b)-10] ^= 1
		}
		_, e = c.Write(b)
		return e
	}
	key := []byte(testKey)
	m, e := read(key)
	if e != nil {
		done <- e
		return
	}
	if m.Cmd != tuya.CmdSessKeyStart || len(m.Payload) != 16 {
		done <- errors.New("invalid handshake start")
		return
	}
	nonce := append([]byte(nil), m.Payload...)
	devnonce := []byte("fake-servernonce")
	mac := hmac.New(sha256.New, key)
	mac.Write(nonce)
	if mode == "badproof" {
		mac.Write([]byte("invalid"))
	}
	if e = send(key, m.Seq, tuya.CmdSessKeyResp, append(append([]byte(nil), devnonce...), mac.Sum(nil)...), false); e != nil {
		done <- e
		return
	}
	m, e = read(key)
	if e != nil {
		done <- e
		return
	}
	mac = hmac.New(sha256.New, key)
	mac.Write(devnonce)
	if m.Cmd != tuya.CmdSessKeyFinish || !hmac.Equal(m.Payload, mac.Sum(nil)) {
		done <- errors.New("invalid handshake finish")
		return
	}
	session, e := tuya.SessionKey("3.5", key, nonce, devnonce)
	if e != nil {
		done <- e
		return
	}
	m, e = read(session)
	if e != nil {
		done <- e
		return
	}
	if m.Cmd != tuya.CmdDPQueryNew || string(m.Payload) != "{}" {
		done <- errors.New("not a read-only query")
		return
	}
	cmd := uint32(tuya.CmdDPQueryNew)
	payload := []byte(`{"dps":{"1":true,"18":450,"19":1050,"20":2205,"17":500}}`)
	if mode == "push" {
		cmd = tuya.CmdStatus
		payload = append(tuya.VersionHeader("3.5"), payload...)
	}
	if mode == "missing" {
		payload = []byte(`{"dps":{"1":true}}`)
	}
	done <- send(session, m.Seq, cmd, payload, mode == "tamper")
}
func config() map[string]any {
	return map[string]any{"host": "127.0.0.1", "device_id": "mock-device-001", "local_key": testKey, "product_id": "fake-product", "model": "Synthetic Metering Socket", "firmware": "fixture-3.5", "profile": "metering-socket-20240621-dp1-18-19-20-v35", "owner_metadata_confirmed": true, "timeout_seconds": 1}
}
func TestLocalAuthenticatedWire(t *testing.T) {
	for _, mode := range []string{"ok", "tamper", "badproof", "wrongkey", "push", "missing"} {
		t.Run(mode, func(t *testing.T) {
			l, e := net.Listen("tcp", "127.0.0.1:0")
			if e != nil {
				t.Fatal(e)
			}
			defer l.Close()
			done := make(chan error, 1)
			go fakeFixture(l, mode, done)
			c, e := parseConfig(config())
			if e != nil {
				t.Fatal(e)
			}
			if mode == "wrongkey" {
				c.LocalKey = "wrongSecret12345"
			}
			v, e := readSocket(context.Background(), c, l.Addr().String())
			if mode == "ok" {
				if e != nil || v["current"] != .45 || v["power"] != 105.0 || v["voltage"] != 220.5 || v["output"] != 1.0 || len(v) != 4 {
					t.Fatalf("unexpected data %v %v", v, e)
				}
			} else if e == nil || v != nil {
				t.Fatal("invalid response accepted")
			}
			select {
			case fixtureErr := <-done:
				if mode != "wrongkey" && mode != "badproof" && fixtureErr != nil && !errors.Is(fixtureErr, io.EOF) {
					t.Fatal(fixtureErr)
				}
			case <-time.After(3 * time.Second):
				t.Fatal("fixture stalled")
			}
		})
	}
}
func TestMetadataAndMapping(t *testing.T) {
	for _, k := range []string{"owner_metadata_confirmed", "product_id", "model", "firmware", "profile", "local_key"} {
		m := config()
		delete(m, k)
		if _, e := parseConfig(m); e == nil {
			t.Errorf("accepted missing %s", k)
		}
	}
	m := config()
	m["host"] = "1.1.1.1"
	if _, e := parseConfig(m); e == nil {
		t.Fatal("accepted public egress")
	}
	for _, raw := range []string{`{"1":true,"18":0.1,"19":0,"20":0}`, `{"1":1,"18":0,"19":0,"20":0}`, `{"1":true,"18":0,"19":-1,"20":0}`, `{"1":true,"18":0,"19":0,"20":6000}`, `{"1":true,"18":0,"19":0,"20":null}`} {
		var d map[string]any
		_ = json.Unmarshal([]byte(raw), &d)
		if v, e := decodeDPS(d); e == nil || v != nil {
			t.Fatal("bad DPS accepted")
		}
	}
	c, _ := parseConfig(config())
	v, e := poll(context.Background(), c, nil, time.Now())
	if e == nil || v != nil {
		t.Fatal("unapproved egress")
	}
}
