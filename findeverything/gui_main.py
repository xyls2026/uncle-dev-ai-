"""
DocInventory - 图形界面入口

功能：
- 按文件类型分组进行文档资产盘点
- 扫描文件系统/分析痕迹（只读操作）
- 清理痕迹（可选，需确认）
- 结果展示和报告导出
"""

import os
import sys
import queue
import threading
import logging
import subprocess
import ctypes
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from doc_extensions import (
    EXTENSION_GROUPS,
    get_default_groups,
    get_all_group_keys,
    collect_extensions,
)
from doc_scanner import (
    scan_directory,
    ScanResult,
    get_default_scan_dirs,
    get_non_system_drives,
)
from trace_analyzer import analyze_traces, TraceAnalysisResult, TraceItem
from trace_cleaner import clean_traces, clean_removable_traces, clean_system_traces, CleanSummary, get_running_browsers, kill_browser_processes
from report_generator import export_to_csv, export_to_json


LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
REPORT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reports")


def setup_logging() -> logging.Logger:
    os.makedirs(LOG_DIR, exist_ok=True)

    logger = logging.getLogger("DocInventory")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    if not logger.handlers:
        log_file = os.path.join(LOG_DIR, f"inventory_gui_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
        ))
        logger.addHandler(file_handler)

        root_logger = logging.getLogger()
        root_logger.setLevel(logging.DEBUG)
        if not any(
            isinstance(handler, logging.FileHandler)
            and getattr(handler, "baseFilename", None) == file_handler.baseFilename
            for handler in root_logger.handlers
        ):
            root_logger.addHandler(file_handler)

    return logger


def is_admin() -> bool:
    """检查当前进程是否以管理员权限运行。"""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("DocInventory v1.1 - 文档资产盘点工具")
        self.root.geometry("1050x700")
        self.root.minsize(850, 550)

        self.logger = setup_logging()
        self.ui_queue: queue.Queue = queue.Queue()
        self.running = False

        # 扫描结果
        self.scan_result: ScanResult | None = None
        self.trace_result: TraceAnalysisResult | None = None
        self.trace_result_context = tk.StringVar(value="当前显示：尚未执行本次痕迹分析")

        # 文件类型分组勾选状态
        self.group_vars: dict[str, tk.BooleanVar] = {}
        for key in get_all_group_keys():
            default_on = EXTENSION_GROUPS[key]["default"]
            self.group_vars[key] = tk.BooleanVar(value=default_on)

        # 痕迹分析选项
        self.analyze_registry_var = tk.BooleanVar(value=True)
        self.analyze_filesystem_var = tk.BooleanVar(value=True)
        self.analyze_browser_var = tk.BooleanVar(value=True)
        self.analyze_system_var = tk.BooleanVar(value=True)
        self.removable_mode_var = tk.StringVar(value="history")

        # 搜索关键词
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", self._on_search_changed)

        # 自定义扫描目录
        self.custom_scan_dirs: list[str] = []
        self.use_custom_dirs_var = tk.BooleanVar(value=False)
        self.include_non_system_drives_var = tk.BooleanVar(value=True)

        # 分页相关
        self.files_page = 0
        self.traces_page = 0
        self.page_size = 500

        self._build_ui()
        self.root.after(120, self._pump_ui_queue)

    def _build_ui(self):
        # ============================================================
        # 顶部标题（精简）
        # ============================================================
        top = ttk.Frame(self.root, padding=(12, 6, 12, 2))
        top.pack(fill=tk.X)

        title = ttk.Label(top, text="DocInventory - Windows 文档资产盘点工具",
                         font=("Microsoft YaHei UI", 11, "bold"))
        title.pack(side=tk.LEFT)

        # ============================================================
        # 文件类型分组勾选面板（4列紧凑布局）
        # ============================================================
        ext_frame = ttk.LabelFrame(self.root, text="文件类型", padding=(8, 4))
        ext_frame.pack(fill=tk.X, padx=12, pady=(4, 0))

        # 分4列显示
        keys = get_all_group_keys()
        cols_count = 4
        col_frames = [ttk.Frame(ext_frame) for _ in range(cols_count)]
        for cf in col_frames:
            cf.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        for i, key in enumerate(keys):
            grp = EXTENSION_GROUPS[key]
            parent = col_frames[i % cols_count]
            cb = ttk.Checkbutton(parent, text=grp["name"], variable=self.group_vars[key])
            cb.pack(anchor="w", pady=0)

        # 快捷按钮放在最后一列下方
        btn_row = ttk.Frame(ext_frame)
        btn_row.pack(side=tk.RIGHT, padx=(0, 4))
        ttk.Button(btn_row, text="全选", command=self._select_all_groups, width=6).pack(side=tk.LEFT, padx=1)
        ttk.Button(btn_row, text="默认", command=self._reset_default_groups, width=6).pack(side=tk.LEFT, padx=1)
        ttk.Button(btn_row, text="清空", command=self._deselect_all_groups, width=6).pack(side=tk.LEFT, padx=1)

        # ============================================================
        # 痕迹分析选项（单行紧凑）
        # ============================================================
        trace_frame = ttk.LabelFrame(self.root, text="痕迹来源", padding=(8, 2))
        trace_frame.pack(fill=tk.X, padx=12, pady=(4, 0))

        trace_row = ttk.Frame(trace_frame)
        trace_row.pack(fill=tk.X)

        ttk.Checkbutton(trace_row, text="注册表", 
                       variable=self.analyze_registry_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(trace_row, text="文件系统", 
                       variable=self.analyze_filesystem_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(trace_row, text="浏览器", 
                       variable=self.analyze_browser_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(trace_row, text="系统缓存", 
                       variable=self.analyze_system_var).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Separator(trace_row, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=(8, 10))
        ttk.Label(trace_row, text="移动设备痕迹范围:").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Radiobutton(
            trace_row,
            text="只看当前连接设备",
            variable=self.removable_mode_var,
            value="strict",
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Radiobutton(
            trace_row,
            text="包含历史外设记录",
            variable=self.removable_mode_var,
            value="history",
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(
            trace_frame,
            text="只看当前连接设备更保守；包含历史外设记录会把过去接入过、现在未连接的 U 盘/移动硬盘/光驱痕迹也算进去。",
            foreground="#666",
        ).pack(anchor="w", pady=(2, 0))

        # ============================================================
        # 扫描目录设置
        # ============================================================
        dir_frame = ttk.LabelFrame(self.root, text="扫描目录", padding=(8, 2))
        dir_frame.pack(fill=tk.X, padx=12, pady=(4, 0))

        dir_row = ttk.Frame(dir_frame)
        dir_row.pack(fill=tk.X)

        ttk.Checkbutton(dir_row, text="使用自定义目录", 
                       variable=self.use_custom_dirs_var,
                       command=self._on_custom_dirs_toggle).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Checkbutton(
            dir_row,
            text="默认同时扫描其他盘符（D:/E:/U: 等）",
            variable=self.include_non_system_drives_var,
            command=self._on_scan_scope_toggle,
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.dirs_label = ttk.Label(dir_frame, text="", foreground="#666")
        self.dirs_label.pack(anchor="w", pady=(2, 0))

        ttk.Label(
            dir_frame,
            text="默认不是全盘扫描：只扫桌面/下载/文档/OneDrive；如果勾选“其他盘符”，会把 D:/E:/U: 等盘从根目录递归扫描。若文件在别的位置，请勾选“使用自定义目录”后自行添加。",
            foreground="#666",
        ).pack(anchor="w")

        self._refresh_dirs_label()
        
        ttk.Button(dir_row, text="添加目录", command=self._add_scan_dir, width=10).pack(side=tk.LEFT, padx=2)
        ttk.Button(dir_row, text="清空目录", command=self._clear_scan_dirs, width=10).pack(side=tk.LEFT, padx=2)
        ttk.Button(dir_row, text="查看目录", command=self._show_scan_dirs, width=10).pack(side=tk.LEFT, padx=2)

        # ============================================================
        # 操作按钮（紧凑单行）
        # ============================================================
        btns = ttk.Frame(self.root, padding=(12, 6))
        btns.pack(fill=tk.X)

        self.buttons = []
        self._add_button(btns, "扫描文件", self.action_scan_files)
        self._add_button(btns, "分析痕迹", self.action_analyze_traces)

        ttk.Separator(btns, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        # 清理按钮
        self._add_button(btns, "模拟清理", self.action_clean_dry_run)
        clean_btn = ttk.Button(btns, text="执行清理", command=self.action_clean_execute)
        clean_btn.pack(side=tk.LEFT, padx=2)
        self.buttons.append(clean_btn)
        self._add_button(btns, "清理移动设备痕迹", self.action_clean_removable)

        # 右侧按钮
        ttk.Button(btns, text="退出", command=self.root.destroy, width=6).pack(side=tk.RIGHT, padx=2)
        ttk.Button(btns, text="清空日志", command=self._clear_output).pack(side=tk.RIGHT, padx=2)

        ttk.Separator(btns, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)
        self._add_button(btns, "导出CSV", self.action_export_csv)
        self._add_button(btns, "导出JSON", self.action_export_json)

        # ============================================================
        # 状态栏和搜索栏
        # ============================================================
        status_row = ttk.Frame(self.root, padding=(12, 2))
        status_row.pack(fill=tk.X)
        
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(status_row, textvariable=self.status_var, foreground="#145a9e").pack(side=tk.LEFT)
        
        # 搜索框
        ttk.Label(status_row, text="  搜索过滤:").pack(side=tk.LEFT, padx=(20, 4))
        self.search_entry = ttk.Entry(status_row, textvariable=self.search_var, width=30)
        self.search_entry.pack(side=tk.LEFT)
        ttk.Button(status_row, text="清除", command=self._clear_search, width=6).pack(side=tk.LEFT, padx=4)
        self.match_count_var = tk.StringVar(value="")
        ttk.Label(status_row, textvariable=self.match_count_var, foreground="#666").pack(side=tk.LEFT, padx=4)
        
        # 右侧显示简约提示
        ttk.Label(status_row, text="双击打开 | 右键定位", foreground="#999").pack(side=tk.RIGHT)

        # ============================================================
        # 结果展示区（最大化空间）
        # ============================================================
        mid = ttk.Frame(self.root, padding=(12, 4, 12, 8))
        mid.pack(fill=tk.BOTH, expand=True)

        # 创建标签页
        self.notebook = ttk.Notebook(mid)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        # 日志标签页
        log_frame = ttk.Frame(self.notebook)
        self.notebook.add(log_frame, text="运行日志")

        self.output = tk.Text(log_frame, wrap=tk.WORD, font=("Consolas", 10))
        self.output.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        ybar = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.output.yview)
        ybar.pack(side=tk.RIGHT, fill=tk.Y)
        self.output.configure(yscrollcommand=ybar.set)

        # 文件列表标签页
        files_frame = ttk.Frame(self.notebook)
        self.notebook.add(files_frame, text="文件列表")

        # 文件列表分页控件
        files_page_frame = ttk.Frame(files_frame)
        files_page_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=2)
        ttk.Button(files_page_frame, text="上一页", command=self._files_prev_page, width=8).pack(side=tk.LEFT, padx=2)
        self.files_page_label = ttk.Label(files_page_frame, text="第 1 页")
        self.files_page_label.pack(side=tk.LEFT, padx=8)
        ttk.Button(files_page_frame, text="下一页", command=self._files_next_page, width=8).pack(side=tk.LEFT, padx=2)
        self.files_total_label = ttk.Label(files_page_frame, text="", foreground="#666")
        self.files_total_label.pack(side=tk.LEFT, padx=12)

        # 文件TreeView
        files_tree_frame = ttk.Frame(files_frame)
        files_tree_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        cols = ("路径", "大小", "类型", "修改时间")
        self.files_tree = ttk.Treeview(files_tree_frame, columns=cols, show="headings")
        for col in cols:
            self.files_tree.heading(col, text=col)
        self.files_tree.column("路径", width=550, minwidth=200)
        self.files_tree.column("大小", width=80, minwidth=60)
        self.files_tree.column("类型", width=80, minwidth=60)
        self.files_tree.column("修改时间", width=130, minwidth=100)
        self.files_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        ybar2 = ttk.Scrollbar(files_tree_frame, orient=tk.VERTICAL, command=self.files_tree.yview)
        ybar2.pack(side=tk.RIGHT, fill=tk.Y)
        self.files_tree.configure(yscrollcommand=ybar2.set)

        # 文件列表事件绑定
        self.files_tree.bind("<Double-1>", self._on_file_double_click)
        self.files_tree.bind("<Button-3>", self._on_file_right_click)
        
        # 文件列表右键菜单
        self.file_context_menu = tk.Menu(self.root, tearoff=0)
        self.file_context_menu.add_command(label="打开文件", command=self._open_selected_file)
        self.file_context_menu.add_command(label="在资源管理器中显示", command=self._show_in_explorer)
        self.file_context_menu.add_separator()
        self.file_context_menu.add_command(label="复制路径", command=self._copy_file_path)

        # 痕迹列表标签页
        traces_frame = ttk.Frame(self.notebook)
        self.notebook.add(traces_frame, text="痕迹列表")

        # 痕迹列表分页控件
        traces_page_frame = ttk.Frame(traces_frame)
        traces_page_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=2)
        ttk.Button(traces_page_frame, text="上一页", command=self._traces_prev_page, width=8).pack(side=tk.LEFT, padx=2)
        self.traces_page_label = ttk.Label(traces_page_frame, text="第 1 页")
        self.traces_page_label.pack(side=tk.LEFT, padx=8)
        ttk.Button(traces_page_frame, text="下一页", command=self._traces_next_page, width=8).pack(side=tk.LEFT, padx=2)
        self.traces_total_label = ttk.Label(traces_page_frame, text="", foreground="#666")
        self.traces_total_label.pack(side=tk.LEFT, padx=12)

        self.traces_context_label = ttk.Label(
            traces_frame,
            textvariable=self.trace_result_context,
            foreground="#666"
        )
        self.traces_context_label.pack(side=tk.TOP, anchor="w", padx=4, pady=(2, 4))

        # 痕迹TreeView
        traces_tree_frame = ttk.Frame(traces_frame)
        traces_tree_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        cols2 = ("来源", "类别", "路径", "状态")
        self.traces_tree = ttk.Treeview(traces_tree_frame, columns=cols2, show="headings")
        for col in cols2:
            self.traces_tree.heading(col, text=col)
        self.traces_tree.column("来源", width=80, minwidth=60)
        self.traces_tree.column("类别", width=100, minwidth=80)
        self.traces_tree.column("路径", width=580, minwidth=200)
        self.traces_tree.column("状态", width=70, minwidth=50)
        self.traces_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        ybar3 = ttk.Scrollbar(traces_tree_frame, orient=tk.VERTICAL, command=self.traces_tree.yview)
        ybar3.pack(side=tk.RIGHT, fill=tk.Y)
        self.traces_tree.configure(yscrollcommand=ybar3.set)

        # 痕迹列表事件绑定
        self.traces_tree.bind("<Double-1>", self._on_trace_double_click)
        self.traces_tree.bind("<Button-3>", self._on_trace_right_click)
        
        # 痕迹列表右键菜单
        self.trace_context_menu = tk.Menu(self.root, tearoff=0)
        self.trace_context_menu.add_command(label="在资源管理器中显示", command=self._show_trace_in_explorer)
        self.trace_context_menu.add_command(label="复制路径", command=self._copy_trace_path)

        # 绑定标签页切换事件，同步搜索过滤
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._log("已启动 DocInventory 图形界面 v1.0")
        self._log("请选择文件类型，然后点击 [扫描文件] 或 [分析痕迹] 开始盘点。")
        self._log("默认已勾选 Office/WPS/PDF/纯文本 等常用文档类型。")
        self._log("提示：执行清理后会自动再做一次痕迹验证。")
        self._log("提示：在结果列表中双击可打开文件，右键可定位到文件位置。")

    def _add_button(self, parent, text, command):
        b = ttk.Button(parent, text=text, command=command)
        b.pack(side=tk.LEFT, padx=2)
        self.buttons.append(b)

    def _select_all_groups(self):
        for var in self.group_vars.values():
            var.set(True)

    def _deselect_all_groups(self):
        for var in self.group_vars.values():
            var.set(False)

    def _reset_default_groups(self):
        default_keys = set(get_default_groups())
        for key, var in self.group_vars.items():
            var.set(key in default_keys)

    def _get_selected_groups(self) -> list:
        return [key for key, var in self.group_vars.items() if var.get()]

    def _get_extensions(self):
        """返回选中的扩展名集合"""
        return collect_extensions(self._get_selected_groups())

    def _set_running(self, running: bool, status: str):
        self.running = running
        self.status_var.set(status)
        state = tk.DISABLED if running else tk.NORMAL
        for btn in self.buttons:
            btn.config(state=state)

    def _clear_output(self):
        self.output.delete("1.0", tk.END)

    def _clear_search(self):
        """清除搜索框"""
        self.search_var.set("")

    # ============================================================
    # 扫描目录管理
    # ============================================================

    def _on_custom_dirs_toggle(self):
        """切换自定义目录模式"""
        if self.use_custom_dirs_var.get():
            if not self.custom_scan_dirs:
                self.dirs_label.config(text="当前为自定义扫描范围：你还没有添加目录，请点击右侧“添加目录”")
            else:
                self._update_dirs_label()
        else:
            self._refresh_dirs_label()

    def _on_scan_scope_toggle(self):
        """切换是否纳入非系统盘"""
        if not self.use_custom_dirs_var.get():
            self._refresh_dirs_label()

    def _add_scan_dir(self):
        """添加扫描目录"""
        dir_path = filedialog.askdirectory(title="选择要扫描的目录")
        if dir_path:
            if dir_path not in self.custom_scan_dirs:
                self.custom_scan_dirs.append(dir_path)
                self.use_custom_dirs_var.set(True)
                self._update_dirs_label()
                self._log(f"已添加扫描目录: {dir_path}")
            else:
                messagebox.showinfo("提示", "该目录已在列表中")

    def _clear_scan_dirs(self):
        """清空自定义目录"""
        if self.custom_scan_dirs:
            self.custom_scan_dirs.clear()
            self.use_custom_dirs_var.set(False)
            self._refresh_dirs_label()
            self._log("已清空自定义目录列表")

    def _show_scan_dirs(self):
        """显示当前扫描目录"""
        if self.use_custom_dirs_var.get() and self.custom_scan_dirs:
            dirs_text = "自定义扫描目录：\n" + "\n".join(f"  • {d}" for d in self.custom_scan_dirs)
        else:
            scan_dirs = self._build_default_scan_dirs()
            dirs_text = "当前默认扫描目录：\n" + "\n".join(f"  • {d}" for d in scan_dirs)
        messagebox.showinfo("扫描目录", dirs_text)

    def _update_dirs_label(self):
        """更新目录标签显示"""
        if self.custom_scan_dirs:
            if len(self.custom_scan_dirs) == 1:
                self.dirs_label.config(text=f"当前为自定义扫描范围：{self.custom_scan_dirs[0]}")
            else:
                self.dirs_label.config(text=f"当前为自定义扫描范围：共 {len(self.custom_scan_dirs)} 个目录")
        else:
            self.dirs_label.config(text="当前为自定义扫描范围：尚未添加目录")

    def _build_default_scan_dirs(self) -> list[str]:
        """默认扫描目录：常用目录 + 可选非系统盘。"""
        dirs = get_default_scan_dirs()
        if self.include_non_system_drives_var.get():
            non_system_drives = get_non_system_drives()
            dirs.extend(non_system_drives)
            if not non_system_drives:
                system_drive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\/")
                dirs.append(f"{system_drive}\\")

        # 去重并保持顺序
        seen = set()
        unique_dirs: list[str] = []
        for d in dirs:
            if d not in seen and os.path.isdir(d):
                seen.add(d)
                unique_dirs.append(d)
        return unique_dirs

    def _refresh_dirs_label(self):
        """刷新默认目录标签（含是否追加非系统盘提示）。"""
        if self.include_non_system_drives_var.get():
            extra_count = len(get_non_system_drives())
            if extra_count > 0:
                self.dirs_label.config(text=f"当前默认只扫桌面 / 下载 / 文档 / OneDrive；另外还会从根目录扫描其他盘符 {extra_count} 个")
            else:
                system_drive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\/")
                self.dirs_label.config(text=f"当前默认只扫桌面 / 下载 / 文档 / OneDrive；由于未检测到其他盘符，额外补扫 {system_drive}\\ 根目录")
        else:
            self.dirs_label.config(text="当前默认只扫桌面 / 下载 / 文档 / OneDrive")

    def _get_removable_scope_text(self) -> str:
        """返回当前移动设备痕迹范围说明。"""
        if self.removable_mode_var.get() == "strict":
            return "只看当前仍连接的移动设备"
        return "包含历史外设记录（所有非系统盘痕迹）"

    def _get_scan_dirs(self) -> list[str]:
        """获取当前扫描目录列表"""
        if self.use_custom_dirs_var.get() and self.custom_scan_dirs:
            return self.custom_scan_dirs.copy()
        return self._build_default_scan_dirs()

    # ============================================================
    # 标签页切换和分页
    # ============================================================

    def _on_tab_changed(self, event):
        """标签页切换时同步搜索过滤"""
        keyword = self.search_var.get().strip().lower()
        if not keyword:
            return
        current_tab = self.notebook.index(self.notebook.select())
        if current_tab == 1:  # 文件列表
            self._filter_files_tree(keyword)
        elif current_tab == 2:  # 痕迹列表
            self._filter_traces_tree(keyword)

    def _files_prev_page(self):
        """文件列表上一页"""
        if self.files_page > 0:
            self.files_page -= 1
            self._refresh_files_tree()

    def _files_next_page(self):
        """文件列表下一页"""
        if self.scan_result:
            max_page = (len(self.scan_result.files) - 1) // self.page_size
            if self.files_page < max_page:
                self.files_page += 1
                self._refresh_files_tree()

    def _traces_prev_page(self):
        """痕迹列表上一页"""
        if self.traces_page > 0:
            self.traces_page -= 1
            self._refresh_traces_tree()

    def _traces_next_page(self):
        """痕迹列表下一页"""
        if self.trace_result:
            max_page = (len(self.trace_result.traces) - 1) // self.page_size
            if self.traces_page < max_page:
                self.traces_page += 1
                self._refresh_traces_tree()

    def _refresh_files_tree(self):
        """刷新文件列表（分页显示）"""
        if not self.scan_result:
            return
        
        keyword = self.search_var.get().strip().lower()
        if keyword:
            # 有搜索关键词时使用过滤
            self._filter_files_tree(keyword)
            return
        
        self.files_tree.delete(*self.files_tree.get_children())
        
        total = len(self.scan_result.files)
        start = self.files_page * self.page_size
        end = min(start + self.page_size, total)
        
        for f in self.scan_result.files[start:end]:
            size_str = self._format_size(f.size_bytes)
            mod_time = f.modified.strftime("%Y-%m-%d %H:%M") if f.modified else ""
            self.files_tree.insert("", tk.END, values=(f.path, size_str, f.group, mod_time))
        
        max_page = (total - 1) // self.page_size + 1 if total > 0 else 1
        self.files_page_label.config(text=f"第 {self.files_page + 1}/{max_page} 页")
        self.files_total_label.config(text=f"共 {total} 个文件，显示 {start+1}-{end}")
        self.match_count_var.set(f"共 {total} 项")

    def _refresh_traces_tree(self):
        """刷新痕迹列表（分页显示）"""
        if not self.trace_result:
            return
        
        keyword = self.search_var.get().strip().lower()
        if keyword:
            # 有搜索关键词时使用过滤
            self._filter_traces_tree(keyword)
            return
        
        self.traces_tree.delete(*self.traces_tree.get_children())
        
        total = len(self.trace_result.traces)
        start = self.traces_page * self.page_size
        end = min(start + self.page_size, total)
        
        for t in self.trace_result.traces[start:end]:
            status_str = self._get_trace_status(t)
            self.traces_tree.insert("", tk.END, values=(t.source, t.category, t.path, status_str))
        
        max_page = (total - 1) // self.page_size + 1 if total > 0 else 1
        self.traces_page_label.config(text=f"第 {self.traces_page + 1}/{max_page} 页")
        self.traces_total_label.config(text=f"共 {total} 条痕迹，显示 {start+1}-{end}")
        self.match_count_var.set(f"共 {total} 项")

    def _get_trace_status(self, trace) -> str:
        """获取痕迹的状态显示文本"""
        parse_quality = trace.extra.get('parse_quality', '')
        
        # 优先检查解析质量
        if parse_quality == 'garbled':
            return '乱码'
        if parse_quality == 'failed':
            return '解析失败'
        
        # 然后检查文件是否存在
        if trace.exists:
            return '存在'
        else:
            return '已删除'

    # ============================================================
    # 文件列表操作
    # ============================================================

    def _get_selected_file_path(self) -> str | None:
        """获取当前选中的文件路径"""
        selection = self.files_tree.selection()
        if not selection:
            return None
        item = self.files_tree.item(selection[0])
        return item["values"][0] if item["values"] else None

    def _on_file_double_click(self, event):
        """双击打开文件"""
        path = self._get_selected_file_path()
        if path and os.path.exists(path):
            try:
                os.startfile(path)
            except Exception as e:
                messagebox.showerror("打开失败", f"无法打开文件:\n{e}")
        elif path:
            messagebox.showwarning("文件不存在", f"文件已被删除或移动:\n{path}")

    def _on_file_right_click(self, event):
        """右键显示上下文菜单"""
        # 选中点击的行
        item = self.files_tree.identify_row(event.y)
        if item:
            self.files_tree.selection_set(item)
            self.file_context_menu.post(event.x_root, event.y_root)

    def _open_selected_file(self):
        """打开选中的文件"""
        path = self._get_selected_file_path()
        if path and os.path.exists(path):
            try:
                os.startfile(path)
            except Exception as e:
                messagebox.showerror("打开失败", f"无法打开文件:\n{e}")
        elif path:
            messagebox.showwarning("文件不存在", f"文件已被删除或移动:\n{path}")

    def _show_in_explorer(self):
        """在资源管理器中显示文件"""
        path = self._get_selected_file_path()
        if not path:
            return

        normalized = self._normalize_explorer_path(path)
        if normalized and os.path.exists(normalized):
            if self._reveal_path_in_explorer(normalized):
                return

        # 文件不存在或定位失败，尝试打开父目录
        target_for_parent = normalized or path
        if not self._open_parent_in_explorer(target_for_parent):
            messagebox.showwarning("路径不存在", f"文件及其目录均不存在:\n{path}")

    def _copy_file_path(self):
        """复制文件路径到剪贴板"""
        path = self._get_selected_file_path()
        if path:
            self.root.clipboard_clear()
            self.root.clipboard_append(path)
            self._log(f"已复制路径: {path}")

    # ============================================================
    # 痕迹列表操作
    # ============================================================

    def _get_selected_trace_path(self) -> str | None:
        """获取当前选中的痕迹路径"""
        selection = self.traces_tree.selection()
        if not selection:
            return None
        item = self.traces_tree.item(selection[0])
        # 路径在第3列（索引2）
        return item["values"][2] if item["values"] and len(item["values"]) > 2 else None

    def _on_trace_double_click(self, event):
        """双击定位痕迹路径"""
        path = self._get_selected_trace_path()
        if not path:
            return

        normalized = self._normalize_explorer_path(path)
        if normalized and os.path.exists(normalized):
            if self._reveal_path_in_explorer(normalized):
                return

        self._open_parent_in_explorer(normalized or path)

    def _on_trace_right_click(self, event):
        """右键显示上下文菜单"""
        item = self.traces_tree.identify_row(event.y)
        if item:
            self.traces_tree.selection_set(item)
            self.trace_context_menu.post(event.x_root, event.y_root)

    def _show_trace_in_explorer(self):
        """在资源管理器中显示痕迹路径"""
        path = self._get_selected_trace_path()
        if not path:
            return

        normalized = self._normalize_explorer_path(path)
        if normalized and os.path.exists(normalized):
            if self._reveal_path_in_explorer(normalized):
                return

        if not self._open_parent_in_explorer(normalized or path):
            messagebox.showwarning("路径不存在", f"路径不存在:\n{path}")

    def _normalize_explorer_path(self, path: str) -> str | None:
        """规范化路径，提升 explorer 在不同机器上的兼容性。"""
        if not path:
            return None

        cleaned = str(path).strip().strip('"').replace("/", "\\")
        # 去掉不可见控制字符，避免 explorer 解析异常打开“此电脑”。
        cleaned = "".join(ch for ch in cleaned if ord(ch) >= 32)
        normalized = os.path.normpath(os.path.abspath(cleaned))
        return normalized if normalized else None

    def _reveal_path_in_explorer(self, path: str) -> bool:
        """在资源管理器中选中文件，失败时返回 False。"""
        if not path or not os.path.exists(path):
            return False

        self._log(f"资源管理器定位目标: {path}")

        cmd = f'explorer.exe /select,"{path}"'
        try:
            # 直接传完整命令行字符串在部分机器上比参数数组更稳定。
            subprocess.run(cmd, check=False)
            return True
        except Exception as e:
            self._log(f"资源管理器定位失败(命令行): {path} ({e})")

        # 兜底：尝试参数数组格式，覆盖少数命令行解析异常场景。
        try:
            subprocess.run(["explorer.exe", "/select,", path], check=False)
            return True
        except Exception as e:
            self._log(f"资源管理器命令行兜底失败: {path} ({e})")
            return False

    def _open_parent_in_explorer(self, path: str) -> bool:
        """打开父目录，作为定位失败时的兜底。"""
        parent = os.path.dirname(path)
        if not parent or not os.path.exists(parent):
            return False

        try:
            os.startfile(parent)
            return True
        except Exception as e:
            self._log(f"打开父目录失败: {parent} ({e})")
            return False

    def _copy_trace_path(self):
        """复制痕迹路径到剪贴板"""
        path = self._get_selected_trace_path()
        if path:
            self.root.clipboard_clear()
            self.root.clipboard_append(path)
            self._log(f"已复制路径: {path}")

    def _on_search_changed(self, *args):
        """搜索关键词变化时过滤列表"""
        keyword = self.search_var.get().strip().lower()
        
        # 获取当前活动标签页
        current_tab = self.notebook.index(self.notebook.select())
        
        if current_tab == 1:  # 文件列表
            self._filter_files_tree(keyword)
        elif current_tab == 2:  # 痕迹列表
            self._filter_traces_tree(keyword)

    def _filter_files_tree(self, keyword: str):
        """过滤文件列表"""
        if not self.scan_result:
            return
        
        self.files_tree.delete(*self.files_tree.get_children())
        
        displayed = 0
        matched = 0
        for f in self.scan_result.files:
            if keyword and keyword not in f.path.lower() and keyword not in f.extension.lower() and keyword not in f.group.lower():
                continue
            
            matched += 1
            if displayed < 1000:
                displayed += 1
                size_str = self._format_size(f.size_bytes)
                mod_time = f.modified.strftime("%Y-%m-%d %H:%M") if f.modified else ""
                self.files_tree.insert("", tk.END, values=(f.path, size_str, f.group, mod_time))
        
        total = len(self.scan_result.files)
        if keyword:
            extra = f"（显示前 {displayed}）" if matched > 1000 else ""
            self.match_count_var.set(f"匹配 {matched}/{total}{extra}")
        else:
            self.match_count_var.set(f"共 {total} 项")

    def _filter_traces_tree(self, keyword: str):
        """过滤痕迹列表"""
        if not self.trace_result:
            return
        
        self.traces_tree.delete(*self.traces_tree.get_children())
        
        displayed = 0
        matched = 0
        for t in self.trace_result.traces:
            if keyword and keyword not in t.path.lower() and keyword not in t.category.lower() and keyword not in t.source.lower() and keyword not in t.extension.lower():
                continue
            
            matched += 1
            if displayed < 1000:
                displayed += 1
                status_str = self._get_trace_status(t)
                self.traces_tree.insert("", tk.END, values=(t.source, t.category, t.path, status_str))
        
        total = len(self.trace_result.traces)
        if keyword:
            extra = f"（显示前 {displayed}）" if matched > 1000 else ""
            self.match_count_var.set(f"匹配 {matched}/{total}{extra}")
        else:
            self.match_count_var.set(f"共 {total} 项")

    def _log(self, msg: str):
        self.output.insert(tk.END, msg + "\n")
        self.output.see(tk.END)

    def _pump_ui_queue(self):
        try:
            while True:
                item = self.ui_queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._log(item[1])
                elif kind == "progress":
                    self.status_var.set(item[1])
                elif kind == "scan_done":
                    self._on_scan_done(item[1])
                elif kind == "trace_done":
                    self._on_trace_done(item[1])
                elif kind == "clean_done":
                    self._on_clean_done(item[1])
                elif kind == "verify_done":
                    self._on_verify_done(item[1])
                elif kind == "done":
                    self._set_running(False, "已完成")
                elif kind == "error":
                    self._set_running(False, "执行失败")
                    messagebox.showerror("执行失败", item[1])
        except queue.Empty:
            pass
        finally:
            self.root.after(120, self._pump_ui_queue)

    def _validate_selection(self) -> bool:
        if not self._get_selected_groups():
            messagebox.showwarning("未选择文件类型", "请至少勾选一种要盘点的文件类型。")
            return False
        return True

    def _thread_run(self, title: str, func):
        if self.running:
            return
        self._set_running(True, f"执行中：{title}")

        def worker():
            try:
                func()
                self.ui_queue.put(("done",))
            except Exception as exc:
                import traceback
                self.logger.error(traceback.format_exc())
                self.ui_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    # ============================================================
    # 核心操作
    # ============================================================

    def action_scan_files(self):
        """扫描文件系统"""
        if not self._validate_selection():
            return

        # 获取扫描目录（必须在主线程获取）
        scan_dirs = self._get_scan_dirs()
        if not scan_dirs:
            messagebox.showwarning("未选择目录", "请添加至少一个扫描目录。")
            return

        def do_scan():
            extensions = self._get_extensions()

            self.ui_queue.put(("log", ""))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", "开始文件扫描"))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", f"扫描目录: {', '.join(scan_dirs)}"))
            self.ui_queue.put(("log", f"扩展名数量: {len(extensions)}"))

            def progress_cb(current_dir, file_count):
                if file_count % 100 == 0:
                    self.ui_queue.put(("progress", f"扫描中... 已发现 {file_count} 个文件"))

            result = scan_directory(
                directories=scan_dirs,
                extensions=extensions,
                progress_callback=progress_cb
            )

            self.ui_queue.put(("scan_done", result))

        self._thread_run("文件扫描", do_scan)

    def _on_scan_done(self, result: ScanResult):
        """扫描完成回调"""
        self.scan_result = result
        self.files_page = 0  # 重置分页
        total_files = len(result.files)

        self._log("")
        self._log(f"扫描完成！")
        self._log(f"  文件数: {total_files:,}")
        self._log(f"  总大小: {result.total_size / 1024 / 1024:.2f} MB")
        self._log(f"  耗时: {result.scan_time_seconds:.2f} 秒")

        # 使用分页显示文件列表
        self._refresh_files_tree()

        # 切换到文件列表标签页
        self.notebook.select(1)

    def action_analyze_traces(self):
        """分析痕迹"""
        if not self._validate_selection():
            return

        def do_analyze():
            extensions = self._get_extensions()

            self.ui_queue.put(("log", ""))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", "开始痕迹分析"))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", f"移动设备痕迹范围: {self._get_removable_scope_text()}"))

            result = analyze_traces(
                extensions=extensions,
                include_registry=self.analyze_registry_var.get(),
                include_filesystem=self.analyze_filesystem_var.get(),
                include_browser=self.analyze_browser_var.get(),
                include_system=self.analyze_system_var.get(),
                removable_mode=self.removable_mode_var.get(),
            )

            self.ui_queue.put(("trace_done", result))

        self._thread_run("痕迹分析", do_analyze)

    def _on_trace_done(self, result: TraceAnalysisResult):
        """痕迹分析完成回调"""
        self.trace_result = result
        self.trace_result_context.set(
            f"当前显示：本次分析内存结果（生成时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}），不会自动读取 reports 目录旧报告"
        )
        self.traces_page = 0  # 重置分页
        summary = result.summary()

        self._log("")
        self._log(f"痕迹分析完成！")
        self._log(f"  总痕迹数: {summary['total_traces']:,}")
        self._log(f"  幽灵痕迹: {summary['ghost_traces']:,} (文件已不存在)")
        self._log(f"  耗时: {summary['analysis_time_seconds']:.2f} 秒")

        if result.errors:
            self._log(f"  错误数: {len(result.errors)}")

        # 来源统计
        self._log("")
        self._log("【按来源统计】")
        for source, count in sorted(summary['by_source'].items(), key=lambda x: -x[1]):
            self._log(f"  {source}: {count}")

        # 使用分页显示痕迹列表
        self._refresh_traces_tree()

        # 切换到痕迹列表标签页
        self.notebook.select(2)

    def action_export_csv(self):
        """导出 CSV 报告"""
        if not self.scan_result and not self.trace_result:
            messagebox.showwarning("无数据", "请先执行扫描或痕迹分析。")
            return

        os.makedirs(REPORT_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        exported = []

        if self.scan_result:
            csv_path = os.path.join(REPORT_DIR, f"doc_inventory_{timestamp}.csv")
            export_to_csv(self.scan_result, csv_path)
            exported.append(csv_path)
            self._log(f"文件清单已导出: {csv_path}")

        if self.trace_result:
            csv_path = os.path.join(REPORT_DIR, f"trace_analysis_{timestamp}.csv")
            self._export_traces_csv(csv_path)
            exported.append(csv_path)
            self._log(f"痕迹报告已导出: {csv_path}")

        messagebox.showinfo("导出完成", f"已导出 {len(exported)} 个报告到:\n{REPORT_DIR}")

    def action_export_json(self):
        """导出 JSON 报告"""
        if not self.scan_result and not self.trace_result:
            messagebox.showwarning("无数据", "请先执行扫描或痕迹分析。")
            return

        os.makedirs(REPORT_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        exported = []

        if self.scan_result:
            json_path = os.path.join(REPORT_DIR, f"doc_inventory_{timestamp}.json")
            export_to_json(self.scan_result, json_path)
            exported.append(json_path)
            self._log(f"文件清单已导出: {json_path}")

        if self.trace_result:
            json_path = os.path.join(REPORT_DIR, f"trace_analysis_{timestamp}.json")
            self._export_traces_json(json_path)
            exported.append(json_path)
            self._log(f"痕迹报告已导出: {json_path}")

        messagebox.showinfo("导出完成", f"已导出 {len(exported)} 个报告到:\n{REPORT_DIR}")

    def _export_traces_csv(self, path: str):
        """导出痕迹分析为 CSV"""
        import csv
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["来源", "类别", "路径", "扩展名", "文件存在", "用户", "位置"])
            for t in self.trace_result.traces:
                writer.writerow([
                    t.source,
                    t.category,
                    t.path,
                    t.extension,
                    "是" if t.exists else "否",
                    t.username,
                    t.location
                ])

    def _export_traces_json(self, path: str):
        """导出痕迹分析为 JSON"""
        import json
        summary = self.trace_result.summary()
        data = {
            "summary": summary,
            "traces": [t.to_dict() for t in self.trace_result.traces]
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    @staticmethod
    def _format_size(size_bytes: int) -> str:
        """格式化文件大小"""
        if size_bytes < 1024:
            return f"{size_bytes} B"
        elif size_bytes < 1024 * 1024:
            return f"{size_bytes / 1024:.1f} KB"
        elif size_bytes < 1024 * 1024 * 1024:
            return f"{size_bytes / 1024 / 1024:.1f} MB"
        else:
            return f"{size_bytes / 1024 / 1024 / 1024:.1f} GB"

    # ============================================================
    # 清理操作
    # ============================================================

    def action_clean_dry_run(self):
        """模拟清理（预览）"""
        if not self._validate_selection():
            return

        system_options = self._ask_system_clean_options(dry_run=True)
        if system_options is None:
            return

        include_system_cache, include_search_index, include_prefetch = system_options
        self._do_clean(
            dry_run=True,
            include_system_cache=include_system_cache,
            include_search_index=include_search_index,
            include_prefetch=include_prefetch,
        )

    def action_clean_execute(self):
        """执行实际清理"""
        if not self._validate_selection():
            return
        
        # 安全确认
        selected = self._get_selected_groups()
        selected_names = [EXTENSION_GROUPS[k]["name"] for k in selected]
        
        confirm_msg = (
            "⚠️ 警告：即将执行实际清理操作！\n\n"
            "这将永久删除以下类型的文档痕迹：\n"
        )
        for name in selected_names[:5]:
            confirm_msg += f"  · {name}\n"
        if len(selected_names) > 5:
            confirm_msg += f"  ...共 {len(selected_names)} 类\n"
        
        confirm_msg += (
            "\n清理范围包括：\n"
            "  · 注册表 MRU 记录\n"
            "  · Recent 快捷方式\n"
            "  · Jump Lists\n"
            "  · 浏览器下载记录\n"
            "\n注册表将在清理前自动备份。\n"
            "\n确定要继续吗？"
        )
        
        if not messagebox.askyesno("清理确认", confirm_msg, icon="warning"):
            return
        
        # 检测正在运行的浏览器，自动提示关闭
        if self.analyze_browser_var.get():
            running = get_running_browsers()
            if running:
                names = "、".join(running.values())
                choice = messagebox.askyesnocancel(
                    "检测到浏览器正在运行",
                    f"以下浏览器正在运行，会锁定 History 数据库：\n\n"
                    f"  {names}\n\n"
                    f"[是] 自动关闭浏览器后继续清理\n"
                    f"[否] 跳过浏览器清理，仅清理其他痕迹\n"
                    f"[取消] 返回",
                    icon="warning",
                )
                if choice is None:
                    return
                if choice:
                    # 用户选择关闭浏览器
                    killed = kill_browser_processes(running)
                    if killed:
                        self._log(f"已关闭浏览器: {', '.join(killed)}")
                        import time; time.sleep(1)  # 等待进程释放文件锁
                else:
                    # 用户选择跳过浏览器
                    self.analyze_browser_var.set(False)
                    self._log("用户选择跳过浏览器清理")
        
        # 二次确认
        if not messagebox.askyesno("最终确认", "请再次确认：是否执行实际清理？", icon="warning"):
            return

        system_options = self._ask_system_clean_options(dry_run=False)
        if system_options is None:
            return

        include_system_cache, include_search_index, include_prefetch = system_options
        self._do_clean(
            dry_run=False,
            include_system_cache=include_system_cache,
            include_search_index=include_search_index,
            include_prefetch=include_prefetch,
        )

    def _ask_system_clean_options(self, dry_run: bool):
        """根据当前勾选情况询问是否连同处理系统缓存。"""
        if not self.analyze_system_var.get():
            return (False, False, False)

        if dry_run:
            choice = messagebox.askyesnocancel(
                "系统缓存",
                "已勾选“系统缓存”分析。\n\n"
                "模拟清理时是否一并预览系统痕迹？\n\n"
                "[是] 一并预览缩略图缓存 + Prefetch\n"
                "[否] 仅预览常规痕迹\n"
                "[取消] 返回\n\n"
                "说明：Search 索引不纳入模拟预览。"
            )
            if choice is None:
                return None
            return (bool(choice), False, bool(choice))

        choice = messagebox.askyesnocancel(
            "系统缓存",
            "已勾选“系统缓存”分析。\n\n"
            "实际清理时是否一并处理系统缓存？\n\n"
            "[是] 清理缩略图缓存 + Prefetch，并继续选择是否处理 Search 索引\n"
            "[否] 仅做常规清理\n"
            "[取消] 返回"
        )
        if choice is None:
            return None
        if not choice:
            return (False, False, False)

        include_search = messagebox.askyesno(
            "Windows Search 索引",
            "是否同时重建 Windows Search 索引？\n\n"
            "[是] 缩略图缓存 + Search 索引\n"
            "[否] 仅缩略图缓存\n\n"
            "说明：需要管理员权限，且一段时间内搜索会变慢。"
        )

        if include_search and not is_admin():
            messagebox.showwarning(
                "权限不足",
                "当前程序不是以管理员权限运行，无法重建 Windows Search 索引。\n\n"
                "本次将仅清理缩略图缓存。\n"
                "如需处理仍能搜索到的旧记录，请以管理员身份启动程序后重试。"
            )
            self._log("权限提示：当前不是管理员权限，本次跳过 Windows Search 索引重建。")
            include_search = False

        return (True, include_search, True)

    @staticmethod
    def _merge_clean_summaries(base: CleanSummary, extra: CleanSummary):
        """合并两个清理汇总。"""
        for result in extra.results:
            base.add_result(result)
        base.duration_seconds += extra.duration_seconds

    def _do_clean(self, dry_run: bool, include_system_cache: bool = False, include_search_index: bool = False, include_prefetch: bool = False):
        """执行清理"""
        def do_clean_work():
            extensions = self._get_extensions()
            
            mode = "模拟" if dry_run else "实际"
            self.ui_queue.put(("log", ""))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", f"{mode}清理痕迹"))
            self.ui_queue.put(("log", "=" * 60))
            
            def progress_cb(msg):
                self.ui_queue.put(("log", msg))
            
            summary = clean_traces(
                extensions=extensions,
                dry_run=dry_run,
                clean_registry_=self.analyze_registry_var.get(),
                clean_filesystem_=self.analyze_filesystem_var.get(),
                clean_browser_=self.analyze_browser_var.get(),
                progress_callback=progress_cb
            )

            if include_system_cache or include_search_index or include_prefetch:
                system_summary = clean_system_traces(
                    dry_run=dry_run,
                    clean_thumbcache_=include_system_cache,
                    clean_search_index_=include_search_index,
                    clean_prefetch_=include_prefetch,
                    progress_callback=progress_cb,
                )
                self._merge_clean_summaries(summary, system_summary)
            
            self.ui_queue.put(("clean_done", summary))
        
        self._thread_run("清理痕迹", do_clean_work)

    def _on_clean_done(self, summary: CleanSummary):
        """清理完成回调"""
        self._log("")
        mode = "模拟" if summary.dry_run else "实际"
        self._log(f"{mode}清理完成！")
        self._log(f"  总清理项: {summary.total_cleaned}")
        self._log(f"  错误数: {summary.total_errors}")
        self._log(f"  耗时: {summary.duration_seconds:.2f} 秒")
        
        self._log("")
        self._log("【分类明细】")
        for r in summary.results:
            status = "✓" if r.errors == 0 else "!"
            self._log(f"  [{status}] {r.category}: 清理 {r.cleaned} 项, 错误 {r.errors}")
        
        if not summary.dry_run:
            self._log("")
            self._log("开始自动验证清理效果...")
            old_count = len(self.trace_result.traces) if self.trace_result else 0
            # 延迟启动验证：等待 "done" 消息处理完毕（将 self.running 置 False）
            # 否则 _thread_run 会因 self.running==True 直接返回，导致验证永不执行
            self.root.after(300, lambda: self._start_verify_clean(old_count))

    def action_clean_removable(self):
        """U盘/可移动驱动器痕迹专项清理"""
        # 检查是否有痕迹分析结果
        if not self.trace_result:
            messagebox.showwarning("提示", "请先执行 [分析痕迹] 获取痕迹列表")
            return
        
        # 获取可移动驱动器痕迹
        removable_traces = self.trace_result.removable_traces
        mode_text = self._get_removable_scope_text()
        
        if not removable_traces:
            messagebox.showinfo(
                "U盘痕迹检测",
                "未检测到可移动驱动器（U盘）相关痕迹。\n\n"
                "可能原因：\n"
                "· 当前未插入U盘\n"
                "· 未使用U盘访问过文档\n"
                "· 痕迹已被清理"
            )
            return
        
        # 显示检测结果，询问是否清理
        # 按来源分类统计
        by_source = {}
        by_drive = {}
        unique_registry_locations = set()
        unique_file_locations = set()
        for t in removable_traces:
            by_source[t.source] = by_source.get(t.source, 0) + 1
            # 提取盘符
            if len(t.path) >= 2 and t.path[1] == ':':
                drive = t.path[0].upper() + ":"
                by_drive[drive] = by_drive.get(drive, 0) + 1
            if t.source == "registry":
                unique_registry_locations.add(t.location)
            elif t.source in ("recent", "jumplist"):
                unique_file_locations.add(t.location)
        
        dedup_count = len(unique_registry_locations) + len(unique_file_locations)
        
        msg = f"当前移动设备痕迹范围：{mode_text}\n检测到 {len(removable_traces)} 条U盘痕迹：\n\n"
        
        msg += "【按驱动器】\n"
        for drive, count in sorted(by_drive.items()):
            msg += f"  {drive} → {count} 条\n"
        
        msg += "\n【按痕迹类型】\n"
        source_names = {
            "registry": "注册表",
            "recent": "Recent快捷方式",
            "jumplist": "Jump Lists",
            "browser": "浏览器记录",
        }
        for src, count in sorted(by_source.items()):
            name = source_names.get(src, src)
            msg += f"  {name}: {count} 条\n"
        
        msg += (
            "\n说明：Jump Lists 常会对同一容器产生大量历史记录，"
            "所以原始条数可能很大。\n"
            f"本次实际去重后预计处理: {dedup_count} 项"
            f"（注册表 {len(unique_registry_locations)} + 文件 {len(unique_file_locations)}）\n"
        )
        
        msg += "\n选择清理模式："
        
        # 询问用户选择
        result = messagebox.askyesnocancel(
            "U盘痕迹清理",
            msg + "\n\n[是] 执行清理  [否] 模拟预览  [取消] 返回"
        )
        
        if result is None:  # 取消
            return
        
        dry_run = not result  # [否]=模拟, [是]=实际清理
        
        # 如果是实际清理，二次确认
        if not dry_run:
            if not messagebox.askyesno(
                "确认清理",
                f"⚠️ 检测到原始 {len(removable_traces)} 条U盘痕迹，\n"
                f"去重后将处理约 {dedup_count} 项。\n\n"
                "此操作将删除指向可移动驱动器的:\n"
                "· 注册表记录\n"
                "· .lnk 快捷方式\n"
                "\n确定继续？",
                icon="warning"
            ):
                return
        
        # 执行清理
        def do_removable_clean():
            mode = "模拟" if dry_run else "实际"
            self.ui_queue.put(("log", ""))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", f"U盘痕迹专项清理（{mode}）"))
            self.ui_queue.put(("log", "=" * 60))
            
            def progress_cb(msg):
                self.ui_queue.put(("log", msg))
            
            summary = clean_removable_traces(
                traces=removable_traces,
                dry_run=dry_run,
                progress_callback=progress_cb
            )
            
            self.ui_queue.put(("clean_done", summary))
        
        self._thread_run("U盘痕迹清理", do_removable_clean)

    def _start_verify_clean(self, old_count: int):
        """启动清理验证流程。"""
        def do_verify():
            extensions = self._get_extensions()

            self.ui_queue.put(("log", ""))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", "验证清理效果"))
            self.ui_queue.put(("log", "=" * 60))
            self.ui_queue.put(("log", f"清理前痕迹数: {old_count}"))
            self.ui_queue.put(("log", f"移动设备痕迹范围: {self._get_removable_scope_text()}"))

            result = analyze_traces(
                extensions=extensions,
                include_registry=self.analyze_registry_var.get(),
                include_filesystem=self.analyze_filesystem_var.get(),
                include_browser=self.analyze_browser_var.get(),
                include_system=self.analyze_system_var.get(),
                removable_mode=self.removable_mode_var.get(),
            )

            self.ui_queue.put(("verify_done", (old_count, result)))

        self._thread_run("验证清理", do_verify)

    def _on_verify_done(self, data):
        """验证完成回调"""
        old_count, result = data
        self.trace_result = result
        self.trace_result_context.set(
            f"当前显示：本次清理后验证结果（生成时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}），不会自动读取 reports 目录旧报告"
        )
        summary = result.summary()
        new_count = summary['total_traces']
        by_source = summary['by_source']
        by_category = summary['by_category']
        
        self._log(f"清理后痕迹数: {new_count}")
        
        if old_count > 0:
            reduced = old_count - new_count
            pct = (reduced / old_count * 100) if old_count > 0 else 0
            self._log(f"减少痕迹: {reduced} 条 ({pct:.1f}%)")
        
        self._log("")
        if new_count == 0:
            self._log("✓ 验证通过！未发现任何痕迹。")
        elif new_count < old_count:
            self._log("○ 部分清理成功，仍有残留痕迹。")
            self._log("  残留痕迹可能来自：")
            self._log("    - 系统保护位置（需管理员权限）")
            self._log("    - Prefetch/缩略图缓存（需重启后清理）")
            self._log("    - 正在使用的程序")
        else:
            self._log("△ 痕迹数量未减少，请检查清理是否成功执行。")

        if by_source:
            self._log("")
            self._log("【残留来源】")
            for source, count in sorted(by_source.items(), key=lambda item: (-item[1], item[0])):
                self._log(f"  - {source}: {count} 条")

        if by_category:
            self._log("")
            self._log("【残留类别 Top 5】")
            for category, count in sorted(by_category.items(), key=lambda item: (-item[1], item[0]))[:5]:
                self._log(f"  - {category}: {count} 条")

        browser_remaining = by_source.get("browser", 0)
        if browser_remaining:
            self._log("")
            self._log("浏览器残留提示：请先彻底关闭 Chrome / Edge，再重跑一次清理。")

        system_remaining = (
            by_source.get("search_index", 0)
            + by_source.get("thumbcache", 0)
            + by_source.get("prefetch", 0)
        )
        if system_remaining:
            self._log("系统残留提示：Windows Search 重建是异步的，不会立刻归零；缩略图缓存可能被 Explorer 占用；Prefetch 现在会尝试自动清理，但部分文件仍可能需要更高权限。")
        
        # 更新痕迹列表（使用分页机制）
        self.traces_page = 0
        self._refresh_traces_tree()
        self.notebook.select(2)


def main():
    root = tk.Tk()
    app = App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
