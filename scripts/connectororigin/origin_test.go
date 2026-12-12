package connectororigin

import (
	"net/url"
	"testing"
)

func TestPin(t *testing.T) {
	before := Pinned
	t.Cleanup(func() { Pinned = before })
	a := Scope()
	if !Matches(url.QueryEscape("http://localhost:8430")) {
		t.Fatal("local")
	}
	Pinned = "https://studio.example:9443"
	if a == Scope() || !Matches(url.QueryEscape(Pinned)) {
		t.Fatal("scope")
	}
	for _, s := range []string{"", "%", "https://studio.example", "http://studio.example:9443", "https://studio.example:9443@other.test", "http://localhost:8430", Pinned + "?q=BAD"} {
		if Matches(url.QueryEscape(s)) {
			t.Fatal("accepted", s)
		}
	}
}
