"""图形界面层：只调用 core，不写压缩逻辑。"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from .core import (VERSION, compress, extract, inspect_archive, preview_entry,
                   safety_report, smart_extract)

THEMES = {
    "light": {"bg": "#f5f5f5", "fg": "#222222", "entry_bg": "#ffffff"},
    "dark": {"bg": "#23272e", "fg": "#e8e8e8", "entry_bg": "#333842"},
}
ARCHIVE_TYPES = [("压缩包", "*.zip *.7z *.tar *.tar.gz *.tgz *.gz *.bz2 *.xz *.zst *.br *.rar *.iso"),
                 ("所有文件", "*.*")]


def run_gui() -> int:
    """简单图形界面（需要系统带 tkinter）。"""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError:
        print("这台机器没有 tkinter，请用命令行模式。", file=sys.stderr)
        return 1

    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
        root = TkinterDnD.Tk()
        has_dnd = True
    except ImportError:
        root = tk.Tk()
        has_dnd = False
    root.title(f"小狗压缩工具 v{VERSION}")
    root.geometry("520x680")
    theme_state = {"dark": False}
    current_archive = {"path": None}

    def do_compress() -> None:
        files = filedialog.askopenfilenames(title="选择要压缩的文件")
        if not files:
            return
        output = filedialog.asksaveasfilename(
            title="保存压缩包", defaultextension=".zip",
            filetypes=[("ZIP", "*.zip"), ("TAR.GZ", "*.tar.gz")],
        )
        if not output:
            return
        run_async(
            lambda: compress(Path(output), [Path(f) for f in files],
                             password=gui_password(), progress=gui_progress,
                             cancel_event=cancel_event),
            "已压缩到",
        )

    def do_extract() -> None:
        archive = filedialog.askopenfilename(
            title="选择压缩包",
            filetypes=ARCHIVE_TYPES,
        )
        if not archive:
            return
        output_dir = filedialog.askdirectory(title="选择解压目录")
        if not output_dir:
            return
        run_async(
            lambda: extract(Path(archive), Path(output_dir),
                            password=gui_password(), progress=gui_progress,
                            cancel_event=cancel_event),
            "已解压到",
        )

    def do_smart() -> None:
        archive = filedialog.askopenfilename(
            title="选择压缩包",
            filetypes=ARCHIVE_TYPES,
        )
        if not archive:
            return
        output_dir = filedialog.askdirectory(title="选择解压目录")
        if not output_dir:
            return
        run_async(
            lambda: smart_extract(Path(archive), Path(output_dir),
                                  password=gui_password()),
            "已智能解压到",
        )

    def do_info() -> None:
        archive = filedialog.askopenfilename(
            title="选择压缩包",
            filetypes=ARCHIVE_TYPES,
        )
        if not archive:
            return
        try:
            entries = inspect_archive(Path(archive))
            problems = safety_report(Path(archive))
            lines = [f"{e.name}  ({e.size} 字节)" for e in entries[:50]]
            if problems:
                lines.append("\n⚠️ " + "；".join(problems))
            messagebox.showinfo("包内内容", "\n".join(lines) or "空压缩包")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))

    def apply_theme() -> None:
        theme = THEMES["dark" if theme_state["dark"] else "light"]
        def paint(widget) -> None:
            try:
                widget.configure(bg=theme["bg"])
            except Exception:  # noqa: BLE001
                pass
            try:
                widget.configure(fg=theme["fg"])
            except Exception:  # noqa: BLE001
                pass
            if isinstance(widget, tk.Entry):
                try:
                    widget.configure(bg=theme["entry_bg"], insertbackground=theme["fg"])
                except Exception:  # noqa: BLE001
                    pass
            for child in widget.winfo_children():
                paint(child)
        paint(root)

    def toggle_theme() -> None:
        theme_state["dark"] = not theme_state["dark"]
        apply_theme()
        status_label.config(text="已切换到" + ("深色模式 🌙" if theme_state["dark"] else "浅色模式 ☀️"))

    def do_browse() -> None:
        archive = filedialog.askopenfilename(title="选择压缩包浏览", filetypes=ARCHIVE_TYPES)
        if not archive:
            return
        try:
            entries = inspect_archive(Path(archive))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))
            return
        current_archive["path"] = Path(archive)
        window = tk.Toplevel(root)
        window.title(f"包内文件：{Path(archive).name}")
        window.geometry("520x420")
        listbox = tk.Listbox(window, width=70, height=18)
        listbox.pack(padx=10, pady=10, fill="both", expand=True)
        for entry in entries:
            listbox.insert("end", f"{entry.name}  ({entry.size} 字节)")
        preview_text = tk.Text(window, height=8, wrap="word")
        preview_text.pack(padx=10, pady=6, fill="x")

        def show_preview(_event=None) -> None:
            selection = listbox.curselection()
            if not selection:
                return
            entry = entries[selection[0]]
            preview_text.delete("1.0", "end")
            if entry.is_dir:
                preview_text.insert("end", "这是文件夹")
                return
            try:
                preview_text.insert(
                    "end", preview_entry(current_archive["path"], entry.name,
                                         password=gui_password()))
            except Exception as exc:  # noqa: BLE001
                preview_text.insert("end", f"预览不了：{exc}")

        listbox.bind("<Double-Button-1>", show_preview)
        tk.Button(window, text="预览选中文件", command=show_preview).pack(pady=6)
        apply_theme()

    tk.Label(root, text="小狗压缩工具 🐶", font=("", 16, "bold")).pack(pady=18)
    hint = "把文件拖进来压缩，把压缩包拖进来智能解压" if has_dnd else "提示：安装 tkinterdnd2 后支持拖拽"
    tk.Label(root, text=hint).pack(pady=2)
    cancel_event = threading.Event()
    progress_bar = ttk.Progressbar(root, length=320, mode="determinate")
    progress_bar.pack(pady=8)
    status_label = tk.Label(root, text="")
    status_label.pack(pady=2)
    tk.Label(root, text="密码（可选，zip/7z 加密或解压用）").pack(pady=2)
    password_entry = tk.Entry(root, show="*", width=32)
    password_entry.pack(pady=2)

    def gui_password():
        value = password_entry.get()
        return value or None

    def gui_progress(done, total, name=""):
        def update():
            progress_bar["maximum"] = max(total, 1)
            progress_bar["value"] = done
            status_label.config(text=f"{done}/{total} {name}")
        root.after(0, update)

    def run_async(work, done_text):
        cancel_event.clear()
        progress_bar["value"] = 0
        def runner():
            try:
                result = work()
                root.after(0, lambda: messagebox.showinfo("完成", f"{done_text}：{result}"))
            except InterruptedError:
                root.after(0, lambda: status_label.config(text="已取消"))
            except Exception as exc:  # noqa: BLE001
                root.after(0, lambda: messagebox.showerror("失败", str(exc)))
        threading.Thread(target=runner, daemon=True).start()
    tk.Button(root, text="压缩文件", width=24, command=do_compress).pack(pady=6)
    tk.Button(root, text="智能解压", width=24, command=do_smart).pack(pady=6)
    tk.Button(root, text="解压文件", width=24, command=do_extract).pack(pady=6)
    tk.Button(root, text="查看包内内容", width=24, command=do_info).pack(pady=6)
    tk.Button(root, text="包内文件浏览", width=24, command=do_browse).pack(pady=6)
    tk.Button(root, text="深色/浅色模式", width=24, command=toggle_theme).pack(pady=6)
    tk.Button(root, text="取消当前任务", width=24,
              command=cancel_event.set).pack(pady=6)
    if has_dnd:
        def on_drop(event) -> None:  # noqa: ANN001 - tkinter 事件
            paths = [Path(x) for x in root.tk.splitlist(event.data)]
            archives = [x for x in paths if x.suffix.lower() in {".zip", ".7z", ".tar", ".tgz", ".gz", ".bz2", ".xz", ".zst", ".br", ".rar", ".iso"}]
            try:
                if archives and len(paths) == 1:
                    out = filedialog.askdirectory(title="选择解压目录")
                    if out:
                        result = smart_extract(archives[0], Path(out))
                        messagebox.showinfo("完成", f"已智能解压到：{result}")
                else:
                    output = filedialog.asksaveasfilename(
                        title="保存压缩包", defaultextension=".zip",
                        filetypes=[("ZIP", "*.zip"), ("7Z", "*.7z"), ("TAR.GZ", "*.tar.gz")],
                    )
                    if output:
                        compress(Path(output), paths)
                        messagebox.showinfo("完成", f"已压缩到：{output}")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("失败", str(exc))

        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", on_drop)
    root.mainloop()
    return 0


