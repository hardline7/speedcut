package main

import (
	"context"
	"crypto/sha256"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"speedcut/connectororigin"
	"strings"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

const scheme = `Software\Classes\speedcut-ai`

func wide(s string) *uint16 { p, _ := windows.UTF16PtrFromString(s); return p }
func dialog(text string, ask bool) bool {
	var flags uint32 = windows.MB_ICONINFORMATION
	if ask {
		flags = windows.MB_YESNO | windows.MB_ICONQUESTION | windows.MB_DEFBUTTON2
	}
	r, _ := windows.MessageBox(0, wide(text), wide("SpeedCut AI"), flags|windows.MB_SETFOREGROUND)
	const idYes = 6
	return r == idYes
}

func install(root string) error {
	if !dialog("이 Windows 계정에서 SpeedCut AI를 설치할까요?\n\n스피드컷의 로그인 버튼이 이 앱을 열도록 등록합니다. 자동 시작은 설정하지 않습니다.\n연결 서버  "+connectororigin.Pinned+"\n설치 위치  "+root, true) {
		return nil
	}
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	raw, err := os.ReadFile(exe)
	if err != nil {
		return err
	}
	dest := filepath.Join(root, fmt.Sprintf("SpeedCutAI-%x.exe", sha256.Sum256(raw)))
	if err = os.MkdirAll(root, 0700); err != nil {
		return err
	}
	if old, e := os.ReadFile(dest); e != nil || sha256.Sum256(raw) != sha256.Sum256(old) {
		if err = os.WriteFile(dest, raw, 0700); err != nil {
			return err
		}
	}
	key, _, err := registry.CreateKey(registry.CURRENT_USER, scheme, registry.SET_VALUE)
	if err != nil {
		return err
	}
	defer key.Close()
	if err = key.SetStringValue("", "URL:SpeedCut AI"); err != nil {
		return err
	}
	if err = key.SetStringValue("URL Protocol", ""); err != nil {
		return err
	}
	cmd, _, err := registry.CreateKey(registry.CURRENT_USER, scheme+`\shell\open\command`, registry.SET_VALUE)
	if err != nil {
		return err
	}
	defer cmd.Close()
	if err = cmd.SetStringValue("", `"`+dest+`" "%1"`); err != nil {
		return err
	}
	dialog("설치했습니다. 스피드컷의 설정 → AI 연결에서 원하는 AI의 로그인 버튼을 누르세요.", false)
	return nil
}

// Only store a SpeedCut device token, encrypted for this Windows user.
func protect(b []byte, decrypt bool) ([]byte, error) {
	if len(b) == 0 || len(b) > 8192 {
		return nil, invalid
	}
	src := windows.DataBlob{Size: uint32(len(b)), Data: &b[0]}
	var dst windows.DataBlob
	var err error
	if decrypt {
		err = windows.CryptUnprotectData(&src, nil, nil, 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &dst)
	} else {
		err = windows.CryptProtectData(&src, nil, nil, 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &dst)
	}
	if err != nil {
		return nil, err
	}
	defer windows.LocalFree(windows.Handle(unsafe.Pointer(dst.Data)))
	return append([]byte(nil), unsafe.Slice(dst.Data, dst.Size)...), nil
}

func find(bin string) program {
	if path, err := exec.LookPath(bin + ".exe"); err == nil && filepath.IsAbs(path) {
		return program{path}
	}
	home, _ := os.UserHomeDir()
	for _, dir := range []string{filepath.Join(home, ".local", "bin"), filepath.Join(os.Getenv("LOCALAPPDATA"), bin, "bin"), filepath.Join(home, "."+bin, "bin")} {
		path := filepath.Join(dir, bin+".exe")
		if info, err := os.Stat(path); err == nil && !info.IsDir() && filepath.IsAbs(path) {
			return program{path}
		}
	}
	// Some Grok Build packages expose the executable as agent in their own folder.
	if bin == "grok" {
		path := filepath.Join(home, ".grok", "bin", "agent.exe")
		if info, err := os.Stat(path); err == nil && !info.IsDir() && filepath.IsAbs(path) {
			return program{path}
		}
	}
	// npm launchers are batch files. Use node directly with a fixed package entry point.
	pkg := map[string]string{"codex": "@openai/codex/bin/codex.js", "claude": "@anthropic-ai/claude-code/cli.js"}[bin]
	if pkg != "" {
		shim, e := exec.LookPath(bin + ".cmd")
		if e != nil {
			shim = filepath.Join(os.Getenv("APPDATA"), "npm", bin+".cmd")
		}
		js := filepath.Join(filepath.Dir(shim), "node_modules", pkg)
		node, e := exec.LookPath("node.exe")
		if _, err := os.Stat(js); err == nil && e == nil && filepath.IsAbs(node) && filepath.IsAbs(js) {
			return program{node, js}
		}
	}
	return nil
}

func discover() (map[string]program, data) {
	apps := map[string]program{}
	names := []string{}
	for name, spec := range providers {
		if p := find(spec.bin); p != nil {
			apps[name] = p
			names = append(names, name)
		}
	}
	return apps, data{"installed": names}
}

func interactive(name string, p program) string {
	if len(p) == 0 {
		return "missing"
	}
	dir, err := os.MkdirTemp("", "speedcut-login-")
	if err != nil {
		return "failed"
	}
	defer os.RemoveAll(dir)
	ctx, cancel := context.WithTimeout(context.Background(), 7*time.Minute)
	defer cancel()
	cmd := p.command(ctx, dir, providers[name].login)
	cmd.Stdin = os.Stdin
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	fmt.Println(name, "로그인 중입니다. 브라우저에서 로그인을 마쳐 주세요.")
	if err = cmd.Run(); err != nil {
		return "cancelled"
	}
	fmt.Println("연결 확인 중…")
	if err := verify(name, p); err == quota {
		return "limit"
	} else if err != nil {
		return "failed"
	}
	return "connected"
}

func connect(root, code string) error {
	if err := os.MkdirAll(root, 0700); err != nil {
		return err
	}
	path := filepath.Join(root, "device.dat")
	raw, _ := os.ReadFile(path)
	prev, _ := protect(raw, true)
	body := data{"previous": string(prev)}
	var info struct {
		Account, Provider, Secret string
		Paired, Replace           bool
	}
	if err := send("inspect", code, body, &info); err != nil {
		return err
	}
	spec, ok := providers[info.Provider]
	if !ok {
		return invalid
	}
	apps, report := discover()
	if !info.Paired && len(apps[info.Provider]) > 0 {
		msg := "연결 서버  " + connectororigin.Pinned + "\n스피드컷 계정 [" + info.Account + "]에 이 PC의 " + info.Provider + " 사용을 허용할까요?\n\n이 계정의 요청이 내 구독 한도를 사용합니다. 본인 계정인지 확인하세요."
		if info.Replace {
			msg += "\n이 계정의 기존 PC 연결이 해제됩니다."
		}
		if len(prev) > 0 {
			msg += "\n이 PC에 저장된 다른 계정의 연결 정보가 교체됩니다."
		}
		body["approved"] = dialog(msg, true)
	}
	device, _ := os.Hostname()
	if device == "" {
		device = "Windows"
	}
	body["device"] = device
	body["installed"] = report["installed"]
	state := "cancelled"
	if info.Paired || body["approved"] == true || len(apps[info.Provider]) == 0 {
		state = interactive(info.Provider, apps[info.Provider])
	}
	body["state"] = state
	if state == "limit" {
		body["state"] = "failed"
	}
	var session struct{ Token, Provider string }
	if err := send("activate", info.Secret, body, &session); err != nil {
		return err
	}
	switch state {
	case "missing":
		dialog(spec.bin+" 프로그램을 찾지 못했습니다. 공식 프로그램을 설치한 뒤 다시 로그인하세요.", false)
		return nil
	case "cancelled":
		dialog("로그인이 완료되지 않았습니다. 스피드컷에서 다시 시도하세요.", false)
		return nil
	case "limit":
		dialog(info.Provider+" 계정의 사용 한도에 도달했습니다. 한도가 갱신되면 다시 연결하세요.", false)
		return nil
	case "failed":
		dialog("응답을 확인하지 못했습니다. 로그인 상태와 사용 한도를 확인해 주세요.", false)
		return nil
	}
	if session.Provider != info.Provider || !strings.HasPrefix(session.Token, "scai_") {
		return invalid
	}
	if session.Token != string(prev) {
		b, err := protect([]byte(session.Token), false)
		if err != nil {
			return err
		}
		if err = os.WriteFile(path, b, 0600); err != nil {
			return err
		}
	}
	mutex, err := windows.CreateMutex(nil, false, wide(fmt.Sprintf(`Local\SpeedCutAI-%x`, sha256.Sum256([]byte(session.Token)))))
	if mutex != 0 {
		defer windows.CloseHandle(mutex)
	}
	if err == windows.ERROR_ALREADY_EXISTS {
		return nil
	}
	if err != nil {
		return err
	}
	fmt.Println("SpeedCut AI 연결 중 · 이 창을 닫으면 PC 연결이 끊깁니다. 최소화해 두세요.")
	work(session.Token, discover)
	return nil
}

func main() {
	base, err := os.UserCacheDir()
	if err != nil {
		return
	}
	root := filepath.Join(base, "SpeedCut", "AI")
	if len(os.Args) == 1 {
		if install(root) != nil {
			dialog("설치하지 못했습니다. Windows 계정의 폴더 권한을 확인하세요.", false)
		}
		return
	}
	if len(os.Args) != 2 {
		return
	}
	m := uri.FindStringSubmatch(os.Args[1])
	if m == nil || !connectororigin.Matches(m[2]) {
		dialog("이 앱의 연결 주소와 현재 스피드컷 주소가 다릅니다. 현재 서버에서 연결 앱을 다시 받아 설치하세요.\n설치된 앱의 서버  "+connectororigin.Pinned, false)
		return
	}
	if connect(filepath.Join(root, connectororigin.Scope()), m[1]) != nil {
		dialog("연결 요청이 만료됐거나 서버에 연결할 수 없습니다. 스피드컷에서 다시 로그인하세요.", false)
	}
}
