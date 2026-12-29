package main

import (
	"crypto/subtle"
	"errors"
	"os"
	"regexp"
	"strings"
)

var refPattern = regexp.MustCompile("^[0-9a-f]{64}$")
var tenantPattern = regexp.MustCompile("^[A-Za-z0-9_-]{1,128}$")

type ownerConfig struct {
	cfg               pollConfig
	tenant, reference string
}

func loadOwner(get func(string) string) (ownerConfig, error) {
	cfg, e := parseConfig(map[string]any{"host": get("TUYA_OWNER_HOST"), "device_id": get("TUYA_OWNER_DEVICE_ID_SECRET"), "local_key": get("TUYA_OWNER_LOCAL_KEY_SECRET"), "product_id": get("TUYA_OWNER_PRODUCT_ID"), "model": get("TUYA_OWNER_MODEL"), "firmware": get("TUYA_OWNER_FIRMWARE"), "profile": get("TUYA_OWNER_PROFILE"), "owner_metadata_confirmed": get("TUYA_OWNER_MODE") == "owner-self-hosted", "interval_seconds": 60, "timeout_seconds": 10})
	o := ownerConfig{cfg: cfg, tenant: get("TUYA_OWNER_TENANT_ID"), reference: get("TUYA_OWNER_REFERENCE_SECRET")}
	if e != nil || !refPattern.MatchString(o.reference) || strings.Trim(o.reference, "0") == "" || !tenantPattern.MatchString(o.tenant) {
		return ownerConfig{}, errors.New("operator owner configuration unavailable")
	}
	return o, nil
}
func ownerFromEnv() (ownerConfig, error) { return loadOwner(os.Getenv) }
func (o ownerConfig) validReference(v map[string]any) bool {
	ref, ok := v["owner_reference"].(string)
	confirmed, _ := v["owner_metadata_confirmed"].(bool)
	return ok && len(v) == 2 && confirmed && refPattern.MatchString(o.reference) && subtle.ConstantTimeCompare([]byte(ref), []byte(o.reference)) == 1
}
