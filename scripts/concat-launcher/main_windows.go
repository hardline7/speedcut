package main

import (
	"crypto/sha256"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"speedcut/connectororigin"
	"strconv"
	"strings"
	"syscall"
	"time"

	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

const scheme = `Software\Classes\speedcut-concat`

func wide(s string) *uint16 { p, _ := windows.UTF16PtrFromString(s); return p }
func dialog(text string, ask bool) bool {
	var flags uint32 = windows.MB_ICONINFORMATION
	if ask {
		flags = windows.MB_YESNO | windows.MB_ICONQUESTION | windows.MB_DEFBUTTON2
	}
	r, _ := windows.MessageBox(0, wide(text), wide("SpeedCut Concat"), flags|windows.MB_SETFOREGROUND)
	const idYes = 6
	return r == idYes
}

func install(root string) error {
	if !dialog("이 Windows 계정에서 SpeedCut Concat 연결 앱을 설치할까요?\n\n스피드컷의 ‘이 PC에서 열기’ 버튼이 이 앱을 열도록 등록합니다. 프로젝트를 열어 둔 동안 저장한 타임라인을 스피드컷과 렌더 PC에 전송합니다.\n연결 서버  "+connectororigin.Pinned+"\n설치 위치  "+root, true) {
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
	dest := filepath.Join(root, fmt.Sprintf("SpeedCutConcat-%x.exe", sha256.Sum256(raw)))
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
	if err = key.SetStringValue("", "URL:SpeedCut Concat"); err != nil {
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
	dialog("설치했습니다. 스피드컷 → Concat 편집에서 ‘이 PC에서 열기’를 누르세요.", false)
	return nil
}

func concatExe() string {
	if path, err := exec.LookPath("concat.exe"); err == nil && filepath.IsAbs(path) {
		return path
	}
	for _, base := range []string{filepath.Join(os.Getenv("LOCALAPPDATA"), "Programs"), os.Getenv("ProgramFiles")} {
		path := filepath.Join(base, "Concat", "concat.exe")
		if s, err := os.Stat(path); err == nil && !s.IsDir() && filepath.IsAbs(path) {
			return path
		}
	}
	return ""
}

// An old lock file by itself is not proof of an open editor.
func owner(dir string) uint32 {
	path := filepath.Join(dir, "concat.lock")
	f, err := os.Open(path)
	if err != nil {
		return 0
	}
	defer f.Close()
	var at windows.Overlapped
	at.Offset = 0xffffffff
	if err = windows.LockFileEx(windows.Handle(f.Fd()), windows.LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &at); err != windows.ERROR_LOCK_VIOLATION {
		return 0
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return 0
	}
	lines := strings.Split(strings.ReplaceAll(string(b), "\r", ""), "\n")
	if len(lines) < 2 || lines[1] != "window" {
		return 0
	}
	pid, _ := strconv.ParseUint(lines[0], 10, 32)
	return uint32(pid)
}

var user32 = windows.NewLazySystemDLL("user32.dll")
var show = user32.NewProc("ShowWindowAsync")
var focus = user32.NewProc("SetForegroundWindow")
var minimized = user32.NewProc("IsIconic")

func runProject(exe, dir string) string {
	pid := owner(dir)
	if pid == 0 {
		cmd := exec.Command(exe, "--project", dir)
		cmd.Dir = filepath.Dir(dir)
		if cmd.Start() != nil {
			return "failed"
		}
		pid = uint32(cmd.Process.Pid)
		defer cmd.Process.Release()
	}
	var hwnd windows.HWND
	cb := syscall.NewCallback(func(h windows.HWND, _ uintptr) uintptr {
		var p uint32
		windows.GetWindowThreadProcessId(h, &p)
		if p == pid && windows.IsWindowVisible(h) {
			hwnd = h
			return 0
		}
		return 1
	})
	for i := 0; i < 120; i++ {
		time.Sleep(250 * time.Millisecond)
		if owner(dir) != pid {
			continue
		}
		hwnd = 0
		windows.EnumWindows(cb, nil)
		if hwnd == 0 {
			continue
		}
		if iconic, _, _ := minimized.Call(uintptr(hwnd)); iconic != 0 {
			show.Call(uintptr(hwnd), 9)
		}
		focus.Call(uintptr(hwnd))
		time.Sleep(750 * time.Millisecond)
		if owner(dir) == pid && windows.IsWindowVisible(hwnd) {
			if windows.GetForegroundWindow() == hwnd {
				return "opened"
			}
			return "background"
		}
	}
	return "failed"
}

func openLocal(item launch, root string) string {
	exe := concatExe()
	if exe == "" {
		dialog("이 PC에서 Concat을 찾지 못했습니다. Windows용 Concat을 설치한 뒤 다시 시도하세요.", false)
		return "missing"
	}
	fmt.Println("SpeedCut ·", item.Project, "편집 프로젝트를 준비합니다…")
	dir, err := prepare(root, item)
	if err != nil {
		dialog("편집 파일을 준비하지 못했습니다. 인터넷 연결과 저장 공간을 확인하세요.", false)
		return "failed"
	}
	status := runProject(exe, dir)
	if status == "failed" {
		dialog("이 PC에서 Concat 프로젝트 창을 확인하지 못했습니다. Concat을 확인해 주세요.\n"+dir, false)
	}
	return status
}

func monitor(item launch, dir string) {
	watch(dir, func() bool { return owner(dir) != 0 },
		func(data []byte) (int, error) { return uploadEdit(item, data) },
		func(message string) { dialog(message, false) }, time.Second)
}

func main() {
	base, err := os.UserCacheDir()
	if err != nil {
		return
	}
	if len(os.Args) == 1 {
		if install(filepath.Join(base, "SpeedCut", "Launcher")) != nil {
			dialog("설치할 수 없습니다. 사용자 폴더 권한을 확인하세요.", false)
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
	home, err := os.UserHomeDir()
	if err != nil {
		return
	}
	if err = connect(filepath.Join(home, "SpeedCut", "Concat", connectororigin.Scope()), m[1], openLocal, monitor); err != nil {
		dialog("연결 요청이 만료됐거나 서버가 응답하지 않습니다. 스피드컷에서 다시 시도하세요.", false)
	}
}
