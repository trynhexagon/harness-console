"""Opt-in synthetic five-role showcase. No customer data or runtime deployment.

HERMES_DEMO_FIVE=1 on a fresh demo data directory. Repeat startup is idempotent.
Definitions and sample counts are seeded once. Example runs and documents exist
only in the read response and never call a model or a worker.
"""
import json
import os
from dataclasses import dataclass
from datetime import date
from . import db
from .skills_service import DSH_SKILL_AGENT_MAP


@dataclass(frozen=True)
class Example:
    task: str
    result: str
    review: str
    checks: tuple
    outputs: tuple


EXAMPLES = {
    'DE-01': Example(
        '核对站点类型和共享户数，分别列出标准报价与待核实的报价。',
        '12 条报价中，10 条可按标准计算，2 条缺少共享户数。',
        '请补齐站点 A03 和 A09 的共享户数，再核定对应租金。',
        (('站点类型', '12 条', '全部匹配'), ('共享户数', '10 条', '可计算'),
         ('缺少户数', '2 条', '暂停报价')),
        ('标准报价', '待核实站点')),
    'DE-02': Example(
        '核验起租日期、签章和资源记录，标出需要补齐材料的订单。',
        '5 个批次共 20 笔订单，18 笔材料完整，2 笔缺少签章。',
        '请先核对第 4 批的两份验收单，再确认这两笔订单的起租日期。',
        (('批次覆盖', '5 批', '无遗漏'), ('材料齐全', '18 笔', '可复核'),
         ('签章缺失', '2 笔', '待补件')),
        ('批次汇总', '起租明细', '补件清单')),
    'DE-03': Example(
        '比对变更台账和设备记录，找出仍然关联原订单的设备。',
        '16 条变更中，15 条已匹配，1 台设备仍关联原订单。',
        '请核查设备 C07 的生效日期和新订单编号，确认后再更新关联。',
        (('变更类型', '4 类', '均有记录'), ('订单一致', '15 条', '匹配'),
         ('原订单残留', '1 条', '待确认')),
        ('变更核对表', '关联差异')),
    'DE-04': Example(
        '清理套表中的重复合计行，拆分明细并核对分表与总表。',
        '剔除 3 行重复合计后，分表与总表均为 120 条明细，条数相符。',
        '请抽查分表 D02 的分类归属，确认每条明细只计入一个分组。',
        (('清洗前', '123 行', '含 3 行合计'), ('分表合计', '120 条', '与总表一致'),
         ('条数差异', '0 条', '分组待抽查')),
        ('清洗记录', '分表 D01', '分表 D02', '分表 D03', '调平清单')),
    'DE-05': Example(
        '汇总月末计提明细，按收入类别比对本月与上月的变化。',
        '12 个收入类别中，11 个可直接对比，1 个新增类别缺少上月基数。',
        '请确认新增类别 E12 的启用月份。上月基数缺失时，保留空值。',
        (('来源表', '4 张', '已汇总'), ('可比类别', '11 个', '可计算环比'),
         ('新增类别', '1 个', '暂不计算环比')),
        ('计提汇总', '分类对比', '新增类别')),
}


def example_runs():
    """Read-only, reproducible examples. No database IDs, files or private config."""
    runs = []
    for item in DSH_SKILL_AGENT_MAP.values():
        code = item['code']
        index = int(code[-2:])
        sample = EXAMPLES[code]
        title = f"{code} · {item['name']}"
        report = (
            f"# {title}\n\n合成示例 · 模型报告\n\n"
            f"## 核对结果\n\n{sample.result}\n\n"
            f"## 人工复核\n\n{sample.review}\n\n"
            "本示例未调用模型或执行核算，未提交业务数据。\n"
        )
        checks = '\n'.join('| ' + ' | '.join(row) + ' |' for row in sample.checks)
        kernel = (
            f"# {title}\n\n合成示例 · 核算报告\n\n{sample.task}\n\n"
            f"| 检查项 | 数量 | 核对结果 |\n| --- | --- | --- |\n{checks}\n\n"
            f"## 人工复核\n\n{sample.review}\n"
        )
        request_id = 'demo-' + code
        outputs = [{'name': name + '.xlsx'} for name in sample.outputs] + [{'name': '核算报告.md'}]
        calls = [
            {'response_id': f'{request_id}-{stage}', 'model': 'demo-chat',
             'usage': {'prompt_tokens': prompt, 'completion_tokens': answer,
                       'total_tokens': prompt + answer}}
            for stage, prompt, answer in [('plan', 68, 20), ('review', 190 + 17 * len(outputs), 94 + index)]
        ]
        detail = {'demo': True, 'provider': 'demo', 'model': 'demo-chat', 'model_calls': calls,
                  'artifact_ids': [], 'output_count': len(outputs), 'counts_sync': 'demo'}
        receipt = {**detail, 'tool': {'code': code, 'request_id': request_id,
                                     'status': 'simulated', 'outputs': outputs}}
        detail['demo_documents'] = [
            {'filename': f'{code}_worker-report.md', 'content': report},
            {'filename': f'{code}_worker-kernel.md', 'content': kernel},
            {'filename': f'{code}_worker-receipt.json',
             'content': json.dumps(receipt, ensure_ascii=False, indent=2)},
        ]
        runs.append({
            'id': index, 'pipeline_run_id': index, 'demo': True, 'tenant_id': db.DEFAULT_TENANT_ID,
            'request_id': request_id, 'code': code, 'status': 'done', 'error': None,
            'started_at': f'2026-01-01T09:{index:02d}:00+08:00',
            'finished_at': f'2026-01-01T09:{index:02d}:08+08:00', 'detail': detail,
        })
    return sorted(runs, key=lambda run: run['id'], reverse=True)


def seed_demo():
    existing = db.list_agent_codes()
    for slug, item in DSH_SKILL_AGENT_MAP.items():
        if item['code'] in existing:
            continue
        code, name = item['code'], item['name']
        desc = f"合成示例 · {EXAMPLES[code].task}"
        agent_md = f"# {name}\n\n编号：{code}\n\n{desc}\n\n只处理已授权输入；结果需人工核验。\n"
        memory_md = '# Memory\n\n合成演示，尚无真实业务记忆。\n'
        aid = db.insert_agent_def(slug=slug, code=code, name=name, role='数字员工',
            description=desc, system_prompt=agent_md, origin='user', owner_tenant_id=1,
            runtime='deepseek-harness', status='registered', planner_model=None, executor_model=None)
        db.insert_agent_version(aid, '0.1.0', 'draft', None, '合成演示定义',
            content_agent_md=agent_md, content_memory_md=memory_md)
        for kind, fname, content in [('agent_md','Agent.md',agent_md),('memory_md','Memory.md',memory_md)]:
            path = os.path.join(db.agent_dir(slug), fname)
            size = db.write_file(path, content)
            db.insert_artifact(run_id=None, agent_def_id=aid, tenant_id=1, type_=kind,
                filename=fname, path=path, version=1, size=size)
        # Public sample skills are catalogue definitions, not executable adapters.
        conn = db.get_conn()
        with conn:
            if not conn.execute('SELECT id FROM skill_def WHERE slug=?', (slug,)).fetchone():
                sid = conn.execute('INSERT INTO skill_def (slug,name,kind,origin,description,status,created_at) VALUES (?,?,?,?,?,?,?)',
                    (slug,name,'workflow','demo',desc,'draft',db.now_iso())).lastrowid
                conn.execute('INSERT INTO skill_version (skill_def_id,version,status,content_md,changelog,created_at) VALUES (?,?,?,?,?,?)',
                    (sid,'0.1.0','draft',agent_md,'合成演示定义',db.now_iso()))
    count_path = os.path.join(db.DATA_DIR, 'dsh-five-counts.json')
    if not os.path.exists(count_path):
        db.write_file(count_path,json.dumps({'version':1,'tenant':1,'days':{date.today().isoformat():
            {slug:{'seed':(i+1)*3,'live':0,'other':0} for i,slug in enumerate(DSH_SKILL_AGENT_MAP)}}},ensure_ascii=False))
