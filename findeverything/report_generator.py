"""
DocInventory - 报告生成器

功能：
- 将扫描结果导出为 CSV/JSON/HTML 格式
- 支持按分组、大小、时间等维度汇总
- 生成可读的统计摘要
"""

import os
import csv
import json
import logging
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional

from doc_scanner import ScanResult, FileInfo
from doc_extensions import EXTENSION_GROUPS


logger = logging.getLogger(__name__)


# ============================================================
# 报告目录
# ============================================================

def get_reports_dir() -> str:
    """获取报告输出目录"""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    reports_dir = os.path.join(script_dir, "reports")
    os.makedirs(reports_dir, exist_ok=True)
    return reports_dir


def generate_report_filename(prefix: str, ext: str) -> str:
    """生成带时间戳的报告文件名"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{timestamp}.{ext}"


# ============================================================
# CSV 报告
# ============================================================

def export_to_csv(
    result: ScanResult,
    output_path: Optional[str] = None,
    include_summary: bool = True,
) -> str:
    """
    导出扫描结果为 CSV 文件
    
    Args:
        result: 扫描结果
        output_path: 输出路径，None 则自动生成
        include_summary: 是否在文件开头包含摘要
    
    Returns:
        str: 输出文件路径
    """
    if output_path is None:
        output_path = os.path.join(
            get_reports_dir(),
            generate_report_filename("doc_inventory", "csv")
        )
    
    # 确保目录存在
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    
    with open(output_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        
        # 写入摘要（作为注释行）
        if include_summary:
            summary = result.summary()
            writer.writerow(["# DocInventory 扫描报告"])
            writer.writerow([f"# 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"])
            writer.writerow([f"# 总文件数: {summary['total_files']}"])
            writer.writerow([f"# 总大小: {summary['total_size_mb']} MB"])
            writer.writerow([f"# 扫描耗时: {summary['scan_time_seconds']} 秒"])
            writer.writerow([])
            
            # 分组统计
            if summary['by_group']:
                writer.writerow(["# --- 按类型统计 ---"])
                for group, count in sorted(summary['by_group'].items()):
                    group_name = EXTENSION_GROUPS.get(group, {}).get("name", group)
                    writer.writerow([f"# {group_name}: {count}"])
                writer.writerow([])
        
        # 写入表头
        headers = ["路径", "文件名", "扩展名", "分组", "大小(字节)", "大小(MB)", "创建时间", "修改时间", "访问时间"]
        writer.writerow(headers)
        
        # 写入数据
        for file_info in result.files:
            row = [
                file_info.path,
                file_info.filename,
                file_info.extension,
                file_info.group,
                file_info.size_bytes,
                round(file_info.size_bytes / (1024 * 1024), 3),
                file_info.created.strftime('%Y-%m-%d %H:%M:%S') if file_info.created else "",
                file_info.modified.strftime('%Y-%m-%d %H:%M:%S') if file_info.modified else "",
                file_info.accessed.strftime('%Y-%m-%d %H:%M:%S') if file_info.accessed else "",
            ]
            writer.writerow(row)
    
    logger.info(f"CSV 报告已生成: {output_path}")
    return output_path


# ============================================================
# JSON 报告
# ============================================================

def export_to_json(
    result: ScanResult,
    output_path: Optional[str] = None,
    indent: int = 2,
) -> str:
    """
    导出扫描结果为 JSON 文件
    
    Args:
        result: 扫描结果
        output_path: 输出路径，None 则自动生成
        indent: JSON 缩进
    
    Returns:
        str: 输出文件路径
    """
    if output_path is None:
        output_path = os.path.join(
            get_reports_dir(),
            generate_report_filename("doc_inventory", "json")
        )
    
    # 确保目录存在
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    
    report_data = {
        "meta": {
            "generated_at": datetime.now().isoformat(),
            "tool": "DocInventory",
            "version": "1.1",
        },
        "summary": result.summary(),
        "files": [f.to_dict() for f in result.files],
        "errors": result.errors,
    }
    
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(report_data, f, ensure_ascii=False, indent=indent)
    
    logger.info(f"JSON 报告已生成: {output_path}")
    return output_path


# ============================================================
# 控制台摘要
# ============================================================

def print_summary(result: ScanResult, show_top_files: int = 10):
    """
    在控制台打印扫描摘要
    
    Args:
        result: 扫描结果
        show_top_files: 显示最大的 N 个文件
    """
    summary = result.summary()
    
    print("\n" + "=" * 60)
    print("DocInventory 扫描报告")
    print("=" * 60)
    
    print(f"\n【基本统计】")
    print(f"  总文件数: {summary['total_files']:,}")
    print(f"  总大小: {summary['total_size_mb']:,.2f} MB ({summary['total_size_bytes']:,} 字节)")
    print(f"  扫描目录数: {summary['scanned_dirs']:,}")
    print(f"  跳过目录数: {result.skipped_dirs:,}")
    print(f"  扫描耗时: {summary['scan_time_seconds']:.2f} 秒")
    
    if summary['permission_errors'] > 0 or summary['error_count'] > 0:
        print(f"\n【警告】")
        if summary['permission_errors'] > 0:
            print(f"  权限错误: {summary['permission_errors']}")
        if summary['error_count'] > 0:
            print(f"  其他错误: {summary['error_count']}")
    
    if summary['by_group']:
        print(f"\n【按文件类型统计】")
        for group, count in sorted(summary['by_group'].items(), key=lambda x: -x[1]):
            group_name = EXTENSION_GROUPS.get(group, {}).get("name", group)
            # 计算该分组的总大小
            group_size = sum(f.size_bytes for f in result.files if f.group == group)
            group_size_mb = group_size / (1024 * 1024)
            print(f"  {group_name}: {count:,} 个, {group_size_mb:,.2f} MB")
    
    if show_top_files > 0 and result.files:
        print(f"\n【最大的 {show_top_files} 个文件】")
        sorted_files = sorted(result.files, key=lambda x: -x.size_bytes)[:show_top_files]
        for i, f in enumerate(sorted_files, 1):
            size_mb = f.size_bytes / (1024 * 1024)
            print(f"  {i}. {f.filename} ({size_mb:,.2f} MB)")
            print(f"     {f.path}")
    
    print("\n" + "=" * 60)


# ============================================================
# 目录分布分析
# ============================================================

def analyze_directory_distribution(result: ScanResult, max_depth: int = 3) -> Dict[str, Dict[str, int]]:
    """
    分析文件在目录中的分布
    
    Args:
        result: 扫描结果
        max_depth: 统计到的最大目录深度
    
    Returns:
        Dict: {目录路径: {"count": 文件数, "size": 总大小}}
    """
    distribution: Dict[str, Dict[str, int]] = {}
    
    for f in result.files:
        path = Path(f.path)
        # 取到指定深度的目录
        parts = path.parts[:max_depth + 1]  # +1 因为包含驱动器
        dir_path = str(Path(*parts)) if parts else str(path.parent)
        
        if dir_path not in distribution:
            distribution[dir_path] = {"count": 0, "size": 0}
        
        distribution[dir_path]["count"] += 1
        distribution[dir_path]["size"] += f.size_bytes
    
    return distribution


def print_directory_distribution(result: ScanResult, top_n: int = 10, max_depth: int = 3):
    """打印目录分布统计"""
    dist = analyze_directory_distribution(result, max_depth)
    
    print(f"\n【文件分布（前 {top_n} 个目录）】")
    sorted_dirs = sorted(dist.items(), key=lambda x: -x[1]["count"])[:top_n]
    
    for dir_path, stats in sorted_dirs:
        size_mb = stats["size"] / (1024 * 1024)
        print(f"  {dir_path}")
        print(f"    {stats['count']:,} 个文件, {size_mb:,.2f} MB")


# ============================================================
# 测试入口
# ============================================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    # 创建模拟数据进行测试
    from doc_scanner import quick_scan
    
    print("正在扫描...")
    result = quick_scan()
    
    # 打印摘要
    print_summary(result)
    
    # 打印目录分布
    print_directory_distribution(result)
    
    # 导出 CSV
    if result.files:
        csv_path = export_to_csv(result)
        print(f"\nCSV 报告: {csv_path}")
        
        json_path = export_to_json(result)
        print(f"JSON 报告: {json_path}")
