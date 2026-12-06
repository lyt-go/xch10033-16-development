"""复审材料包场景种子数据。

场景与既有示例数据对齐：
- 技术评审 ``tech_review#2``：PLOT-004 地块修复方案，状态「需修改」，
  退改意见为「热脱附参数需重新核算」「补充小试实验数据」。
- 修复方案 ``remedy_plan#3``：PLOT-004，REMEDY-003，编制人周海涛，
  技术负责人秦立峰负责提交修复覆盖范围。

同一次退改申请 ``RA-2026-0002`` 下预置一套 V1 边界资料：
- CH-01 热脱附参数章节：范围修订前已由评审组单独确认「符合」，结论可沿原结论办理；
- CH-02 小试数据章节：未确认，且必备附件《小试实验报告.pdf》缺失；
- CH-03 覆盖范围边界章节：与方案范围版本绑定（scope_related）；
- CH-04 高级氧化监测章节：未确认但附件齐备。

V2 新版边界不在种子里直接生效，而由「技术负责人提交新修复范围」动作产生，
用于复现「下载已点击、新范围刚提交、包尚未取到」的并发交接。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

APPLICATION_KEY = "RA-2026-0002"
PLOT_NUMBER = "PLOT-004"
REVIEW_ID = 2
PLAN_ID = 3
PLAN_CODE = "REMEDY-003"
PREPARER = "周海涛"
TECH_OWNER = "秦立峰"

SEED_APPLICATION: dict[str, Any] = {
    "application_key": APPLICATION_KEY,
    "application_no": "TG-SH-2026-0002",
    "title": "PLOT-004地块修复方案退改复审申请",
    "plot_number": PLOT_NUMBER,
    "tech_review_id": REVIEW_ID,
    "remedy_plan_id": PLAN_ID,
    "plan_code": PLAN_CODE,
    "preparer": PREPARER,
    "tech_owner": TECH_OWNER,
    "review_status": "需修改",
    "review_date": "2026-09-05",
    "created_at": "2026-09-06T09:00:00+08:00",
    "remark": "退改意见要求修改后重新提交评审；材料包用于修复方案补审入口。",
    "derived": False,
}

# 仅预置当前生效的 V1；V2 由范围修订动作写入。
SEED_SCOPE_VERSIONS: list[dict[str, Any]] = [
    {
        "application_key": APPLICATION_KEY,
        "plan_id": PLAN_ID,
        "version": "V1",
        "seq": 1,
        "scope_code": "SCOPE-REMEDY-003-V1",
        "name": "PLOT-004修复覆盖范围（首版边界）",
        "coverage": (
            "热脱附一区（原农药仓库用地）约0.80hm²，高级氧化辅助区约0.30hm²；"
            "东侧DDT临时堆放场未纳入本版修复边界，仅做围挡管控。"
        ),
        "boundary_text": (
            "北界：原农药仓库北围墙；东界：厂区道路中线（不含东侧DDT临时堆放场）；"
            "南界：农田排水沟北侧；西界：PLOT-004地块西界。"
        ),
        "areas": [
            {"zone": "热脱附一区", "area_hm2": 0.80, "note": "原农药仓库用地，DDT/对硫磷污染核心区"},
            {"zone": "高级氧化辅助区", "area_hm2": 0.30, "note": "热脱附尾气与氧化处理辅助区"},
        ],
        "total_area_hm2": 1.10,
        "submitted_by": TECH_OWNER,
        "submitted_at": "2026-08-02T09:30:00+08:00",
        "change_note": "随REMEDY-003首版方案确定修复边界",
        "revision_of": None,
        "is_current": True,
    },
]

SEED_CHAPTERS: list[dict[str, Any]] = [
    {
        "chapter_no": "CH-01",
        "application_key": APPLICATION_KEY,
        "review_id": REVIEW_ID,
        "order": 1,
        "title": "热脱附工艺参数复核章节",
        "opinion": "热脱附参数需重新核算：原设计处理温度与停留时间缺乏小试支撑，须按退改意见补充核算口径。",
        "requirement": "提交温度-停留时间核算表，明确DDT/对硫磷达标工况参数。",
        "scope_related": False,
        "confirmation": {
            "state": "confirmed",
            "conclusion": "符合：550℃、停留时间≥35min 的核算口径予以认可，该章节沿2026-09-12单独确认结论办理。",
            "confirmed_by": "徐教授",
            "confirmed_at": "2026-09-12T10:20:00+08:00",
            "confirmed_before_scope_revision": True,
        },
        "confirmation_history": [
            {
                "action": "单独确认符合",
                "at": "2026-09-12T10:20:00+08:00",
                "by": "徐教授",
                "conclusion": "参数核算口径符合要求，可作为补审沿用章节",
                "scope_version_at_time": "V1",
            }
        ],
        "attachments": [
            {
                "attachment_no": "ATT-CH01-01",
                "name": "热脱附参数核算表.pdf",
                "kind": "核算表",
                "required": True,
                "present": True,
                "size_bytes": 184320,
                "content_excerpt": "550℃工况下停留时间35min；DDT去除率设计保证值≥99%；核算人：周海涛。",
            }
        ],
        "evidence_excerpts": [
            {
                "evidence_no": "EV-CH01-01",
                "source_module": "effect_assess",
                "source_ref": "effect_assess#4 / 关联方案 REMEDY-003",
                "quote": "DDT残留 12.3 mg/kg（修复前）→ 5.6 mg/kg（中期，2026-11-01），达标情况：未达标，需延长处理。",
                "note": "中期评估支撑工艺参数重新核算",
            },
            {
                "evidence_no": "EV-CH01-02",
                "source_module": "remedy_progress",
                "source_ref": "remedy_progress#4 / REMEDY-003 热脱附处理",
                "quote": "热脱附处理完成进度25%，修复量2100m³土壤；设备故障导致进度延误（异常记录）。",
                "note": "现场工况与参数核算相互印证",
            },
        ],
    },
    {
        "chapter_no": "CH-02",
        "application_key": APPLICATION_KEY,
        "review_id": REVIEW_ID,
        "order": 2,
        "title": "小试实验数据补充章节",
        "opinion": "补充小试实验数据，验证热脱附对DDT、对硫磷的去除率，并给出可放大的工况区间。",
        "requirement": "提交经实验室审核盖章的完整小试实验报告（含去除率、温度/停留时间梯度、平行样）。",
        "scope_related": False,
        "confirmation": {
            "state": "unconfirmed",
            "conclusion": "",
            "confirmed_by": "",
            "confirmed_at": "",
            "confirmed_before_scope_revision": False,
        },
        "confirmation_history": [],
        "attachments": [
            {
                "attachment_no": "ATT-CH02-01",
                "name": "小试实验方案.pdf",
                "kind": "实验方案",
                "required": False,
                "present": True,
                "size_bytes": 96200,
                "content_excerpt": "小试采用回转式热脱附装置，设450/500/550℃三档，停留时间20/30/35min梯度。",
            },
            {
                "attachment_no": "ATT-CH02-02",
                "name": "小试实验报告.pdf",
                "kind": "实验报告",
                "required": True,
                "present": False,
                "size_bytes": 0,
                "content_excerpt": "",
                "missing_reason": "实验室正式报告尚在审核盖章，导出材料包时附件缺失。",
            },
        ],
        "evidence_excerpts": [
            {
                "evidence_no": "EV-CH02-01",
                "source_module": "小试原始记录（草稿，未盖章）",
                "source_ref": "raw-lab-notes/2026-09",
                "quote": "草稿记录：550℃/35min 条件下 DDT 去除率91.2%、对硫磷去除率95.7%（平行样偏差待核）。",
                "note": "仅为草稿摘录，不能替代正式实验报告附件",
            }
        ],
    },
    {
        "chapter_no": "CH-03",
        "application_key": APPLICATION_KEY,
        "review_id": REVIEW_ID,
        "order": 3,
        "title": "修复覆盖范围与边界章节",
        "opinion": "明确热脱附区与高级氧化区的边界坐标；东侧DDT临时堆放场是否纳入本次修复范围必须给出结论。",
        "requirement": "提交带坐标的边界图与范围说明，章节口径必须与材料包内方案范围版本完全一致。",
        "scope_related": True,
        "confirmation": {
            "state": "unconfirmed",
            "conclusion": "",
            "confirmed_by": "",
            "confirmed_at": "",
            "confirmed_before_scope_revision": False,
        },
        "confirmation_history": [],
        "attachments": [
            {
                "attachment_no": "ATT-CH03-01",
                "name": "PLOT-004修复边界图-V1.dwg",
                "kind": "边界图",
                "required": True,
                "present": True,
                "size_bytes": 2_412_000,
                "content_excerpt": "V1边界多边形含热脱附一区、高级氧化辅助区；东侧堆放场以虚线管控范围表示。",
            },
            {
                "attachment_no": "ATT-CH03-02",
                "name": "修复范围说明-V1.pdf",
                "kind": "范围说明",
                "required": True,
                "present": True,
                "size_bytes": 142_800,
                "content_excerpt": "V1修复总面积1.10hm²，不含东侧DDT临时堆放场；该堆场实施围挡封闭与定期监测。",
            },
        ],
        "evidence_excerpts": [
            {
                "evidence_no": "EV-CH03-01",
                "source_module": "enterprise_super",
                "source_ref": "enterprise_super#1 / 江城农药集团 PLOT-004",
                "quote": "危废管理不规范，已立案；监管地块 PLOT-004，排污类型危险废物。",
                "note": "东侧堆放场历史堆存DDT相关废物，边界争议来源",
            },
            {
                "evidence_no": "EV-CH03-02",
                "source_module": "control_measure",
                "source_ref": "PLOT-004 管控记录（围挡封闭）",
                "quote": "PLOT-004 采取围挡封闭、设置警示牌、限制进入；修复完成前持续管控。",
                "note": "未纳入修复边界区域的现行管控措施",
            },
        ],
    },
    {
        "chapter_no": "CH-04",
        "application_key": APPLICATION_KEY,
        "review_id": REVIEW_ID,
        "order": 4,
        "title": "高级氧化辅助区运行与监测章节",
        "opinion": "补充高级氧化药剂投加量核算，并明确辅助区地下水监测频次与预警阈值。",
        "requirement": "提交药剂投加方案与地下水监测计划，数据与修复进展记录一致。",
        "scope_related": False,
        "confirmation": {
            "state": "unconfirmed",
            "conclusion": "",
            "confirmed_by": "",
            "confirmed_at": "",
            "confirmed_before_scope_revision": False,
        },
        "confirmation_history": [],
        "attachments": [
            {
                "attachment_no": "ATT-CH04-01",
                "name": "高级氧化药剂投加方案.pdf",
                "kind": "技术方案",
                "required": True,
                "present": True,
                "size_bytes": 205_400,
                "content_excerpt": "氧化剂投加浓度按小试1.2倍安全系数取值；辅助区800m³氧化处理。",
            },
            {
                "attachment_no": "ATT-CH04-02",
                "name": "地下水监测计划.pdf",
                "kind": "监测计划",
                "required": True,
                "present": True,
                "size_bytes": 118_900,
                "content_excerpt": "辅助区上下游各设1口监测井，每月监测1次DDT/对硫磷，预警值按风险管控值80%设置。",
            },
        ],
        "evidence_excerpts": [
            {
                "evidence_no": "EV-CH04-01",
                "source_module": "remedy_progress",
                "source_ref": "remedy_progress#5 / REMEDY-003 高级氧化辅助区",
                "quote": "高级氧化辅助区完成进度15%，修复量800m³氧化处理；氧化槽运行正常。",
                "note": "投加方案与现场工程量对应",
            }
        ],
    },
]


def seed_bundle() -> dict[str, Any]:
    """返回深拷贝，避免调用方改动种子常量。"""
    return {
        "application": deepcopy(SEED_APPLICATION),
        "scope_versions": deepcopy(SEED_SCOPE_VERSIONS),
        "chapters": deepcopy(SEED_CHAPTERS),
    }
