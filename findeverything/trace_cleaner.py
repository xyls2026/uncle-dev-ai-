"""
DocInventory - 痕迹清理模块

功能：
- 集成 DocTraceCleaner 的清理功能
- 提供统一的清理接口
- 支持模拟运行（dry_run）和注册表备份

安全设计：
- 默认模拟运行，不实际删除
- 清理前必须显式确认
- 注册表操作前自动备份
"""

import os
import sys
import logging
import importlib.util
import subprocess
from typing import List, FrozenSet, Dict, Any, Optional, Callable, TypedDict
from dataclasses import dataclass, field

from user_enum import get_all_user_profiles, get_current_user_profile

logger = logging.getLogger(__name__)

# 默认目录
ARCHIVE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "archive_doctracecleaner")
BACKUP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backups")
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")

# 浏览器进程名 → 显示名称
BROWSER_PROCESSES: Dict[str, str] = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "brave.exe": "Brave",
    "firefox.exe": "Firefox",
}


def get_running_browsers() -> Dict[str, str]:
    """检测正在运行的浏览器进程。返回 {进程名: 显示名}。"""
    running = {}
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=10,
        )
        output_lower = result.stdout.lower()
        for proc_name, display_name in BROWSER_PROCESSES.items():
            if proc_name.lower() in output_lower:
                running[proc_name] = display_name
    except Exception as e:
        logger.debug(f"检测浏览器进程失败: {e}")
    return running


def kill_browser_processes(browsers: Dict[str, str] | None = None,
                           progress_callback: Optional[Callable[[str], None]] = None) -> List[str]:
    """关闭指定浏览器进程。返回成功关闭的浏览器名称列表。"""
    if browsers is None:
        browsers = get_running_browsers()

    closed = []
    for proc_name, display_name in browsers.items():
        try:
            subprocess.run(
                ["taskkill", "/F", "/IM", proc_name],
                capture_output=True, timeout=15,
            )
            closed.append(display_name)
            msg = f"已关闭 {display_name} ({proc_name})"
            logger.info(msg)
            if progress_callback:
                progress_callback(msg)
        except Exception as e:
            msg = f"关闭 {display_name} 失败: {e}"
            logger.warning(msg)
            if progress_callback:
                progress_callback(msg)
    return closed


class CleanerStats(TypedDict):
    category: str
    cleaned: int
    errors: int


ProgressCallback = Optional[Callable[[str], None]]


def _load_module_from_archive(module_name: str):
    """从归档目录加载模块"""
    module_path = os.path.join(ARCHIVE_DIR, f"{module_name}.py")
    spec = importlib.util.spec_from_file_location(f"archive_{module_name}", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载归档模块: {module_name}")
    module = importlib.util.module_from_spec(spec)
    
    # 临时修改 sys.path 以确保模块内的相对导入正确
    original_path = sys.path.copy()
    try:
        # 将 archive 目录放在最前面，这样模块内的 import 会优先从 archive 找
        sys.path.insert(0, ARCHIVE_DIR)
        spec.loader.exec_module(module)
    finally:
        sys.path = original_path
    
    return module


# 延迟加载清理模块
_registry_cleaner = None
_file_cleaner = None
_browser_cleaner = None


def _get_registry_cleaner():
    global _registry_cleaner
    if _registry_cleaner is None:
        _registry_cleaner = _load_module_from_archive("registry_cleaner")
    return _registry_cleaner


def _get_file_cleaner():
    global _file_cleaner
    if _file_cleaner is None:
        _file_cleaner = _load_module_from_archive("file_cleaner")
    return _file_cleaner


def _get_browser_cleaner():
    global _browser_cleaner
    if _browser_cleaner is None:
        _browser_cleaner = _load_module_from_archive("browser_cleaner")
    return _browser_cleaner


@dataclass
class CleanResult:
    """清理结果"""
    category: str
    cleaned: int = 0
    errors: int = 0
    details: List[str] = field(default_factory=lambda: [])

    def to_dict(self) -> Dict[str, Any]:
        return {
            "category": self.category,
            "cleaned": self.cleaned,
            "errors": self.errors,
            "details": self.details,
        }


@dataclass
class CleanSummary:
    """清理汇总"""
    results: List[CleanResult] = field(default_factory=lambda: [])
    total_cleaned: int = 0
    total_errors: int = 0
    dry_run: bool = True
    duration_seconds: float = 0.0

    def add_result(self, result: CleanResult):
        self.results.append(result)
        self.total_cleaned += result.cleaned
        self.total_errors += result.errors


def clean_traces(
    extensions: FrozenSet[str],
    dry_run: bool = True,
    clean_registry_: bool = True,
    clean_filesystem_: bool = True,
    clean_browser_: bool = True,
    backup_dir: Optional[str] = None,
    progress_callback: ProgressCallback = None,
) -> CleanSummary:
    """
    执行痕迹清理
    
    Args:
        extensions: 要清理的扩展名集合（带点，如 {'.doc', '.pdf'}）
        dry_run: 模拟运行，不实际删除（默认 True）
        clean_registry_: 是否清理注册表
        clean_filesystem_: 是否清理文件系统
        clean_browser_: 是否清理浏览器
        backup_dir: 注册表备份目录
        progress_callback: 进度回调函数 (message: str) -> None
    
    Returns:
        CleanSummary: 清理结果汇总
    """
    import time
    start_time = time.time()
    
    if backup_dir is None:
        backup_dir = BACKUP_DIR
    
    os.makedirs(backup_dir, exist_ok=True)
    
    summary = CleanSummary(dry_run=dry_run)
    
    def notify(msg: str):
        if progress_callback:
            progress_callback(msg)
        logger.info(msg)
    
    mode = "模拟" if dry_run else "实际"
    notify(f"开始{mode}清理痕迹...")
    
    # 注册表清理
    if clean_registry_:
        notify("正在清理注册表痕迹...")
        try:
            registry_cleaner = _get_registry_cleaner()
            results = registry_cleaner.clean_registry(
                extensions=extensions,
                dry_run=dry_run,
                backup_dir=backup_dir
            )
            for r in results:
                summary.add_result(CleanResult(
                    category=r.get("category", "注册表"),
                    cleaned=r.get("cleaned", 0),
                    errors=r.get("errors", 0),
                ))
        except Exception as e:
            logger.error(f"注册表清理异常: {e}")
            summary.add_result(CleanResult(category="注册表", errors=1))
    
    # 文件系统清理
    if clean_filesystem_:
        notify("正在清理文件系统痕迹...")
        try:
            file_cleaner = _get_file_cleaner()
            results = file_cleaner.clean_filesystem(
                extensions=extensions,
                dry_run=dry_run
            )
            for r in results:
                summary.add_result(CleanResult(
                    category=r.get("category", "文件系统"),
                    cleaned=r.get("cleaned", 0),
                    errors=r.get("errors", 0),
                ))
        except Exception as e:
            logger.error(f"文件系统清理异常: {e}")
            summary.add_result(CleanResult(category="文件系统", errors=1))
    
    # 浏览器清理
    if clean_browser_:
        notify("正在清理浏览器痕迹...")
        try:
            # browser_cleaner 使用 Tuple 而不是 FrozenSet
            browser_cleaner = _get_browser_cleaner()
            ext_tuple = tuple(extensions)
            results = browser_cleaner.clean_browser(
                extensions=ext_tuple,
                dry_run=dry_run
            )
            for r in results:
                summary.add_result(CleanResult(
                    category=r.get("category", "浏览器"),
                    cleaned=r.get("cleaned", 0),
                    errors=r.get("errors", 0),
                ))
        except Exception as e:
            logger.error(f"浏览器清理异常: {e}")
            summary.add_result(CleanResult(category="浏览器", errors=1))
    
    summary.duration_seconds = time.time() - start_time
    
    notify(f"\n{mode}清理完成！共清理 {summary.total_cleaned} 项，错误 {summary.total_errors} 项")
    
    return summary


def _is_admin() -> bool:
    """检查是否以管理员权限运行。"""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _get_user_profiles_safe():
    """获取用户配置列表，失败时回退到当前用户。"""
    profiles = get_all_user_profiles()
    if profiles:
        return profiles
    return [get_current_user_profile()]


def _run_sc_command(action: str, service_name: str) -> tuple[bool, str]:
    """执行 sc 命令并返回是否成功。"""
    try:
        completed = subprocess.run(
            ["sc", action, service_name],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except Exception as e:
        return False, str(e)

    output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    if completed.returncode == 0:
        return True, output

    output_lower = output.lower()
    if action == "stop" and ("service has not been started" in output_lower or "stopped" in output_lower):
        return True, output
    if action == "start" and ("already running" in output_lower or "已经启动" in output_lower):
        return True, output
    if action == "query" and output:
        return True, output
    return False, output


def _query_service_state(service_name: str) -> str:
    """查询服务状态，返回 RUNNING/STOPPED/UNKNOWN。"""
    ok, output = _run_sc_command("query", service_name)
    if not ok:
        return "UNKNOWN"

    output_upper = output.upper()
    if "RUNNING" in output_upper:
        return "RUNNING"
    if "STOPPED" in output_upper:
        return "STOPPED"
    return "UNKNOWN"


def _wait_for_service_state(service_name: str, expected_state: str, timeout_seconds: int = 20) -> bool:
    """等待服务进入目标状态。"""
    import time

    deadline = time.time() + timeout_seconds
    expected = expected_state.upper()
    while time.time() < deadline:
        if _query_service_state(service_name) == expected:
            return True
        time.sleep(1)
    return _query_service_state(service_name) == expected


def _clean_thumbcache_files(dry_run: bool, notify_callback: ProgressCallback = None) -> CleanerStats:
    """清理所有用户的缩略图缓存。"""
    result: CleanerStats = {"category": "缩略图缓存", "cleaned": 0, "errors": 0}

    def warn(msg: str):
        logger.warning(msg)
        if notify_callback:
            notify_callback(msg)

    for profile in _get_user_profiles_safe():
        explorer_dir = os.path.join(profile.local_appdata, "Microsoft", "Windows", "Explorer")
        if not os.path.isdir(explorer_dir):
            continue

        try:
            for entry in os.listdir(explorer_dir):
                entry_lower = entry.lower()
                if not entry_lower.startswith(("thumbcache_", "iconcache_")) or not entry_lower.endswith(".db"):
                    continue

                cache_path = os.path.join(explorer_dir, entry)
                if not os.path.isfile(cache_path):
                    continue

                if dry_run:
                    result["cleaned"] += 1
                    continue

                try:
                    os.remove(cache_path)
                    result["cleaned"] += 1
                except FileNotFoundError:
                    continue
                except PermissionError:
                    warn(f"缩略图缓存被占用或权限不足: {cache_path}")
                    result["errors"] += 1
                except OSError as e:
                    warn(f"删除缩略图缓存失败 {cache_path}: {e}")
                    result["errors"] += 1
        except PermissionError:
            warn(f"无权访问缩略图缓存目录: {explorer_dir}")
            result["errors"] += 1

    return result


def _clean_windows_search_index(dry_run: bool, notify_callback: ProgressCallback = None) -> CleanerStats:
    """重建 Windows Search 索引（删除主索引库并重启服务）。"""
    result: CleanerStats = {"category": "Windows Search 索引", "cleaned": 0, "errors": 0}

    def warn(msg: str):
        logger.warning(msg)
        if notify_callback:
            notify_callback(msg)

    search_dir = os.path.join(
        os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
        "Microsoft", "Search", "Data", "Applications", "Windows"
    )
    search_db = os.path.join(search_dir, "Windows.edb")

    if dry_run:
        if os.path.exists(search_db):
            result["cleaned"] += 1
        return result

    if not os.path.exists(search_db):
        return result

    if not _is_admin():
        warn("重建 Windows Search 索引需要管理员权限，当前进程不是管理员，已跳过。")
        result["errors"] += 1
        return result

    stopped = False
    try:
        ok, output = _run_sc_command("stop", "WSearch")
        if not ok:
            warn(f"停止 Windows Search 服务失败: {output}")
            result["errors"] += 1
            return result

        stopped = _wait_for_service_state("WSearch", "STOPPED", timeout_seconds=20)
        if not stopped:
            warn("Windows Search 服务未能在超时前停止")
            result["errors"] += 1
            return result

        try:
            os.remove(search_db)
            result["cleaned"] += 1
        except FileNotFoundError:
            pass
        except Exception as e:
            warn(f"删除 Windows.edb 失败: {e}")
            result["errors"] += 1

        # 一并清理同目录下的日志/检查点文件，减少旧索引残留。
        try:
            for entry in os.listdir(search_dir):
                entry_lower = entry.lower()
                if entry_lower == "windows.edb":
                    continue
                if not (
                    entry_lower.startswith("edb")
                    or entry_lower.endswith(".log")
                    or entry_lower.endswith(".jrs")
                    or entry_lower.endswith(".chk")
                ):
                    continue

                path = os.path.join(search_dir, entry)
                if not os.path.isfile(path):
                    continue

                try:
                    os.remove(path)
                    result["cleaned"] += 1
                except FileNotFoundError:
                    continue
                except Exception as e:
                    warn(f"删除索引辅助文件失败 {path}: {e}")
                    result["errors"] += 1
        except Exception as e:
            warn(f"枚举索引目录失败: {e}")
            result["errors"] += 1

    finally:
        if stopped:
            ok, output = _run_sc_command("start", "WSearch")
            if not ok:
                warn(f"启动 Windows Search 服务失败: {output}")
                result["errors"] += 1
            else:
                _wait_for_service_state("WSearch", "RUNNING", timeout_seconds=20)

    return result


def _clean_prefetch_files(dry_run: bool, notify_callback: ProgressCallback = None) -> CleanerStats:
    """清理文档相关程序的 Prefetch 执行痕迹。"""
    result: CleanerStats = {"category": "Prefetch 执行痕迹", "cleaned": 0, "errors": 0}

    def warn(msg: str):
        logger.warning(msg)
        if notify_callback:
            notify_callback(msg)

    prefetch_dir = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "Prefetch")
    if not os.path.isdir(prefetch_dir):
        return result

    office_prefixes = (
        "WINWORD",
        "EXCEL",
        "POWERPNT",
        "MSACCESS",
        "OUTLOOK",
        "ONENOTE",
        "WPS",
        "ET",
        "WPP",
        "ACRORD32",
        "ACROBAT",
        "FOXITREADER",
        "SUMATRAPDF",
        "NOTEPAD",
        "NOTEPAD++",
    )

    try:
        for entry in os.listdir(prefetch_dir):
            entry_upper = entry.upper()
            if not entry_upper.endswith(".PF"):
                continue
            if not any(entry_upper.startswith(prefix) for prefix in office_prefixes):
                continue

            path = os.path.join(prefetch_dir, entry)
            if not os.path.isfile(path):
                continue

            if dry_run:
                result["cleaned"] += 1
                continue

            try:
                os.remove(path)
                result["cleaned"] += 1
            except FileNotFoundError:
                continue
            except PermissionError:
                warn(f"Prefetch 文件被占用或权限不足: {path}")
                result["errors"] += 1
            except OSError as e:
                warn(f"删除 Prefetch 文件失败 {path}: {e}")
                result["errors"] += 1
    except PermissionError:
        warn(f"无权访问 Prefetch 目录: {prefetch_dir}")
        result["errors"] += 1

    return result


def clean_system_traces(
    dry_run: bool = True,
    clean_thumbcache_: bool = True,
    clean_search_index_: bool = False,
    clean_prefetch_: bool = True,
    progress_callback: ProgressCallback = None,
) -> CleanSummary:
    """执行系统缓存清理。"""
    import time

    start_time = time.time()
    summary = CleanSummary(dry_run=dry_run)

    def notify(msg: str):
        if progress_callback:
            progress_callback(msg)
        logger.info(msg)

    mode = "模拟" if dry_run else "实际"
    notify(f"开始{mode}清理系统缓存...")

    if clean_thumbcache_:
        notify("正在处理缩略图缓存...")
        result = _clean_thumbcache_files(dry_run=dry_run, notify_callback=notify)
        summary.add_result(CleanResult(
            category=str(result.get("category", "缩略图缓存")),
            cleaned=int(result.get("cleaned", 0)),
            errors=int(result.get("errors", 0)),
        ))

    if clean_search_index_:
        notify("正在重建 Windows Search 索引...")
        result = _clean_windows_search_index(dry_run=dry_run, notify_callback=notify)
        summary.add_result(CleanResult(
            category=str(result.get("category", "Windows Search 索引")),
            cleaned=int(result.get("cleaned", 0)),
            errors=int(result.get("errors", 0)),
        ))

    if clean_prefetch_:
        notify("正在清理 Prefetch 执行痕迹...")
        result = _clean_prefetch_files(dry_run=dry_run, notify_callback=notify)
        summary.add_result(CleanResult(
            category=str(result.get("category", "Prefetch 执行痕迹")),
            cleaned=int(result.get("cleaned", 0)),
            errors=int(result.get("errors", 0)),
        ))

    summary.duration_seconds = time.time() - start_time
    notify(f"\n{mode}系统缓存清理完成！共处理 {summary.total_cleaned} 项，错误 {summary.total_errors} 项")
    return summary


# ============================================================
# U盘/可移动驱动器痕迹专项清理
# ============================================================

def clean_removable_traces(
    traces: List[Any],  # List[TraceItem]
    dry_run: bool = True,
    backup_dir: Optional[str] = None,
    progress_callback: ProgressCallback = None,
) -> CleanSummary:
    """
    清理可移动驱动器（U盘等）相关的痕迹
    
    这是基于 trace_analyzer 分析结果的定向清理：
    - 只清理 is_removable=True 的痕迹
    - 按痕迹的 location 字段定向删除
    
    Args:
        traces: 要清理的痕迹列表（应传入 result.removable_traces）
        dry_run: 模拟运行，不实际删除（默认 True）
        backup_dir: 注册表备份目录
        progress_callback: 进度回调函数
    
    Returns:
        CleanSummary: 清理结果汇总
    """
    import time
    start_time = time.time()
    
    if backup_dir is None:
        backup_dir = BACKUP_DIR
    os.makedirs(backup_dir, exist_ok=True)
    
    summary = CleanSummary(dry_run=dry_run)
    
    def notify(msg: str):
        if progress_callback:
            progress_callback(msg)
        logger.info(msg)
    
    mode = "模拟" if dry_run else "实际"
    # 去重：Jump List / Recent 常会出现大量重复记录（同一容器反复命中）
    unique_registry: Dict[str, Any] = {}
    unique_files: Dict[str, Any] = {}
    browser_count = 0
    unknown_count = 0
    
    for trace in traces:
        source = trace.source
        location = trace.location
        if source == "registry":
            unique_registry[location] = trace
        elif source in ("recent", "jumplist"):
            unique_files[location] = trace
        elif source == "browser":
            browser_count += 1
        else:
            unknown_count += 1
    
    total_ops = len(unique_registry) + len(unique_files)
    notify(
        f"开始{mode}清理U盘痕迹：原始 {len(traces)} 条，"
        f"去重后待处理 {total_ops} 项（注册表 {len(unique_registry)}，文件 {len(unique_files)}）..."
    )
    if browser_count:
        notify(f"浏览器相关 {browser_count} 条（当前专项清理暂不处理数据库记录）")
    if unknown_count:
        notify(f"未知来源 {unknown_count} 条（已跳过）")

    # 按来源分类统计
    registry_cleaned = 0
    registry_errors = 0
    filesystem_cleaned = 0
    filesystem_errors = 0
    
    # 分阶段处理并节流日志，避免 UI 因大量日志更新看起来卡住
    if unique_registry:
        notify(f"处理注册表项（{len(unique_registry)}）...")
    for index, trace in enumerate(unique_registry.values(), start=1):
        try:
            success = _clean_registry_trace(trace, dry_run, backup_dir)
            if success:
                registry_cleaned += 1
            else:
                registry_errors += 1
        except Exception as e:
            logger.error(f"清理注册表痕迹失败 {trace.location}: {e}")
            registry_errors += 1

        if index == 1 or index % 25 == 0 or index == len(unique_registry):
            notify(f"  [注册表] 进度 {index}/{len(unique_registry)}")

    if unique_files:
        notify(f"处理文件痕迹项（{len(unique_files)}）...")
    for index, trace in enumerate(unique_files.values(), start=1):
        try:
            success = _clean_file_trace(trace.location, dry_run)
            if success:
                filesystem_cleaned += 1
            else:
                filesystem_errors += 1
        except Exception as e:
            logger.error(f"清理文件痕迹失败 {trace.location}: {e}")
            filesystem_errors += 1

        if index == 1 or index % 25 == 0 or index == len(unique_files):
            notify(f"  [文件] 进度 {index}/{len(unique_files)}")
    
    # 汇总结果
    if registry_cleaned > 0 or registry_errors > 0:
        summary.add_result(CleanResult(
            category="U盘痕迹-注册表",
            cleaned=registry_cleaned,
            errors=registry_errors,
        ))
    
    if filesystem_cleaned > 0 or filesystem_errors > 0:
        summary.add_result(CleanResult(
            category="U盘痕迹-文件系统",
            cleaned=filesystem_cleaned,
            errors=filesystem_errors,
        ))
    
    summary.duration_seconds = time.time() - start_time
    notify(
        f"\n{mode}清理U盘痕迹完成！共清理 {summary.total_cleaned} 项，错误 {summary.total_errors} 项"
        f"（原始 {len(traces)} 条，去重后 {total_ops} 项）"
    )
    
    return summary


def _clean_registry_trace(trace: Any, dry_run: bool, backup_dir: str) -> bool:
    """
    清理单条注册表痕迹
    
    Args:
        trace: TraceItem 对象
        dry_run: 模拟运行
        backup_dir: 备份目录
    
    Returns:
        成功返回 True
    """
    location = trace.location
    
    # 解析 location 字符串
    # 格式: "HKU\S-1-5-21-xxx\Software\...\ValueName" 或
    #       "HKCU\Software\...\ValueName"
    
    # 尝试识别根键
    if location.startswith("HKU\\"):
        # 用户注册表
        parts = location[4:].split("\\", 1)
        if len(parts) < 2:
            return False
        sid = parts[0]
        rest = parts[1]
        
        # 分离键路径和值名
        # 对于 RecentDocs，整个子键需要删除
        # 对于 MRU，可能需要删除特定值
        
        # 找出值名（如果有）
        if "\\Item " in rest or "\\MRUListEx" in rest:
            # 这是一个值，需要删除值
            key_path, value_name = rest.rsplit("\\", 1)
            return _delete_registry_value_by_sid(sid, key_path, value_name, dry_run, backup_dir)
        else:
            # 这是一个键，需要删除键
            return _delete_registry_key_by_sid(sid, rest, dry_run, backup_dir)
    
    elif location.startswith("HKCU\\"):
        rest = location[5:]
        if "\\Item " in rest or "\\MRUListEx" in rest:
            key_path, value_name = rest.rsplit("\\", 1)
            return _delete_registry_value_hkcu(key_path, value_name, dry_run, backup_dir)
        else:
            return _delete_registry_key_hkcu(rest, dry_run, backup_dir)
    
    return False


def _delete_registry_value_by_sid(sid: str, key_path: str, value_name: str, 
                                   dry_run: bool, backup_dir: str) -> bool:
    """通过 SID 删除注册表值"""
    import winreg
    
    try:
        full_key = f"{sid}\\{key_path}"
        key = winreg.OpenKey(winreg.HKEY_USERS, full_key, 0, 
                             winreg.KEY_READ | winreg.KEY_WRITE)
        
        if dry_run:
            winreg.CloseKey(key)
            return True
        
        winreg.DeleteValue(key, value_name)
        winreg.CloseKey(key)
        return True
    
    except FileNotFoundError:
        return True  # 已不存在，视为成功
    except PermissionError:
        logger.warning(f"权限不足，无法删除注册表值: {key_path}\\{value_name}")
        return False
    except Exception as e:
        logger.error(f"删除注册表值失败: {e}")
        return False


def _delete_registry_key_by_sid(sid: str, key_path: str, 
                                 dry_run: bool, backup_dir: str) -> bool:
    """通过 SID 删除注册表键"""
    import winreg
    
    try:
        full_key = f"{sid}\\{key_path}"
        
        if dry_run:
            # 检查键是否存在
            try:
                key = winreg.OpenKey(winreg.HKEY_USERS, full_key, 0, winreg.KEY_READ)
                winreg.CloseKey(key)
                return True
            except FileNotFoundError:
                return True
        
        # 实际删除
        winreg.DeleteKey(winreg.HKEY_USERS, full_key)
        return True
    
    except FileNotFoundError:
        return True
    except PermissionError:
        logger.warning(f"权限不足，无法删除注册表键: {key_path}")
        return False
    except Exception as e:
        logger.error(f"删除注册表键失败: {e}")
        return False


def _delete_registry_value_hkcu(key_path: str, value_name: str, 
                                 dry_run: bool, backup_dir: str) -> bool:
    """删除 HKCU 下的注册表值"""
    import winreg
    
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, 
                             winreg.KEY_READ | winreg.KEY_WRITE)
        
        if dry_run:
            winreg.CloseKey(key)
            return True
        
        winreg.DeleteValue(key, value_name)
        winreg.CloseKey(key)
        return True
    
    except FileNotFoundError:
        return True
    except PermissionError:
        logger.warning(f"权限不足，无法删除注册表值: {key_path}\\{value_name}")
        return False
    except Exception as e:
        logger.error(f"删除注册表值失败: {e}")
        return False


def _delete_registry_key_hkcu(key_path: str, dry_run: bool, backup_dir: str) -> bool:
    """删除 HKCU 下的注册表键"""
    import winreg
    
    try:
        if dry_run:
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ)
                winreg.CloseKey(key)
                return True
            except FileNotFoundError:
                return True
        
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
        return True
    
    except FileNotFoundError:
        return True
    except PermissionError:
        logger.warning(f"权限不足，无法删除注册表键: {key_path}")
        return False
    except Exception as e:
        logger.error(f"删除注册表键失败: {e}")
        return False


def _clean_file_trace(filepath: str, dry_run: bool) -> bool:
    """
    清理文件系统痕迹（删除 .lnk 文件等）
    
    Args:
        filepath: 文件路径
        dry_run: 模拟运行
    
    Returns:
        成功返回 True
    """
    try:
        if not os.path.exists(filepath):
            return True  # 已不存在
        
        if dry_run:
            return True
        
        os.remove(filepath)
        return True
    
    except PermissionError:
        logger.warning(f"权限不足，无法删除文件: {filepath}")
        return False
    except Exception as e:
        logger.error(f"删除文件失败 {filepath}: {e}")
        return False


# ============================================================
# 测试入口
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S"
    )
    
    from doc_extensions import collect_extensions, get_default_groups
    
    print("痕迹清理模块测试（模拟运行）")
    print("=" * 50)
    
    extensions = collect_extensions(get_default_groups())
    print(f"扩展名数量: {len(extensions)}")
    
    summary = clean_traces(
        extensions=extensions,
        dry_run=True,  # 模拟运行
        progress_callback=print
    )
    
    print("\n清理结果:")
    for r in summary.results:
        print(f"  [{r.category}] 清理: {r.cleaned}, 错误: {r.errors}")
    
    print(f"\n总计: 清理 {summary.total_cleaned} 项, 错误 {summary.total_errors} 项")
    print(f"耗时: {summary.duration_seconds:.2f} 秒")
