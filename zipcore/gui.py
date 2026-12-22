"""图形界面层：只调用 core，不写压缩/图片逻辑。

布局（学 NanaZip/Bandizip 的清爽分组）：标题 + 醒目状态栏 + 密码行 +
分组按钮区（压缩与解压 / 查看与修复 / 图片工具 / 其他），按钮两列等宽、
字号间距统一，深色/浅色主题对所有控件一致生效。无广告、无捆绑、无弹窗
（完成/失败提示框是操作结果反馈，不是广告弹窗）。
"""
from __future__ import annotations

import io
import sys
import threading
from pathlib import Path

from .core import (VERSION, batch_convert_images, batch_extract, compress,
                   extract, extract_archive_image, extract_archive_images,
                   inspect_archive, list_archive_images, preview_entry,
                   read_archive_entry, repair_zip, safety_report,
                   smart_extract)

THEMES = {
    "light": {"bg": "#f5f6f8", "surface": "#ffffff", "fg": "#1f2328",
              "muted": "#5b6470", "entry_bg": "#ffffff", "border": "#d4d9e0",
              "accent": "#2563eb", "accent_fg": "#ffffff",
              "status_bg": "#e8eefc", "status_fg": "#1e3a8a"},
    "dark": {"bg": "#23272e", "surface": "#2b3038", "fg": "#e8e8e8",
             "muted": "#a7b0bc", "entry_bg": "#333842", "border": "#454c58",
             "accent": "#3b82f6", "accent_fg": "#ffffff",
             "status_bg": "#2c3a55", "status_fg": "#cfe0ff"},
}
ARCHIVE_TYPES = [("压缩包", "*.zip *.7z *.tar *.tar.gz *.tgz *.gz *.bz2 *.xz *.zst *.br *.rar *.iso"),
                 ("所有文件", "*.*")]
IMAGE_TYPES = [("图片", "*.jpg *.jpeg *.png *.webp *.bmp *.gif *.tif *.tiff"),
               ("所有文件", "*.*")]
# 按钮分组：界面按这个顺序两列排布，测试也核对这里不缺功能入口
BUTTON_GROUPS = [
    ("压缩与解压", ["压缩文件", "智能解压", "解压文件", "批量解压"]),
    ("查看与修复", ["查看包内内容", "包内文件浏览", "包内图片预览", "ZIP 修复抢救"]),
    ("图片工具", ["批量图片转换/压缩"]),
    ("其他", ["深色/浅色模式", "取消当前任务"]),
]
FONT_TITLE = ("", 17, "bold")
FONT_GROUP = ("", 11, "bold")
FONT_BODY = ("", 11)
FONT_STATUS = ("", 11, "bold")
PAD = 10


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
    root.geometry("560x700")
    root.minsize(500, 640)
    theme_state = {"dark": False}
    current_archive = {"path": None}
    cancel_event = threading.Event()
    action_buttons: list = []

    # ---------------- 基础控件：标题 / 状态栏 / 进度 / 密码 ----------------
    tk.Label(root, text="小狗压缩工具 🐶", font=FONT_TITLE).pack(pady=(16, 2))
    hint = ("拖文件进来压缩 · 拖一个压缩包智能解压 · 拖多个压缩包批量解压"
            if has_dnd else "提示：安装 tkinterdnd2 后支持拖拽")
    hint_label = tk.Label(root, text=hint, font=FONT_BODY)
    hint_label.pack(pady=(0, 8))

    status_label = tk.Label(root, text="就绪：选一个功能开始吧", font=FONT_STATUS,
                            anchor="w", padx=PAD, pady=7)
    status_label.pack(fill="x", padx=PAD, pady=(0, 6))
    progress_bar = ttk.Progressbar(root, mode="determinate")
    progress_bar.pack(fill="x", padx=PAD, pady=(0, 8))

    password_row = tk.Frame(root)
    password_row.pack(fill="x", padx=PAD, pady=(0, 4))
    tk.Label(password_row, text="密码（可选）", font=FONT_BODY).pack(side="left")
    password_entry = tk.Entry(password_row, show="*", width=28, font=FONT_BODY)
    password_entry.pack(side="left", padx=(8, 8))
    password_hint = tk.Label(password_row, text="zip/7z 加密或解压时用",
                             font=FONT_BODY)
    password_hint.pack(side="left")

    def gui_password():
        return password_entry.get() or None

    def set_status(text: str) -> None:
        root.after(0, lambda: status_label.config(text=text))

    def gui_progress(done, total, name=""):
        def update():
            progress_bar["maximum"] = max(total, 1)
            progress_bar["value"] = done
            status_label.config(text=f"进行中 {done}/{total}  {name}")
        root.after(0, update)

    def run_async(work, done_text):
        """后台跑任务：忙时禁用功能按钮（取消除外），状态栏醒目反馈。"""
        cancel_event.clear()
        progress_bar["value"] = 0
        set_status("进行中…（可点「取消当前任务」停止）")
        for button in action_buttons:
            button.config(state="disabled")

        def finish(ok: bool, text: str) -> None:
            for button in action_buttons:
                button.config(state="normal")
            status_label.config(text=text)
            if ok:
                messagebox.showinfo("完成", text)
            elif text != "已取消":
                messagebox.showerror("失败", text)

        def runner():
            try:
                result = work()
                root.after(0, lambda: finish(True, f"✅ {done_text}：{result}"))
            except InterruptedError:
                root.after(0, lambda: finish(False, "已取消"))
            except Exception as exc:  # noqa: BLE001
                root.after(0, lambda: finish(
                    False, f"❌ 失败：{exc or exc.__class__.__name__}"))
        threading.Thread(target=runner, daemon=True).start()

    # ---------------- 各功能动作（只调 core） ----------------
    def do_compress() -> None:
        files = filedialog.askopenfilenames(title="选择要压缩的文件")
        if not files:
            return
        output = filedialog.asksaveasfilename(
            title="保存压缩包", defaultextension=".zip",
            filetypes=[("ZIP", "*.zip"), ("7Z", "*.7z"),
                       ("TAR.GZ", "*.tar.gz")])
        if not output:
            return
        run_async(
            lambda: compress(Path(output), [Path(f) for f in files],
                             password=gui_password(), progress=gui_progress,
                             cancel_event=cancel_event),
            "已压缩到")

    def _pick_archive_and_dir(title: str):
        archive = filedialog.askopenfilename(title=title, filetypes=ARCHIVE_TYPES)
        if not archive:
            return None, None
        output_dir = filedialog.askdirectory(title="选择解压目录")
        if not output_dir:
            return None, None
        return Path(archive), Path(output_dir)

    def do_extract() -> None:
        archive, output_dir = _pick_archive_and_dir("选择压缩包")
        if archive is None:
            return
        run_async(
            lambda: extract(archive, output_dir, password=gui_password(),
                            progress=gui_progress, cancel_event=cancel_event),
            "已解压到")

    def do_smart() -> None:
        archive, output_dir = _pick_archive_and_dir("选择压缩包（智能解压）")
        if archive is None:
            return
        run_async(
            lambda: smart_extract(archive, output_dir,
                                  password=gui_password(),
                                  progress=gui_progress,
                                  cancel_event=cancel_event),
            "已智能解压到")

    def do_batch_extract() -> None:
        archives = filedialog.askopenfilenames(
            title="选择要批量解压的压缩包（可多选）", filetypes=ARCHIVE_TYPES)
        if not archives:
            return
        output_dir = filedialog.askdirectory(
            title="选择输出目录（每个包进各自子目录）")
        if not output_dir:
            return

        def work():
            results = batch_extract(
                [Path(a) for a in archives], Path(output_dir),
                password=gui_password(), progress=gui_progress,
                cancel_event=cancel_event)
            failed = [r for r in results if not r.ok]
            summary = (f"成功 {len(results) - len(failed)} 个，"
                       f"失败 {len(failed)} 个 -> {output_dir}")
            if failed:
                summary += "\n失败的包：" + "；".join(
                    f"{r.archive.name}（{r.error}）" for r in failed)
            return summary
        run_async(work, "批量解压完成")

    def do_repair() -> None:
        archive = filedialog.askopenfilename(
            title="选择损坏的 ZIP（中央目录损坏/截断也能抢救）",
            filetypes=[("ZIP", "*.zip"), ("所有文件", "*.*")])
        if not archive:
            return
        output = filedialog.asksaveasfilename(
            title="抢救出的新 ZIP 保存到", defaultextension=".zip",
            filetypes=[("ZIP", "*.zip")])
        if not output:
            return
        if Path(archive).resolve() == Path(output).resolve():
            messagebox.showerror("失败", "抢救输出不能覆盖源文件，请换一个文件名")
            return

        def work():
            result = repair_zip(Path(archive), Path(output))
            text = (f"抢救成功 {result.rescued} 个，跳过 {result.skipped} 个"
                    f" -> {result.output}")
            if result.skipped_names:
                text += "\n跳过：" + "、".join(result.skipped_names[:10])
            if result.rescued == 0:
                raise ValueError(text + "（一个都没救出，已写出合法空 zip）")
            return text
        run_async(work, "ZIP 修复完成")

    def do_info() -> None:
        archive = filedialog.askopenfilename(title="选择压缩包",
                                             filetypes=ARCHIVE_TYPES)
        if not archive:
            return
        try:
            entries = inspect_archive(Path(archive))
            problems = safety_report(Path(archive), entries=entries)
            total = sum(e.size for e in entries)
            lines = [f"共 {len(entries)} 个条目，解压后 {total} 字节", ""]
            lines += [f"{e.name}  ({e.size} 字节)" for e in entries[:50]]
            if len(entries) > 50:
                lines.append(f"…还有 {len(entries) - 50} 个")
            lines.append("\n安全检查：" + ("；".join(problems)
                                           if problems else "没发现问题 ✅"))
            messagebox.showinfo("包内内容", "\n".join(lines))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))

    def do_browse() -> None:
        archive = filedialog.askopenfilename(title="选择压缩包浏览",
                                             filetypes=ARCHIVE_TYPES)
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
        window.geometry("540x460")
        listbox = tk.Listbox(window, width=72, height=16, font=FONT_BODY)
        listbox.pack(padx=PAD, pady=PAD, fill="both", expand=True)
        for entry in entries:
            listbox.insert("end", f"{entry.name}  ({entry.size} 字节)")
        preview_text = tk.Text(window, height=8, wrap="word", font=FONT_BODY)
        preview_text.pack(padx=PAD, pady=(0, 6), fill="x")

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
        tk.Button(window, text="预览选中文件", font=FONT_BODY,
                  command=show_preview).pack(pady=(0, PAD))
        apply_theme()

    def do_archive_images() -> None:
        archive = filedialog.askopenfilename(
            title="选择压缩包（不解压看包内图片）", filetypes=ARCHIVE_TYPES)
        if not archive:
            return
        archive_path = Path(archive)
        try:
            images = list_archive_images(archive_path, password=gui_password())
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))
            return
        window = tk.Toplevel(root)
        window.title(f"包内图片：{archive_path.name}（共 {len(images)} 张）")
        window.geometry("560x560")
        if not images:
            tk.Label(window, text="这个包里没有图片", font=FONT_BODY).pack(
                padx=PAD, pady=20)
            apply_theme()
            return
        listbox = tk.Listbox(window, width=72, height=10, font=FONT_BODY)
        listbox.pack(padx=PAD, pady=PAD, fill="x")
        for image in images:
            listbox.insert("end", image.describe())
        image_label = tk.Label(window, text="双击或点「预览选中图片」看图",
                               font=FONT_BODY)
        image_label.pack(padx=PAD, pady=6, expand=True)
        photo_ref = {"photo": None}

        def show_image(_event=None) -> None:
            selection = listbox.curselection()
            if not selection:
                return
            image = images[selection[0]]
            try:
                data = read_archive_entry(archive_path, image.name,
                                          password=gui_password())
            except Exception as exc:  # noqa: BLE001
                image_label.config(text=f"读不了这张图：{exc}", image="")
                return
            try:  # 有 Pillow：jpg/webp/bmp 都能缩略预览
                from PIL import Image, ImageTk
                with Image.open(io.BytesIO(data)) as img:
                    img.thumbnail((480, 320))
                    photo = ImageTk.PhotoImage(img.copy())
            except ImportError:
                try:  # 没 Pillow：tkinter 原生只认 PNG/GIF
                    photo = tk.PhotoImage(data=data)
                    scale = max(1, max(photo.width() // 480,
                                       photo.height() // 320))
                    if scale > 1:
                        photo = photo.subsample(scale, scale)
                except Exception:  # noqa: BLE001
                    image_label.config(
                        text=f"{image.describe()}\n装 Pillow 后可预览此格式："
                             "pip install Pillow", image="")
                    return
            except Exception as exc:  # noqa: BLE001
                image_label.config(text=f"预览不了：{exc}", image="")
                return
            photo_ref["photo"] = photo  # 保持引用，否则图片会被回收
            image_label.config(image=photo, text="")

        def extract_selected() -> None:
            selection = listbox.curselection()
            if not selection:
                messagebox.showinfo("提示", "先在列表里选一张图片")
                return
            image = images[selection[0]]
            output = filedialog.asksaveasfilename(
                title="提取图片到", initialfile=Path(image.name).name)
            if not output:
                return
            try:
                result = extract_archive_image(
                    archive_path, image.name, Path(output),
                    password=gui_password())
                messagebox.showinfo("完成", f"已提取到：{result}")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("失败", str(exc))

        def extract_all() -> None:
            output_dir = filedialog.askdirectory(title="选择图片提取目录")
            if not output_dir:
                return

            def work():
                results = extract_archive_images(
                    archive_path, Path(output_dir), password=gui_password())
                failed = [r for r in results if not r.ok]
                return (f"成功 {len(results) - len(failed)} 张，"
                        f"失败 {len(failed)} 张 -> {output_dir}")
            run_async(work, "包内图片提取完成")

        listbox.bind("<Double-Button-1>", show_image)
        row = tk.Frame(window)
        row.pack(pady=(0, PAD))
        for text, command in (("预览选中图片", show_image),
                              ("提取选中图片", extract_selected),
                              ("提取全部图片", extract_all)):
            tk.Button(row, text=text, font=FONT_BODY,
                      command=command).pack(side="left", padx=5)
        apply_theme()

    def do_image_convert() -> None:
        files = filedialog.askopenfilenames(
            title="选择要转换/压缩的图片（可多选）", filetypes=IMAGE_TYPES)
        if not files:
            return
        output_dir = filedialog.askdirectory(title="选择输出目录（不覆盖原图）")
        if not output_dir:
            return
        dialog = tk.Toplevel(root)
        dialog.title("批量图片转换/压缩")
        dialog.geometry("380x300")
        tk.Label(dialog, text=f"已选 {len(files)} 张图片 -> {output_dir}",
                 font=FONT_BODY, wraplength=350).pack(padx=PAD, pady=PAD)
        fmt_var = tk.StringVar(value="webp")
        quality_var = tk.StringVar(value="85")
        max_width_var = tk.StringVar(value="")
        for label, widget in (
                ("输出格式", ttk.Combobox(
                    dialog, textvariable=fmt_var, state="readonly", width=12,
                    values=["webp", "jpg", "png", "bmp", "gif", "tiff"])),
                ("质量 1-100（jpg/webp）", tk.Entry(
                    dialog, textvariable=quality_var, width=12)),
                ("最大宽度像素（留空不限）", tk.Entry(
                    dialog, textvariable=max_width_var, width=12))):
            row = tk.Frame(dialog)
            row.pack(fill="x", padx=PAD, pady=4)
            tk.Label(row, text=label, font=FONT_BODY, width=24,
                     anchor="w").pack(side="left")
            widget.pack(side="left")

        def start() -> None:
            try:
                quality = int(quality_var.get())
                max_width = (int(max_width_var.get())
                             if max_width_var.get().strip() else None)
            except ValueError:
                messagebox.showerror("失败", "质量和最大宽度要填整数")
                return
            dialog.destroy()

            def work():
                results = batch_convert_images(
                    [Path(f) for f in files], Path(output_dir),
                    fmt=fmt_var.get(), quality=quality, max_width=max_width,
                    progress=gui_progress, cancel_event=cancel_event)
                failed = [r for r in results if not r.ok]
                summary = (f"成功 {len(results) - len(failed)} 张，"
                           f"失败 {len(failed)} 张 -> {output_dir}")
                if failed:
                    summary += "\n失败：" + "；".join(
                        f"{r.source.name}（{r.error}）" for r in failed[:5])
                return summary
            run_async(work, "批量图片转换完成")

        tk.Button(dialog, text="开始转换", font=FONT_GROUP,
                  command=start).pack(pady=PAD)
        apply_theme()

    # ---------------- 主题 ----------------
    def apply_theme() -> None:
        theme = THEMES["dark" if theme_state["dark"] else "light"]

        def paint(widget) -> None:
            # bg/fg 分开设置：Tk/Frame 没有 fg 选项，一起设会整句失败、
            # 背景刷不上（离屏截图发现的白斑问题）
            # 注意 Tk 类名大小写不规整（LabelFrame 的类名是 Labelframe），
            # 统一小写比较，否则分组框底色刷不上（离屏截图发现）
            name = widget.winfo_class().lower()
            if widget is status_label:
                options = {"bg": theme["status_bg"], "fg": theme["status_fg"]}
            elif name in ("labelframe", "frame", "toplevel", "tk", "label"):
                options = {"bg": theme["bg"], "fg": theme["fg"]}
            elif name == "button":
                options = {"bg": theme["surface"], "fg": theme["fg"],
                           "activebackground": theme["status_bg"],
                           "activeforeground": theme["fg"],
                           "relief": "groove", "borderwidth": 1}
            elif name in ("entry", "listbox", "text"):
                options = {"bg": theme["entry_bg"], "fg": theme["fg"],
                           "insertbackground": theme["fg"],
                           "selectbackground": theme["accent"],
                           "selectforeground": theme["accent_fg"]}
            else:
                options = {}
            for key, value in options.items():
                try:
                    widget.configure(**{key: value})
                except Exception:  # noqa: BLE001 - 不支持的属性跳过
                    pass
            for child in widget.winfo_children():
                paint(child)

        paint(root)
        hint_label.configure(fg=theme["muted"])
        password_hint.configure(fg=theme["muted"])
        style = ttk.Style(root)
        style.configure("TProgressbar", background=theme["accent"],
                        troughcolor=theme["surface"])
        style.configure("TCombobox", fieldbackground=theme["entry_bg"],
                        background=theme["surface"], foreground=theme["fg"])

    def toggle_theme() -> None:
        theme_state["dark"] = not theme_state["dark"]
        apply_theme()
        status_label.config(
            text="已切换到" + ("深色模式 🌙" if theme_state["dark"]
                               else "浅色模式 ☀️"))

    # ---------------- 分组按钮区（两列等宽） ----------------
    commands = {
        "压缩文件": do_compress,
        "智能解压": do_smart,
        "解压文件": do_extract,
        "批量解压": do_batch_extract,
        "查看包内内容": do_info,
        "包内文件浏览": do_browse,
        "包内图片预览": do_archive_images,
        "ZIP 修复抢救": do_repair,
        "批量图片转换/压缩": do_image_convert,
        "深色/浅色模式": toggle_theme,
        "取消当前任务": cancel_event.set,
    }
    for group_name, labels in BUTTON_GROUPS:
        frame = tk.LabelFrame(root, text=group_name, font=FONT_GROUP,
                              padx=PAD, pady=6)
        frame.pack(fill="x", padx=PAD, pady=(8, 0))
        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)
        for index, label in enumerate(labels):
            button = tk.Button(frame, text=label, font=FONT_BODY,
                               command=commands[label])
            # 单按钮的分组（如图片工具）横跨两列，不留半边空位
            span = 2 if len(labels) == 1 else 1
            button.grid(row=index // 2, column=index % 2, columnspan=span,
                        sticky="ew", padx=4, pady=4)
            if label not in ("深色/浅色模式", "取消当前任务"):
                action_buttons.append(button)

    footer = tk.Label(root, text="永远无广告、无捆绑、无弹窗 🐶",
                      font=FONT_BODY)
    footer.pack(pady=12)

    if has_dnd:
        def on_drop(event) -> None:  # noqa: ANN001 - tkinter 事件
            paths = [Path(x) for x in root.tk.splitlist(event.data)]
            archive_suffixes = {".zip", ".7z", ".tar", ".tgz", ".gz", ".bz2",
                                ".xz", ".zst", ".br", ".rar", ".iso"}
            archives = [x for x in paths
                        if x.suffix.lower() in archive_suffixes]
            try:
                if archives and len(archives) == len(paths) and len(paths) > 1:
                    out = filedialog.askdirectory(
                        title="选择输出目录（每个包进各自子目录）")
                    if out:
                        run_async(
                            lambda: batch_extract(
                                archives, Path(out), password=gui_password(),
                                progress=gui_progress,
                                cancel_event=cancel_event)
                            and f"{len(archives)} 个包 -> {out}",
                            "批量解压完成")
                elif archives and len(paths) == 1:
                    out = filedialog.askdirectory(title="选择解压目录")
                    if out:
                        run_async(
                            lambda: smart_extract(
                                archives[0], Path(out),
                                password=gui_password(),
                                progress=gui_progress,
                                cancel_event=cancel_event),
                            "已智能解压到")
                else:
                    output = filedialog.asksaveasfilename(
                        title="保存压缩包", defaultextension=".zip",
                        filetypes=[("ZIP", "*.zip"), ("7Z", "*.7z"),
                                   ("TAR.GZ", "*.tar.gz")])
                    if output:
                        run_async(
                            lambda: compress(
                                Path(output), paths, password=gui_password(),
                                progress=gui_progress,
                                cancel_event=cancel_event),
                            "已压缩到")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("失败", str(exc))

        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", on_drop)

    apply_theme()
    root.mainloop()
    return 0
