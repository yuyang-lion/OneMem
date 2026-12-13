"""Native Windows setup dialog. Both architectures use only system GUI libraries."""
import ctypes as c
from ctypes import wintypes as w

user = c.WinDLL("user32", use_last_error=True)
H = w.HWND
U = w.UINT
P = c.c_ssize_t
S = w.LPCWSTR
callback = c.WINFUNCTYPE(P, H, U, w.WPARAM, w.LPARAM)


def bind(name, result, *args):
    func = getattr(user, name)
    func.restype, func.argtypes = result, args
    return func


# Explicit pointer-sized types are required on both ARM64 and x64.
create = bind("CreateWindowExW", H, U, S, S, U, c.c_int, c.c_int, c.c_int, c.c_int, H, H, H, H)
send = bind("SendMessageW", P, H, U, w.WPARAM, w.LPARAM)
destroy = bind("DestroyWindow", w.BOOL, H)
message = bind("MessageBoxW", c.c_int, H, S, S, U)
set_text = bind("SetWindowTextW", w.BOOL, H, S)
read_text = bind("GetWindowTextW", c.c_int, H, w.LPWSTR, c.c_int)
enable = bind("EnableWindow", w.BOOL, H, w.BOOL)
default = bind("DefWindowProcW", P, H, U, w.WPARAM, w.LPARAM)
get_message = bind("GetMessageW", c.c_int, c.POINTER(w.MSG), H, U, U)
dialog = bind("IsDialogMessageW", w.BOOL, H, c.POINTER(w.MSG))
dispatch = bind("DispatchMessageW", P, c.POINTER(w.MSG))
show_window = bind("ShowWindow", w.BOOL, H, c.c_int)
set_proc = bind("SetWindowLongPtrW", P, H, c.c_int, callback)
get_font = c.WinDLL("gdi32").GetStockObject
get_font.restype = H

WM_COMMAND, WM_DESTROY, WM_SETFONT = 0x111, 2, 0x30
BM_CLICK, BM_GETCHECK, BM_SETCHECK = 0xF5, 0xF0, 0xF1
TAB, PASSWORD, RADIO = 0x10000, 0x20, 9
INSTALL, CANCEL, LOCAL, REMOTE = 1, 2, 3, 4


def show(app, *, test=False):
    existing = app.settings_path().is_file()
    window = create(0, "STATIC", "安装 OneMem " + app.server.VERSION, 0x00CA0000,
                    -2147483648, 0, 530, 200 if existing else 425, None, None, None, None)
    if not window:
        raise c.WinError()
    fields = {}
    errors = []

    def control(kind, text, x, y, width, style=0, identifier=0):
        handle = create(0, kind, text, 0x50000000 | style, x, y, width, 26,
                        window, identifier, None, None)
        if not handle:
            raise c.WinError()
        send(handle, WM_SETFONT, get_font(17), 1)
        return handle

    def toggle(remote):
        send(local, BM_SETCHECK, int(not remote), 0)
        send(online, BM_SETCHECK, int(remote), 0)
        for handle in fields.values():
            enable(handle, remote)

    def submit():
        enable(button, False)
        set_text(button, "安装中…")
        values = {}
        remote = not existing and send(online, BM_GETCHECK, 0, 0)
        if remote:
            for key, handle in fields.items():
                buffer = c.create_unicode_buffer(4097)
                read_text(handle, buffer, len(buffer))
                values[key] = buffer.value
        try:
            backend = None if existing else ("weknora" if remote else "sqlite")
            app.configure(True, backend, values)
        except (OSError, ValueError) as exc:
            if test:
                raise
            message(window, str(exc), "安装未完成", 0x10)
            set_text(button, "重试")
            enable(button, True)
            return
        if not test:
            message(window, "请从开始菜单打开 OneMem。\n客户端配置示例位于\n" +
                    str(app.settings_path().parent / "onemem-client.json"), "安装完成", 0x40)
        destroy(window)

    @callback
    def handle(hwnd, event, wp, lp):
        # Exceptions may not cross the native callback boundary.
        try:
            if event == WM_DESTROY:
                user.PostQuitMessage(0)
                return 0
            if event == WM_COMMAND and wp >> 16 == 0:
                if wp == INSTALL:
                    submit()
                elif wp == CANCEL:
                    destroy(hwnd)
                elif wp in (LOCAL, REMOTE):
                    toggle(wp == REMOTE)
                return 0
            return default(hwnd, event, wp, lp)
        except Exception as exc:
            errors.append(exc)
            destroy(hwnd)
            return 0

    control("STATIC", "安装位置  " + str(app.destination()), 20, 15, 475, 0x8000)
    if existing:
        control("STATIC", "升级会沿用当前存储方案，保留密钥和记忆。", 20, 55, 475)
    else:
        local = control("BUTTON", "SQLite · 本机离线", 20, 55, 180, TAB | RADIO | 0x20000, LOCAL)
        online = control("BUTTON", "WeKnora · 连接已有服务", 220, 55, 260, TAB | RADIO, REMOTE)
        for idx, (name, label) in enumerate([("URL", "服务地址"), ("KEY", "API Key"), ("KB_ID", "活跃库 ID"),
                                             ("ARCHIVE_KB_ID", "归档库 ID（可选）"), ("HISTORY_KB_ID", "历史库 ID（可选）")]):
            y = 98 + 38 * idx
            control("STATIC", label, 20, y + 3, 150)
            edit = control("EDIT", "", 175, y, 315, TAB | 0x800080 | (PASSWORD if name == "KEY" else 0), 10+idx)
            send(edit, 0xC5, 4096, 0)  # EM_SETLIMITTEXT
            fields[name] = edit
        control("STATIC", "建议使用 HTTPS。远程 HTTP 会明文传输密钥和记忆。", 20, 296, 480)
        toggle(False)
    y = 106 if existing else 337
    control("BUTTON", "取消", 277, y, 100, TAB | 0x20000, CANCEL)
    button = control("BUTTON", "升级" if existing else "安装", 390, y, 100, TAB | 1, INSTALL)
    if not set_proc(window, -4, handle):  # GWLP_WNDPROC
        raise c.WinError()
    show_window(window, 5)
    if test:
        if not existing:
            send(online, BM_CLICK, 0, 0)
            assert send(online, BM_GETCHECK, 0, 0) and send(fields["KEY"], 0xD2, 0, 0)
            send(local, BM_CLICK, 0, 0)
            assert send(local, BM_GETCHECK, 0, 0)
        send(button, BM_CLICK, 0, 0)
    msg = w.MSG()
    while True:
        result = get_message(c.byref(msg), None, 0, 0)
        if result < 0:
            raise c.WinError()
        if not result:
            break
        if not dialog(window, c.byref(msg)):
            user.TranslateMessage(c.byref(msg))
            dispatch(c.byref(msg))
    if errors:
        raise errors[0]
    return 0
