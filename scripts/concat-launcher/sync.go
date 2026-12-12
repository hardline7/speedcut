package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// Send only a native timeline, never files from arbitrary paths on this computer.
func portable(b []byte, dir string) ([]byte, error) {
	var doc map[string]any
	d := json.NewDecoder(bytes.NewReader(b))
	d.UseNumber()
	if d.Decode(&doc) != nil {
		return nil, invalid
	}
	media, ok := doc["media"].(map[string]any)
	if !ok {
		return nil, invalid
	}
	files, _ := doc["fonts"].([]any)
	for _, m := range media {
		files = append(files, m)
	}
	for _, v := range files {
		row, _ := v.(map[string]any)
		path, _ := row["path"].(string)
		name := "assets/" + filepath.Base(path)
		if !asset.MatchString(name) || (!strings.EqualFold(filepath.Clean(path), filepath.Join(dir, name)) && filepath.ToSlash(path) != name) {
			return nil, invalid
		}
		row["path"] = name
	}
	return json.Marshal(doc)
}

func uploadEdit(item launch, data []byte) (int, error) {
	req, err := http.NewRequest("POST", api+"sync", bytes.NewReader(data))
	if err != nil {
		return 0, err
	}
	req.Header.Set("Authorization", "Bearer "+item.Secret)
	req.Header.Set("Content-Type", "application/json")
	sender := client
	sender.Timeout = 30 * time.Second
	resp, err := sender.Do(req)
	if err != nil {
		return 0, err
	}
	defer resp.Body.Close()
	io.Copy(io.Discard, io.LimitReader(resp.Body, 2048))
	return resp.StatusCode, nil
}

// Wait for atomic saves to settle. Check once more after the window releases its lock.
func watch(dir string, open func() bool, send func([]byte) (int, error), warn func(string), interval time.Duration) {
	var last, seen [32]byte
	var closed, retries int
	failed := false
	for {
		time.Sleep(interval)
		if open() {
			closed = 0
		} else {
			closed++
		}
		path := filepath.Join(dir, "project.concat")
		f, err := os.Open(path)
		var b []byte
		if err == nil {
			b, err = io.ReadAll(io.LimitReader(f, (32<<20)+1))
			f.Close()
		}
		if err != nil || len(b) > 32<<20 || !json.Valid(b) {
			if closed >= 4 {
				warn("마지막 저장본을 읽지 못했습니다. 이 PC에서 다시 열어 주세요.")
				return
			}
			continue
		}
		sum := sha256.Sum256(b)
		if sum != seen {
			seen = sum
			retries = 0
			continue
		}
		if sum != last {
			data, e := portable(b, dir)
			if e != nil {
				data = []byte(`{"unsupported":true}`)
			}
			status, e := send(data)
			if e != nil || status >= 500 || status == 429 {
				retries++
				if retries == 3 {
					warn("스피드컷에 연결하지 못했습니다. 로컬 파일은 유지되며 연결을 다시 시도합니다.")
				}
				if closed > 0 && retries >= 8 {
					warn("저장본이 전송되지 않았습니다. 인터넷 연결 후 이 PC에서 다시 열어 주세요.")
					return
				}
				time.Sleep(4 * interval)
				continue
			}
			if status == 401 {
				warn("동기화 연결이 만료되었거나 새 창에서 연결했습니다. 이 창의 저장본이 필요하면 스피드컷에서 다시 열어 주세요.")
				return
			}
			if status != 200 && !failed {
				warn("이 저장본을 동기화하지 못했습니다. 스피드컷의 Concat 편집에서 원인을 확인하세요.")
			}
			failed = status != 200
			last = sum
			retries = 0
		}
		if closed >= 3 {
			return
		}
	}
}
