package main

import (
	"archive/zip"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestExtract(t *testing.T) {
	for _, name := range []string{"assets/001.mp4", "../bad", "assets/../bad", "assets/a.exe", "assets/CON.mp4/../bad"} {
		dir := t.TempDir()
		file := filepath.Join(dir, "test.zip")
		f, _ := os.Create(file)
		z := zip.NewWriter(f)
		for n, s := range map[string]string{"concat.json": "{}", name: "clip", "project.concat": `{"media":{"m1":{"path":"assets/001.mp4"}},"items":{"a":{"len":15554444444444444}}}`} {
			w, _ := z.Create(n)
			w.Write([]byte(s))
		}
		z.Close()
		f.Close()
		e := unpack(file, dir, dir)
		if name != "assets/001.mp4" {
			if e == nil {
				t.Fatal("accepted", name)
			}
			continue
		}
		if e != nil {
			t.Fatal(e)
		}
		b, _ := os.ReadFile(filepath.Join(dir, "project.concat"))
		if !strings.Contains(string(b), "15554444444444444") {
			t.Fatal("tick loss")
		}
		var d struct {
			Media map[string]struct{ Path string }
		}
		json.Unmarshal(b, &d)
		if d.Media["m1"].Path != filepath.Join(dir, name) {
			t.Fatal("media path")
		}
	}
}
func TestUserCopy(t *testing.T) {
	root := t.TempDir()
	item := launch{Project: "film-qa", Version: strings.Repeat("1", 32)}
	folder := filepath.Join(root, "SpeedCut-film-qa", "version-"+item.Version)
	os.MkdirAll(folder, 0700)
	for _, name := range []string{"concat.json", "project.concat"} {
		os.WriteFile(filepath.Join(folder, name), []byte("user edits"), 0600)
	}
	if path, err := prepare(root, item); err != nil || path != folder {
		t.Fatal("existing copy", err)
	}
	if _, err := prepare(root, launch{Project: "../escape", Version: item.Version}); err == nil {
		t.Fatal("invalid ID")
	}
}
func TestLiveArchive(t *testing.T) {
	name := os.Getenv("CONCAT_TEST_ARCHIVE")
	if name == "" {
		t.Skip()
	}
	dir := os.Getenv("CONCAT_TEST_TARGET")
	if dir == "" {
		t.Fatal("no target")
	}
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := unpack(name, dir, dir); err != nil {
		t.Fatal(err)
	}
}

func TestNativeSaveWatcher(t *testing.T) {
	dir := t.TempDir()
	file := filepath.Join(dir, "project.concat")
	write := func(title, path string) {
		data, _ := json.Marshal(map[string]any{"media": map[string]any{"a": map[string]string{"path": path}}, "text": title})
		if err := os.WriteFile(file, data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	assetPath := filepath.Join(dir, "assets", "001.mp4")
	write("before", assetPath)
	var uploads []string
	watch(dir, func() bool { return len(uploads) < 2 }, func(raw []byte) (int, error) {
		uploads = append(uploads, string(raw))
		if len(uploads) == 1 {
			write("after", assetPath)
		}
		return 200, nil
	}, func(s string) { t.Fatal(s) }, time.Millisecond)
	if len(uploads) != 2 || !strings.Contains(uploads[1], "after") || !strings.Contains(uploads[1], "assets/001.mp4") || strings.Contains(uploads[1], dir) {
		t.Fatal(uploads)
	}
	write("external", filepath.Join(dir, "..", "private.mp4"))
	b, _ := os.ReadFile(file)
	if _, e := portable(b, dir); e == nil {
		t.Fatal("outside media accepted")
	}
}

func TestOpenRequiresBoundOrigin(t *testing.T) {
	link := "speedcut-concat://open/abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG"
	if uri.MatchString(link) || !uri.MatchString(link+"?origin=https%3A%2F%2Fstudio.example") {
		t.Fatal("expected a ticket and one encoded origin")
	}
}
