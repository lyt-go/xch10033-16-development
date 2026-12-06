"""复审材料包 / 修复方案补审 端到端验收测试。

逐条对应任务陈述中的不变量：
- 原下载请求重复提交只生效一次（幂等键 / 相同指纹 / 并发）；
- 材料包三件套同版本、同处理号，失败重试返回同一冻结包；
- 范围修订并发后旧包仍锚定 V1，并给出接续指引；旧意见混新版编号被拒；
- 修订前已确认章节可单独复查并沿原结论办理；缺附件未确认章节不能交卷；
- 补审联按原下载编号幂等，回包丢失重试不产生第二项已受理补审；
- 历史下载冻结文件与补审联指纹可复查。
"""
from __future__ import annotations

import concurrent.futures

import pytest

from app.review_package.service import review_package_service

APP_KEY = "RA-2026-0002"
DL_PREFIX = "RMP-DL-"
SLIP_PREFIX = "RMP-BS-"


def _create_old_download(client, *, request_id="REQ-OLD-001", payload_extra=None):
    body = {"review_id": 2, "plan_id": 3, "request_id": request_id, "actor": "周海涛"}
    if payload_extra:
        body.update(payload_extra)
    resp = client.post("/api/review-packages/download-requests", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    return data["download_no"], data


def _full_submission(download_no: str, *, key: str = "SUB-GOOD-1", scope_version="V1"):
    return {
        "download_no": download_no,
        "submitted_by": "周海涛",
        "idempotency_key": key,
        "scope_version": scope_version,
        "remark": "按退改章节逐项补审",
        "chapter_results": [
            {
                "chapter_no": "CH-02",
                "decision": "remediated",
                "response": "正式小试实验报告已审核盖章：550℃/35min DDT去除率92.6%、对硫磷95.9%。",
                "supplement_attachments": [
                    {"attachment_no": "ATT-CH02-02", "name": "小试实验报告.pdf",
                     "kind": "实验报告", "content": "小试实验报告（盖章版）正文……去除率数据齐全。"}
                ],
            },
            {"chapter_no": "CH-03", "decision": "compliant",
             "response": "按包内 V1 边界提交带坐标边界图，东侧堆放场本版维持围挡管控。"},
            {"chapter_no": "CH-04", "decision": "compliant",
             "response": "药剂投加方案与月度地下水监测计划已按要求补充。"},
        ],
    }


# ---------------- 种子场景 ----------------
def test_seeded_scenario_encodes_handover_story(client):
    resp = client.get("/api/review-packages/applications")
    assert resp.status_code == 200
    detail = next(a for a in resp.json()["items"] if a["application"]["application_key"] == APP_KEY)
    app = detail["application"]
    assert app["tech_review_id"] == 2 and app["remedy_plan_id"] == 3
    assert app["plot_number"] == "PLOT-004"
    versions = [v["version"] for v in detail["scope_versions"]]
    assert versions == ["V1"]
    current = next(v for v in detail["scope_versions"] if v["is_current"])
    assert current["total_area_hm2"] == 1.10

    chapters = {c["chapter_no"]: c for c in detail["chapters"]}
    ch01 = chapters["CH-01"]
    assert ch01["confirmation"]["state"] == "confirmed"
    assert ch01["confirmation"]["confirmed_before_scope_revision"] is True
    assert ch01["confirmation_history"][0]["scope_version_at_time"] == "V1"
    ch02 = chapters["CH-02"]
    missing = [a for a in ch02["attachments"] if a["required"] and not a["present"]]
    assert [a["name"] for a in missing] == ["小试实验报告.pdf"]
    assert chapters["CH-03"]["scope_related"] is True
    assert len(ch01["evidence_excerpts"]) >= 1


# ---------------- 下载幂等 ----------------
def test_duplicate_submission_of_same_original_request_hits_once(client):
    dl, first = _create_old_download(client)
    assert first["replayed"] is False

    # 完全相同的原下载请求重复提交（双击 / 重试）
    again = client.post("/api/review-packages/download-requests",
                        json={"review_id": 2, "plan_id": 3, "request_id": "REQ-OLD-001", "actor": "周海涛"})
    assert again.status_code == 200
    assert again.json()["download_no"] == dl
    assert again.json()["replayed"] is True

    # 不带幂等键、请求体指纹相同也去重
    body = {"review_id": 2, "plan_id": 3, "actor": "指纹测试", "remark": "same-fingerprint"}
    a = client.post("/api/review-packages/download-requests", json=body)
    b = client.post("/api/review-packages/download-requests", json=dict(body))
    assert a.json()["download_no"] == b.json()["download_no"]
    assert b.json()["replayed"] is True

    # Idempotency-Key 头去重
    h1 = client.post("/api/review-packages/download-requests",
                     json={"review_id": 2, "plan_id": 3}, headers={"Idempotency-Key": "HDR-77"})
    h2 = client.post("/api/review-packages/download-requests",
                     json={"review_id": 2, "plan_id": 3}, headers={"Idempotency-Key": "HDR-77"})
    assert h1.json()["download_no"] == h2.json()["download_no"]
    assert h2.json()["replayed"] is True

    rows = client.get("/api/review-packages/downloads", params={"application_key": APP_KEY}).json()["items"]
    keys = [r["download_no"] for r in rows]
    assert len(keys) == len(set(keys))
    assert any(r.get("replay_count", 0) >= 1 for r in rows)


def test_concurrent_duplicate_requests_create_single_download():
    body = {"review_id": 2, "plan_id": 3, "request_id": "CONC-KEY-1", "actor": "并发编制人"}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(
            lambda _: review_package_service.create_download(dict(body)), range(8)))
    numbers = {rec["download_no"] for rec, _replayed in results}
    assert len(numbers) == 1
    assert sum(1 for _rec, replayed in results if not replayed) == 1
    record = review_package_service.repo.find_download_by_key("CONC-KEY-1")
    assert record is not None


def test_tech_review_alias_entry_works(client):
    r = client.post("/api/tech_review/2/review-package-downloads", json={"request_id": "ALIAS-1"})
    assert r.status_code == 200
    dl = r.json()["download_no"]
    listed = client.get("/api/tech_review/2/review-packages").json()
    assert listed["total"] >= 1
    assert any(d["download_no"] == dl for d in listed["items"])


# ---------------- 失败重试与一致性 ----------------
def test_simulated_old_download_failure_then_retry_returns_same_frozen_package(client):
    dl, _ = _create_old_download(client, request_id="REQ-FAIL-1")
    arm = client.post("/api/review-packages/faults/arm", json={"download_no": dl, "fail_times": 1})
    assert arm.json()["armed"] is True

    failed = client.get(f"/api/review-packages/downloads/{dl}/package")
    assert failed.status_code == 503
    assert failed.json()["code"] == "DOWNLOAD_PACKAGE_FETCH_FAILED"

    retry = client.get(f"/api/review-packages/downloads/{dl}/package")
    assert retry.status_code == 200
    pkg = retry.json()["package"]
    assert pkg["download_no"] == dl
    first_hash = pkg["bundle_sha256"]

    again = client.get(f"/api/review-packages/downloads/{dl}/package").json()["package"]
    assert again["bundle_sha256"] == first_hash
    assert again["processing_id"] == f"PROC-{dl}"

    verify = client.get(f"/api/review-packages/downloads/{dl}/verify").json()["verification"]
    assert verify["consistent"] is True
    assert all(check["ok"] for check in verify["checks"])
    kinds = {e["kind"] for e in client.get("/api/review-packages/events").json()["items"]}
    assert {"package_fetch_failed", "package_fetched", "package_assembled"} <= kinds


def test_frozen_file_content_can_be_rechecked(client):
    dl, _ = _create_old_download(client, request_id="REQ-FILE-1")
    resp = client.get(f"/api/review-packages/downloads/{dl}/files/F04", params={"download": 1})
    assert resp.status_code == 200
    assert "text/plain" in resp.headers["content-type"]
    assert "V1" in resp.text and "1.10" in resp.text
    assert "attachment" in resp.headers["content-disposition"]

    f02 = client.get(f"/api/review-packages/downloads/{dl}/files/F02").json()["file"]
    assert "CH-01" in f02["content"]
    assert "沿2026-09-12单独确认结论办理" in f02["content"]
    assert "★缺失（必备）" in f02["content"]  # CH-02 缺失附件被冻结留痕


# ---------------- 并发范围修订 ----------------
def test_scope_revision_after_download_keeps_old_version_set_and_advises(client):
    dl, _ = _create_old_download(client, request_id="REQ-CONC-REV")

    rev = client.post("/api/remedy_plan/3/scope-revisions", json={
        "coverage": "东侧DDT临时堆放场0.20hm²已纳入，修复总面积调整为1.30hm²",
        "boundary_text": "东界外扩至临时堆放场东围墙",
        "total_area_hm2": 1.30,
        "submitted_by": "秦立峰",
        "change_note": "技术负责人刚提交新修复范围（另一操作端）",
    })
    assert rev.status_code == 200
    assert rev.json()["scope"]["version"] == "V2"
    versions = client.get("/api/remedy_plan/3/scope-versions").json()["items"]
    assert [v["version"] for v in versions] == ["V1", "V2"]

    pkg = client.get(f"/api/review-packages/downloads/{dl}/package").json()["package"]
    # 旧包没有被新范围回改
    assert pkg["scope"]["version"] == "V1"
    assert pkg["version_set"]["version_set_id"] == f"VS-{APP_KEY}-V1"
    assert pkg["adjustment"]["pinned_scope_version"] == "V1"
    assert pkg["adjustment"]["current_scope_version"] == "V2"
    cont = pkg["continuation"]
    assert cont["scope_adjusted"] is True
    assert cont["carried_chapter_nos"] == ["CH-01"]
    assert [m["chapter_no"] for m in cont["missing_attachment_chapters"]] == ["CH-02"]
    assert cont["new_version_package"]["target_scope_version"] == "V2"

    verify = client.get(f"/api/review-packages/downloads/{dl}/verify").json()["verification"]
    assert verify["consistent"] is True
    # 修复方案台账已回写当前版本
    plan = client.get("/api/remedy_plan/3").json()
    assert plan.get("覆盖范围版本") == "V2"


def test_mixing_old_opinions_with_new_version_number_rejected(client):
    dl, _ = _create_old_download(client, request_id="REQ-MIX-1")
    client.post("/api/remedy_plan/3/scope-revisions",
                json={"coverage": "V2 范围", "submitted_by": "秦立峰"})
    resp = client.post("/api/remedy_plan/3/supplement-reviews",
                       json={"download_no": dl, "scope_version": "V2", "chapter_results": []})
    assert resp.status_code == 409
    assert resp.json()["code"] == "VERSION_MIXED"
    assert client.get("/api/review-packages/supplement-reviews",
                      params={"plan_id": 3}).json()["total"] == 0


def test_new_v2_package_is_its_own_coherent_version_set(client):
    client.post("/api/remedy_plan/3/scope-revisions",
                json={"coverage": "V2 扩展范围", "submitted_by": "秦立峰"})
    r = client.post("/api/review-packages/download-requests",
                    json={"review_id": 2, "plan_id": 3, "scope_version": "V2",
                          "request_id": "REQ-V2-PKG"})
    assert r.status_code == 200
    dl2 = r.json()["download_no"]
    assert r.json()["pinned_scope_version"] == "V2"
    pkg = client.get(f"/api/review-packages/downloads/{dl2}/package").json()["package"]
    assert pkg["scope"]["version"] == "V2"
    assert pkg["version_set_id"] == f"VS-{APP_KEY}-V2"
    assert all(ch["version_set_id"] == f"VS-{APP_KEY}-V2" for ch in pkg["chapters"])
    assert client.get(f"/api/review-packages/downloads/{dl2}/verify").json()["verification"]["consistent"]

    # V2 包反过来声称 V1 同样是混装
    bad = client.post("/api/remedy_plan/3/supplement-reviews",
                      json={"download_no": dl2, "scope_version": "V1", "chapter_results": []})
    assert bad.status_code == 409 and bad.json()["code"] == "VERSION_MIXED"


# ---------------- 章节确认与附件门槛 ----------------
def test_pre_confirmed_chapter_stays_reviewable_and_carries(client):
    dl, _ = _create_old_download(client, request_id="REQ-CARRY-1")
    chapter = client.get("/api/review-packages/chapters/CH-01").json()["chapter"]
    assert chapter["confirmation"]["state"] == "confirmed"
    assert chapter["confirmation"]["confirmed_before_scope_revision"] is True

    # 提交时不显式处理 CH-01，服务端自动沿原结论办理
    submission = _full_submission(dl, key="SUB-CARRY-1")
    submission["chapter_results"] = [r for r in submission["chapter_results"] if r["chapter_no"] != "CH-01"]
    resp = client.post("/api/remedy_plan/3/supplement-reviews", json=submission)
    assert resp.status_code == 200, resp.text
    slip = resp.json()["slip"]
    assert slip["carried_chapter_nos"] == ["CH-01"]
    ch01_outcome = next(o for o in slip["chapter_outcomes"] if o["chapter_no"] == "CH-01")
    assert ch01_outcome["outcome"] == "carried_original_conclusion"
    assert "550℃" in ch01_outcome["conclusion"]

    # 历史下载当时的章节文件仍可复查
    archive = client.get(f"/api/review-packages/downloads/{dl}/archive").json()["archive"]
    f02 = next(f for f in archive["package"]["files"] if f["file_no"] == "F02")
    assert "徐教授" in f02["content"]


def test_unconfirmed_chapter_with_missing_attachment_cannot_pass_on_export(client):
    dl, _ = _create_old_download(client, request_id="REQ-BLOCK-1")
    resp = client.post("/api/remedy_plan/3/supplement-reviews", json={
        "download_no": dl, "submitted_by": "周海涛", "idempotency_key": "SUB-BLOCK-1",
        "chapter_results": [
            {"chapter_no": "CH-02", "decision": "remediated", "response": "以为导出成功即可交卷"},
        ],
    })
    assert resp.status_code == 422
    body = resp.json()
    assert body["code"] == "SUPPLEMENT_VALIDATION_FAILED"
    codes = {(b["chapter_no"], b["code"]) for b in body["report"]["blockers"]}
    assert ("CH-02", "ATTACHMENT_MISSING") in codes
    assert ("CH-03", "CHAPTER_RESULT_MISSING") in codes
    assert ("CH-04", "CHAPTER_RESULT_MISSING") in codes
    # 未受理：没有补审联，下载联未挂补审
    assert client.get("/api/review-packages/supplement-reviews").json()["total"] == 0
    detail = client.get(f"/api/review-packages/downloads/{dl}").json()["download"]
    assert detail["slip"] is None


def test_runtime_chapter_confirmation_endpoint(client):
    resp = client.post("/api/review-packages/chapters/CH-04/confirm", json={
        "confirmed_by": "马高工", "conclusion": "监测频次安排符合要求，单独确认"})
    assert resp.status_code == 200
    chapter = resp.json()["chapter"]
    assert chapter["confirmation"]["state"] == "confirmed"
    assert len(chapter["confirmation_history"]) == 1


# ---------------- 补审联幂等与历史复查 ----------------
def test_accepted_slip_idempotent_against_lost_response(client):
    dl, _ = _create_old_download(client, request_id="REQ-SLIP-1")
    submission = _full_submission(dl, key="SUB-OK-1")
    first = client.post("/api/remedy_plan/3/supplement-reviews", json=submission)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["replayed"] is False
    slip_no = first_body["slip"]["slip_no"]
    assert slip_no.startswith(SLIP_PREFIX)
    assert first_body["slip"]["status"] == "已受理"
    assert first_body["slip"]["download_no"] == dl

    # 回包丢失：同一请求（同一幂等键）重试
    replay_same_key = client.post("/api/remedy_plan/3/supplement-reviews", json=submission)
    assert replay_same_key.status_code == 200
    rb = replay_same_key.json()
    assert rb["replayed"] is True
    assert rb["slip"]["slip_no"] == slip_no
    assert rb["replay_reason"] == "idempotency_key"

    # 客户端换了幂等键但仍用同一下载联重试
    retry_other_key = dict(submission)
    retry_other_key["idempotency_key"] = "SUB-OK-1-RETRY"
    replay_dl = client.post("/api/review-packages/supplement-reviews", json=retry_other_key)
    assert replay_dl.json()["replayed"] is True
    assert replay_dl.json()["slip"]["slip_no"] == slip_no
    assert replay_dl.json()["replay_reason"] == "download_no"

    slips = client.get("/api/review-packages/supplement-reviews").json()["items"]
    assert len(slips) == 1
    assert slips[0]["slip_no"] == slip_no

    # 补审联详情与历史档案指纹一致
    slip_detail = client.get(f"/api/review-packages/supplement-reviews/{slip_no}").json()["slip"]
    archive = client.get(f"/api/review-packages/downloads/{dl}/archive").json()["archive"]
    assert archive["slip"]["slip_no"] == slip_no
    assert slip_detail["package_sha256"] == archive["package"]["package_sha256"]
    verify = client.get(f"/api/review-packages/downloads/{dl}/verify").json()["verification"]
    assert verify["package_sha256"] == slip_detail["package_sha256"]


def test_plan_path_mismatch_and_unknown_download(client):
    dl, _ = _create_old_download(client)
    mismatch = client.post("/api/remedy_plan/999/supplement-reviews",
                           json={"download_no": dl, "chapter_results": []})
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "PLAN_MISMATCH"

    unknown = client.post("/api/review-packages/supplement-reviews",
                          json={"download_no": "RMP-DL-20261206-9999"})
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "DOWNLOAD_NOT_FOUND"

    missing_no = client.post("/api/remedy_plan/3/supplement-reviews", json={"chapter_results": []})
    assert missing_no.status_code == 400
    assert missing_no.json()["code"] == "DOWNLOAD_NO_REQUIRED"


# ---------------- 通用派生导出 ----------------
def test_export_from_other_return_review_derives_package(client):
    # tech_review#1 是 PLOT-001 已通过档案；接口仍应能按评审派生可复核材料包
    r = client.post("/api/review-packages/download-requests",
                    json={"review_id": 1, "request_id": "DERIVE-R1"})
    assert r.status_code == 200, r.text
    dl = r.json()["download_no"]
    pkg = client.get(f"/api/review-packages/downloads/{dl}/package").json()["package"]
    assert pkg["application"]["plot_number"] == "PLOT-001"
    assert pkg["chapters"][0]["chapter_no"] == "CH-01"
    verify = client.get(f"/api/review-packages/downloads/{dl}/verify").json()["verification"]
    assert verify["consistent"] is True


def test_overview_and_events(client):
    _create_old_download(client, request_id="REQ-OV-1")
    overview = client.get("/api/review-packages/overview").json()
    assert overview["ok"] is True
    assert overview["downloads"] >= 1
    events = client.get("/api/review-packages/events", params={"ref": "CH-01"}).json()["items"]
    assert isinstance(events, list)
