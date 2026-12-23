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

from .core import (VERSION, compare_archives, batch_convert_images, batch_extract, compress,
                   compress_separate, create_checksum_manifest, extract,
                   extract_archive_image, extract_archive_images,
                   find_duplicates, format_size, inspect_archive,
                   list_archive_images, preview_entry, read_archive_entry,
                   repair_zip, safety_report, search_archive, smart_extract,
                   verify_checksum_manifest)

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
    ("压缩与解压", ["压缩文件", "智能解压", "解压文件", "批量解压",
                    "文件管理器（双栏）", "粘贴剪贴板压缩", "分别压缩"]),
    ("查看与修复", ["查看包内内容", "包内文件浏览", "包内图片预览",
                    "ZIP 修复抢救", "压缩包注释/笔记", "包内搜索",
                    "查找重复文件", "校验清单", "对比压缩包"]),
    ("图片工具", ["批量图片转换/压缩"]),
    ("密码工具", ["生成强密码", "压缩密码箱"]),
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
    root.geometry("560x960")
    root.minsize(500, 900)
    theme_state = {"dark": False}
    current_archive = {"path": None}
    cancel_event = threading.Event()
    action_buttons: list = []

    # ---------------- 基础控件：标题 / 状态栏 / 进度 / 密码 ----------------
    tk.Label(root, text="小狗压缩工具 🐶", font=FONT_TITLE).pack(pady=(8, 2))
    hint = ("拖文件进来压缩 · 拖一个压缩包智能解压 · 拖多个压缩包批量解压"
            if has_dnd else "提示：安装 tkinterdnd2 后支持拖拽")
    hint_label = tk.Label(root, text=hint, font=FONT_BODY)
    hint_label.pack(pady=(0, 5))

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

    clean_junk_var = tk.BooleanVar(value=False)
    junk_row = tk.Frame(root)
    junk_row.pack(fill="x", padx=PAD, pady=(0, 4))
    tk.Checkbutton(
        junk_row, text="压缩时排除系统垃圾（.DS_Store/__MACOSX/Thumbs.db，学 Keka）",
        variable=clean_junk_var, font=FONT_BODY).pack(side="left")

    def gui_password():
        return password_entry.get() or None

    def gui_clean_junk() -> bool:
        return bool(clean_junk_var.get())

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
                             cancel_event=cancel_event,
                             clean_junk=gui_clean_junk()),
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
        window.geometry("540x500")
        filter_row = tk.Frame(window)
        filter_row.pack(fill="x", padx=PAD, pady=(PAD, 4))
        tk.Label(filter_row, text="即时过滤", font=FONT_BODY).pack(side="left")
        browse_filter_var = tk.StringVar()
        browse_filter_entry = tk.Entry(
            filter_row, textvariable=browse_filter_var, font=FONT_BODY)
        browse_filter_entry.pack(side="left", fill="x", expand=True, padx=6)
        listbox = tk.Listbox(window, width=72, height=16, font=FONT_BODY)
        listbox.pack(padx=PAD, pady=4, fill="both", expand=True)
        visible = {"entries": list(entries)}

        def refresh_browse(_event=None) -> None:
            keyword = browse_filter_var.get().strip().lower()
            visible["entries"] = [
                e for e in entries if keyword in e.name.lower()]
            listbox.delete(0, "end")
            for entry in visible["entries"]:
                listbox.insert("end", f"{entry.name}  ({entry.size} 字节)")

        browse_filter_entry.bind("<KeyRelease>", refresh_browse)
        refresh_browse()
        preview_text = tk.Text(window, height=8, wrap="word", font=FONT_BODY)
        preview_text.pack(padx=PAD, pady=(0, 6), fill="x")

        def show_preview(_event=None) -> None:
            selection = listbox.curselection()
            if not selection:
                return
            entry = visible["entries"][selection[0]]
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

        def step_image(delta: int) -> None:
            # 包内连续看图（学好压）：上一张/下一张翻页，不用逐个点
            selection = listbox.curselection()
            index = (selection[0] + delta) if selection else 0
            index = max(0, min(len(images) - 1, index))
            listbox.selection_clear(0, "end")
            listbox.selection_set(index)
            listbox.see(index)
            show_image()

        listbox.bind("<Double-Button-1>", show_image)
        window.bind("<Left>", lambda _e: step_image(-1))
        window.bind("<Right>", lambda _e: step_image(1))
        row = tk.Frame(window)
        row.pack(pady=(0, PAD))
        for text, command in (("⬅ 上一张", lambda: step_image(-1)),
                              ("预览选中图片", show_image),
                              ("下一张 ➡", lambda: step_image(1)),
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

    def do_separate() -> None:
        """分别压缩（学 PeaZip）：每个文件各压一个包。"""
        files = filedialog.askopenfilenames(
            title="选择要分别压缩的文件（每个文件一个包，可多选）")
        if not files:
            return
        output_dir = filedialog.askdirectory(
            title="选择输出目录（每个文件生成一个 .zip）")
        if not output_dir:
            return

        def work():
            results = compress_separate(
                Path(output_dir), [Path(f) for f in files],
                password=gui_password(), clean_junk=gui_clean_junk(),
                progress=gui_progress, cancel_event=cancel_event)
            failed = [r for r in results if not r.ok]
            summary = (f"成功 {len(results) - len(failed)} 个，"
                       f"失败 {len(failed)} 个 -> {output_dir}")
            if failed:
                summary += "\n失败：" + "；".join(
                    f"{r.source.name}（{r.error}）" for r in failed[:5])
            return summary
        run_async(work, "分别压缩完成")

    def do_search_archive() -> None:
        """包内搜索（学 PeaZip/好压包内文件查找）：文件名+可选内容。"""
        archive = filedialog.askopenfilename(title="选择要搜索的压缩包",
                                             filetypes=ARCHIVE_TYPES)
        if not archive:
            return
        archive_path = Path(archive)
        window = tk.Toplevel(root)
        window.title(f"包内搜索：{archive_path.name}")
        window.geometry("560x520")
        row = tk.Frame(window)
        row.pack(fill="x", padx=PAD, pady=PAD)
        tk.Label(row, text="关键词", font=FONT_BODY).pack(side="left")
        query_var = tk.StringVar()
        query_entry = tk.Entry(row, textvariable=query_var, font=FONT_BODY)
        query_entry.pack(side="left", fill="x", expand=True, padx=6)
        content_var = tk.BooleanVar(value=True)
        tk.Checkbutton(row, text="连内容一起搜", variable=content_var,
                       font=FONT_BODY).pack(side="left")
        listbox = tk.Listbox(window, width=76, height=18, font=FONT_BODY)
        listbox.pack(padx=PAD, fill="both", expand=True)
        search_status = tk.Label(window, text="输入关键词后点「搜索」"
                                 "（大文件/二进制内容自动跳过）",
                                 font=FONT_BODY, anchor="w")
        search_status.pack(fill="x", padx=PAD, pady=6)

        def run_search(_event=None) -> None:
            query = query_var.get().strip()
            if not query:
                search_status.config(text="❌ 先输入关键词")
                return
            try:
                result = search_archive(
                    archive_path, query, content=bool(content_var.get()),
                    password=gui_password())
            except Exception as exc:  # noqa: BLE001
                search_status.config(text=f"❌ {exc}")
                return
            listbox.delete(0, "end")
            for hit in result.hits:
                listbox.insert("end", hit.describe().replace("\n", " "))
            search_status.config(
                text=f"找到 {len(result.hits)} 个命中"
                     f"（搜了 {result.scanned} 个条目内容，"
                     f"跳过超大 {result.skipped_large}、"
                     f"二进制 {result.skipped_binary}、"
                     f"读不了 {result.unreadable}）")

        query_entry.bind("<Return>", run_search)
        tk.Button(window, text="搜索", font=FONT_GROUP,
                  command=run_search).pack(pady=(0, PAD))
        query_entry.focus_set()
        apply_theme()

    def do_duplicates() -> None:
        """查找重复文件（学 PeaZip）：只报告，绝不自动删除。"""
        directory = filedialog.askdirectory(
            title="选择要查找重复文件的文件夹（递归查找）")
        if not directory:
            return

        def work():
            groups = find_duplicates(
                [Path(directory)], progress=gui_progress,
                cancel_event=cancel_event)
            if not groups:
                return f"{directory} 里没发现重复文件 ✅"
            wasted = sum(g.wasted_bytes for g in groups)
            lines = [f"共 {len(groups)} 组重复，只留一份可省 "
                     f"{format_size(wasted)}（只报告，不自动删除）"]
            for group in groups[:8]:
                lines.append(group.describe())
            if len(groups) > 8:
                lines.append(f"…还有 {len(groups) - 8} 组，"
                             "命令行 duplicates 看全部")
            return "\n".join(lines)
        run_async(work, "重复文件查找完成")

    def do_checksum() -> None:
        """校验清单（学 NanaZip/PeaZip 哈希）：生成或验证 sha256 清单。"""
        window = tk.Toplevel(root)
        window.title("校验清单（SHA-256）")
        window.geometry("480x300")
        tk.Label(window, text="生成清单：选文件后保存 .sha256 清单，"
                 "以后能验证文件有没有被改（sha256sum -c 也能验）。\n"
                 "验证清单：选已有清单，逐个重算哈希比对。",
                 font=FONT_BODY, wraplength=440).pack(padx=PAD, pady=PAD)
        ck_status = tk.Label(window, text="选一个操作开始", font=FONT_BODY,
                             wraplength=440)
        ck_status.pack(padx=PAD, pady=6)

        def create_it() -> None:
            files = filedialog.askopenfilenames(title="选择要生成清单的文件")
            if not files:
                return
            output = filedialog.asksaveasfilename(
                title="保存校验清单", defaultextension=".sha256",
                filetypes=[("SHA-256 清单", "*.sha256"),
                           ("所有文件", "*.*")])
            if not output:
                return
            try:
                entries = create_checksum_manifest(
                    Path(output), [Path(f) for f in files])
                ck_status.config(
                    text=f"✅ 清单已生成：{output}（{len(entries)} 个文件）")
                set_status(f"✅ 校验清单已生成：{Path(output).name}")
            except Exception as exc:  # noqa: BLE001
                ck_status.config(text=f"❌ {exc}")

        def verify_it() -> None:
            manifest = filedialog.askopenfilename(
                title="选择校验清单",
                filetypes=[("校验清单", "*.sha256 *.sha512 *.md5 *.sha1"),
                           ("所有文件", "*.*")])
            if not manifest:
                return
            try:
                results = verify_checksum_manifest(Path(manifest))
            except Exception as exc:  # noqa: BLE001
                ck_status.config(text=f"❌ {exc}")
                return
            failed = [r for r in results if r.status != "ok"]
            text = (f"校验完成：通过 {len(results) - len(failed)} 个，"
                    f"失败 {len(failed)} 个")
            if failed:
                text += "\n" + "\n".join(r.describe() for r in failed[:8])
            ck_status.config(text=text)
            set_status("✅ " + text.splitlines()[0] if not failed
                       else "❌ " + text.splitlines()[0])

        row = tk.Frame(window)
        row.pack(pady=PAD)
        tk.Button(row, text="生成清单", font=FONT_GROUP,
                  command=create_it).pack(side="left", padx=5)
        tk.Button(row, text="验证清单", font=FONT_GROUP,
                  command=verify_it).pack(side="left", padx=5)
        apply_theme()

    def do_compare() -> None:
        left=filedialog.askopenfilename(title="选左压缩包")
        if not left: return
        right=filedialog.askopenfilename(title="选右压缩包")
        if not right: return
        def work():
            r=compare_archives(Path(left),Path(right),hash_content=True)
            lines=[f"只在左包: {n}" for n in r.only_left]+[f"只在右包: {n}" for n in r.only_right]+[f"已变化: {n}" for n,_,_ in r.changed]
            return "\n".join(lines[:30]) or "两个包内容相同 ✅"
        run_async(work,"对比完成")
    def do_file_manager() -> None:
        """双栏文件管理器（学 7-Zip/PeaZip）：左栏本地文件、右栏包内条目。

        左栏多选压缩、双击进文件夹/打开压缩包到右栏；右栏多选条目
        提取。带即时过滤框（学 PeaZip instant filter）。
        """
        from .core import browse_directory, extract_selected, is_archive_path
        window = tk.Toplevel(root)
        window.title("文件管理器（双栏）：左本地文件 · 右包内条目")
        window.geometry("980x560")
        state = {"dir": Path.home(), "entries": [], "archive": None,
                 "archive_entries": []}
        top = tk.Frame(window)
        top.pack(fill="x", padx=PAD, pady=(PAD, 4))
        tk.Label(top, text="当前目录", font=FONT_BODY).pack(side="left")
        path_var = tk.StringVar(value=str(state["dir"]))
        path_entry = tk.Entry(top, textvariable=path_var, font=FONT_BODY)
        path_entry.pack(side="left", fill="x", expand=True, padx=6)
        tk.Label(top, text="过滤", font=FONT_BODY).pack(side="left")
        filter_var = tk.StringVar()
        filter_entry = tk.Entry(top, textvariable=filter_var, width=16,
                                font=FONT_BODY)
        filter_entry.pack(side="left", padx=(4, 0))
        pane_titles = tk.Frame(window)
        pane_titles.pack(fill="x", padx=PAD)
        tk.Label(pane_titles, text="左栏：本地文件（多选压缩）",
                 font=FONT_GROUP).pack(side="left")
        tk.Label(pane_titles, text="右栏：包内条目（双击压缩包打开，多选提取）",
                 font=FONT_GROUP).pack(side="right")
        panes = tk.Frame(window)
        panes.pack(fill="both", expand=True, padx=PAD, pady=4)
        left_box = tk.Listbox(panes, selectmode="extended", font=FONT_BODY,
                              width=52)
        left_box.pack(side="left", fill="both", expand=True)
        right_box = tk.Listbox(panes, selectmode="extended", font=FONT_BODY,
                               width=52)
        right_box.pack(side="right", fill="both", expand=True, padx=(8, 0))
        fm_status = tk.Label(window, text="双击文件夹进入、双击压缩包看包内；"
                             "可多选后压缩/提取", font=FONT_STATUS, anchor="w",
                             padx=PAD, pady=6)
        fm_status.pack(fill="x", padx=PAD, pady=(2, 4))

        def refresh_left() -> None:
            try:
                state["entries"] = browse_directory(
                    state["dir"], filter_text=filter_var.get().strip())
            except Exception as exc:  # noqa: BLE001
                fm_status.config(text=f"❌ {exc}")
                return
            path_var.set(str(state["dir"]))
            left_box.delete(0, "end")
            for entry in state["entries"]:
                left_box.insert("end", entry.describe())
            fm_status.config(
                text=f"📁 {state['dir']}（{len(state['entries'])} 项，"
                     "选中后可压缩；双击压缩包在右栏看包内）")

        def load_archive(archive: Path) -> None:
            try:
                state["archive_entries"] = inspect_archive(archive)
            except Exception as exc:  # noqa: BLE001
                fm_status.config(text=f"❌ 打开压缩包失败：{exc}")
                return
            state["archive"] = archive
            right_box.delete(0, "end")
            for entry in state["archive_entries"]:
                icon = "📁" if entry.is_dir else "📄"
                right_box.insert(
                    "end", f"{icon} {entry.name}  ({entry.size} 字节)")
            fm_status.config(
                text=f"🗜️ {archive.name}：包内 {len(state['archive_entries'])} "
                     "个条目，选中后点「提取选中条目」")

        def selected_local() -> list:
            return [state["entries"][i] for i in left_box.curselection()]

        def on_left_double(_event=None) -> None:
            selection = left_box.curselection()
            if not selection:
                return
            entry = state["entries"][selection[0]]
            if entry.is_dir:
                state["dir"] = entry.path
                filter_var.set("")
                refresh_left()
            elif is_archive_path(entry.path):
                load_archive(entry.path)
            else:
                fm_status.config(text=f"📄 {entry.name}（选中后点「压缩选中」）")

        def go_up() -> None:
            if state["dir"].parent != state["dir"]:
                state["dir"] = state["dir"].parent
                filter_var.set("")
                refresh_left()

        def go_path(_event=None) -> None:
            target = Path(path_var.get().strip()).expanduser()
            if target.is_dir():
                state["dir"] = target
                refresh_left()
            elif target.is_file() and is_archive_path(target):
                load_archive(target)
            else:
                fm_status.config(text=f"❌ 路径不存在或不是目录：{target}")

        def compress_selected() -> None:
            chosen = selected_local()
            if not chosen:
                messagebox.showinfo("提示", "先在左栏选中要压缩的文件/文件夹")
                return
            output = filedialog.asksaveasfilename(
                title="保存压缩包", defaultextension=".zip",
                initialdir=str(state["dir"]),
                filetypes=[("ZIP", "*.zip"), ("7Z", "*.7z"),
                           ("TAR.GZ", "*.tar.gz")])
            if not output:
                return
            paths = [entry.path for entry in chosen]
            run_async(
                lambda: compress(Path(output), paths,
                                 password=gui_password(),
                                 progress=gui_progress,
                                 cancel_event=cancel_event,
                                 clean_junk=gui_clean_junk()),
                "已压缩选中到")

        def extract_chosen_entries() -> None:
            if state["archive"] is None:
                messagebox.showinfo("提示", "先双击一个压缩包，在右栏打开它")
                return
            selection = right_box.curselection()
            if not selection:
                messagebox.showinfo("提示", "先在右栏选中要提取的条目")
                return
            output_dir = filedialog.askdirectory(title="选择提取目录")
            if not output_dir:
                return
            names = [state["archive_entries"][i].name for i in selection]
            archive = state["archive"]

            def work():
                written = extract_selected(
                    archive, names, Path(output_dir),
                    password=gui_password(), progress=gui_progress,
                    cancel_event=cancel_event)
                return f"{len(written)} 个文件 -> {output_dir}"
            run_async(work, "选中条目提取完成")

        def extract_whole() -> None:
            if state["archive"] is None:
                messagebox.showinfo("提示", "先双击一个压缩包，在右栏打开它")
                return
            output_dir = filedialog.askdirectory(title="选择解压目录")
            if not output_dir:
                return
            archive = state["archive"]
            run_async(
                lambda: smart_extract(archive, Path(output_dir),
                                      password=gui_password(),
                                      progress=gui_progress,
                                      cancel_event=cancel_event),
                "已智能解压到")

        left_box.bind("<Double-Button-1>", on_left_double)
        path_entry.bind("<Return>", go_path)
        filter_entry.bind("<KeyRelease>", lambda _e: refresh_left())
        row = tk.Frame(window)
        row.pack(pady=(0, PAD))
        for text, command in (("⬆ 上级目录", go_up),
                              ("刷新", refresh_left),
                              ("压缩选中", compress_selected),
                              ("提取选中条目", extract_chosen_entries),
                              ("智能解压整个包", extract_whole)):
            tk.Button(row, text=text, font=FONT_BODY,
                      command=command).pack(side="left", padx=4)
        refresh_left()
        apply_theme()

    def do_clipboard_compress() -> None:
        """粘贴剪贴板文件列表压缩（学 WinRAR Ctrl+V 粘贴文件）。"""
        from .core import (compress_clipboard_files,
                           parse_clipboard_file_list,
                           read_clipboard_file_paths)
        paths: list = []
        try:  # 先读 tkinter 剪贴板文本（路径/uri-list 形态）
            paths = parse_clipboard_file_list(root.clipboard_get())
        except Exception:  # noqa: BLE001 - 剪贴板为空/非文本
            paths = []
        if not any(p.exists() for p in paths):
            try:  # 再试系统剪贴板（Windows CF_HDROP、Linux uri-list）
                system_paths = read_clipboard_file_paths()
                if any(p.exists() for p in system_paths):
                    paths = system_paths
            except Exception:  # noqa: BLE001
                pass
        used = [p for p in paths if p.exists()]
        missing = [p for p in paths if not p.exists()]
        if not used:
            messagebox.showinfo(
                "提示", "剪贴板里没有可压缩的文件。\n"
                "请先在文件管理器里选中文件按 Ctrl+C 复制，再点这里"
                "（或在主窗口按 Ctrl+V）。")
            return
        listing = "\n".join(str(p) for p in used[:10])
        if len(used) > 10:
            listing += f"\n…还有 {len(used) - 10} 个"
        if missing:
            listing += f"\n（另有 {len(missing)} 个路径不存在，将跳过）"
        if not messagebox.askyesno(
                "粘贴剪贴板压缩",
                f"剪贴板里有 {len(used)} 个文件/文件夹：\n{listing}\n\n"
                "把它们压缩吗？"):
            return
        output = filedialog.asksaveasfilename(
            title="保存压缩包", defaultextension=".zip",
            filetypes=[("ZIP", "*.zip"), ("7Z", "*.7z"),
                       ("TAR.GZ", "*.tar.gz")])
        if not output:
            return

        def work():
            result = compress_clipboard_files(
                Path(output), paths=paths, password=gui_password(),
                progress=gui_progress, cancel_event=cancel_event,
                clean_junk=gui_clean_junk())
            return f"{len(result.used)} 个文件 -> {result.output}"
        run_async(work, "剪贴板粘贴压缩完成")

    def do_comment() -> None:
        """压缩包注释/笔记编辑（学 Bandizip/PeaZip/WinRAR）。"""
        from .core import get_archive_comment, set_archive_comment
        archive = filedialog.askopenfilename(
            title="选择 ZIP 压缩包（注释/笔记）",
            filetypes=[("ZIP", "*.zip"), ("所有文件", "*.*")])
        if not archive:
            return
        archive_path = Path(archive)
        try:
            current = get_archive_comment(archive_path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("失败", str(exc))
            return
        window = tk.Toplevel(root)
        window.title(f"压缩包注释/笔记：{archive_path.name}")
        window.geometry("520x380")
        tk.Label(window, text="注释会存在 ZIP 包里，别人用 Bandizip/WinRAR/"
                 "本工具打开都能看到（上限 65535 字节）",
                 font=FONT_BODY, wraplength=480).pack(padx=PAD, pady=PAD)
        text_box = tk.Text(window, height=10, wrap="word", font=FONT_BODY)
        text_box.pack(padx=PAD, fill="both", expand=True)
        text_box.insert("end", current)
        count_label = tk.Label(window, text="", font=FONT_BODY)
        count_label.pack(padx=PAD, pady=4)

        def update_count(_event=None) -> None:
            size = len(text_box.get("1.0", "end-1c").encode("utf-8"))
            count_label.config(text=f"当前 {size} / 65535 字节")

        text_box.bind("<KeyRelease>", update_count)
        update_count()

        def save() -> None:
            try:
                set_archive_comment(
                    archive_path, text_box.get("1.0", "end-1c"))
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("失败", str(exc))
                return
            set_status(f"✅ 已保存压缩包注释：{archive_path.name}")
            window.destroy()

        def clear() -> None:
            text_box.delete("1.0", "end")
            update_count()

        row = tk.Frame(window)
        row.pack(pady=(0, PAD))
        tk.Button(row, text="保存注释", font=FONT_GROUP,
                  command=save).pack(side="left", padx=5)
        tk.Button(row, text="清空（保存后生效）", font=FONT_BODY,
                  command=clear).pack(side="left", padx=5)
        apply_theme()

    def do_password_gen() -> None:
        """生成强密码，可复制或直接填入上方密码框。"""
        from .core import generate_password, password_strength
        generated = generate_password(20)
        window = tk.Toplevel(root)
        window.title("生成强密码")
        window.geometry("440x220")
        tk.Label(window, text=f"已生成 20 位强密码（强度："
                 f"{password_strength(generated)}）",
                 font=FONT_BODY).pack(padx=PAD, pady=PAD)
        entry = tk.Entry(window, font=FONT_BODY, justify="center")
        entry.insert(0, generated)
        entry.pack(padx=PAD, fill="x")

        def copy_it() -> None:
            root.clipboard_clear()
            root.clipboard_append(generated)
            set_status("✅ 强密码已复制到剪贴板")

        def fill_it() -> None:
            password_entry.delete(0, "end")
            password_entry.insert(0, generated)
            set_status("✅ 强密码已填入密码框，压缩/解压时会用它")
            window.destroy()

        row = tk.Frame(window)
        row.pack(pady=PAD)
        tk.Button(row, text="复制", font=FONT_BODY,
                  command=copy_it).pack(side="left", padx=5)
        tk.Button(row, text="填入密码框", font=FONT_GROUP,
                  command=fill_it).pack(side="left", padx=5)
        apply_theme()

    def do_vault() -> None:
        """压缩密码箱（学 Bandizip Pro/PeaZip 密码管理器，只管压缩密码）。

        主密码解锁后：把上方密码框的密码按名称存入、或取出填回密码框。
        密码箱文件加密存放在用户目录，主密码不落盘、丢了无法找回。
        """
        from .core import (VAULT_DEFAULT_PATH, vault_add, vault_get,
                           vault_list, vault_remove)
        window = tk.Toplevel(root)
        window.title("压缩密码箱")
        window.geometry("480x460")
        tk.Label(window, text=f"密码箱文件：{VAULT_DEFAULT_PATH}\n"
                 "用主密码加密保存压缩包密码；主密码丢了无法找回，请记牢",
                 font=FONT_BODY, wraplength=440).pack(padx=PAD, pady=PAD)
        master_row = tk.Frame(window)
        master_row.pack(fill="x", padx=PAD, pady=4)
        tk.Label(master_row, text="主密码", font=FONT_BODY,
                 width=10, anchor="w").pack(side="left")
        master_entry = tk.Entry(master_row, show="*", font=FONT_BODY)
        master_entry.pack(side="left", fill="x", expand=True)
        name_row = tk.Frame(window)
        name_row.pack(fill="x", padx=PAD, pady=4)
        tk.Label(name_row, text="名称", font=FONT_BODY,
                 width=10, anchor="w").pack(side="left")
        name_entry = tk.Entry(name_row, font=FONT_BODY)
        name_entry.pack(side="left", fill="x", expand=True)
        listbox = tk.Listbox(window, height=8, font=FONT_BODY)
        listbox.pack(padx=PAD, pady=6, fill="both", expand=True)
        vault_status = tk.Label(window, text="输入主密码后点「列出名称」"
                                "（第一次用：填名称+上方密码框，点「存入」新建）",
                                font=FONT_BODY, wraplength=440)
        vault_status.pack(padx=PAD, pady=4)

        def master() -> str:
            return master_entry.get()

        def refresh_names(names) -> None:
            listbox.delete(0, "end")
            for name in names:
                listbox.insert("end", name)
            vault_status.config(text=f"密码箱里共 {len(names)} 条")

        def list_names() -> None:
            try:
                refresh_names(vault_list(VAULT_DEFAULT_PATH, master()))
            except Exception as exc:  # noqa: BLE001
                vault_status.config(text=f"❌ {exc}")

        def save_current() -> None:
            name = name_entry.get().strip()
            current = gui_password()
            if not name:
                vault_status.config(text="❌ 先填名称（如「工作备份包」）")
                return
            if not current:
                vault_status.config(
                    text="❌ 上方密码框是空的：先填要保存的压缩包密码")
                return
            try:
                refresh_names(vault_add(VAULT_DEFAULT_PATH, master(),
                                        name, current))
                vault_status.config(text=f"✅ 已存入「{name}」")
            except Exception as exc:  # noqa: BLE001
                vault_status.config(text=f"❌ {exc}")

        def fill_selected() -> None:
            selection = listbox.curselection()
            name = (listbox.get(selection[0]) if selection
                    else name_entry.get().strip())
            if not name:
                vault_status.config(text="❌ 先在列表里选一条，或填名称")
                return
            try:
                password = vault_get(VAULT_DEFAULT_PATH, master(), name)
            except Exception as exc:  # noqa: BLE001
                vault_status.config(text=f"❌ {exc}")
                return
            password_entry.delete(0, "end")
            password_entry.insert(0, password)
            set_status(f"✅ 已把「{name}」的密码填入密码框")
            window.destroy()

        def remove_selected() -> None:
            selection = listbox.curselection()
            if not selection:
                vault_status.config(text="❌ 先在列表里选一条")
                return
            name = listbox.get(selection[0])
            if not messagebox.askyesno("删除", f"删除密码箱里的「{name}」？"):
                return
            try:
                refresh_names(vault_remove(VAULT_DEFAULT_PATH, master(), name))
            except Exception as exc:  # noqa: BLE001
                vault_status.config(text=f"❌ {exc}")

        row = tk.Frame(window)
        row.pack(pady=(0, PAD))
        for text, command in (("列出名称", list_names),
                              ("存入上方密码", save_current),
                              ("取出填入密码框", fill_selected),
                              ("删除选中", remove_selected)):
            tk.Button(row, text=text, font=FONT_BODY,
                      command=command).pack(side="left", padx=4)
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
            elif name in ("button", "checkbutton", "radiobutton"):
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
        "文件管理器（双栏）": do_file_manager,
        "粘贴剪贴板压缩": do_clipboard_compress,
        "分别压缩": do_separate,
        "包内搜索": do_search_archive,
        "查找重复文件": do_duplicates,
        "校验清单": do_checksum,
        "对比压缩包": do_compare,
        "压缩包注释/笔记": do_comment,
        "生成强密码": do_password_gen,
        "压缩密码箱": do_vault,
        "深色/浅色模式": toggle_theme,
        "取消当前任务": cancel_event.set,
    }
    for group_name, labels in BUTTON_GROUPS:
        frame = tk.LabelFrame(root, text=group_name, font=FONT_GROUP,
                              padx=PAD, pady=6)
        frame.pack(fill="x", padx=PAD, pady=(5, 0))
        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)
        for index, label in enumerate(labels):
            button = tk.Button(frame, text=label, font=FONT_BODY,
                               command=commands[label])
            # 单按钮分组/奇数个的最后一个横跨两列，不留半边空位
            span = 2 if len(labels) == 1 or (
                len(labels) % 2 == 1 and index == len(labels) - 1) else 1
            button.grid(row=index // 2, column=index % 2, columnspan=span,
                        sticky="ew", padx=4, pady=2)
            if label not in ("深色/浅色模式", "取消当前任务"):
                action_buttons.append(button)

    footer = tk.Label(
        root, text="永远无广告、无捆绑、无弹窗 🐶  快捷键：Ctrl+V 粘贴压缩 · "
                   "Ctrl+F 包内搜索 · Ctrl+D 查找重复文件",
        font=FONT_BODY, wraplength=520)
    footer.pack(pady=7)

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
                                cancel_event=cancel_event,
                                clean_junk=gui_clean_junk()),
                            "已压缩到")
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("失败", str(exc))

        root.drop_target_register(DND_FILES)
        root.dnd_bind("<<Drop>>", on_drop)

    def on_ctrl_v(event):  # noqa: ANN001 - tkinter 事件
        if event.widget.winfo_class() in ("Entry", "Text"):
            return None  # 正在输入框里打字，Ctrl+V 是普通粘贴
        do_clipboard_compress()
        return "break"

    root.bind("<Control-v>", on_ctrl_v)

    def _shortcut(action):
        def handler(event):  # noqa: ANN001 - tkinter 事件
            if event.widget.winfo_class() in ("Entry", "Text"):
                return None
            action()
            return "break"
        return handler

    root.bind("<Control-f>", _shortcut(do_search_archive))
    root.bind("<Control-d>", _shortcut(do_duplicates))
    apply_theme()
    root.mainloop()
    return 0
