#!/usr/bin/env python3
"""复审材料包端到端验收脚本（仅用标准库，可对任意已启动的后端运行）。

复现任务陈述中的完整交接场景：
  1. 重置到 PLOT-004 / 评审#2 / 方案#3 的 V1 边界种子；
  2. 编制人发起「原下载请求」，并发重复提交只生效一次（同一原下载编号）；
  3. 模拟旧下载回包失败后用同一编号重试，取回同一冻结材料包；
  4. 另一操作端（技术负责人）提交 V2 新修复范围；
  5. 旧下载联的包仍锚定 V1，三件套同处理号/同版本套，返回接续指引；
  6. 核对修订前已单独确认的 CH-01 仍可单独复查；
  7. 缺附件的 CH-02 未确认章节不能交卷（422），混装 V2 编号被拒（409）；
  8. 补齐材料后用下载联提交 V1 对应版本补审，产生唯一补审联；
  9. 模拟补审回包丢失后重试：不产生第二项已受理补审；
  10. 历史档案指纹复查；另取 V2 材料包验证新版自成一套。

用法：
  python scripts/acceptance_review_package.py [--base-url http://127.0.0.1:8000]
                                              [--report /tmp/...json]
后端需先启动：
  cd backend && WORKBENCH_DB=/tmp/rp-accept.sqlite3 .venv/bin/python -m uvicorn \
      app.main:app --host 127.0.0.1 --port 8231
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))


class CheckRunner:
    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")
        self.checks: list[dict] = []
        self.failures = 0
        self._print_lock = threading.Lock()

    def request(self, method: str, path: str, body: dict | None = None,
                headers: dict | None = None, raw: bool = False):
        url = f"{self.base}{path}"
        data = None
        hdrs = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8")
                status = resp.status
                ctype = resp.headers.get("content-type", "")
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            ctype = exc.headers.get("content-type", "") if exc.headers else ""
        if raw or "application/json" not in ctype:
            return status, text, ctype
        try:
            return status, json.loads(text), ctype
        except json.JSONDecodeError:
            return status, {"_raw": text}, ctype

    def check(self, label: str, condition: bool, detail: str = "") -> bool:
        ok = bool(condition)
        self.checks.append({"label": label, "ok": ok, "detail": detail[:600]})
        if not ok:
            self.failures += 1
        with self._print_lock:
            mark = "PASS" if ok else "FAIL"
            print(f"[{mark}] {label}" + (f" — {detail}" if detail and not ok else ""))
        return ok

    def step(self, title: str) -> None:
        print(f"\n=== {title} ===")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--report", default="/tmp/review-package-acceptance-report.json")
    args = parser.parse_args()
    runner = CheckRunner(args.base_url)

    status, health, _ = runner.request("GET", "/api/health")
    runner.check("健康检查", status == 200 and health.get("ok") is True, str(health)[:200])

    # 0. 重置演示场景，保证可重复执行
    status, reset, _ = runner.request("POST", "/api/review-packages/reset", {})
    runner.check("重置复审材料包场景", status == 200 and reset.get("ok") is True, str(reset)[:200])

    # 1. 种子场景核对
    runner.step("1. 种子场景：同一申请 RA-2026-0002 的 V1 边界与四个退改章节")
    status, apps, _ = runner.request("GET", "/api/review-packages/applications")
    app_detail = next((a for a in apps["items"] if a["application"]["application_key"] == "RA-2026-0002"), None)
    runner.check("存在 PLOT-004 退改申请（评审#2/方案#3）", app_detail is not None, str(apps)[:200])
    if app_detail:
        versions = [v["version"] for v in app_detail["scope_versions"]]
        chapters = {c["chapter_no"]: c for c in app_detail["chapters"]}
        runner.check("初始只有 V1 范围版本", versions == ["V1"], str(versions))
        ch01 = chapters.get("CH-01", {})
        runner.check("CH-01 为修订前已单独确认符合章节",
                     ch01.get("confirmation", {}).get("state") == "confirmed"
                     and ch01["confirmation"].get("confirmed_before_scope_revision") is True)
        ch02 = chapters.get("CH-02", {})
        missing = [a["name"] for a in ch02.get("attachments", []) if a.get("required") and not a.get("present")]
        runner.check("CH-02 存在缺失必备附件《小试实验报告.pdf》", missing == ["小试实验报告.pdf"], str(missing))

    # 2. 原下载请求 + 并发重复提交只生效一次
    runner.step("2. 编制人点击下载退改材料；并发重复提交同一原下载请求")
    original_body = {"review_id": 2, "plan_id": 3, "request_id": "ACCEPT-REQ-OLD-001",
                     "actor": "周海涛", "remark": "旧评审材料导出（V1 交接）"}

    def post_once(_idx: int):
        return runner.request("POST", "/api/review-packages/download-requests", dict(original_body))

    with ThreadPoolExecutor(max_workers=6) as pool:
        concurrent_results = list(pool.map(post_once, range(6)))
    numbers = {r[1].get("download_no") for r in concurrent_results if isinstance(r[1], dict)}
    statuses = {r[0] for r in concurrent_results}
    runner.check("6 个并发重复请求全部 200", statuses == {200}, str(statuses))
    runner.check("重复提交只生成一个原下载编号", len(numbers) == 1, str(numbers))
    dl = next(iter(numbers)) if numbers else None
    replay_flags = [r[1].get("replayed") for r in concurrent_results if isinstance(r[1], dict)]
    runner.check("恰好一次首次生效，其余均为重放", replay_flags.count(False) == 1 and replay_flags.count(True) == 5,
                 str(replay_flags))

    # 串行再重复一次（模拟客户端重试）
    status, again, _ = runner.request("POST", "/api/review-packages/download-requests", dict(original_body))
    runner.check("串行重试仍返回同一下载联", status == 200 and again.get("download_no") == dl and again.get("replayed") is True)

    # 3. 模拟旧下载失败后重试
    runner.step("3. 模拟旧下载回包失败，用同一编号重试取回冻结包")
    status, armed, _ = runner.request("POST", "/api/review-packages/faults/arm",
                                      {"download_no": dl, "fail_times": 1})
    runner.check("故障注入已武装", status == 200 and armed.get("armed") is True, str(armed)[:200])
    status, failed, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/package")
    runner.check("首次取包返回 503 且码为 DOWNLOAD_PACKAGE_FETCH_FAILED",
                 status == 503 and failed.get("code") == "DOWNLOAD_PACKAGE_FETCH_FAILED", f"{status} {failed}")
    status, pkg_resp, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/package")
    runner.check("重试取包成功 200", status == 200 and isinstance(pkg_resp, dict) and "package" in pkg_resp, str(status))
    pkg = pkg_resp.get("package", {})
    hash1 = pkg.get("bundle_sha256")
    status, pkg_retry, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/package")
    hash2 = pkg_retry.get("package", {}).get("bundle_sha256")
    runner.check("重试前后材料包版本指纹一致", hash1 and hash1 == hash2, f"{hash1} vs {hash2}")

    status, verify, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/verify")
    verification = verify.get("verification", {})
    runner.check("一致性校验全部通过（资料指向同次处理）",
                 status == 200 and verification.get("consistent") is True,
                 json.dumps(verification.get("checks", []), ensure_ascii=False)[:500])
    proc = f"PROC-{dl}"
    same_proc = (
        pkg.get("processing_id") == proc
        and pkg.get("scope", {}).get("processing_id") == proc
        and all(ch.get("processing_id") == proc for ch in pkg.get("chapters", []))
        and all(ev.get("processing_id") == proc for ev in pkg.get("evidence_excerpts", []))
    )
    runner.check("退改章节/证据摘录/方案范围均指向同一处理号", same_proc, proc)
    same_vs = all(
        c.get("version_set_id") == f"VS-RA-2026-0002-V1"
        for c in pkg.get("chapters", []) + pkg.get("evidence_excerpts", [])
    ) and pkg.get("version_set_id") == "VS-RA-2026-0002-V1"
    runner.check("三件套同属 V1 版本套", same_vs)

    # 4. 另一操作端提交新范围 V2
    runner.step("4. 另一操作端：技术负责人刚提交新修复范围 V2")
    rev_body = {
        "coverage": "东侧DDT临时堆放场0.20hm²纳入修复，修复总面积由1.10hm²调整为1.30hm²；北界不变，东界外扩至堆放场东围墙。",
        "boundary_text": "北界：原农药仓库北围墙；东界：东侧DDT临时堆放场东围墙（新增）；南界：农田排水沟北侧；西界：PLOT-004地块西界。",
        "total_area_hm2": 1.30,
        "submitted_by": "秦立峰（技术负责人）",
        "change_note": "边界复核：将东侧DDT临时堆放场纳入本次修复范围",
    }
    status, rev, _ = runner.request("POST", "/api/remedy_plan/3/scope-revisions", rev_body)
    runner.check("V2 范围修订提交成功", status == 200 and rev.get("scope", {}).get("version") == "V2", str(rev)[:200])

    # 5. 旧包感知调整但仍锚定 V1
    runner.step("5. 打开旧评审材料导出：旧包提示范围调整并给出接续版本")
    status, pkg2_resp, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/package")
    old_pkg = pkg2_resp["package"]
    adj = old_pkg.get("adjustment") or {}
    cont = old_pkg.get("continuation") or {}
    runner.check("旧包冻结范围仍为 V1（未被新版回改）", old_pkg.get("scope", {}).get("version") == "V1")
    runner.check("取数碰到调整：pinned=V1/current=V2",
                 adj.get("pinned_scope_version") == "V1" and adj.get("current_scope_version") == "V2", str(adj)[:300])
    runner.check("接续指引：CH-01 可沿原结论；CH-02 缺附件；V2 需新包",
                 cont.get("carried_chapter_nos") == ["CH-01"]
                 and [m["chapter_no"] for m in cont.get("missing_attachment_chapters", [])] == ["CH-02"]
                 and cont.get("new_version_package", {}).get("target_scope_version") == "V2",
                 json.dumps(cont, ensure_ascii=False)[:400])
    status, verify2, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/verify")
    runner.check("修订后旧包一致性仍通过", verify2["verification"]["consistent"] is True)

    # 6. 已确认章节单独复查
    runner.step("6. 核对一章已确认意见仍可单独复查")
    status, ch01_resp, _ = runner.request("GET", "/api/review-packages/chapters/CH-01")
    ch01 = ch01_resp.get("chapter", {})
    runner.check("CH-01 单独复查返回原确认结论",
                 status == 200 and ch01.get("confirmation", {}).get("state") == "confirmed"
                 and "550℃" in ch01.get("confirmation", {}).get("conclusion", ""), str(ch01)[:200])
    status, f02_text, _ctype = runner.request(
        "GET", f"/api/review-packages/downloads/{dl}/files/F02?download=1", raw=True)
    runner.check("历史冻结文件《退改章节汇编》保留 CH-01 结论与 CH-02 缺失留痕",
                 status == 200 and "沿2026-09-12单独确认结论办理" in f02_text
                 and "★缺失（必备）" in f02_text, f"status={status}")

    # 7. 交卷门槛与混装拒绝
    runner.step("7. 用旧下载联去修复方案补审：先尝试不合格交卷与版本混装")
    bad_submission = {
        "download_no": dl, "submitted_by": "周海涛", "idempotency_key": "ACCEPT-SUB-BAD",
        "chapter_results": [
            {"chapter_no": "CH-02", "decision": "remediated", "response": "只写了说明，未附小试报告"},
        ],
    }
    status, bad, _ = runner.request("POST", "/api/remedy_plan/3/supplement-reviews", bad_submission)
    codes = {(b.get("chapter_no"), b.get("code")) for b in bad.get("report", {}).get("blockers", [])}
    runner.check("缺附件未确认章节不能以导出成功交卷（422 ATTACHMENT_MISSING）",
                 status == 422 and bad.get("code") == "SUPPLEMENT_VALIDATION_FAILED"
                 and ("CH-02", "ATTACHMENT_MISSING") in codes
                 and ("CH-03", "CHAPTER_RESULT_MISSING") in codes,
                 f"{status} {codes}")
    status, slips_before, _ = runner.request(
        "GET", "/api/review-packages/supplement-reviews?plan_id=3")
    runner.check("被拒后没有产生补审联", slips_before.get("total") == 0, str(slips_before)[:150])

    status, mixed, _ = runner.request("POST", "/api/remedy_plan/3/supplement-reviews",
                                      {"download_no": dl, "scope_version": "V2", "chapter_results": []})
    runner.check("旧意见混新版编号被拒（409 VERSION_MIXED）",
                 status == 409 and mixed.get("code") == "VERSION_MIXED", f"{status} {mixed.get('code')}")

    # 8. 补齐后按 V1 对应版本受理
    runner.step("8. 编制人凭取得的 V1 包提交对应版本补审（补齐 CH-02 报告）")
    good = {
        "download_no": dl,
        "submitted_by": "周海涛（方案编制人）",
        "idempotency_key": "ACCEPT-SUB-GOOD-1",
        "scope_version": "V1",
        "remark": "旧下载联对应 V1 材料；CH-01 沿原结论，CH-02 补盖章报告",
        "chapter_results": [
            {"chapter_no": "CH-02", "decision": "remediated",
             "response": "正式小试实验报告已盖章：550℃/35min DDT去除率92.6%、对硫磷95.9%。",
             "supplement_attachments": [
                 {"attachment_no": "ATT-CH02-02", "name": "小试实验报告.pdf", "kind": "实验报告",
                  "content": "小试实验报告（盖章版）：温度梯度/停留时间梯度/平行样齐全，结论达标。"}]},
            {"chapter_no": "CH-03", "decision": "compliant",
             "response": "按本包 V1 边界提交坐标边界图；东侧堆放场在 V1 中维持围挡管控。"},
            {"chapter_no": "CH-04", "decision": "compliant",
             "response": "药剂投加方案与地下水月度监测计划已按要求补充。"},
        ],
    }
    status, accepted, _ = runner.request("POST", "/api/remedy_plan/3/supplement-reviews", good)
    runner.check("补审受理并生成补审联",
                 status == 200 and accepted.get("ok") is True and accepted.get("replayed") is False
                 and accepted.get("slip", {}).get("status") == "已受理", str(accepted)[:300])
    slip_no = accepted.get("slip", {}).get("slip_no")
    runner.check("CH-01 沿原结论携带，其余三章为本次补审",
                 accepted.get("slip", {}).get("carried_chapter_nos") == ["CH-01"]
                 and set(accepted.get("slip", {}).get("accepted_chapter_nos", [])) == {"CH-02", "CH-03", "CH-04"},
                 str(accepted.get("slip", {}).get("carried_chapter_nos")))

    # 9. 回包丢失重试幂等
    runner.step("9. 丢失同一次补审回包后重试：不产生第二项已受理补审")
    status, replay1, _ = runner.request("POST", "/api/remedy_plan/3/supplement-reviews", good)
    runner.check("同幂等键重试返回原补审联",
                 status == 200 and replay1.get("replayed") is True and replay1.get("slip", {}).get("slip_no") == slip_no,
                 str(replay1)[:200])
    retry_other_key = dict(good)
    retry_other_key["idempotency_key"] = "ACCEPT-SUB-GOOD-1-RETRY-AFTER-LOSS"
    status, replay2, _ = runner.request("POST", "/api/review-packages/supplement-reviews", retry_other_key)
    runner.check("换新幂等键但同一下载联仍返回原补审联",
                 status == 200 and replay2.get("replayed") is True
                 and replay2.get("slip", {}).get("slip_no") == slip_no
                 and replay2.get("replay_reason") == "download_no", str(replay2)[:200])
    status, slips, _ = runner.request("GET", "/api/review-packages/supplement-reviews?plan_id=3")
    runner.check("方案#3 仅有一张已受理补审联", slips.get("total") == 1 and slips["items"][0]["slip_no"] == slip_no,
                 str([s["slip_no"] for s in slips.get("items", [])]))

    # 10. 历史档案复查
    runner.step("10. 历史下载复查当时文件，补审联指纹与冻结包一致")
    status, archive_resp, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/archive")
    archive = archive_resp.get("archive", {})
    runner.check("档案含同一补审联", archive.get("slip", {}).get("slip_no") == slip_no)
    runner.check("补审联 package_sha256 与历史冻结包一致",
                 archive.get("slip", {}).get("package_sha256") == archive.get("package", {}).get("package_sha256"),
                 f"{archive.get('slip',{}).get('package_sha256')}")
    status, verify3, _ = runner.request("GET", f"/api/review-packages/downloads/{dl}/verify")
    runner.check("复查校验仍一致且指纹未变",
                 verify3["verification"]["consistent"] is True
                 and verify3["verification"]["package_sha256"] == archive["slip"]["package_sha256"])

    # 11. V2 新包自成一套，可接续新版材料
    runner.step("11. 针对当前 V2 范围新建材料包：新版三件套同套且校验通过")
    status, v2req, _ = runner.request("POST", "/api/review-packages/download-requests",
                                      {"review_id": 2, "plan_id": 3, "scope_version": "V2",
                                       "request_id": "ACCEPT-REQ-V2-NEW"})
    dl2 = v2req.get("download_no")
    runner.check("V2 下载请求生效且锚定 V2", status == 200 and v2req.get("pinned_scope_version") == "V2", str(v2req)[:200])
    status, v2pkg_resp, _ = runner.request("GET", f"/api/review-packages/downloads/{dl2}/package")
    v2pkg = v2pkg_resp["package"]
    runner.check("V2 包范围/版本套编号一致",
                 v2pkg["scope"]["version"] == "V2" and v2pkg["version_set_id"] == "VS-RA-2026-0002-V2"
                 and all(c["version_set_id"] == "VS-RA-2026-0002-V2" for c in v2pkg["chapters"]))
    status, v2verify, _ = runner.request("GET", f"/api/review-packages/downloads/{dl2}/verify")
    runner.check("V2 包一致性通过", v2verify["verification"]["consistent"] is True)

    # 汇总
    report = {
        "run_at": datetime.now(CST).isoformat(timespec="seconds"),
        "base_url": args.base_url,
        "total": len(runner.checks),
        "passed": sum(1 for c in runner.checks if c["ok"]),
        "failed": runner.failures,
        "checks": runner.checks,
        "download_no": dl,
        "v2_download_no": dl2,
        "slip_no": slip_no,
    }
    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"\n=== 验收结果：{report['passed']}/{report['total']} 通过，失败 {runner.failures} ===")
    print(f"报告已写入：{args.report}")
    return 1 if runner.failures else 0


if __name__ == "__main__":
    sys.exit(main())
