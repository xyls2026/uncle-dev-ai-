"""
DocInventory - 痕迹分析器

功能：
- 分析文档在系统各位置留下的痕迹（只读操作）
- 支持注册表/文件系统/浏览器三类痕迹源
- 生成结构化的痕迹报告
- 支持与文件扫描结果交叉关联

设计原则：
- 只读操作，绝不修改任何数据
- 安全防护：跳过符号链接/重解析点
- 权限不足时跳过并记录，不中断
"""

import os
import winreg
import sqlite3
import struct
import logging
import subprocess
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Set, FrozenSet, Optional, Any, Tuple
from dataclasses import dataclass, field

from doc_extensions import collect_extensions, get_default_groups
from user_enum import get_all_user_profiles, get_all_user_sids, UserProfile

logger = logging.getLogger(__name__)


# ============================================================
# 可移动驱动器检测
# ============================================================

# Windows 驱动器类型常量
DRIVE_UNKNOWN = 0
DRIVE_NO_ROOT_DIR = 1
DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
DRIVE_REMOTE = 4
DRIVE_CDROM = 5
DRIVE_RAMDISK = 6

# 缓存已检测的驱动器信息
_removable_drives_cache: Optional[Set[str]] = None
_fixed_drives_cache: Optional[Set[str]] = None


def _get_usb_logical_drives() -> Set[str]:
    """
    获取 USB 接口磁盘对应的盘符（小写）

    说明：
    - 很多移动硬盘会被 Windows 标记为 DRIVE_FIXED，而不是 DRIVE_REMOVABLE。
    - 这里通过 WMI 关联查询 USB 磁盘 -> 分区 -> 逻辑盘，补足这类情况。
    """
    drives: Set[str] = set()

    ps_cmd = r"""
$ErrorActionPreference = 'SilentlyContinue'
$usbDisks = Get-CimInstance Win32_DiskDrive | Where-Object { $_.InterfaceType -eq 'USB' }
foreach ($disk in $usbDisks) {
    $parts = Get-CimAssociatedInstance -InputObject $disk -ResultClassName Win32_DiskPartition
    foreach ($part in $parts) {
        $letters = Get-CimAssociatedInstance -InputObject $part -ResultClassName Win32_LogicalDisk | Select-Object -ExpandProperty DeviceID
        foreach ($letter in $letters) {
            $letter
        }
    }
}
"""

    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if completed.returncode != 0:
            return drives

        for raw in completed.stdout.splitlines():
            token = raw.strip()
            if len(token) >= 2 and token[1] == ":":
                drives.add(token[0].lower())
    except Exception as e:
        logger.debug(f"USB 盘符检测（WMI）失败: {e}")

    return drives


def _get_removable_drives() -> Set[str]:
    """
    获取所有可移动驱动器盘符（小写，如 {'d', 'e', 'f'}）
    
    使用 Windows API GetDriveTypeW 检测驱动器类型
    """
    global _removable_drives_cache
    
    if _removable_drives_cache is not None:
        return _removable_drives_cache
    
    removable: Set[str] = set()
    
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        
        # 获取所有驱动器的位掩码
        drives_bitmask = kernel32.GetLogicalDrives()
        
        for i in range(26):  # A-Z
            if drives_bitmask & (1 << i):
                drive_letter = chr(ord('A') + i)
                drive_path = f"{drive_letter}:\\"
                
                drive_type = kernel32.GetDriveTypeW(drive_path)
                
                if drive_type == DRIVE_REMOVABLE:
                    removable.add(drive_letter.lower())
                    logger.debug(f"检测到可移动驱动器: {drive_letter}:")
                elif drive_type == DRIVE_CDROM:
                    removable.add(drive_letter.lower())
                    logger.debug(f"检测到光驱: {drive_letter}:")
    
    except Exception as e:
        logger.warning(f"获取可移动驱动器失败: {e}")

    # 补充 USB 接口但被系统标记为固定磁盘的移动硬盘
    usb_drives = _get_usb_logical_drives()
    if usb_drives:
        removable.update(usb_drives)
        logger.debug(f"检测到 USB 接口驱动器: {sorted(usb_drives)}")
    
    _removable_drives_cache = removable
    return removable


def _get_fixed_drives() -> Set[str]:
    """获取当前系统中固定磁盘盘符（小写，如 {'c', 'd'}）"""
    global _fixed_drives_cache

    if _fixed_drives_cache is not None:
        return _fixed_drives_cache

    fixed: Set[str] = set()
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        drives_bitmask = kernel32.GetLogicalDrives()

        for i in range(26):
            if drives_bitmask & (1 << i):
                drive_letter = chr(ord('A') + i)
                drive_path = f"{drive_letter}:\\"
                drive_type = kernel32.GetDriveTypeW(drive_path)
                if drive_type == DRIVE_FIXED:
                    fixed.add(drive_letter.lower())
    except Exception as e:
        logger.debug(f"获取固定磁盘失败: {e}")

    _fixed_drives_cache = fixed
    return fixed


def _clear_removable_drives_cache():
    """清除可移动驱动器缓存（用于重新检测）"""
    global _removable_drives_cache, _fixed_drives_cache
    _removable_drives_cache = None
    _fixed_drives_cache = None


def is_removable_path(path: Optional[str], include_historical: bool = True) -> bool:
    """
    检查路径是否属于“U盘/外接盘痕迹”

     规则：
    1) 当前可确认是可移动盘或 USB 盘 -> True
     2) include_historical=True 时：
         当前未挂载但盘符不是本机固定盘（且非系统盘）-> 视为历史外接盘痕迹 True
       （用于“未插盘也应能看到历史痕迹”的场景）
    
    Args:
        path: 文件路径，如 "E:\\工作文档\\报告.docx"
    
    Returns:
        True 如果路径在可移动驱动器上
    """
    if not path:
        return False
    
    # 提取盘符
    path = path.strip()
    if len(path) >= 2 and path[1] == ':':
        drive_letter = path[0].lower()
        removable_drives = _get_removable_drives()
        if drive_letter in removable_drives:
            return True

        # 严格模式：仅识别当前已连接的可移动/USB 驱动器
        if not include_historical:
            return False

        # 历史模式：非系统盘、且当前不是已确认的固定磁盘 -> 视为潜在外接盘痕迹
        # 这样可以避免把本机数据盘（如 D:）误判为 U 盘痕迹
        system_drive = os.environ.get("SystemDrive", "C:").strip().lower()
        system_drive_letter = system_drive[0] if len(system_drive) >= 1 else "c"

        if drive_letter == system_drive_letter:
            return False

        # 如果该盘符当前是本机固定盘，不算外接盘痕迹
        fixed_drives = _get_fixed_drives()
        if drive_letter in fixed_drives:
            return False

        return True
    
    return False


# ============================================================
# 数据结构
# ============================================================

@dataclass
class TraceItem:
    """单条痕迹记录"""
    source: str           # 痕迹来源 (registry/recent/jumplist/browser/recycle)
    category: str         # 具体类别 (RecentDocs/OpenSaveMRU/Chrome/...)
    path: str             # 痕迹中记录的文件路径
    extension: str        # 扩展名
    username: str         # 所属用户
    location: str         # 痕迹存储位置（注册表键/文件路径等）
    exists: bool = True   # 指向的文件是否存在（幽灵痕迹检测）
    is_removable: bool = False  # 路径是否在可移动驱动器上（U盘等）
    extra: Dict[str, Any] = field(default_factory=dict)  # 额外信息
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "category": self.category,
            "path": self.path,
            "extension": self.extension,
            "username": self.username,
            "location": self.location,
            "exists": self.exists,
            "is_removable": self.is_removable,
            "extra": self.extra,
        }


@dataclass
class TraceAnalysisResult:
    """痕迹分析结果汇总"""
    traces: List[TraceItem] = field(default_factory=list)
    ghost_traces: List[TraceItem] = field(default_factory=list)  # 指向不存在文件的痕迹
    removable_traces: List[TraceItem] = field(default_factory=list)  # 可移动驱动器痕迹
    removable_mode: str = "history"  # strict|history
    errors: List[str] = field(default_factory=list)
    analysis_time_seconds: float = 0.0
    
    def add_trace(self, trace: TraceItem):
        """添加痕迹（自动设置 is_removable 标志）"""
        # 自动检测是否为可移动驱动器路径
        include_historical = self.removable_mode != "strict"
        trace.is_removable = is_removable_path(trace.path, include_historical=include_historical)
        
        self.traces.append(trace)
        if not trace.exists:
            self.ghost_traces.append(trace)
        if trace.is_removable:
            self.removable_traces.append(trace)
    
    def summary(self) -> Dict[str, Any]:
        """返回摘要统计"""
        by_source: Dict[str, int] = {}
        by_category: Dict[str, int] = {}
        by_user: Dict[str, int] = {}
        
        for t in self.traces:
            by_source[t.source] = by_source.get(t.source, 0) + 1
            by_category[t.category] = by_category.get(t.category, 0) + 1
            by_user[t.username] = by_user.get(t.username, 0) + 1
        
        return {
            "total_traces": len(self.traces),
            "ghost_traces": len(self.ghost_traces),
            "removable_traces": len(self.removable_traces),
            "removable_mode": self.removable_mode,
            "error_count": len(self.errors),
            "analysis_time_seconds": round(self.analysis_time_seconds, 2),
            "by_source": by_source,
            "by_category": by_category,
            "by_user": by_user,
        }


# ============================================================
# 注册表痕迹分析
# ============================================================

def _analyze_registry_mru_key(
    hive, base_key: str, category: str, username: str,
    extensions: FrozenSet[str], result: TraceAnalysisResult
):
    """分析单个 MRU 注册表键"""
    try:
        key = winreg.OpenKey(hive, base_key, 0, winreg.KEY_READ)
    except (FileNotFoundError, PermissionError):
        return
    except Exception as e:
        result.errors.append(f"无法打开注册表键 {base_key}: {e}")
        return
    
    try:
        # 枚举子键（扩展名子键）
        subkeys = []
        i = 0
        while True:
            try:
                subkeys.append(winreg.EnumKey(key, i))
                i += 1
            except OSError:
                break
        
        for subkey_name in subkeys:
            # 检查是否为目标扩展名
            ext_lower = subkey_name.lower()
            if ext_lower.startswith('.') and ext_lower in extensions:
                # 这是一个扩展名子键，包含该类型文件的痕迹
                full_key = f"{base_key}\\{subkey_name}"
                try:
                    ext_key = winreg.OpenKey(key, subkey_name, 0, winreg.KEY_READ)
                    # 枚举值
                    j = 0
                    while True:
                        try:
                            name, data, vtype = winreg.EnumValue(ext_key, j)
                            j += 1
                            
                            # MRUListEx 是索引，跳过
                            if name.lower() == "mrulistex":
                                continue
                            
                            # 尝试解析路径（二进制数据中可能包含路径）
                            file_path = _extract_path_from_mru_value(data, vtype)
                            if file_path:
                                _, ext = os.path.splitext(file_path)
                                exists = os.path.exists(file_path)
                                
                                trace = TraceItem(
                                    source="registry",
                                    category=category,
                                    path=file_path,
                                    extension=ext.lower(),
                                    username=username,
                                    location=full_key,
                                    exists=exists,
                                )
                                result.add_trace(trace)
                        except OSError:
                            break
                    winreg.CloseKey(ext_key)
                except (FileNotFoundError, PermissionError):
                    pass
    finally:
        winreg.CloseKey(key)


def _extract_path_from_mru_value(data: bytes, vtype: int) -> Optional[str]:
    """从 MRU 值中提取文件路径"""
    if vtype == winreg.REG_SZ:
        return data if isinstance(data, str) else data.decode('utf-16le', errors='ignore').strip('\x00')
    
    if vtype == winreg.REG_BINARY and data:
        # 尝试 UTF-16LE 解码
        try:
            text = data.decode('utf-16le', errors='ignore')
            # 查找路径模式 (如 C:\...)
            for part in text.split('\x00'):
                part = part.strip()
                if len(part) > 3 and part[1:3] == ':\\':
                    return part
        except:
            pass
    
    return None


def analyze_registry_traces(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析注册表中的文档痕迹"""
    
    # 当前用户的痕迹
    current_user = os.environ.get("USERNAME", "Unknown")
    
    # RecentDocs
    _analyze_registry_mru_key(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\RecentDocs",
        "RecentDocs",
        current_user,
        extensions,
        result
    )
    
    # OpenSavePidlMRU
    _analyze_registry_mru_key(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\ComDlg32\OpenSavePidlMRU",
        "OpenSaveMRU",
        current_user,
        extensions,
        result
    )
    
    # Office MRU (各版本)
    office_versions = ["16.0", "15.0", "14.0"]
    office_apps = ["Word", "Excel", "PowerPoint"]
    
    for ver in office_versions:
        for app in office_apps:
            mru_key = rf"Software\Microsoft\Office\{ver}\{app}\File MRU"
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, mru_key, 0, winreg.KEY_READ)
                i = 0
                while True:
                    try:
                        name, data, vtype = winreg.EnumValue(key, i)
                        i += 1
                        if name.lower().startswith("item"):
                            # Office MRU 值格式: [F00000000][T...]*path
                            if isinstance(data, str) and '*' in data:
                                path = data.split('*', 1)[-1]
                                _, ext = os.path.splitext(path)
                                if ext.lower() in extensions:
                                    exists = os.path.exists(path)
                                    trace = TraceItem(
                                        source="registry",
                                        category=f"Office {app}",
                                        path=path,
                                        extension=ext.lower(),
                                        username=current_user,
                                        location=mru_key,
                                        exists=exists,
                                    )
                                    result.add_trace(trace)
                    except OSError:
                        break
                winreg.CloseKey(key)
            except (FileNotFoundError, PermissionError):
                pass


# ============================================================
# 文件系统痕迹分析
# ============================================================

def _is_reparse_point(path: str) -> bool:
    """检测是否为重解析点/符号链接"""
    try:
        attrs = os.lstat(path).st_file_attributes
        FILE_ATTRIBUTE_REPARSE_POINT = 0x400
        return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
    except (AttributeError, OSError):
        return os.path.islink(path)


def analyze_recent_files(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析 Recent 文件夹中的 .lnk 快捷方式"""
    
    profiles = get_all_user_profiles()
    if not profiles:
        # 回退到当前用户
        profile_path = os.environ.get("USERPROFILE", os.path.expanduser("~"))
        profiles = [UserProfile("UNKNOWN", profile_path, os.environ.get("USERNAME", "Unknown"))]
    
    for profile in profiles:
        recent_dir = profile.recent_dir
        if not os.path.isdir(recent_dir):
            continue
        
        if _is_reparse_point(recent_dir):
            continue
        
        try:
            for entry in os.listdir(recent_dir):
                if not entry.lower().endswith('.lnk'):
                    continue
                
                filepath = os.path.join(recent_dir, entry)
                if not os.path.isfile(filepath):
                    continue
                
                # 提取原文件扩展名（如 "报告.docx.lnk" → ".docx"）
                name_without_lnk = entry[:-4]
                _, ext = os.path.splitext(name_without_lnk)
                ext_lower = ext.lower()
                
                if ext_lower not in extensions:
                    continue
                
                # 尝试解析快捷方式目标（优先 COM，回退二进制）
                target_path, parse_quality = _parse_lnk_target(filepath)
                
                # 如果完全解析失败，使用文件名作为路径（保留幽灵痕迹）
                display_path = target_path or name_without_lnk
                exists = os.path.exists(target_path) if target_path else False
                
                trace = TraceItem(
                    source="recent",
                    category="Recent .lnk",
                    path=display_path,
                    extension=ext_lower,
                    username=profile.username,
                    location=filepath,
                    exists=exists,
                    extra={
                        "parse_quality": parse_quality,
                        "original_name": name_without_lnk,
                    },
                )
                result.add_trace(trace)
                
        except PermissionError:
            result.errors.append(f"无权访问 Recent 目录: {recent_dir}")
        except Exception as e:
            result.errors.append(f"分析 Recent 目录失败 {recent_dir}: {e}")


def _parse_lnk_com(lnk_path: str) -> Optional[str]:
    """
    使用 Windows Shell COM 解析 .lnk 文件的目标路径（最准确）
    
    Returns:
        目标路径字符串，失败返回 None
    """
    try:
        import pythoncom
        from win32com.shell import shell, shellcon
        
        # 创建 ShellLink 对象
        shell_link = pythoncom.CoCreateInstance(
            shell.CLSID_ShellLink,
            None,
            pythoncom.CLSCTX_INPROC_SERVER,
            shell.IID_IShellLink
        )
        
        # 加载 .lnk 文件
        persist_file = shell_link.QueryInterface(pythoncom.IID_IPersistFile)
        persist_file.Load(lnk_path)
        
        # 获取目标路径
        target_path, _ = shell_link.GetPath(shell.SLGP_UNCPRIORITY)
        
        if target_path and len(target_path) > 3:
            return target_path
    except ImportError:
        # pywin32 未安装，静默失败
        pass
    except Exception:
        # COM 解析失败，静默失败
        pass
    return None


def _parse_lnk_binary(lnk_path: str) -> Optional[str]:
    """
    使用二进制解析 .lnk 文件的目标路径（回退方案）
    
    Returns:
        目标路径字符串，失败返回 None
    """
    try:
        with open(lnk_path, 'rb') as f:
            data = f.read()
        
        import re
        # 简单搜索路径模式
        for encoding in ['utf-16le', 'utf-8', 'gbk']:
            try:
                text = data.decode(encoding, errors='ignore')
                # 查找 C:\... 或 D:\... 模式
                matches = re.findall(r'[A-Z]:\\[^\x00\n\r"<>|]+\.[a-zA-Z0-9]{1,10}', text)
                if matches:
                    return matches[0]
            except:
                continue
    except:
        pass
    return None


def _is_garbled_path(path: str) -> bool:
    """
    检测路径是否包含乱码（疑似解析错误）
    
    判断标准：
    - 包含替换字符 U+FFFD
    - 包含"异常字符"：非 ASCII、非 CJK、非日韩文、非常见符号的字符
    - 连续出现多个这类异常字符则判定为乱码
    
    Returns:
        True 表示疑似乱码
    """
    if not path:
        return True
    
    # 替换字符
    if '\ufffd' in path or '�' in path:
        return True
    
    # 检查整个路径（包括目录名，乱码可能出现在任何位置）
    # 但排除盘符部分 (如 C:\)
    check_text = path[3:] if len(path) > 3 and path[1:3] == ':\\' else path
    
    # 统计"异常字符"数量
    # 正常字符包括：ASCII、CJK 中文、常用标点、日韩文
    # 异常字符：Latin Extended、IPA、Hebrew、Arabic、Syriac、NKo 等（常见于编码错误）
    suspicious_count = 0
    cjk_count = 0
    
    for c in check_text:
        cp = ord(c)
        
        # CJK 中文
        if 0x4E00 <= cp <= 0x9FFF:
            cjk_count += 1
            continue
        
        # CJK 扩展区
        if 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x2A6DF:
            cjk_count += 1
            continue
        
        # 日文假名
        if 0x3040 <= cp <= 0x30FF:
            continue
        
        # 韩文
        if 0xAC00 <= cp <= 0xD7AF:
            continue
        
        # ASCII 可打印字符
        if 0x0020 <= cp <= 0x007E:
            continue
        
        # CJK 符号和标点
        if 0x3000 <= cp <= 0x303F:
            continue
        
        # 全角字符
        if 0xFF00 <= cp <= 0xFFEF:
            continue
        
        # 常用 Unicode 标点（中文文件名中合法出现）
        # 通用标点：破折号、弯引号、省略号、连字符等 (U+2000-U+206F)
        if 0x2000 <= cp <= 0x206F:
            continue
        
        # Latin-1 补充中的常用符号：°×÷·±²³½¼¾ 等 (U+00B0-U+00FF)
        if 0x00B0 <= cp <= 0x00FF:
            continue
        
        # 其他所有非 ASCII 字符都算作"可疑"
        # 包括：Latin Extended (0x100+), IPA, Hebrew, Arabic, Syriac, NKo 等
        if cp > 0x007F:
            suspicious_count += 1
    
    # 如果可疑字符 >= 2，且没有正常 CJK 字符，判定为乱码
    # 如果可疑字符 >= 4，无论是否有 CJK，都判定为乱码
    if suspicious_count >= 4:
        return True
    if suspicious_count >= 2 and cjk_count == 0:
        return True
    
    # 检测非法文件名字符（不应出现在路径中）
    if any(c in path for c in ['*', '?', '<', '>', '|']) and '\\' in path:
        return True
    
    return False


def _parse_lnk_target(lnk_path: str) -> tuple[Optional[str], str]:
    """
    解析 .lnk 文件的目标路径，返回路径和解析质量
    
    Returns:
        (target_path, parse_quality)
        parse_quality: 'com' | 'binary' | 'garbled' | 'failed'
    """
    # 优先尝试 COM 解析（最准确）
    target = _parse_lnk_com(lnk_path)
    if target:
        if _is_garbled_path(target):
            return target, 'garbled'
        return target, 'com'
    
    # 回退到二进制解析
    target = _parse_lnk_binary(lnk_path)
    if target:
        if _is_garbled_path(target):
            return target, 'garbled'
        return target, 'binary'
    
    return None, 'failed'


def analyze_jump_lists(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析 Jump Lists 中的文档痕迹"""
    
    profiles = get_all_user_profiles()
    if not profiles:
        profile_path = os.environ.get("USERPROFILE", os.path.expanduser("~"))
        profiles = [UserProfile("UNKNOWN", profile_path, os.environ.get("USERNAME", "Unknown"))]
    
    for profile in profiles:
        recent_dir = profile.recent_dir
        jump_dirs = [
            os.path.join(recent_dir, "AutomaticDestinations"),
            os.path.join(recent_dir, "CustomDestinations"),
        ]
        
        for jdir in jump_dirs:
            if not os.path.isdir(jdir):
                continue
            
            if _is_reparse_point(jdir):
                continue
            
            try:
                for entry in os.listdir(jdir):
                    filepath = os.path.join(jdir, entry)
                    if not os.path.isfile(filepath):
                        continue
                    
                    # 提取 Jump List 中的文件路径
                    extracted_paths = _extract_paths_from_jumplist(filepath, extensions)
                    
                    for file_path, ext in extracted_paths:
                        file_exists = os.path.exists(file_path)
                        # 检测乱码并标记解析质量
                        parse_quality = 'garbled' if _is_garbled_path(file_path) else 'binary'
                        trace = TraceItem(
                            source="jumplist",
                            category="Jump Lists",
                            path=file_path,
                            extension=ext,
                            username=profile.username,
                            location=filepath,
                            exists=file_exists,
                            extra={"jumplist_file": entry, "parse_quality": parse_quality},
                        )
                        result.add_trace(trace)
                        
            except PermissionError:
                result.errors.append(f"无权访问 Jump Lists: {jdir}")
            except Exception as e:
                result.errors.append(f"分析 Jump Lists 失败 {jdir}: {e}")


def _extract_paths_from_jumplist(filepath: str, extensions: FrozenSet[str]) -> List[Tuple[str, str]]:
    """从 Jump List 文件中提取文件路径"""
    import re
    results = []
    seen_paths = set()  # 去重
    
    try:
        with open(filepath, 'rb') as f:
            data = f.read()
        
        # 方法1: UTF-16LE 解码后用正则提取路径
        try:
            text_utf16 = data.decode('utf-16le', errors='ignore')
            # 匹配 Windows 路径格式: D:\xxx\xxx.ext 或 C:\xxx\xxx.ext
            path_pattern = r'[A-Za-z]:\\(?:[^\\/:*?"<>|\x00-\x1f\r\n]+\\)*[^\\/:*?"<>|\x00-\x1f\r\n]+\.[a-zA-Z0-9]{1,10}'
            matches = re.findall(path_pattern, text_utf16)
            for match in matches:
                # 清理路径（去除尾部垃圾字符）
                clean_path = match.strip()
                if len(clean_path) > 5:
                    _, ext = os.path.splitext(clean_path)
                    ext_lower = ext.lower()
                    if ext_lower in extensions and clean_path not in seen_paths:
                        seen_paths.add(clean_path)
                        results.append((clean_path, ext_lower))
        except:
            pass
        
        # 方法2: ASCII/UTF-8 解码
        try:
            text_ascii = data.decode('utf-8', errors='ignore')
            path_pattern = r'[A-Za-z]:\\(?:[^\\\x00-\x1f]+\\)*[^\\\x00-\x1f]+\.[a-zA-Z0-9]{1,10}'
            matches = re.findall(path_pattern, text_ascii)
            for match in matches:
                clean_path = match.strip()
                if len(clean_path) > 5:
                    _, ext = os.path.splitext(clean_path)
                    ext_lower = ext.lower()
                    if ext_lower in extensions and clean_path not in seen_paths:
                        seen_paths.add(clean_path)
                        results.append((clean_path, ext_lower))
        except:
            pass
            
    except Exception:
        pass
    
    return results


def _scan_jumplist_for_extensions(filepath: str, extensions: FrozenSet[str]) -> Set[str]:
    """扫描 Jump List 文件中包含的扩展名（保留用于兼容）"""
    matched = set()
    try:
        with open(filepath, 'rb') as f:
            data = f.read()
        
        data_lower = data.lower()
        
        for ext in extensions:
            # ASCII 匹配
            if ext.encode('ascii') in data_lower:
                matched.add(ext)
                continue
            # UTF-16LE 匹配
            try:
                if ext.encode('utf-16le') in data_lower:
                    matched.add(ext)
            except:
                pass
    except:
        pass
    
    return matched


def analyze_recycle_bin(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析回收站中的文档痕迹"""
    
    for drive_letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        recycle_base = f"{drive_letter}:\\$Recycle.Bin"
        if not os.path.isdir(recycle_base):
            continue
        
        try:
            for sid_dir in os.listdir(recycle_base):
                sid_path = os.path.join(recycle_base, sid_dir)
                if not os.path.isdir(sid_path):
                    continue
                if not sid_dir.startswith("S-1-5-21-"):
                    continue
                
                try:
                    for entry in os.listdir(sid_path):
                        if not entry.upper().startswith("$I"):
                            continue
                        
                        i_file_path = os.path.join(sid_path, entry)
                        if not os.path.isfile(i_file_path):
                            continue
                        
                        original_path = _parse_recycle_i_file(i_file_path)
                        if not original_path:
                            continue
                        
                        _, ext = os.path.splitext(original_path)
                        ext_lower = ext.lower()
                        
                        if ext_lower not in extensions:
                            continue
                        
                        # 检查对应的 $R 文件是否存在
                        r_name = "$R" + entry[2:]
                        r_path = os.path.join(sid_path, r_name)
                        r_exists = os.path.exists(r_path)
                        
                        trace = TraceItem(
                            source="recycle",
                            category="回收站",
                            path=original_path,
                            extension=ext_lower,
                            username=sid_dir,  # 使用 SID 作为用户标识
                            location=i_file_path,
                            exists=r_exists,
                            extra={"r_file": r_path if r_exists else None},
                        )
                        result.add_trace(trace)
                        
                except PermissionError:
                    result.errors.append(f"无权访问回收站目录: {sid_path}")
                except Exception as e:
                    result.errors.append(f"分析回收站失败 {sid_path}: {e}")
                    
        except PermissionError:
            result.errors.append(f"无法列出回收站目录: {recycle_base}")


def _parse_recycle_i_file(i_file_path: str) -> Optional[str]:
    """解析回收站 $I 文件中的原始路径"""
    try:
        with open(i_file_path, 'rb') as f:
            raw = f.read()
        
        if len(raw) < 28:
            return None
        
        header = struct.unpack_from("<Q", raw, 0)[0]
        if header not in (1, 2):
            return None
        
        path_bytes = raw[24:]
        if not path_bytes:
            return None
        
        path_text = path_bytes.decode("utf-16le", errors="ignore").split("\x00", 1)[0].strip()
        return path_text or None
    except:
        return None


# ============================================================
# 浏览器痕迹分析
# ============================================================

def analyze_browser_traces(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析浏览器下载记录中的文档痕迹"""
    
    profiles = get_all_user_profiles()
    if not profiles:
        profile_path = os.environ.get("USERPROFILE", os.path.expanduser("~"))
        profiles = [UserProfile("UNKNOWN", profile_path, os.environ.get("USERNAME", "Unknown"))]
    
    # Chromium 浏览器配置
    browsers = [
        ("Chrome", os.path.join("Google", "Chrome", "User Data")),
        ("Edge", os.path.join("Microsoft", "Edge", "User Data")),
        ("Brave", os.path.join("BraveSoftware", "Brave-Browser", "User Data")),
    ]
    
    for profile in profiles:
        for browser_name, rel_path in browsers:
            browser_base = os.path.join(profile.local_appdata, rel_path)
            _analyze_chromium_history(browser_name, browser_base, extensions, profile.username, result)
        
        # Firefox
        firefox_base = os.path.join(profile.appdata, "Mozilla", "Firefox", "Profiles")
        _analyze_firefox_history(firefox_base, extensions, profile.username, result)


def _analyze_chromium_history(
    browser_name: str,
    profile_base: str,
    extensions: FrozenSet[str],
    username: str,
    result: TraceAnalysisResult
):
    """分析 Chromium 浏览器的下载记录"""
    if not os.path.isdir(profile_base):
        return
    
    # 查找所有 Profile 目录中的 History 数据库
    history_files = []
    seen_history_paths = set()
    
    try:
        for entry in os.listdir(profile_base):
            profile_dir = os.path.join(profile_base, entry)
            if os.path.isdir(profile_dir):
                history_db = os.path.join(profile_dir, "History")
                if os.path.exists(history_db):
                    real_path = os.path.normcase(os.path.abspath(history_db))
                    if real_path not in seen_history_paths:
                        seen_history_paths.add(real_path)
                        history_files.append(history_db)
        
        # 默认 Profile
        default_history = os.path.join(profile_base, "History")
        if os.path.exists(default_history):
            real_path = os.path.normcase(os.path.abspath(default_history))
            if real_path not in seen_history_paths:
                seen_history_paths.add(real_path)
                history_files.append(default_history)
    except:
        return
    
    for history_db in history_files:
        try:
            # 复制到临时位置以避免锁定问题
            import tempfile
            import shutil
            
            with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as tmp:
                tmp_path = tmp.name
            
            shutil.copy2(history_db, tmp_path)
            
            conn = sqlite3.connect(tmp_path)
            cursor = conn.cursor()
            
            # 查询下载记录
            try:
                cursor.execute("SELECT target_path FROM downloads")
                for (target_path,) in cursor.fetchall():
                    if not target_path:
                        continue
                    
                    _, ext = os.path.splitext(target_path)
                    ext_lower = ext.lower()
                    
                    if ext_lower not in extensions:
                        continue
                    
                    exists = os.path.exists(target_path)
                    
                    trace = TraceItem(
                        source="browser",
                        category=browser_name,
                        path=target_path,
                        extension=ext_lower,
                        username=username,
                        location=history_db,
                        exists=exists,
                    )
                    result.add_trace(trace)
                    
            except sqlite3.OperationalError:
                pass
            
            conn.close()
            os.remove(tmp_path)
            
        except Exception as e:
            result.errors.append(f"分析 {browser_name} 历史失败: {e}")


def _analyze_firefox_history(
    profiles_base: str,
    extensions: FrozenSet[str],
    username: str,
    result: TraceAnalysisResult
):
    """分析 Firefox 浏览器的下载记录"""
    if not os.path.isdir(profiles_base):
        return
    
    try:
        for profile_dir in os.listdir(profiles_base):
            profile_path = os.path.join(profiles_base, profile_dir)
            if not os.path.isdir(profile_path):
                continue
            
            places_db = os.path.join(profile_path, "places.sqlite")
            if not os.path.exists(places_db):
                continue
            
            try:
                import tempfile
                import shutil
                
                with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as tmp:
                    tmp_path = tmp.name
                
                shutil.copy2(places_db, tmp_path)
                
                conn = sqlite3.connect(tmp_path)
                cursor = conn.cursor()
                
                # Firefox 下载记录在 moz_annos 表中
                try:
                    cursor.execute("""
                        SELECT p.url FROM moz_places p
                        JOIN moz_annos a ON p.id = a.place_id
                        WHERE a.anno_attribute_id IN (
                            SELECT id FROM moz_anno_attributes WHERE name LIKE '%download%'
                        )
                    """)
                    
                    for (url,) in cursor.fetchall():
                        if not url:
                            continue
                        
                        # 从 URL 提取文件名
                        filename = url.split('/')[-1].split('?')[0]
                        _, ext = os.path.splitext(filename)
                        ext_lower = ext.lower()
                        
                        if ext_lower not in extensions:
                            continue
                        
                        trace = TraceItem(
                            source="browser",
                            category="Firefox",
                            path=url,
                            extension=ext_lower,
                            username=username,
                            location=places_db,
                            exists=False,  # URL 无法检查存在性
                        )
                        result.add_trace(trace)
                        
                except sqlite3.OperationalError:
                    pass
                
                conn.close()
                os.remove(tmp_path)
                
            except Exception as e:
                result.errors.append(f"分析 Firefox 历史失败 {profile_path}: {e}")
                
    except PermissionError:
        result.errors.append(f"无权访问 Firefox Profiles: {profiles_base}")


# ============================================================
# Office Recent 文件夹痕迹
# ============================================================

def analyze_office_recent(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析 Office Recent 文件夹中的痕迹（.lnk 快捷方式）"""
    
    profiles = get_all_user_profiles()
    if not profiles:
        profile_path = os.environ.get("USERPROFILE", os.path.expanduser("~"))
        profiles = [UserProfile("UNKNOWN", profile_path, os.environ.get("USERNAME", "Unknown"))]
    
    for profile in profiles:
        # Office Recent 文件夹路径
        office_recent = os.path.join(profile.profile_path, "AppData", "Roaming", 
                                     "Microsoft", "Office", "Recent")
        
        if not os.path.isdir(office_recent):
            continue
        
        try:
            for entry in os.listdir(office_recent):
                if not entry.lower().endswith(".lnk"):
                    continue
                
                lnk_path = os.path.join(office_recent, entry)
                if not os.path.isfile(lnk_path):
                    continue
                
                # 解析 .lnk 获取目标路径（优先 COM，回退二进制）
                name_without_lnk = entry[:-4]
                target_path, parse_quality = _parse_lnk_target(lnk_path)
                
                # 确定扩展名（优先从解析出的路径，否则从文件名）
                if target_path:
                    _, ext = os.path.splitext(target_path)
                else:
                    _, ext = os.path.splitext(name_without_lnk)
                ext_lower = ext.lower()
                
                if ext_lower not in extensions:
                    continue
                
                # 保留所有痕迹（包括解析失败的幽灵痕迹）
                display_path = target_path or name_without_lnk
                file_exists = os.path.exists(target_path) if target_path else False
                
                trace = TraceItem(
                    source="filesystem",
                    category="Office Recent",
                    path=display_path,
                    extension=ext_lower,
                    username=profile.username,
                    location=lnk_path,
                    exists=file_exists,
                    extra={
                        "parse_quality": parse_quality,
                        "original_name": name_without_lnk,
                    },
                )
                result.add_trace(trace)
                
        except PermissionError:
            result.errors.append(f"无权访问 Office Recent: {office_recent}")
        except Exception as e:
            result.errors.append(f"分析 Office Recent 失败: {e}")


# ============================================================
# Windows Search 索引痕迹
# ============================================================

def _normalize_search_path(path: str) -> str:
    """将 Windows Search 返回的本地化显示路径转换为真实文件系统路径。

    Windows Search 的 ``System.ItemPathDisplay`` 可能使用系统本地化的文件夹
    名称（例如中文系统下返回 ``C:\\用户\\`` 而非 ``C:\\Users\\``），
    ``os.path.exists()`` 无法识别这类本地化名称。
    此函数将已知的本地化前缀替换为对应的真实路径。
    """
    # 已知的本地化 → 真实路径映射（中文 Windows）
    _LOCALIZED_PREFIXES = [
        ("C:\\用户\\", "C:\\Users\\"),
        ("C:\\程序文件\\", "C:\\Program Files\\"),
        ("C:\\程序文件 (x86)\\", "C:\\Program Files (x86)\\"),
    ]
    for localized, real in _LOCALIZED_PREFIXES:
        if path.startswith(localized):
            return real + path[len(localized):]
        # 也处理小写形式
        if path.lower().startswith(localized.lower()):
            return real + path[len(localized):]
    return path


def analyze_windows_search(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析 Windows Search 索引中的文档痕迹"""
    import subprocess
    
    # Windows Search 数据库位置
    search_db_path = os.path.join(
        os.environ.get("PROGRAMDATA", "C:\\ProgramData"),
        "Microsoft", "Search", "Data", "Applications", "Windows", "Windows.edb"
    )
    
    # 检查索引数据库是否存在；数据库文件本身属于系统正常组件，不作为残留痕迹展示。
    if os.path.exists(search_db_path):
        try:
            os.path.getsize(search_db_path)
        except PermissionError:
            result.errors.append(f"无权访问 Windows Search 数据库: {search_db_path}")
    
    # 使用 PowerShell + OleDB 查询 Windows Search 索引
    try:
        # 构建扩展名过滤条件（限制数量避免命令过长）
        ext_list = list(extensions)[:15]  # 取前15个扩展名
        ext_conditions = " OR ".join([f"System.ItemPathDisplay LIKE '%{ext}'" for ext in ext_list])
        
        # PowerShell 脚本：使用 ADO 查询 Windows Search 索引
        ps_script = f'''
$conn = New-Object -ComObject ADODB.Connection
$rs = New-Object -ComObject ADODB.Recordset
try {{
    $conn.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
    $query = "SELECT TOP 100 System.ItemPathDisplay FROM SystemIndex WHERE ({ext_conditions})"
    $rs.Open($query, $conn)
    while (-not $rs.EOF) {{
        $path = $rs.Fields.Item("System.ItemPathDisplay").Value
        if ($path) {{ Write-Output $path }}
        $rs.MoveNext()
    }}
    $rs.Close()
    $conn.Close()
}} catch {{
    # 静默失败
}}
'''
        
        # 执行 PowerShell 查询
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            startupinfo=startupinfo
        )
        
        if proc.returncode == 0 and proc.stdout.strip():
            indexed_paths = proc.stdout.strip().split('\n')
            seen_paths = set()
            for file_path in indexed_paths:
                file_path = file_path.strip()
                if not file_path:
                    continue
                file_path_lower = file_path.lower()
                if file_path_lower in seen_paths:
                    continue
                seen_paths.add(file_path_lower)
                
                _, ext = os.path.splitext(file_path)
                ext_lower = ext.lower()
                
                if ext_lower in extensions:
                    # Windows Search 可能返回本地化路径（如 C:\用户\），
                    # 需要先转换为真实路径再做存在性检查
                    real_path = _normalize_search_path(file_path)
                    file_exists = os.path.exists(real_path) or os.path.exists(file_path)
                    if file_exists:
                        continue
                    trace = TraceItem(
                        source="search_index",
                        category="Windows Search",
                        path=file_path,
                        extension=ext_lower,
                        username="SYSTEM",
                        location="Windows Search Index",
                        exists=False,
                        extra={"source": "OleDB Query"},
                    )
                    result.add_trace(trace)
                    
    except subprocess.TimeoutExpired:
        result.errors.append("Windows Search 查询超时")
    except FileNotFoundError:
        result.errors.append("PowerShell 不可用，跳过 Windows Search 查询")
    except Exception as e:
        result.errors.append(f"Windows Search 查询异常: {e}")


# ============================================================
# 缩略图缓存痕迹
# ============================================================

def analyze_thumbcache(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析缩略图缓存（可能包含已删除文档的预览图）"""
    
    profiles = get_all_user_profiles()
    if not profiles:
        profile_path = os.environ.get("USERPROFILE", os.path.expanduser("~"))
        profiles = [UserProfile("UNKNOWN", profile_path, os.environ.get("USERNAME", "Unknown"))]
    
    for profile in profiles:
        # 缩略图缓存目录
        explorer_path = os.path.join(profile.profile_path, "AppData", "Local",
                                     "Microsoft", "Windows", "Explorer")
        
        if not os.path.isdir(explorer_path):
            continue
        
        try:
            for entry in os.listdir(explorer_path):
                # 匹配 thumbcache_*.db 和 iconcache_*.db
                if entry.lower().startswith(("thumbcache_", "iconcache_")) and entry.lower().endswith(".db"):
                    cache_path = os.path.join(explorer_path, entry)
                    if not os.path.isfile(cache_path):
                        continue
                    
                    try:
                        cache_size = os.path.getsize(cache_path)
                        
                        # 只报告较大的缓存文件（可能包含更多数据）
                        if cache_size > 1024:  # > 1KB
                            trace = TraceItem(
                                source="thumbcache",
                                category="缩略图缓存",
                                path=cache_path,
                                extension=".db",
                                username=profile.username,
                                location=explorer_path,
                                exists=True,
                                extra={"size_bytes": cache_size, 
                                       "note": "可能包含已删除文档的预览图"},
                            )
                            result.add_trace(trace)
                    except PermissionError:
                        pass
                        
        except PermissionError:
            result.errors.append(f"无权访问缩略图缓存目录: {explorer_path}")
        except Exception as e:
            result.errors.append(f"分析缩略图缓存失败: {e}")


# ============================================================
# Prefetch 预读取痕迹
# ============================================================

def analyze_prefetch(
    extensions: FrozenSet[str],
    result: TraceAnalysisResult
):
    """分析 Prefetch 预读取文件（记录程序执行历史）"""
    
    prefetch_dir = os.path.join(os.environ.get("SYSTEMROOT", "C:\\Windows"), "Prefetch")
    
    if not os.path.isdir(prefetch_dir):
        return
    
    # Office 相关程序的 Prefetch 文件
    office_apps = {
        "WINWORD.EXE": "Microsoft Word",
        "EXCEL.EXE": "Microsoft Excel",
        "POWERPNT.EXE": "Microsoft PowerPoint",
        "MSACCESS.EXE": "Microsoft Access",
        "OUTLOOK.EXE": "Microsoft Outlook",
        "ONENOTE.EXE": "Microsoft OneNote",
        "WPS.EXE": "WPS Office",
        "ET.EXE": "WPS 表格",
        "WPP.EXE": "WPS 演示",
        "ACRORD32.EXE": "Adobe Reader",
        "ACROBAT.EXE": "Adobe Acrobat",
        "FOXITREADER.EXE": "Foxit Reader",
        "SUMATRAPDF.EXE": "SumatraPDF",
        "NOTEPAD.EXE": "记事本",
        "NOTEPAD++.EXE": "Notepad++",
    }
    
    try:
        for entry in os.listdir(prefetch_dir):
            if not entry.upper().endswith(".PF"):
                continue
            
            # 检查是否为文档相关程序
            entry_upper = entry.upper()
            matched_app = None
            for app_name, app_desc in office_apps.items():
                if entry_upper.startswith(app_name.replace(".EXE", "")):
                    matched_app = app_desc
                    break
            
            if not matched_app:
                continue
            
            pf_path = os.path.join(prefetch_dir, entry)
            if not os.path.isfile(pf_path):
                continue
            
            try:
                pf_stat = os.stat(pf_path)
                trace = TraceItem(
                    source="prefetch",
                    category="Prefetch",
                    path=pf_path,
                    extension=".pf",
                    username="SYSTEM",
                    location=prefetch_dir,
                    exists=True,
                    extra={
                        "app_name": matched_app,
                        "last_run": datetime.fromtimestamp(pf_stat.st_mtime).isoformat(),
                        "note": f"记录 {matched_app} 的执行历史"
                    },
                )
                result.add_trace(trace)
            except PermissionError:
                pass
                
    except PermissionError:
        result.errors.append(f"无权访问 Prefetch 目录: {prefetch_dir}")
    except Exception as e:
        result.errors.append(f"分析 Prefetch 失败: {e}")


# ============================================================
# 主分析入口
# ============================================================

def analyze_traces(
    extensions: Optional[FrozenSet[str]] = None,
    include_registry: bool = True,
    include_filesystem: bool = True,
    include_browser: bool = True,
    include_system: bool = True,
    removable_mode: str = "history",
) -> TraceAnalysisResult:
    """
    执行完整的痕迹分析
    
    Args:
        extensions: 要分析的扩展名集合，None 则使用默认组
        include_registry: 是否分析注册表
        include_filesystem: 是否分析文件系统
        include_browser: 是否分析浏览器
        include_system: 是否分析系统痕迹（Windows Search/缩略图/Prefetch）
        removable_mode: U盘痕迹识别模式
            - "strict": 仅当前已插入可移动/USB 驱动器
            - "history": 包含未插盘历史外接盘路径
    
    Returns:
        TraceAnalysisResult: 分析结果
    """
    import time
    start_time = time.time()

    # 每次分析前刷新可移动驱动器缓存，避免插拔设备后识别结果陈旧
    _clear_removable_drives_cache()
    
    if extensions is None:
        extensions = collect_extensions(get_default_groups())
    
    mode = (removable_mode or "history").strip().lower()
    if mode not in ("strict", "history"):
        mode = "history"

    result = TraceAnalysisResult(removable_mode=mode)
    
    if include_registry:
        try:
            analyze_registry_traces(extensions, result)
        except Exception as e:
            result.errors.append(f"注册表分析异常: {e}")
    
    if include_filesystem:
        try:
            analyze_recent_files(extensions, result)
        except Exception as e:
            result.errors.append(f"Recent 分析异常: {e}")
        
        try:
            analyze_jump_lists(extensions, result)
        except Exception as e:
            result.errors.append(f"Jump Lists 分析异常: {e}")
        
        try:
            analyze_recycle_bin(extensions, result)
        except Exception as e:
            result.errors.append(f"回收站分析异常: {e}")
        
        try:
            analyze_office_recent(extensions, result)
        except Exception as e:
            result.errors.append(f"Office Recent 分析异常: {e}")
    
    if include_browser:
        try:
            analyze_browser_traces(extensions, result)
        except Exception as e:
            result.errors.append(f"浏览器分析异常: {e}")
    
    if include_system:
        try:
            analyze_windows_search(extensions, result)
        except Exception as e:
            result.errors.append(f"Windows Search 分析异常: {e}")
        
        try:
            analyze_thumbcache(extensions, result)
        except Exception as e:
            result.errors.append(f"缩略图缓存分析异常: {e}")
        
        try:
            analyze_prefetch(extensions, result)
        except Exception as e:
            result.errors.append(f"Prefetch 分析异常: {e}")
    
    result.analysis_time_seconds = time.time() - start_time
    return result


# ============================================================
# 测试入口
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    print("DocInventory 痕迹分析器测试")
    print("=" * 50)
    
    # 执行分析
    print("\n正在分析痕迹...")
    result = analyze_traces()
    
    # 显示结果
    summary = result.summary()
    print(f"\n分析完成! 耗时: {summary['analysis_time_seconds']} 秒")
    print(f"总痕迹数: {summary['total_traces']}")
    print(f"幽灵痕迹（文件已不存在）: {summary['ghost_traces']}")
    print(f"错误数: {summary['error_count']}")
    
    if summary['by_source']:
        print("\n按来源统计:")
        for source, count in sorted(summary['by_source'].items()):
            print(f"  {source}: {count}")
    
    if summary['by_category']:
        print("\n按类别统计:")
        for cat, count in sorted(summary['by_category'].items()):
            print(f"  {cat}: {count}")
    
    # 显示部分痕迹
    if result.traces:
        print(f"\n前 10 条痕迹:")
        for t in result.traces[:10]:
            ghost_mark = " [幽灵]" if not t.exists else ""
            print(f"  [{t.source}] {t.path}{ghost_mark}")
