package main

import (
	"fmt"
	"io"
	"os"
	"os/exec"
	"slices"
	"strings"
	"testing"
)

func TestURI(t *testing.T) {
	prefix := "speedcut-ai://connect/"
	code := "abcDef0123456789_c-qrU0V"
	if m := uri.FindStringSubmatch(prefix + code + "?origin=http%3A%2F%2F127.0.0.1%3A8430"); len(m) != 3 || m[1] != code {
		t.Fatal("ticket")
	}
	for _, bad := range []string{prefix + code, prefix + code + "?origin=x&other=y", "http://connect/" + code, prefix + code + "?a=b", prefix + code + "/extra", prefix + code + " --help", prefix + code[:23], prefix + "../" + code} {
		if uri.MatchString(bad) {
			t.Fatal(bad)
		}
	}
}

func TestFakeCLI(t *testing.T) {
	if os.Getenv("SPEEDCUT_CLI_TEST") != "yes" {
		return
	}
	if os.Getenv("OPENAI_API_KEY") != "" || os.Getenv("ANTHROPIC_API_KEY") != "" {
		os.Exit(3)
	}
	args := os.Args
	if want := os.Getenv("SPEEDCUT_EXPECT_EFFORT"); want != "" && !strings.Contains(strings.Join(args, " "), want) {
		os.Exit(7)
	}
	if slices.Contains(args, "--prompt-file") || slices.Contains(args, "--sandbox") && !slices.Contains(args, "exec") {
		if b, err := os.ReadFile("prompt.txt"); err != nil || !strings.Contains(string(b), "ok") {
			os.Exit(4)
		}
	} else if b, err := io.ReadAll(os.Stdin); err != nil || !strings.Contains(string(b), "ok") {
		os.Exit(5)
	}
	if slices.Contains(args, "exec") {
		if err := os.WriteFile("answer.txt", []byte(`{"ok": true}`), 0600); err != nil {
			os.Exit(6)
		}
	} else {
		fmt.Println(`{"ok":true}`)
	}
	os.Exit(0)
}

func TestLimit(t *testing.T) {
	if !limitMessage([]byte("Error: Weekly usage limit reached.")) || limitMessage([]byte("login failed")) {
		t.Fatal("usage limit detection")
	}
}

func TestCommands(t *testing.T) {
	t.Setenv("SPEEDCUT_CLI_TEST", "yes")
	t.Setenv("OPENAI_API_KEY", "test")
	t.Setenv("ANTHROPIC_API_KEY", "test")
	exe, _ := os.Executable()
	for name := range providers {
		if verify(name, program{exe, "-test.run=TestFakeCLI", "--"}) != nil {
			t.Error(name)
		}
	}
	if _, err := execute("", job{Agent: "gemini", Files: []string{"../video.mp4"}, Timeout: 10}, program{exe}); err == nil {
		t.Fatal("unsafe path")
	}
}

func TestEffort(t *testing.T) {
	t.Setenv("SPEEDCUT_CLI_TEST", "yes")
	exe, _ := os.Executable()
	cli := program{exe, "-test.run=TestFakeCLI", "--"}
	for name, level := range map[string]string{"claude": "max", "codex": "ultra"} {
		want := "--effort " + level
		if name == "codex" {
			want = "model_reasoning_effort=" + level
		}
		t.Setenv("SPEEDCUT_EXPECT_EFFORT", want)
		if _, err := execute("", job{Agent: name, Effort: level, Timeout: 10, Prompt: "ok", Search: true}, cli); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := execute("", job{Agent: "claude", Effort: "ultra", Timeout: 10}, cli); err != invalid {
		t.Fatal("invalid effort")
	}
}

func TestLocalCLI(t *testing.T) {
	if os.Getenv("SPEEDCUT_CLI_SMOKE") != "yes" {
		t.Skip("requires a signed-in CLI")
	}
	for name, provider := range providers {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			exe, err := exec.LookPath(provider.bin)
			if err != nil {
				t.Skip("missing")
			}
			if err := verify(name, program{exe}); err != nil {
				if err == quota {
					t.Skip("provider usage limit reached")
				}
				t.Error("no test reply")
			}
		})
	}
}
