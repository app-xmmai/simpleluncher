// SimpleLauncher for Windows - tiny starter. (c) XMM AI Corporation
// Unpacks the launcher, fetches the official Python runtime once, then starts the launcher.
package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"
)

//go:embed payload.zip
var payload []byte

const pyURL = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip"
const noWindow = 0x08000000

var (
	k32 = syscall.NewLazyDLL("kernel32.dll")
	u32 = syscall.NewLazyDLL("user32.dll")
)

func box(text string) {
	t, _ := syscall.UTF16PtrFromString(text)
	c, _ := syscall.UTF16PtrFromString("SimpleLauncher")
	u32.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(t)), uintptr(unsafe.Pointer(c)), 0x10)
}

func fail(format string, a ...any) {
	box(fmt.Sprintf(format, a...))
	os.Exit(1)
}

func unzip(data []byte, dest string) error {
	r, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return err
	}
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

func download(url, dest string, con *os.File) error {
	sys := os.Getenv("SystemRoot")
	curl := filepath.Join(sys, "System32", "curl.exe")
	var cmd *exec.Cmd
	if _, err := os.Stat(curl); err == nil {
		cmd = exec.Command(curl, "-L", "--fail", "-o", dest, url)
	} else {
		ps := filepath.Join(sys, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
		cmd = exec.Command(ps, "-NoProfile", "-Command",
			"[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '"+url+"' -OutFile '"+dest+"'")
	}
	cmd.Stdout, cmd.Stderr = con, con
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: false}
	return cmd.Run()
}

func main() {
	local := os.Getenv("LOCALAPPDATA")
	if local == "" {
		local = filepath.Join(os.Getenv("USERPROFILE"), "AppData", "Local")
	}
	root := filepath.Join(local, "SimpleLauncher")
	app := filepath.Join(root, "app")
	py := filepath.Join(root, "python")
	pyw := filepath.Join(py, "pythonw.exe")

	sum := sha256.Sum256(payload)
	stamp := hex.EncodeToString(sum[:])
	sf := filepath.Join(app, ".stamp")
	if b, err := os.ReadFile(sf); err != nil || string(b) != stamp {
		if err := unzip(payload, app); err != nil {
			fail("Could not unpack SimpleLauncher:\n%v", err)
		}
		os.WriteFile(sf, []byte(stamp), 0o644)
	}

	if _, err := os.Stat(pyw); err != nil {
		k32.NewProc("AllocConsole").Call()
		con, _ := os.OpenFile("CONOUT$", os.O_WRONLY, 0)
		if con == nil {
			con = os.Stdout
		}
		fmt.Fprintln(con, "SimpleLauncher - first start")
		fmt.Fprintln(con, "Downloading the Python runtime from python.org (about 10 MB). This happens only once...")
		fmt.Fprintln(con)
		os.MkdirAll(root, 0o755)
		zp := filepath.Join(root, "python.zip.part")
		if err := download(pyURL, zp, con); err != nil {
			os.Remove(zp)
			fail("Could not download the Python runtime. Check your internet connection and start SimpleLauncher again.\n\n%v", err)
		}
		data, err := os.ReadFile(zp)
		if err != nil {
			fail("Could not read the download:\n%v", err)
		}
		tmp := py + ".tmp"
		os.RemoveAll(tmp)
		if err := unzip(data, tmp); err != nil {
			os.RemoveAll(tmp)
			os.Remove(zp)
			fail("Could not unpack the Python runtime:\n%v", err)
		}
		os.RemoveAll(py)
		if err := os.Rename(tmp, py); err != nil {
			fail("Could not install the Python runtime:\n%v", err)
		}
		os.Remove(zp)
		k32.NewProc("FreeConsole").Call()
	}

	cmd := exec.Command(pyw, "launcher.py")
	cmd.Dir = app
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: noWindow}
	if err := cmd.Start(); err != nil {
		fail("Could not start SimpleLauncher:\n%v", err)
	}
}
