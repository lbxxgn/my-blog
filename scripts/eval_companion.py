#!/usr/bin/env python3
"""个人智能体评测入口。

离线基线（默认，无需 API Key，不碰真实数据库，在临时库上跑确定性检索/工具/权限/引用评测）：
    .venv/bin/python scripts/eval_companion.py

真实模型评测（使用指定用户的已配置模型跑 30 题黄金问题集，会产生真实模型调用费用）：
    .venv/bin/python scripts/eval_companion.py --live --user-id 1 [--limit 5] [--output report.json]
"""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('SKIP_SECRET_KEY_CHECK', '1')

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / '.env', override=False)


def main():
    parser = argparse.ArgumentParser(description='个人智能体评测')
    parser.add_argument('--live', action='store_true', help='使用真实用户与模型跑黄金问题（默认离线确定性基线）')
    parser.add_argument('--user-id', type=int, default=None)
    parser.add_argument('--in-place', action='store_true', help='直接写入当前数据库跑评测（默认复制临时快照库，不污染真实数据）')
    parser.add_argument('--limit', type=int, default=None)
    parser.add_argument('--output', type=str, default='', help='可选：把完整报告 JSON 写到指定文件')
    parser.add_argument('--fail-under', type=float, default=None, help='通过率低于该值时退出码为 1（如 0.8）')
    args = parser.parse_args()

    if args.live:
        os.environ['BACKGROUND_WORKERS_DISABLED'] = '1'
        from backend.app import app
        from backend.models.db import get_db_context
        from backend.services.agent.eval import run_live_eval
        with app.app_context():
            uid = args.user_id
            if not uid:
                with get_db_context() as conn:
                    row = conn.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone() or conn.execute('SELECT id FROM users ORDER BY id LIMIT 1').fetchone()
                uid = row['id'] if row else 1
            report = run_live_eval(uid, limit=args.limit, in_place=args.in_place)
    else:
        from backend.services.agent.eval import run_offline_eval
        report = run_offline_eval()

    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'报告已写入 {args.output}')

    print('=' * 60)
    print(f"模式: {report['mode']} | 用例: {report['passed_cases']}/{report['total_cases']} ({report['pass_rate'] * 100:.1f}%)")
    if report['mode'] == 'offline':
        print('指标明细：')
        for k, v in report['metrics'].items():
            print(f'  {k}: {v}')
        print(f"目标门槛全部达标: {report['targets_met']}")
        for f in report['failures']:
            print(f"  [FAIL] {f['id']}: {f.get('detail', '')}")
    else:
        print(f"运行位置: {'当前数据库（in-place）' if report.get('snapshot') == 'in_place' else '临时快照副本（不影响真实数据）'}")
        print(f"平均耗时: {report['avg_latency_ms']} ms | 总 tokens: {report['total_tokens']} | 估算费用: {report['total_cost']}")
        for label, key in (
            ('预期来源命中率（链接或正文提及）', 'source_expected_pass_rate'),
            ('结构化引用准确率（来源链接命中）', 'source_citation_accuracy'),
            ('诚实拒答/不确定准确率', 'refusal_accuracy'),
        ):
            val = report.get(key)
            val_text = 'N/A（本次题目未覆盖）' if val is None else f'{val * 100:.1f}%'
            print(f'  {label}: {val_text}')
        if report.get('aborted_early'):
            print(f"[提前终止] {report.get('abort_reason')}")
        for cat, st in report['by_category'].items():
            print(f"  {cat}: {st['passed']}/{st['total']} ({st['rate'] * 100:.1f}%)")
        for r in report['results']:
            if not r['passed']:
                print(f"  [FAIL] {r['id']} ({r['category']}): {'; '.join(r['reasons'])}")

    threshold = args.fail_under
    if threshold is None and report['mode'] == 'offline':
        threshold = 0.8
    if report.get('aborted_early') or (threshold is not None and report['pass_rate'] < threshold):
        sys.exit(1)


if __name__ == '__main__':
    main()
