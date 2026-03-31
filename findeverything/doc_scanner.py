"""
DocInventory - 文件系统扫描器

功能：
- 按扩展名组扫描指定目录下的所有文档文件
- 收集文件元数据（路径、大小、时间戳）
- 支持排除模式（如 node_modules、.git）
- 跳过符号链接和重解析点（安全防护）
"""

import os
import string
import ctypes
import stat
import logging
from pathlib import Path
from datetime import datetime
from typing import List, Set, FrozenSet, Dict, Any, Optional, Callable, Iterator
from dataclasses import dataclass, field

from doc_extensions import (
    EXTENSION_GROUPS,
    collect_extensions,
    get_default_groups,
    get_group_for_extension,
)


logger = logging.getLogger(__name__)


# ============================================================
# 数据结构
# ============================================================

@dataclass
class FileInfo:
    """扫描到的文件信息"""
    path: str
    filename: str
    extension: str
    group: str
    size_bytes: int
    created: Optional[datetime]
    modified: Optional[datetime]
    accessed: Optional[datetime]
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典，便于序列化"""
        return {
            "path": self.path,
            "filename": self.filename,
            "extension": self.extension,
            "group": self.group,
            "size_bytes": self.size_bytes,
            "created": self.created.isoformat() if self.created else None,
            "modified": self.modified.isoformat() if self.modified else None,
            "accessed": self.accessed.isoformat() if self.accessed else None,
        }


@dataclass
class ScanResult:
    """扫描结果汇总"""
    files: List[FileInfo] = field(default_factory=list)
    total_size: int = 0
    scanned_dirs: int = 0
    skipped_dirs: int = 0
    permission_errors: int = 0
    errors: List[str] = field(default_factory=list)
    scan_time_seconds: float = 0.0
    
    def add_file(self, file_info: FileInfo):
        """添加扫描到的文件"""
        self.files.append(file_info)
        self.total_size += file_info.size_bytes
    
    def summary(self) -> Dict[str, Any]:
        """返回摘要统计"""
        # 按分组统计
        by_group: Dict[str, int] = {}
        for f in self.files:
            by_group[f.group] = by_group.get(f.group, 0) + 1
        
        return {
            "total_files": len(self.files),
            "total_size_bytes": self.total_size,
            "total_size_mb": round(self.total_size / (1024 * 1024), 2),
            "scanned_dirs": self.scanned_dirs,
            "skipped_dirs": self.skipped_dirs,
            "permission_errors": self.permission_errors,
            "error_count": len(self.errors),
            "scan_time_seconds": round(self.scan_time_seconds, 2),
            "by_group": by_group,
        }


# ============================================================
# 默认配置
# ============================================================

# 默认扫描目录（用户目录下的常见位置）
def get_default_scan_dirs() -> List[str]:
    """获取默认扫描目录列表"""
    user_home = os.path.expanduser("~")
    candidates = [
        os.path.join(user_home, "Desktop"),
        os.path.join(user_home, "Downloads"),
        os.path.join(user_home, "Documents"),
        os.path.join(user_home, "OneDrive"),
        os.path.join(user_home, "OneDrive - Personal"),
    ]
    # 只返回存在的目录
    return [d for d in candidates if os.path.isdir(d)]


def _get_drive_type(drive_root: str) -> int:
    """获取驱动器类型（Windows GetDriveTypeW）。"""
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(drive_root)
    except Exception:
        return 0


def get_available_drives(
    include_types: Optional[Set[int]] = None,
) -> List[str]:
    """
    获取当前可用驱动器列表（按盘符升序）。

    默认包含：
      - DRIVE_REMOVABLE (2)
      - DRIVE_FIXED (3)
      - DRIVE_CDROM (5)
      - DRIVE_RAMDISK (6)
    """
    if include_types is None:
        include_types = {2, 3, 5, 6}

    drives: List[str] = []
    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if not os.path.exists(drive):
            continue

        drive_type = _get_drive_type(drive)
        # 无法识别类型时，保守纳入
        if drive_type == 0 or drive_type in include_types:
            drives.append(drive)

    return sorted(set(drives))


def get_non_system_drives(
    include_types: Optional[Set[int]] = None,
) -> List[str]:
    """获取所有非系统盘（默认含固定盘/可移动盘/光驱/RAM 盘）。"""
    system_drive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\/")
    system_root = f"{system_drive}\\"
    return [d for d in get_available_drives(include_types=include_types) if d.upper() != system_root]


# 默认排除目录名（不递归进入）
DEFAULT_EXCLUDE_DIRS: Set[str] = {
    "node_modules",
    ".git",
    ".svn",
    ".hg",
    "__pycache__",
    ".venv",
    "venv",
    ".idea",
    ".vscode",
    "AppData",
    "$RECYCLE.BIN",
    "System Volume Information",
}


# ============================================================
# 扫描器核心
# ============================================================

def is_reparse_point(path: str) -> bool:
    """检测路径是否为重解析点/符号链接（Windows 安全防护）"""
    try:
        # Windows 重解析点检测
        attrs = os.lstat(path).st_file_attributes
        FILE_ATTRIBUTE_REPARSE_POINT = 0x400
        return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
    except (AttributeError, OSError):
        # 非 Windows 或无法获取属性时，检查是否为符号链接
        return os.path.islink(path)


def scan_directory(
    directories: List[str],
    extensions: FrozenSet[str],
    exclude_dirs: Optional[Set[str]] = None,
    progress_callback: Optional[Callable[[str, int], None]] = None,
) -> ScanResult:
    """
    扫描指定目录下的所有匹配文件
    
    Args:
        directories: 要扫描的目录列表
        extensions: 要匹配的扩展名集合（带点，如 '.doc'）
        exclude_dirs: 要排除的目录名集合
        progress_callback: 进度回调 (当前路径, 已扫描文件数)
    
    Returns:
        ScanResult: 扫描结果
    """
    import time
    start_time = time.time()
    
    result = ScanResult()
    exclude = exclude_dirs or DEFAULT_EXCLUDE_DIRS
    extensions_lower = frozenset(ext.lower() for ext in extensions)
    
    for base_dir in directories:
        if not os.path.isdir(base_dir):
            result.errors.append(f"目录不存在: {base_dir}")
            continue
        
        # 检查基目录是否为重解析点
        if is_reparse_point(base_dir):
            result.errors.append(f"跳过重解析点: {base_dir}")
            result.skipped_dirs += 1
            continue
        
        try:
            for root, dirs, files in os.walk(base_dir, topdown=True):
                result.scanned_dirs += 1
                
                # 过滤要排除的目录（原地修改 dirs 列表）
                dirs[:] = [
                    d for d in dirs
                    if d not in exclude and not is_reparse_point(os.path.join(root, d))
                ]
                
                for filename in files:
                    filepath = os.path.join(root, filename)
                    
                    # 获取扩展名
                    _, ext = os.path.splitext(filename)
                    ext_lower = ext.lower()
                    
                    # 检查是否匹配
                    if ext_lower not in extensions_lower:
                        continue
                    
                    # 跳过符号链接文件
                    if is_reparse_point(filepath):
                        continue
                    
                    try:
                        stat_info = os.stat(filepath)
                        
                        file_info = FileInfo(
                            path=filepath,
                            filename=filename,
                            extension=ext_lower,
                            group=get_group_for_extension(ext_lower),
                            size_bytes=stat_info.st_size,
                            created=_safe_datetime(stat_info.st_ctime),
                            modified=_safe_datetime(stat_info.st_mtime),
                            accessed=_safe_datetime(stat_info.st_atime),
                        )
                        result.add_file(file_info)
                        
                        # 进度回调
                        if progress_callback:
                            progress_callback(filepath, len(result.files))
                            
                    except PermissionError:
                        result.permission_errors += 1
                    except OSError as e:
                        result.errors.append(f"读取失败: {filepath} - {e}")
                        
        except PermissionError:
            result.permission_errors += 1
            result.errors.append(f"无权访问目录: {base_dir}")
        except Exception as e:
            result.errors.append(f"扫描异常: {base_dir} - {e}")
    
    result.scan_time_seconds = time.time() - start_time
    return result


def _safe_datetime(timestamp: float) -> Optional[datetime]:
    """安全转换时间戳为 datetime"""
    try:
        return datetime.fromtimestamp(timestamp)
    except (ValueError, OSError):
        return None


# ============================================================
# 便捷函数
# ============================================================

def quick_scan(
    groups: Optional[List[str]] = None,
    directories: Optional[List[str]] = None,
    progress_callback: Optional[Callable[[str, int], None]] = None,
) -> ScanResult:
    """
    快速扫描（使用默认配置）
    
    Args:
        groups: 要扫描的扩展名组列表，None 则使用默认组
        directories: 要扫描的目录列表，None 则使用默认目录
        progress_callback: 进度回调
    
    Returns:
        ScanResult: 扫描结果
    """
    selected_groups = groups or get_default_groups()
    extensions = collect_extensions(selected_groups)

    if directories:
        scan_dirs = directories
    else:
        non_system_drives = get_non_system_drives()
        scan_dirs = get_default_scan_dirs() + non_system_drives
        if not non_system_drives:
            system_drive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\/")
            scan_dirs.append(f"{system_drive}\\")

        # 去重并保持顺序
        seen = set()
        dedup_scan_dirs: List[str] = []
        for d in scan_dirs:
            if d not in seen and os.path.isdir(d):
                seen.add(d)
                dedup_scan_dirs.append(d)
        scan_dirs = dedup_scan_dirs
    
    return scan_directory(
        directories=scan_dirs,
        extensions=extensions,
        progress_callback=progress_callback,
    )


def get_all_local_drives() -> List[str]:
    """获取所有当前可用驱动器（含固定盘/可移动盘/光驱/RAM 盘）。"""
    return get_available_drives()


# ============================================================
# 测试入口
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    print("DocInventory 文件扫描器测试")
    print("=" * 50)
    
    # 显示默认扫描目录
    default_dirs = get_default_scan_dirs()
    print(f"默认扫描目录: {default_dirs}")
    
    # 显示默认扩展名组
    default_groups = get_default_groups()
    print(f"默认扩展名组: {default_groups}")
    
    # 执行快速扫描
    print("\n开始扫描...")
    
    def on_progress(path: str, count: int):
        if count % 100 == 0:
            print(f"  已扫描 {count} 个文件...")
    
    result = quick_scan(progress_callback=on_progress)
    
    # 显示结果
    summary = result.summary()
    print("\n扫描完成!")
    print(f"  总文件数: {summary['total_files']}")
    print(f"  总大小: {summary['total_size_mb']} MB")
    print(f"  扫描目录数: {summary['scanned_dirs']}")
    print(f"  耗时: {summary['scan_time_seconds']} 秒")
    print(f"  权限错误: {summary['permission_errors']}")
    
    if summary['by_group']:
        print("\n按分组统计:")
        for group, count in sorted(summary['by_group'].items()):
            print(f"  {group}: {count}")
