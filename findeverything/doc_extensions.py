"""
DocInventory - 文档扩展名统一配置（分类版）

说明：
- 按文件用途分组，GUI 以分组为单位提供勾选。
- 每个分组包含: 显示名称、扩展名元组、是否默认勾选。
- 运行时由 GUI 收集用户选中的分组，合并为最终扩展名集合后
  传递给各模块，实现"按用户勾选精准扫描/分析"。

来源：继承自 DocTraceCleaner v3.0
"""

from typing import Iterable, Tuple, Dict, FrozenSet, List
from collections import OrderedDict


# ============================================================
# 分组定义  (group_key, display_name, extensions, default_on)
# ============================================================

EXTENSION_GROUPS: "OrderedDict[str, dict]" = OrderedDict()

def _g(key: str, name: str, exts: Tuple[str, ...], default: bool = False):
    EXTENSION_GROUPS[key] = {"name": name, "exts": exts, "default": default}

_g("office",     "Office 文档 (doc/docx/xls/xlsx/ppt/pptx...)",
   ('.doc', '.docx', '.dot', '.dotx', '.docm',
    '.xls', '.xlsx', '.xlt', '.xltx', '.xlsm', '.xlsb',
    '.ppt', '.pptx', '.pot', '.potx', '.pptm'), default=True)

_g("wps",        "WPS 文档 (wps/et/dps)",
   ('.wps', '.et', '.dps'), default=True)

_g("pdf",        "PDF / 电子文档 (pdf/xps/djvu)",
   ('.pdf', '.xps', '.djvu'), default=True)

_g("text",       "纯文本 / 标记 (txt/rtf/csv/tsv/md/log)",
   ('.txt', '.rtf', '.csv', '.tsv', '.md', '.log'), default=True)

_g("opendoc",    "OpenDocument (odt/ods/odp/odg/odf)",
   ('.odt', '.ods', '.odp', '.odg', '.odf'), default=False)

_g("ebook",      "电子书 (epub/mobi)",
   ('.epub', '.mobi'), default=False)

_g("image",      "图片 / 扫描件 (jpg/png/bmp/tiff/webp/svg...)",
   ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tiff', '.tif',
    '.webp', '.svg', '.heic', '.heif', '.ico'), default=False)

_g("raw_photo",  "RAW 照片 (raw/cr2/nef/arw/dng)",
   ('.raw', '.cr2', '.nef', '.arw', '.dng'), default=False)

_g("archive",    "压缩包 (zip/rar/7z/tar/gz/cab)",
   ('.zip', '.rar', '.7z', '.tar', '.gz', '.cab'), default=False)

_g("audio",      "音频 (mp3/wav/wma/aac/flac/ogg/m4a)",
   ('.mp3', '.wav', '.wma', '.aac', '.flac', '.ogg', '.m4a'), default=False)

_g("video",      "视频 (mp4/avi/wmv/mkv/mov/flv/webm/rmvb)",
   ('.mp4', '.avi', '.wmv', '.mkv', '.mov', '.flv', '.webm', '.rmvb'), default=False)

_g("design",     "设计 / 工程 (psd/ai/cdr/dwg/dxf/vsd/vsdx)",
   ('.psd', '.ai', '.cdr', '.dwg', '.dxf', '.vsd', '.vsdx'), default=False)

_g("email",      "邮件 (eml/msg)",
   ('.eml', '.msg'), default=False)

_g("web_data",   "网页 / 数据 (html/htm/xml/json/yaml)",
   ('.html', '.htm', '.xml', '.json', '.yaml'), default=False)

_g("database",   "数据库 (mdb/accdb/sql/db/sqlite)",
   ('.mdb', '.accdb', '.sql', '.db', '.sqlite'), default=False)

_g("latex",      "LaTeX (tex/bib)",
   ('.tex', '.bib'), default=False)

_g("iwork",      "Apple iWork (pages/numbers/key)",
   ('.pages', '.numbers', '.key'), default=False)

del _g   # 清理临时辅助函数


# ============================================================
# 运行时辅助
# ============================================================

def get_default_groups() -> List[str]:
    """返回默认勾选的分组 key 列表。"""
    return [k for k, v in EXTENSION_GROUPS.items() if v["default"]]


def get_all_group_keys() -> List[str]:
    """返回所有分组 key（保持定义顺序）。"""
    return list(EXTENSION_GROUPS.keys())


def collect_extensions(selected_groups: Iterable[str]) -> FrozenSet[str]:
    """根据选中的分组 key，合并并返回扩展名冻结集合。"""
    exts = set()
    for key in selected_groups:
        grp = EXTENSION_GROUPS.get(key)
        if grp:
            exts.update(grp["exts"])
    return frozenset(exts)


def collect_extensions_tuple(selected_groups: Iterable[str]) -> Tuple[str, ...]:
    """同 collect_extensions，但返回有序元组。"""
    exts: list = []
    seen: set = set()
    for key in selected_groups:
        grp = EXTENSION_GROUPS.get(key)
        if grp:
            for ext in grp["exts"]:
                if ext not in seen:
                    seen.add(ext)
                    exts.append(ext)
    return tuple(exts)


def get_group_for_extension(ext: str) -> str:
    """根据扩展名返回其所属分组 key，未找到返回空字符串。"""
    ext_lower = ext.lower() if ext.startswith('.') else f'.{ext.lower()}'
    for key, grp in EXTENSION_GROUPS.items():
        if ext_lower in grp["exts"]:
            return key
    return ""


def build_sql_like_disjunction(column_sql: str, extensions: Iterable[str]) -> str:
   """为归档浏览器清理模块构建 LIKE 条件。"""
   normalized_exts = tuple(extensions)
   if not normalized_exts:
      return "1=0"
   return " OR ".join(f"LOWER({column_sql}) LIKE ?" for _ in normalized_exts)


def build_sql_like_params(extensions: Iterable[str]) -> List[str]:
   """为归档浏览器清理模块构建 LIKE 参数。"""
   return [f"%{ext.lower()}" for ext in extensions]


# ============================================================
# 向后兼容
# ============================================================

# 默认扩展名集（供无 GUI 场景或测试使用）
DEFAULT_EXTENSIONS: FrozenSet[str] = collect_extensions(get_default_groups())
BROWSER_DOC_EXTENSIONS: Tuple[str, ...] = collect_extensions_tuple(get_default_groups())
