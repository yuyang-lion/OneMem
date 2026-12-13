"""Windows setup dialog. The CLI and GUI share config validation and installation."""
import os


def show(app, *, test=False):
    os.environ["TCL_LIBRARY"] = str(app.ROOT / "runtime/tcl/tcl8.6")
    os.environ["TK_LIBRARY"] = str(app.ROOT / "runtime/tcl/tk8.6")
    import tkinter as tk
    from tkinter import ttk, messagebox

    window = tk.Tk()
    window.title("安装 OneMem")
    window.resizable(False, False)
    panel = ttk.Frame(window, padding=24)
    panel.grid()
    ttk.Label(panel, text="OneMem  " + app.server.VERSION, font=("Segoe UI", 17, "bold")).grid(sticky="w")
    ttk.Label(panel, text=str(app.destination()), wraplength=440).grid(sticky="w", pady=(4, 18))
    existing = app.settings_path().is_file()
    backend = tk.StringVar(value="sqlite")
    fields = {}
    if existing:
        ttk.Label(panel, text="检测到已有配置。升级将保留原存储方案、密钥和记忆。").grid(sticky="w")
    else:
        choices = ttk.Frame(panel)
        choices.grid(sticky="w")
        remote = ttk.Frame(panel, padding=(0, 12, 0, 0))
        remote.grid(sticky="we")
        remote.grid_remove()
        for name, label in [("sqlite", "SQLite · 本机离线"), ("weknora", "WeKnora · 连接已有服务")]:
            ttk.Radiobutton(choices, text=label, variable=backend, value=name,
                            command=remote.grid if name == "weknora" else remote.grid_remove).pack(side="left", padx=6)
        for row, (name, label) in enumerate([("URL", "服务地址"), ("KEY", "API Key"), ("KB_ID", "活跃库 ID"),
                                             ("ARCHIVE_KB_ID", "归档库 ID（可选）"), ("HISTORY_KB_ID", "历史库 ID（可选）")]):
            ttk.Label(remote, text=label).grid(row=row, column=0, sticky="w")
            entry = ttk.Entry(remote, width=36, show="*" if name == "KEY" else "")
            entry.grid(row=row, column=1, pady=3)
            fields[name] = entry
        ttk.Label(remote, text="请使用 HTTPS。远程 HTTP 会明文传输密钥和记忆。").grid(columnspan=2, sticky="w")
    footer = ttk.Frame(panel)
    footer.grid(sticky="e", pady=(22, 0))
    ttk.Button(footer, text="取消", command=window.destroy).pack(side="left", padx=8)

    def submit():
        button.configure(state="disabled", text="安装中…")
        window.update_idletasks()
        try:
            app.configure(True, None if existing else backend.get(), {k: v.get() for k, v in fields.items()})
        except (OSError, ValueError) as exc:
            messagebox.showerror("安装未完成", str(exc), parent=window)
            button.configure(state="normal", text="重试")
            return
        if not test:
            messagebox.showinfo("安装完成", "从开始菜单打开 OneMem。\n客户端配置示例位于\n" +
                                str(app.settings_path().parent / "onemem-client.json"), parent=window)
        window.destroy()

    button = ttk.Button(footer, text="升级" if existing else "安装", command=submit)
    button.pack(side="left")
    if test:
        if not existing:
            buttons = choices.winfo_children()
            buttons[1].invoke()
            assert remote.grid_info() and fields["KEY"].cget("show") == "*"
            buttons[0].invoke()
            assert not remote.grid_info()
        window.after(50, submit)
    window.mainloop()
    return 0
