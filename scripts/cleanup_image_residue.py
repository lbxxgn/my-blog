#!/usr/bin/env python3
"""清理图片优化体系的历史残留文件与失效记录（默认只试运行，不改动任何数据）。

清理范围：
1. static/uploads/images/ 下的旧单文件产物 *_optimized.webp、*_thumb.webp（无引用时删除）
2. static/uploads/optimized/ 下无任何引用的孤儿文件与中断残留的 *.tmp
3. 可选 --prune-dangling-records：原图已丢失的 optimized_images 记录及其独占优化文件
   （删除记录前会自动用 SQLite backup API 备份数据库到同级 backups/）
4. 可选 --check-stale：检测旧版固定外框规则遗留的过窄/尺寸不符优化图并提示重生成
   （只报告不删除；重生成请运行 scripts/regenerate_optimized_images.py）

用法：
    python scripts/cleanup_image_residue.py                    # 试运行（默认）
    python scripts/cleanup_image_residue.py --apply            # 实际删除遗留文件与孤儿
    python scripts/cleanup_image_residue.py --apply --prune-dangling-records
    python scripts/cleanup_image_residue.py --check-stale      # 附带检测历史过窄优化图
    python scripts/cleanup_image_residue.py --json --apply
"""

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 清理脚本是运维 CLI，不需要 Web 会话密钥；并加载 .env 以读取正确的 DATABASE_URL
os.environ.setdefault('SKIP_SECRET_KEY_CHECK', '1')
try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / '.env', override=False)
except ImportError:
    pass


def _fmt_kb(n):
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return '0 KB'
    if n < 1024 * 1024:
        return f'{n / 1024:.1f} KB'
    return f'{n / (1024 * 1024):.2f} MB'


def _print_report(report):
    s = report['summary']
    mode = '试运行（不删除，使用 --apply 执行）' if report.get('dry_run') else '实际执行'
    print('🧹 图片优化残留清理')
    print(f'上传目录: {report["upload_root"]}')
    print(f'模式: {mode}')
    print('-' * 56)
    print(f'1) 旧单文件产物 (*_optimized.webp / *_thumb.webp): {s["legacy_count"]} 个 '
          f'({_fmt_kb(s["legacy_bytes"])})'
          + (f'，其中 {s["skipped_referenced_legacy"]} 个仍被引用已保留' if s['skipped_referenced_legacy'] else ''))
    print(f'2) optimized/ 孤儿/临时文件: {s["orphan_optimized_count"]} 个 '
          f'({_fmt_kb(s["orphan_optimized_bytes"])})')
    print(f'3) 原图丢失的失效记录: {s["dangling_record_count"]} 条 '
          f'(涉及优化文件 {s["dangling_file_count"]} 个，{_fmt_kb(s["dangling_bytes"])})')
    if not report.get('prune_dangling_records') and s['dangling_record_count']:
        print('   ↳ 默认保留；确认要清理请加 --prune-dangling-records 与 --apply')
    if report.get('kept_business_referenced_files'):
        print(f'   ↳ 其中 {len(report["kept_business_referenced_files"])} 个优化文件仍被正文引用，只删记录、保留文件')
    if report.get('check_stale') or s['stale_count']:
        print(f'4) 旧规则尺寸不符（如历史窄缩略图）: {s["stale_count"]} 条（只提示不删除）')
        for sample in report.get('stale_records', [])[:5]:
            diff = ', '.join(
                f'{m["size"]} {m["actual"][0]}x{m["actual"][1]}→{m["expected"][0]}x{m["expected"][1]}'
                for m in sample['mismatches']
            )
            print(f'   - #{sample["id"]}: {diff}')
        if s['stale_count']:
            print('   ↳ 建议执行: python scripts/regenerate_optimized_images.py')

    print('-' * 56)
    if report.get('dry_run'):
        print(f'待清理文件 {s["pending_cleanup_count"]} 个 ({_fmt_kb(s["pending_cleanup_bytes"])})'
              + (f'，待清理记录 {len(report.get("planned_record_deletes", []))} 条'
                 if report.get('prune_dangling_records') else ''))
        for item in report.get('planned_file_deletes', [])[:10]:
            print(f'   - [{item["reason"]}] {item["rel"]}')
        if len(report.get('planned_file_deletes', [])) > 10:
            print(f'   ... 共 {len(report["planned_file_deletes"])} 个')
        print('确认后运行: python scripts/cleanup_image_residue.py --apply'
              + (' --prune-dangling-records' if report.get('prune_dangling_records') else ''))
    else:
        print(f'已删除文件: {report["deleted_count"]} 个 ({_fmt_kb(report["deleted_bytes"])})')
        if report.get('deleted_records'):
            print(f'已删除失效记录: {report["deleted_records"]} 条')
        if report.get('backup_file'):
            print(f'数据库备份: {report["backup_file"]}')
        if report.get('failed_files'):
            print(f'⚠️ 删除失败: {len(report["failed_files"])} 个')
            for f in report['failed_files'][:5]:
                print(f'   - {f["path"]}: {f.get("error")}')


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='清理图片优化体系的历史残留文件与失效记录（默认试运行）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('--dry-run', action='store_true', default=True,
                        help='试运行，只扫描出报告不删除（默认）')
    parser.add_argument('--apply', action='store_true',
                        help='实际执行删除（取消试运行）')
    parser.add_argument('--prune-dangling-records', action='store_true',
                        help='同时清理原图已丢失的 optimized_images 记录及其独占优化文件')
    parser.add_argument('--check-stale', action='store_true',
                        help='检测旧规则遗留的过窄/尺寸不符优化图（只提示重生成，不删除）')
    parser.add_argument('--no-db-backup', action='store_true',
                        help='清理 DB 记录前不自动做 SQLite 备份（不推荐）')
    parser.add_argument('--upload-folder', default=None,
                        help='自定义 uploads 根目录（默认取 config.UPLOAD_FOLDER）')
    parser.add_argument('--json', action='store_true', dest='as_json',
                        help='以 JSON 输出完整报告')
    args = parser.parse_args(argv)

    from backend.services.image_residue_cleanup import cleanup_image_residue

    report = cleanup_image_residue(
        dry_run=not args.apply,
        prune_dangling_records=args.prune_dangling_records,
        upload_folder=args.upload_folder,
        check_stale=args.check_stale,
        backup_database=not args.no_db_backup,
    )
    report['check_stale'] = bool(args.check_stale)

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_report(report)
    return 1 if report.get('failed_files') else 0


if __name__ == '__main__':
    sys.exit(main())
