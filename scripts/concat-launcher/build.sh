#!/bin/sh
set -eu
cd "$(dirname "$0")"
out=../../dashboard/bin
mkdir -p "$out"
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags="-s -w -H windowsgui" -o "$out/SpeedCutConcat.exe" .
