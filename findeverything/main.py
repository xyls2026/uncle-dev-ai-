#!/usr/bin/env python3
"""
DocInventory - 文档资产盘点工具

用途：扫描系统中的文档文件，生成资产清单报告
定位：DocTraceCleaner 的前置工具，清理前先摸底

用法示例：
  python main.py                          # 使用默认设置扫描
  python main.py --list-groups            # 列出所有文件类型组
  python main.py --groups office,pdf      # 仅扫描 Office 和 PDF
  python main.py --all-groups             # 扫描所有类型
  python main.py --scan-dirs "D:\\Work"   # 指定扫描目录
  python main.py --output report.csv      # 指定输出文件
  python main.py --format json            # 输出 JSON 格式
"""

import os
import sys
import argparse
import logging
from datetime import datetime

from doc_extensions import (
    EXTENSION_GROUPS,
    get_default_groups,
    get_all_group_keys,
    collect_extensions,
)
from doc_scanner import (
    scan_directory,
    get_default_scan_dirs,
    get_all_local_drives,
    get_non_system_drives,
    DEFAULT_EXCLUDE_DIRS,
)
from report_generator import (
    export_to_csv,
    export_to_json,
    print_summary,
    print_directory_distribution,
    get_reports_dir,
)
from trace_analyzer import analyze_traces, TraceAnalysisResult


# ============================================================
# 日志配置
# ============================================================

def setup_logging(verbose: bool = False):
    """配置日志"""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format='%(asctime)s - %(levelname)s - %(message)s',
        datefmt='%H:%M:%S'
    )


# ============================================================
# 痕迹分析辅助函数
# ============================================================

def print_trace_summary(trace_result: TraceAnalysisResult):
    """打印痕迹分析摘要"""
    summary = trace_result.summary()
    
    print("\n" + "=" * 60)
    print("痕迹分析报告")
    print("=" * 60)
    
    print(f"\n【基本统计】")
    print(f"  总痕迹数: {summary['total_traces']:,}")
    print(f"  幽灵痕迹（文件已不存在）: {summary['ghost_traces']:,}")
    print(f"  分析耗时: {summary['analysis_time_seconds']:.2f} 秒")
    
    if summary['error_count'] > 0:
        print(f"  错误数: {summary['error_count']}")
    
    if summary['by_source']:
        print(f"\n【按来源统计】")
        source_names = {
            "registry": "注册表",
            "recent": "最近文件",
            "jumplist": "跳转列表",
            "browser": "浏览器",
            "recycle": "回收站",
        }
        for source, count in sorted(summary['by_source'].items(), key=lambda x: -x[1]):
            name = source_names.get(source, source)
            print(f"  {name}: {count:,}")
    
    if summary['by_category']:
        print(f"\n【按类别统计】")
        for cat, count in sorted(summary['by_category'].items(), key=lambda x: -x[1]):
            print(f"  {cat}: {count:,}")
    
    if trace_result.ghost_traces:
        print(f"\n【幽灵痕迹示例（前 5 条）】")
        for t in trace_result.ghost_traces[:5]:
            print(f"  [{t.category}] {t.path[:60]}...")
    
    print("\n" + "=" * 60)


def export_traces_to_csv(trace_result: TraceAnalysisResult, output_path: str = None) -> str:
    """导出痕迹分析结果为 CSV"""
    import csv
    
    if output_path is None:
        reports_dir = get_reports_dir()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = os.path.join(reports_dir, f"trace_analysis_{timestamp}.csv")
    
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    
    with open(output_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        
        # 摘要
        summary = trace_result.summary()
        writer.writerow(["# DocInventory 痕迹分析报告"])
        writer.writerow([f"# 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"])
        writer.writerow([f"# 总痕迹数: {summary['total_traces']}"])
        writer.writerow([f"# 幽灵痕迹: {summary['ghost_traces']}"])
        writer.writerow([])
        
        # 表头
        headers = ["来源", "类别", "文件路径", "扩展名", "用户", "痕迹位置", "文件存在"]
        writer.writerow(headers)
        
        # 数据
        for t in trace_result.traces:
            row = [
                t.source,
                t.category,
                t.path,
                t.extension,
                t.username,
                t.location,
                "是" if t.exists else "否（幽灵痕迹）",
            ]
            writer.writerow(row)
    
    return output_path


# ============================================================
# 命令行参数
# ============================================================

def create_parser() -> argparse.ArgumentParser:
    """创建命令行解析器"""
    parser = argparse.ArgumentParser(
        prog="DocInventory",
        description="文档资产盘点工具 - 扫描系统中的文档文件，生成资产清单",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s                            使用默认设置扫描
  %(prog)s --list-groups              列出所有可用的文件类型组
  %(prog)s --groups office,pdf        仅扫描 Office 和 PDF 文件
  %(prog)s --all-groups               扫描所有类型的文件
  %(prog)s --scan-dirs "D:\\Work"     指定扫描目录
  %(prog)s --all-drives               扫描所有本地驱动器（耗时较长）
  %(prog)s --format json              输出 JSON 格式报告
        """
    )
    
    # 文件类型选择
    type_group = parser.add_argument_group("文件类型选择")
    type_group.add_argument(
        "--groups", "-g",
        type=str,
        help="指定要扫描的文件类型组（逗号分隔），如: office,pdf,text"
    )
    type_group.add_argument(
        "--all-groups", "-a",
        action="store_true",
        help="扫描所有文件类型"
    )
    type_group.add_argument(
        "--list-groups",
        action="store_true",
        help="列出所有可用的文件类型组并退出"
    )
    
    # 扫描范围
    scan_group = parser.add_argument_group("扫描范围")
    scan_group.add_argument(
        "--scan-dirs", "-d",
        type=str,
        help="指定扫描目录（逗号分隔）；未指定时默认扫描用户常用目录 + 非系统盘（单盘机器自动补系统盘根目录）"
    )
    scan_group.add_argument(
        "--all-drives",
        action="store_true",
        help="扫描所有本地驱动器（警告：可能非常耗时）"
    )
    scan_group.add_argument(
        "--exclude",
        type=str,
        help="额外要排除的目录名（逗号分隔）"
    )
    
    # 输出选项
    output_group = parser.add_argument_group("输出选项")
    output_group.add_argument(
        "--output", "-o",
        type=str,
        help="输出文件路径（默认自动生成带时间戳的文件名）"
    )
    output_group.add_argument(
        "--format", "-f",
        choices=["csv", "json", "both"],
        default="csv",
        help="输出格式: csv, json, both（默认: csv）"
    )
    output_group.add_argument(
        "--no-report",
        action="store_true",
        help="不生成报告文件，仅在控制台显示摘要"
    )
    output_group.add_argument(
        "--top-files",
        type=int,
        default=10,
        help="在摘要中显示最大的 N 个文件（默认: 10）"
    )
    output_group.add_argument(
        "--show-dirs",
        action="store_true",
        help="显示目录分布统计"
    )
    
    # 痕迹分析
    trace_group = parser.add_argument_group("痕迹分析")
    trace_group.add_argument(
        "--trace", "-t",
        action="store_true",
        help="分析文档痕迹（注册表/Recent/Jump Lists/浏览器/回收站）"
    )
    trace_group.add_argument(
        "--trace-only",
        action="store_true",
        help="仅分析痕迹，不扫描文件系统"
    )
    trace_group.add_argument(
        "--no-registry",
        action="store_true",
        help="痕迹分析时跳过注册表"
    )
    trace_group.add_argument(
        "--no-browser",
        action="store_true",
        help="痕迹分析时跳过浏览器"
    )
    
    # 其他
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="显示详细输出"
    )
    parser.add_argument(
        "--quiet", "-q",
        action="store_true",
        help="静默模式，仅输出报告路径"
    )
    
    return parser


# ============================================================
# 列出分组
# ============================================================

def list_groups():
    """列出所有可用的文件类型组"""
    print("\n可用的文件类型组:")
    print("=" * 60)
    
    default_groups = set(get_default_groups())
    
    for key, grp in EXTENSION_GROUPS.items():
        is_default = "√" if key in default_groups else " "
        exts = ", ".join(grp["exts"][:5])
        if len(grp["exts"]) > 5:
            exts += f" ... (共 {len(grp['exts'])} 种)"
        
        print(f"  [{is_default}] {key:12} - {grp['name']}")
        print(f"      扩展名: {exts}")
    
    print("\n说明: [√] 表示默认勾选的类型组")
    print("用法: --groups office,pdf,text")


# ============================================================
# 主流程
# ============================================================

def main():
    """主入口"""
    parser = create_parser()
    args = parser.parse_args()
    
    # 列出分组
    if args.list_groups:
        list_groups()
        return 0
    
    # 配置日志
    if not args.quiet:
        setup_logging(args.verbose)
    
    # 确定扫描的文件类型组
    if args.all_groups:
        selected_groups = get_all_group_keys()
    elif args.groups:
        selected_groups = [g.strip() for g in args.groups.split(",")]
        # 验证分组名
        invalid = [g for g in selected_groups if g not in EXTENSION_GROUPS]
        if invalid:
            print(f"错误: 未知的文件类型组: {', '.join(invalid)}")
            print("使用 --list-groups 查看所有可用的类型组")
            return 1
    else:
        selected_groups = get_default_groups()
    
    extensions = collect_extensions(selected_groups)
    
    # 确定扫描目录
    fallback_to_system_root = False
    if args.all_drives:
        scan_dirs = get_all_local_drives()
        if not args.quiet:
            print(f"警告: 将扫描所有本地驱动器，这可能需要很长时间！")
            print(f"驱动器: {', '.join(scan_dirs)}")
    elif args.scan_dirs:
        scan_dirs = [d.strip() for d in args.scan_dirs.split(",")]
        # 验证目录存在
        missing = [d for d in scan_dirs if not os.path.isdir(d)]
        if missing:
            print(f"错误: 目录不存在: {', '.join(missing)}")
            return 1
    else:
        non_system_drives = get_non_system_drives()
        scan_dirs = get_default_scan_dirs() + non_system_drives
        if not non_system_drives:
            system_drive = os.environ.get("SystemDrive", "C:").upper().rstrip("\\/")
            scan_dirs.append(f"{system_drive}\\")
            fallback_to_system_root = True

        # 去重并保持顺序
        seen = set()
        dedup_scan_dirs = []
        for d in scan_dirs:
            if d not in seen and os.path.isdir(d):
                seen.add(d)
                dedup_scan_dirs.append(d)
        scan_dirs = dedup_scan_dirs
    
    # 排除目录
    exclude_dirs = set(DEFAULT_EXCLUDE_DIRS)
    if args.exclude:
        extra_exclude = [d.strip() for d in args.exclude.split(",")]
        exclude_dirs.update(extra_exclude)
    
    # 显示扫描信息
    if not args.quiet:
        print("\n" + "=" * 60)
        print("DocInventory 文档资产盘点")
        print("=" * 60)
        
        mode = "仅痕迹分析" if args.trace_only else ("文件扫描 + 痕迹分析" if args.trace else "文件扫描")
        print(f"\n模式: {mode}")
        
        if not args.trace_only:
            print(f"扫描目录: {', '.join(scan_dirs)}")
            if fallback_to_system_root:
                print("提示: 未检测到非系统盘，已自动追加系统盘根目录以避免遗漏。")
        print(f"文件类型: {', '.join(selected_groups)} ({len(extensions)} 种扩展名)")
        
        if not args.trace_only:
            print(f"排除目录: {len(exclude_dirs)} 个")
    
    result = None
    trace_result = None
    
    # ============================================================
    # 文件系统扫描
    # ============================================================
    if not args.trace_only:
        if not args.quiet:
            print("\n开始文件扫描，请稍候...")
        
        # 进度回调
        last_count = [0]
        def on_progress(path: str, count: int):
            if not args.quiet and count - last_count[0] >= 100:
                print(f"  已扫描 {count:,} 个文件...", end="\r")
                last_count[0] = count
        
        # 执行扫描
        from doc_scanner import scan_directory
        result = scan_directory(
            directories=scan_dirs,
            extensions=extensions,
            exclude_dirs=exclude_dirs,
            progress_callback=on_progress if not args.quiet else None,
        )
        
        if not args.quiet:
            print(" " * 50, end="\r")  # 清除进度行
            print_summary(result, show_top_files=args.top_files)
            
            if args.show_dirs:
                print_directory_distribution(result)
    
    # ============================================================
    # 痕迹分析
    # ============================================================
    if args.trace or args.trace_only:
        if not args.quiet:
            print("\n开始痕迹分析，请稍候...")
        
        trace_result = analyze_traces(
            extensions=extensions,
            include_registry=not args.no_registry,
            include_filesystem=True,
            include_browser=not args.no_browser,
        )
        
        if not args.quiet:
            print_trace_summary(trace_result)
    
    # ============================================================
    # 生成报告
    # ============================================================
    if not args.no_report:
        output_paths = []
        
        # 文件扫描报告
        if result and result.files:
            if args.format in ("csv", "both"):
                csv_path = args.output if args.format == "csv" and args.output else None
                csv_path = export_to_csv(result, csv_path)
                output_paths.append(("文件清单", csv_path))
            
            if args.format in ("json", "both"):
                json_path = args.output if args.format == "json" and args.output else None
                json_path = export_to_json(result, json_path)
                output_paths.append(("文件清单", json_path))
        
        # 痕迹分析报告
        if trace_result and trace_result.traces:
            trace_csv = export_traces_to_csv(trace_result)
            output_paths.append(("痕迹分析", trace_csv))
        
        if output_paths:
            if args.quiet:
                for _, p in output_paths:
                    print(p)
            else:
                print(f"\n报告已生成:")
                for label, p in output_paths:
                    print(f"  [{label}] {p}")
        elif not args.quiet:
            if args.trace_only:
                if not trace_result or not trace_result.traces:
                    print("\n未找到任何匹配的痕迹。")
            else:
                print("\n未找到任何匹配的文件或痕迹。")
    
    return 0


# ============================================================
# 入口
# ============================================================

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\n用户中断")
        sys.exit(130)
    except Exception as e:
        print(f"\n错误: {e}")
        sys.exit(1)
