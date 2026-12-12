// SpeedCut personal connector. The web app supplies a ticket, never a command or host.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"speedcut/connectororigin"
	"strings"
	"time"
)

var endpoint = connectororigin.Pinned + "/api/ai-pc/worker/"

var client = http.Client{Timeout: 45 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
var unauthorized = errors.New("expired")
var invalid = errors.New("bad response")
var quota = errors.New("usage limit")
var uri = regexp.MustCompile(`^speedcut-ai://connect/([a-zA-Z0-9_-]{24})\?origin=([A-Za-z0-9.%-]{1,512})$`)
var jobID = regexp.MustCompile(`^[a-f0-9]{32}$`)
var filename = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,64}\.(mp4|mov|mkv|webm)$`)

type data map[string]any

func post(route, token string, body data, limit int64) ([]byte, error) {
	payload, err := json.Marshal(body)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequest(http.MethodPost, endpoint+route, bytes.NewReader(payload))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode == 401 {
		return nil, unauthorized
	}
	if resp.StatusCode != 200 {
		return nil, invalid
	}
	b, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if int64(len(b)) > limit {
		return nil, invalid
	}
	return b, err
}

func send(route, token string, body data, dst any) error {
	b, err := post(route, token, body, 4<<20)
	if err != nil {
		return err
	}
	if dst != nil {
		return json.Unmarshal(b, dst)
	}
	return nil
}

type job struct {
	ID, Agent, Prompt, Effort string
	Files                     []string
	Search                    bool
	Timeout                   int
}

type provider struct {
	bin        string
	login, run []string
}

var providers = map[string]provider{
	"codex":  {"codex", []string{"login"}, []string{"exec", "--ignore-user-config", "--skip-git-repo-check", "--sandbox", "read-only", "--disable", "shell_tool", "--disable", "plugins", "--disable", "hooks", "-c", `web_search="disabled"`, "--ephemeral", "-o", "answer.txt", "-"}},
	"claude": {"claude", []string{"auth", "login", "--claudeai"}, []string{"-p", "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence", "--output-format", "text"}},
	"grok":   {"grok", []string{"login", "--oauth"}, []string{"--prompt-file", "prompt.txt", "--permission-mode", "dontAsk", "--no-plan", "--tools", "web_search,web_fetch,XSearch", "--allow", "WebSearch", "--allow", "WebFetch(https://**)", "--deny", "MCPTool", "--no-subagents", "--no-memory", "--output-format", "plain"}},
	"gemini": {"agy", []string{"login"}, []string{"--mode", "plan", "--sandbox", "--disable-slash-commands", "--output-format", "text", "-p", "이 폴더의 prompt.txt를 읽고 그 지시대로 답하세요. 파일을 만들거나 명령을 실행하지 마세요."}},
}

func cleanEnv() []string {
	var env []string
	for _, item := range os.Environ() {
		key, _, _ := strings.Cut(item, "=")
		switch strings.ToUpper(key) {
		case "CLAUDECODE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY", "GROK_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY":
			continue
		}
		env = append(env, item)
	}
	return env
}

type program []string

func (p program) command(ctx context.Context, dir string, args []string) *exec.Cmd {
	cmd := exec.CommandContext(ctx, p[0], append(p[1:], args...)...)
	cmd.Env = cleanEnv()
	cmd.Dir = dir
	cmd.WaitDelay = 3 * time.Second
	return cmd
}

func execute(token string, j job, p program) (string, error) {
	spec, ok := providers[j.Agent]
	if !ok || len(p) == 0 || j.Timeout < 1 || len(j.Files) > 10 || (len(j.Files) > 0 && j.Agent != "gemini") {
		return "", invalid
	}
	dir, err := os.MkdirTemp("", "speedcut-ai-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(dir)
	remaining := int64(128 << 20)
	for _, name := range j.Files {
		if !filename.MatchString(name) || !filepath.IsLocal(name) {
			return "", invalid
		}
		b, err := post("media", token, data{"task": j.ID, "name": name}, remaining)
		if err != nil {
			return "", err
		}
		remaining -= int64(len(b))
		if err = os.WriteFile(filepath.Join(dir, name), b, 0600); err != nil {
			return "", err
		}
	}
	args := append([]string(nil), spec.run...)
	if j.Effort != "" {
		switch j.Effort {
		case "low", "medium", "high", "xhigh", "max", "ultra":
		default:
			return "", invalid
		}
		switch {
		case j.Agent == "claude" && j.Effort != "ultra":
			args = append(args, "--effort", j.Effort)
		case j.Agent == "codex":
			args = append([]string{"exec", "-c", "model_reasoning_effort=" + j.Effort}, args[1:]...)
		default:
			return "", invalid
		}
	}
	if j.Search {
		for i, arg := range args {
			if j.Agent == "codex" && arg == `web_search="disabled"` {
				args[i] = `web_search="live"`
			}
			if j.Agent == "claude" && arg == "--tools" {
				args[i+1] = "WebSearch,WebFetch"
			}
		}
		if j.Agent == "claude" {
			args = append(args, "--allowedTools", "WebSearch", "WebFetch")
		}
	}
	input := j.Prompt
	if j.Agent == "grok" || j.Agent == "gemini" {
		if err = os.WriteFile(filepath.Join(dir, "prompt.txt"), []byte(input), 0600); err != nil {
			return "", err
		}
		input = ""
		if j.Agent == "grok" && !j.Search {
			args = append(args, "--disable-web-search")
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(min(j.Timeout, 1200))*time.Second)
	defer cancel()
	cmd := p.command(ctx, dir, args)
	cmd.Stdin = strings.NewReader(input)
	b, err := cmd.Output()
	if err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) && (limitMessage(exit.Stderr) || limitMessage(b)) {
			return "", quota
		}
		return "", err
	}
	if j.Agent == "codex" {
		b, err = os.ReadFile(filepath.Join(dir, "answer.txt"))
		if err != nil {
			return "", err
		}
	}
	out := strings.TrimSpace(string(b))
	if out == "" || len([]rune(out)) > 500000 {
		return "", invalid
	}
	return out, nil
}

func limitMessage(b []byte) bool {
	msg := strings.ToLower(string(b))
	return strings.Contains(msg, "usage limit reached") || strings.Contains(msg, "hit your limit") ||
		strings.Contains(msg, "usage limit exceeded") || strings.Contains(msg, "quota exceeded")
}

func verify(name string, p program) error {
	answer, err := execute("", job{Agent: name, Prompt: `다른 말 없이 JSON {"ok":true} 만 답하세요.`, Timeout: 90}, p)
	if err != nil {
		return err
	}
	if limitMessage([]byte(answer)) {
		return quota
	}
	first, last := strings.IndexByte(answer, '{'), strings.LastIndexByte(answer, '}')
	var result struct{ OK bool }
	if first < 0 || last < first || json.Unmarshal([]byte(answer[first:last+1]), &result) != nil || !result.OK {
		return invalid
	}
	return nil
}

func heartbeat(token string, report data) func() {
	stop := make(chan struct{})
	go func() {
		t := time.NewTicker(10 * time.Second)
		defer t.Stop()
		for {
			select {
			case <-stop:
				return
			case <-t.C:
				_ = send("poll?busy=true", token, report, nil)
			}
		}
	}()
	return func() { close(stop) }
}

func work(token string, discover func() (map[string]program, data)) {
	for {
		apps, report := discover()
		var response struct{ Job *job }
		err := send("poll", token, report, &response)
		if errors.Is(err, unauthorized) {
			return
		}
		if err != nil || response.Job == nil {
			time.Sleep(3 * time.Second)
			continue
		}
		j := *response.Job
		if !jobID.MatchString(j.ID) {
			return
		}
		stop := heartbeat(token, report)
		answer, err := execute(token, j, apps[j.Agent])
		for attempt := 0; attempt < 3; attempt++ {
			if e := send("result/"+j.ID, token, data{"answer": answer, "error": err != nil}, nil); e == nil || errors.Is(e, unauthorized) || errors.Is(e, invalid) {
				break
			}
			time.Sleep(2 * time.Second)
		}
		stop()
	}
}
