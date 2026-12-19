"""Opt-in synthetic five-role showcase. No customer data or runtime deployment.

HERMES_DEMO_FIVE=1 on a fresh demo data directory. Repeat startup is idempotent.
This only registers definitions and sample counts; it never calls DeepSeek Harness.
"""
import json
import os
from datetime import date
from . import db
from .skills_service import DSH_SKILL_AGENT_MAP


def seed_demo():
    existing = db.list_agent_codes()
    for slug, item in DSH_SKILL_AGENT_MAP.items():
        if item['code'] in existing:
            continue
        code, name = item['code'], item['name']
        desc = f"{item['stage']} · 合成演示定义。执行需另行接入 DeepSeek Harness。"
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
