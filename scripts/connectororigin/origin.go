// Package connectororigin binds the two Windows helpers to one installation.
// The browser can prove a URL matches, but cannot change the network destination.
package connectororigin

import (
	"crypto/sha256"
	"fmt"
	"net/url"
	"strings"
)

// Pinned is set by scripts/setup.py at build time.
var Pinned = "http://127.0.0.1:8430"

// Scope separates credentials, locks and project files of different installations.
func Scope() string {
	return fmt.Sprintf("%x", sha256.Sum256([]byte(Pinned)))
}

func Matches(encoded string) bool {
	origin, err := url.QueryUnescape(encoded)
	if err != nil || origin == "" || Pinned == "" {
		return false
	}
	if origin == Pinned {
		return true
	}
	// Accept the alternate browser spelling of the same local dashboard.
	return strings.HasPrefix(Pinned, "http://127.0.0.1:") &&
		origin == strings.Replace(Pinned, "127.0.0.1", "localhost", 1)
}
