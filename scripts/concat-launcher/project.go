package main

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"speedcut/connectororigin"
	"strings"
	"time"
)

var api = connectororigin.Pinned + "/api/concat-local/"

const limit = 4 << 30

var uri = regexp.MustCompile(`^speedcut-concat://open/([a-zA-Z0-9_-]{43})\?origin=([A-Za-z0-9.%-]{1,512})$`)
var projectID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,120}$`)
var versionID = regexp.MustCompile(`^[a-f0-9]{32}$`)
var asset = regexp.MustCompile(`^assets/[a-zA-Z0-9_-]+\.(mp4|webm|m4a|wav|mp3|mov|png|jpg|jpeg|ttf|otf|txt)$`)
var invalid = errors.New("invalid project")
var client = http.Client{Timeout: 12 * time.Minute, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}

type launch struct{ Project, Version, Secret string }

func post(route, token, status string) (io.ReadCloser, error) {
	b, _ := json.Marshal(map[string]any{"status": status, "sync": true})
	req, err := http.NewRequest("POST", api+route, bytes.NewReader(b))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode != 200 {
		resp.Body.Close()
		return nil, invalid
	}
	return resp.Body, nil
}

func copyFile(src io.Reader, path string, max int64) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	n, err := io.Copy(f, io.LimitReader(src, max+1))
	closed := f.Close()
	if err != nil {
		return err
	}
	if n > max {
		return invalid
	}
	return closed
}

func unpack(bundle, dir, final string) error {
	z, err := zip.OpenReader(bundle)
	if err != nil {
		return err
	}
	defer z.Close()
	if len(z.File) > 10000 {
		return invalid
	}
	if err = os.Mkdir(filepath.Join(dir, "assets"), 0700); err != nil {
		return err
	}
	remaining := int64(limit)
	for _, file := range z.File {
		name := file.Name
		if !file.Mode().IsRegular() || !filepath.IsLocal(name) || (!asset.MatchString(name) && name != "project.concat" && name != "concat.json") {
			return invalid
		}
		if file.UncompressedSize64 > uint64(remaining) || (!asset.MatchString(name) && file.UncompressedSize64 > 32<<20) {
			return invalid
		}
		f, e := file.Open()
		if e != nil {
			return e
		}
		e = copyFile(f, filepath.Join(dir, name), int64(file.UncompressedSize64))
		f.Close()
		if e != nil {
			return e
		}
		remaining -= int64(file.UncompressedSize64)
	}
	// Concat stores absolute paths. Only link media and fonts in this exact snapshot.
	doc := filepath.Join(dir, "project.concat")
	b, err := os.ReadFile(doc)
	if err != nil {
		return err
	}
	var d map[string]any
	decoder := json.NewDecoder(bytes.NewReader(b))
	decoder.UseNumber()
	if decoder.Decode(&d) != nil {
		return invalid
	}
	media, ok := d["media"].(map[string]any)
	if !ok || len(media) == 0 {
		return invalid
	}
	files, _ := d["fonts"].([]any)
	for _, m := range media {
		files = append(files, m)
	}
	for _, v := range files {
		row, _ := v.(map[string]any)
		name, _ := row["path"].(string)
		if !asset.MatchString(name) {
			return invalid
		}
		if _, err = os.Stat(filepath.Join(dir, name)); err != nil {
			return err
		}
		row["path"] = filepath.Join(final, name)
	}
	if _, err = os.Stat(filepath.Join(dir, "concat.json")); err != nil {
		return err
	}
	b, err = json.Marshal(d)
	if err != nil {
		return err
	}
	return os.WriteFile(doc, b, 0600)
}

func prepare(root string, item launch) (string, error) {
	if !projectID.MatchString(item.Project) || !versionID.MatchString(item.Version) {
		return "", invalid
	}
	parent := filepath.Join(root, "SpeedCut-"+item.Project)
	dest := filepath.Join(parent, "version-"+item.Version)
	if _, err := os.Stat(dest); err == nil {
		for _, name := range []string{"project.concat", "concat.json"} {
			if _, err = os.Stat(filepath.Join(dest, name)); err != nil {
				return "", invalid
			}
		}
		return dest, nil
	}
	if err := os.MkdirAll(parent, 0700); err != nil {
		return "", err
	}
	temp, err := os.MkdirTemp(parent, ".incoming-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(temp)
	payload, err := post("receive", item.Secret, "")
	if err != nil {
		return "", err
	}
	defer payload.Close()
	archive := filepath.Join(temp, "project.zip")
	if err = copyFile(payload, archive, limit); err != nil {
		return "", err
	}
	if err = unpack(archive, temp, dest); err != nil {
		return "", err
	}
	if err = os.Remove(archive); err != nil {
		return "", err
	}
	if err = os.Rename(temp, dest); err != nil {
		return "", err
	}
	return dest, nil
}

func connect(root, code string, open func(launch, string) string, monitor func(launch, string)) error {
	payload, err := post("claim", code, "")
	if err != nil {
		return err
	}
	defer payload.Close()
	var item launch
	if json.NewDecoder(io.LimitReader(payload, 2048)).Decode(&item) != nil || !projectID.MatchString(item.Project) || !versionID.MatchString(item.Version) || len(item.Secret) != 43 || strings.ContainsAny(item.Secret, "\r\n") {
		return invalid
	}
	status := open(item, root)
	result, err := post("result", item.Secret, status)
	if err == nil {
		result.Close()
		if status == "opened" || status == "background" {
			monitor(item, filepath.Join(root, "SpeedCut-"+item.Project, "version-"+item.Version))
		}
	}
	return err
}
