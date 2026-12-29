// Synthetic only, never compiled into production connector image.
package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"errors"
	tuya "github.com/cB-Sigma/tuyalan"
	"log"
	"net"
	"os"
	"strconv"
	"sync/atomic"
	"time"
)

const testKey = "fixtureKey123456"

func fakeFixture(c net.Conn, done chan<- error) {
	defer close(done)
	mode := "ok"
	var e error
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
	q := queries.Add(1)
	if e = os.WriteFile("/tmp/tuya-fixture-count.tmp", []byte(strconv.FormatUint(q, 10)), 0600); e != nil {
		done <- e
		return
	}
	if e = os.Rename("/tmp/tuya-fixture-count.tmp", "/tmp/tuya-fixture-count"); e != nil {
		done <- e
		return
	}
	done <- send(session, m.Seq, cmd, payload, mode == "tamper")
}

var queries atomic.Uint64

func main() {
	if len(os.Args) == 2 && os.Args[1] == "--counts" {
		b, e := os.ReadFile("/tmp/tuya-fixture-count")
		if os.IsNotExist(e) {
			os.Stdout.Write([]byte("0"))
			return
		}
		if e != nil {
			log.Fatal("fixture count unavailable")
		}
		os.Stdout.Write(b)
		return
	}
	if os.Getenv("TP819_SYNTHETIC_FIXTURE") != "1" {
		log.Fatal("explicit synthetic fixture required")
	}
	l, e := net.Listen("tcp", ":6668")
	if e != nil {
		log.Fatal("fixture listen failure")
	}
	defer l.Close()
	for {
		c, e := l.Accept()
		if e != nil {
			log.Fatal("fixture connection failure")
		}
		func() {
			done := make(chan error, 1)
			fakeFixture(c, done)
			if e := <-done; e != nil {
				log.Print("fixture request rejected")
			}
		}()
	}
}
