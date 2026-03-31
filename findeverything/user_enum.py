"""
DocInventory - Windows 用户枚举模块

功能：获取系统中所有用户的 SID、Profile 路径等信息
来源：继承自 DocTraceCleaner v3.0
"""

import os
import winreg
import subprocess
import logging
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)


class UserProfile:
    """表示一个 Windows 用户配置"""
    def __init__(self, sid: str, profile_path: str, username: str = ""):
        self.sid = sid                    # 用户 SID (如 S-1-5-21-...)
        self.profile_path = profile_path  # 用户目录 (如 C:\Users\John)
        self.username = username          # 用户名
        
    @property
    def appdata(self) -> str:
        return os.path.join(self.profile_path, "AppData", "Roaming")
    
    @property
    def local_appdata(self) -> str:
        return os.path.join(self.profile_path, "AppData", "Local")
    
    @property
    def recent_dir(self) -> str:
        return os.path.join(self.appdata, "Microsoft", "Windows", "Recent")
    
    def exists(self) -> bool:
        return os.path.isdir(self.profile_path)
    
    def __repr__(self):
        return f"UserProfile(sid={self.sid}, path={self.profile_path}, user={self.username})"


def get_all_user_profiles() -> List[UserProfile]:
    """
    枚举系统中所有真实用户的 Profile 信息。
    
    通过注册表 ProfileList 获取所有用户的 SID 和 Profile 路径，
    过滤掉系统账户（如 SYSTEM, LOCAL SERVICE, NETWORK SERVICE）。
    
    Returns:
        UserProfile 对象列表
    """
    profiles = []
    profile_list_key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"
    
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, profile_list_key, 0, winreg.KEY_READ)
        
        i = 0
        while True:
            try:
                sid = winreg.EnumKey(key, i)
                i += 1
                
                # 过滤：只要真实用户 SID (S-1-5-21-xxx 开头，长度较长)
                if not sid.startswith("S-1-5-21-"):
                    continue
                
                try:
                    subkey = winreg.OpenKey(key, sid, 0, winreg.KEY_READ)
                    profile_path, _ = winreg.QueryValueEx(subkey, "ProfileImagePath")
                    winreg.CloseKey(subkey)
                    
                    # 展开环境变量
                    profile_path = os.path.expandvars(profile_path)
                    
                    if os.path.isdir(profile_path):
                        username = os.path.basename(profile_path)
                        profiles.append(UserProfile(sid, profile_path, username))
                        logger.debug(f"发现用户: {username} (SID: {sid})")
                        
                except (FileNotFoundError, OSError):
                    pass
                    
            except OSError:
                break
        
        winreg.CloseKey(key)
        
    except Exception as e:
        logger.error(f"枚举用户 Profile 失败: {e}")
        return _fallback_enumerate_users()
    
    if not profiles:
        return _fallback_enumerate_users()
    
    logger.debug(f"共发现 {len(profiles)} 个用户: {', '.join(p.username for p in profiles)}")
    return profiles


def _fallback_enumerate_users() -> List[UserProfile]:
    """
    回退方案：通过遍历 C:\\Users 目录来枚举用户。
    无法获取 SID，但能获取 Profile 路径。
    """
    profiles = []
    users_dir = os.path.join(os.environ.get("SYSTEMDRIVE", "C:"), os.sep, "Users")
    
    # 排除系统目录
    exclude_dirs = {"Public", "Default", "Default User", "All Users", "desktop.ini"}
    
    if os.path.isdir(users_dir):
        for entry in os.listdir(users_dir):
            if entry in exclude_dirs:
                continue
            full_path = os.path.join(users_dir, entry)
            if os.path.isdir(full_path):
                # 检查是否有 NTUSER.DAT（真实用户标志）
                ntuser = os.path.join(full_path, "NTUSER.DAT")
                if os.path.exists(ntuser):
                    profiles.append(UserProfile("UNKNOWN", full_path, entry))
                    logger.debug(f"发现用户(回退模式): {entry}")
    
    logger.debug(f"回退枚举: 发现 {len(profiles)} 个用户")
    return profiles


def get_all_user_sids() -> List[str]:
    """
    获取 HKEY_USERS 下所有已加载的用户 SID。
    仅返回真实用户（S-1-5-21-xxx），排除 _Classes 后缀。
    """
    sids = []
    try:
        key = winreg.OpenKey(winreg.HKEY_USERS, "")
        i = 0
        while True:
            try:
                sid = winreg.EnumKey(key, i)
                i += 1
                # 只要真实用户的主 SID，排除 _Classes
                if sid.startswith("S-1-5-21-") and not sid.endswith("_Classes"):
                    sids.append(sid)
            except OSError:
                break
        winreg.CloseKey(key)
    except Exception as e:
        logger.warning(f"枚举 HKU SID 失败: {e}")
    
    return sids


def get_current_user_profile() -> UserProfile:
    """获取当前用户的 Profile 信息"""
    profile_path = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    username = os.environ.get("USERNAME", os.path.basename(profile_path))
    
    # 尝试获取当前用户 SID
    sid = "UNKNOWN"
    try:
        import ctypes
        from ctypes import wintypes
        
        advapi32 = ctypes.windll.advapi32
        GetUserNameW = advapi32.GetUserNameW
        # 这里简化处理，仅返回 UNKNOWN
    except:
        pass
    
    return UserProfile(sid, profile_path, username)


def load_user_hive(profile: UserProfile) -> Optional[str]:
    """
    将未登录用户的 NTUSER.DAT 临时加载到 HKU。

    兼容归档清理模块；若用户已登录或加载失败则返回 None。
    """
    ntuser_dat = os.path.join(profile.profile_path, "NTUSER.DAT")
    if not os.path.exists(ntuser_dat):
        return None

    if profile.sid != "UNKNOWN":
        try:
            winreg.OpenKey(winreg.HKEY_USERS, profile.sid, 0, winreg.KEY_READ)
            return None
        except FileNotFoundError:
            pass
        except OSError:
            pass

    temp_key = f"TEMP_CLEANER_{profile.username}"
    try:
        completed = subprocess.run(
            ["reg", "load", f"HKU\\{temp_key}", ntuser_dat],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as e:
        logger.warning(f"加载用户 {profile.username} 蜂巢异常: {e}")
        return None

    if completed.returncode == 0:
        logger.info(f"已加载用户 {profile.username} 的注册表蜂巢")
        return temp_key

    logger.warning(f"加载用户 {profile.username} 蜂巢失败: {completed.stderr.strip()}")
    return None


def unload_user_hive(temp_key: str) -> bool:
    """卸载通过 load_user_hive 临时加载的注册表蜂巢。"""
    try:
        import gc

        gc.collect()
        completed = subprocess.run(
            ["reg", "unload", f"HKU\\{temp_key}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as e:
        logger.warning(f"卸载临时蜂巢异常: {temp_key} - {e}")
        return False

    if completed.returncode == 0:
        logger.debug(f"已卸载临时蜂巢: {temp_key}")
        return True

    logger.warning(f"卸载临时蜂巢失败: {temp_key} - {completed.stderr.strip()}")
    return False
