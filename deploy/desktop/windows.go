// Windows per-user installer. The embedded payload is built from an allowlist.
package main

import (
	"archive/zip"
	"bytes"
	_ "embed"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

//go:embed payload.zip
var payload []byte

func unpack(root string) error {
	archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	for _, file := range archive.File {
		path := filepath.FromSlash(file.Name)
		if !filepath.IsLocal(path) || !file.Mode().IsRegular() {
			return fmt.Errorf("invalid package member %q", file.Name)
		}
		dest := filepath.Join(root, path)
		if err := os.MkdirAll(filepath.Dir(dest), 0700); err != nil {
			return err
		}
		src, err := file.Open()
		if err != nil {
			return err
		}
		out, err := os.OpenFile(dest, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if err != nil {
			src.Close()
			return err
		}
		_, copyErr := io.Copy(out, src)
		src.Close()
		closeErr := out.Close()
		if copyErr != nil {
			return copyErr
		}
		if closeErr != nil {
			return closeErr
		}
	}
	return nil
}

func install() error {
	root, err := os.MkdirTemp("", "OneMem-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(root)
	if err := unpack(root); err != nil {
		return err
	}
	args := []string{"-I", "-B", "-S", "-X", "utf8", filepath.Join(root, "launcher.py"), "--install-user"}
	if len(os.Args) == 1 {
		args[len(args)-1] = "--wizard"
	} else if os.Args[1] == "--wizard-test" {
		args[len(args)-1] = "--wizard-test"
	} else {
		args = append(args, os.Args[1:]...)
	}
	setup := exec.Command(filepath.Join(root, "runtime", "python.exe"), args...)
	setup.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	if len(os.Args) > 1 {
		setup.Stdin, setup.Stdout, setup.Stderr = os.Stdin, os.Stdout, os.Stderr
	}
	return setup.Run()
}

func main() {
	if err := install(); err != nil {
		if len(os.Args) == 1 {
			title, _ := syscall.UTF16PtrFromString("OneMem")
			message, _ := syscall.UTF16PtrFromString("安装未完成，请检查磁盘空间与文件权限。")
			syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(message)), uintptr(unsafe.Pointer(title)), 0x10)
		} else {
			fmt.Fprintln(os.Stderr, "Setup failed:", err)
		}
		os.Exit(1)
	}
}
