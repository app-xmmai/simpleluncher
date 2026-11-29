// SimpleLauncher for Windows - starter with a setup window. (c) XMM AI Corporation
// First start: shows a setup screen, unpacks the launcher and fetches the official Python runtime once.
// Later starts: launches straight away.
package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

//go:embed payload.zip
var payload []byte

//go:embed setup.html
var setupHTML []byte

const pyURL = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip"
const noWindow = 0x08000000

var root, app, py, pyw string

var mu sync.Mutex
var running, finished bool
var st = struct {
	Step   string `json:"step"`
	Pct    int    `json:"pct"`
	Detail string `json:"detail"`
	Err    string `json:"err"`
	Done   bool   `json:"done"`
}{Step: "Getting ready…", Detail: "This only happens the first time."}

func set(step string, pct int, detail string) {
	mu.Lock()
	st.Step, st.Pct, st.Detail, st.Err = step, pct, detail, ""
	mu.Unlock()
}

func box(text string) {
	t, _ := syscall.UTF16PtrFromString(text)
	c, _ := syscall.UTF16PtrFromString("SimpleLauncher")
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(t)), uintptr(unsafe.Pointer(c)), 0x10)
}

func fail(format string, a ...any) {
	box(fmt.Sprintf(format, a...))
	os.Exit(1)
}

func extract(r *zip.Reader, dest string) error {
	base := filepath.Clean(dest) + string(os.PathSeparator)
	for _, f := range r.File {
		t := filepath.Join(dest, filepath.FromSlash(f.Name))
		if !strings.HasPrefix(t, base) {
			return fmt.Errorf("bad path in zip: %s", f.Name)
		}
		if f.FileInfo().IsDir() {
			if err := os.MkdirAll(t, 0o755); err != nil {
				return err
			}
			continue
		}
		if err := os.MkdirAll(filepath.Dir(t), 0o755); err != nil {
			return err
		}
		rc, err := f.Open()
		if err != nil {
			return err
		}
		out, err := os.Create(t)
		if err != nil {
			rc.Close()
			return err
		}
		_, err = io.Copy(out, rc)
		rc.Close()
		if cerr := out.Close(); err == nil {
			err = cerr
		}
		if err != nil {
			return err
		}
	}
	return nil
}

func unpackPayload() error {
	sum := sha256.Sum256(payload)
	stamp := hex.EncodeToString(sum[:])
	sf := filepath.Join(app, ".stamp")
	if b, err := os.ReadFile(sf); err == nil && string(b) == stamp {
		return nil
	}
	r, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	if err := extract(r, app); err != nil {
		return err
	}
	return os.WriteFile(sf, []byte(stamp), 0o644)
}

func download(url, dest string) error {
	client := &http.Client{Transport: &http.Transport{Proxy: http.ProxyFromEnvironment, ResponseHeaderTimeout: 25 * time.Second, TLSHandshakeTimeout: 15 * time.Second}}
	resp, err := client.Get(url)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return fmt.Errorf("server answered %s", resp.Status)
	}
	f, err := os.Create(dest)
	if err != nil {
		return err
	}
	total, got := resp.ContentLength, int64(0)
	buf := make([]byte, 64<<10)
	last := time.Now()
	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			if _, werr := f.Write(buf[:n]); werr != nil {
				f.Close()
				return werr
			}
			got += int64(n)
			if time.Since(last) > 120*time.Millisecond {
				last = time.Now()
				if total > 0 {
					set("Downloading the Python runtime", 5+int(80*got/total), fmt.Sprintf("%.1f of %.1f MB", float64(got)/1e6, float64(total)/1e6))
				} else {
					set("Downloading the Python runtime", 45, fmt.Sprintf("%.1f MB", float64(got)/1e6))
				}
			}
		}
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			f.Close()
			return rerr
		}
	}
	return f.Close()
}

func install() error {
	set("Unpacking SimpleLauncher", 3, "")
	if err := unpackPayload(); err != nil {
		return fmt.Errorf("could not unpack the launcher: %v", err)
	}
	if _, err := os.Stat(pyw); err != nil {
		zp := filepath.Join(root, "python.zip.part")
		set("Downloading the Python runtime", 5, "Connecting to python.org…")
		if err := download(pyURL, zp); err != nil {
			os.Remove(zp)
			return fmt.Errorf("could not download the Python runtime (%v). Check your internet connection and try again", err)
		}
		set("Installing the Python runtime", 88, "")
		tmp := py + ".tmp"
		os.RemoveAll(tmp)
		zr, err := zip.OpenReader(zp)
		if err != nil {
			os.Remove(zp)
			return fmt.Errorf("the downloaded file is damaged (%v). Try again", err)
		}
		err = extract(&zr.Reader, tmp)
		zr.Close()
		if err != nil {
			os.RemoveAll(tmp)
			os.Remove(zp)
			return fmt.Errorf("could not install the Python runtime: %v", err)
		}
		os.RemoveAll(py)
		if err := os.Rename(tmp, py); err != nil {
			return fmt.Errorf("could not install the Python runtime: %v", err)
		}
		os.Remove(zp)
	}
	return nil
}

func startLauncher() error {
	cmd := exec.Command(pyw, "launcher.py")
	cmd.Dir = app
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: noWindow}
	return cmd.Start()
}

func findBrowser() string {
	for _, e := range []string{"ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"} {
		b := os.Getenv(e)
		if b == "" {
			continue
		}
		for _, p := range []string{`Microsoft\Edge\Application\msedge.exe`, `Google\Chrome\Application\chrome.exe`} {
			full := filepath.Join(b, p)
			if _, err := os.Stat(full); err == nil {
				return full
			}
		}
	}
	return ""
}

func main() {
	local := os.Getenv("LOCALAPPDATA")
	if local == "" {
		local = filepath.Join(os.Getenv("USERPROFILE"), "AppData", "Local")
	}
	root = filepath.Join(local, "SimpleLauncher")
	app = filepath.Join(root, "app")
	py = filepath.Join(root, "python")
	pyw = filepath.Join(py, "pythonw.exe")
	os.MkdirAll(root, 0o755)

	// Normal start: everything is installed, go straight to the launcher.
	if _, err := os.Stat(pyw); err == nil {
		if err := unpackPayload(); err != nil {
			fail("Could not unpack SimpleLauncher:\n%v", err)
		}
		if err := startLauncher(); err != nil {
			fail("Could not start SimpleLauncher:\n%v", err)
		}
		return
	}

	// First start: show the setup window.
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		fail("Could not open the setup window:\n%v", err)
	}
	var br *exec.Cmd
	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.Write(setupHTML)
	})
	mux.HandleFunc("/icon.png", func(w http.ResponseWriter, r *http.Request) {
		b, err := os.ReadFile(filepath.Join(app, "ui", "icon.png"))
		if err != nil {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "image/png")
		w.Write(b)
	})
	mux.HandleFunc("/status", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		b, _ := json.Marshal(st)
		mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Cache-Control", "no-store")
		w.Write(b)
	})
	run := func() {
		mu.Lock()
		if running {
			mu.Unlock()
			return
		}
		running = true
		mu.Unlock()
		err := install()
		if err == nil {
			set("Starting SimpleLauncher", 100, "")
			err = startLauncher()
			if err != nil {
				err = fmt.Errorf("could not start SimpleLauncher: %v", err)
			}
		}
		mu.Lock()
		running = false
		if err != nil {
			st.Err = err.Error()
			mu.Unlock()
			return
		}
		finished = true
		st.Done = true
		mu.Unlock()
		time.Sleep(3 * time.Second)
		if br != nil && br.Process != nil {
			br.Process.Kill()
		}
		os.Exit(0)
	}
	mux.HandleFunc("/retry", func(w http.ResponseWriter, r *http.Request) {
		if r.Method == "POST" {
			go run()
		}
	})
	go http.Serve(ln, mux)
	url := "http://" + ln.Addr().String() + "/"

	// The setup page needs the icon, so unpack first (fast), then open the window and continue.
	unpackPayload()
	if b := findBrowser(); b != "" {
		br = exec.Command(b, "--app="+url, "--user-data-dir="+filepath.Join(root, "setupweb"), "--window-size=520,440",
			"--no-first-run", "--no-default-browser-check", "--disable-extensions")
		if err := br.Start(); err == nil {
			t0 := time.Now()
			go func() {
				br.Wait()
				mu.Lock()
				f := finished
				mu.Unlock()
				if !f && time.Since(t0) > 3*time.Second {
					os.Exit(0) // setup window closed by the user
				}
			}()
		} else {
			br = nil
		}
	}
	if br == nil {
		exec.Command("rundll32", "url.dll,FileProtocolHandler", url).Start()
	}
	run()
	select {}
}
