package main

import (
	"context"
	"log/slog"
	"net"
	"os"
	"os/signal"
	"syscall"

	sdk "github.com/thingspanel/device-connector-sdk-go"
)

func main() {
	info := sdk.FromEnv()
	if info.ServiceIdentifier != "tuya-local" || info.InstanceID == "" || info.BackendURL == "" || info.MQTTBroker == "" {
		slog.Error("exact managed service identifier, instance, backend and broker required")
		os.Exit(1)
	}
	allowed, err := parseAllowCIDRs(os.Getenv("TUYA_ALLOWED_CIDRS"))
	if err != nil || len(allowed) == 0 {
		slog.Error("TUYA_ALLOWED_CIDRS is required for managed mode and must contain explicit valid device/API network CIDRs")
		os.Exit(1)
	}
	owner, err := ownerFromEnv()
	if err != nil || !destinationAllowed(net.ParseIP(owner.cfg.Host), allowed) {
		slog.Error("owner configuration or device CIDR unavailable")
		os.Exit(1)
	}
	h := newHandler(info, owner, allowed)
	server := sdk.NewServer(info, h)
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	go startReconciliation(ctx, server.Platform(), h)
	if err := server.Run(ctx); err != nil {
		slog.Error("connector stopped", "error", err)
		os.Exit(1)
	}
}
