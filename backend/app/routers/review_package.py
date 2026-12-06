"""复审材料包 HTTP 接口。

主路由挂在 ``/api/review-packages``；与修复方案、技术评审关联的入口挂在
``/api/remedy_plan/{id}/...`` 与 ``/api/tech_review/{id}/...``，
便于前端「修复方案补审页面」和「技术评审导出」直接对接。
"""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import Response

from app.review_package.service import PackageError, review_package_service as service

router = APIRouter(prefix="/api/review-packages", tags=["复审材料包"])
# 关联模块的实际入口（路径与通用资源路由不同段，注册顺序在前即可优先匹配）。
link_router = APIRouter(prefix="/api", tags=["复审材料包-关联入口"])


def _download_summary(record: dict[str, Any]) -> dict[str, Any]:
    return service._download_summary(record)


# ================= 总览 / 场景 =================
@router.get("/overview")
def overview() -> dict[str, Any]:
    service.seed_scenario()
    apps = service.repo.list_applications()
    downloads = service.repo.list_downloads()
    slips = service.repo.list_slips()
    return {
        "ok": True,
        "applications": len(apps),
        "downloads": len(downloads),
        "accepted_slips": len(slips),
        "faults_armed": sum(1 for v in service.fetch_faults.values() if v > 0),
        "recent_events": service.repo.list_events(limit=12),
    }


@router.post("/reset")
def reset_scenario() -> dict[str, Any]:
    return service.reset_scenario()


# ================= 退改申请与章节 =================
@router.get("/applications")
def list_applications() -> dict[str, Any]:
    return {"ok": True, "items": service.list_applications_detail()}


@router.get("/applications/{application_key}")
def get_application(application_key: str) -> dict[str, Any]:
    return {"ok": True, **service.application_detail(application_key)}


@router.get("/chapters/{chapter_no}")
def get_chapter(chapter_no: str) -> dict[str, Any]:
    chapter = service.repo.get_chapter(chapter_no)
    if chapter is None:
        raise PackageError(404, "CHAPTER_NOT_FOUND", f"退改章节 {chapter_no} 不存在")
    history = service.repo.list_events(ref=chapter_no, limit=50)
    return {"ok": True, "chapter": chapter, "events": history}


@router.post("/chapters/{chapter_no}/confirm")
def confirm_chapter(chapter_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    chapter = service.confirm_chapter(chapter_no, payload)
    return {"ok": True, "message": f"章节 {chapter_no} 已单独确认，结论可沿原结论办理", "chapter": chapter}


@router.post("/chapters/{chapter_no}/attachments")
def add_chapter_attachment(chapter_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    chapter = service.register_attachment(chapter_no, payload)
    return {"ok": True, "message": f"章节 {chapter_no} 附件已登记", "chapter": chapter}


# ================= 下载请求（幂等）与材料包回包 =================
@router.post("/download-requests")
def create_download(payload: dict[str, Any] = Body(default_factory=dict), request: Request = None) -> dict[str, Any]:  # type: ignore[assignment]
    idem_header = request.headers.get("Idempotency-Key") if request else None
    record, replayed = service.create_download(payload, idem_header=idem_header)
    summary = _download_summary(record)
    return {
        "ok": True,
        "replayed": replayed,
        "message": (
            f"原下载请求已生效，复审材料包下载联编号 {record['download_no']}"
            + ("（重复提交，返回同一下载编号）" if replayed else "")
        ),
        "download_no": record["download_no"],
        "package_no": record["package_no"],
        "processing_id": record["processing_id"],
        "version_set_id": record["version_set_id"],
        "pinned_scope_version": record["pinned_version"],
        "download": summary,
        "package_url": f"/api/review-packages/downloads/{record['download_no']}/package",
        "verify_url": f"/api/review-packages/downloads/{record['download_no']}/verify",
    }


@router.get("/downloads")
def list_downloads(application_key: str | None = Query(default=None), plan_id: int | None = Query(default=None)) -> dict[str, Any]:
    items = [_download_summary(r) for r in service.repo.list_downloads(application_key, plan_id)]
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/downloads/{download_no}")
def get_download(download_no: str) -> dict[str, Any]:
    return {"ok": True, "download": service.get_download_detail(download_no)}


@router.get("/downloads/{download_no}/package")
def get_package(download_no: str) -> dict[str, Any]:
    return {"ok": True, "package": service.fetch_package(download_no)}


@router.get("/downloads/{download_no}/verify")
def verify_download(download_no: str) -> dict[str, Any]:
    return {"ok": True, "verification": service.verify_package(download_no)}


@router.get("/downloads/{download_no}/archive")
def archive_download(download_no: str) -> dict[str, Any]:
    return {"ok": True, "archive": service.archive(download_no)}


@router.get("/downloads/{download_no}/files/{file_no}")
def get_file(download_no: str, file_no: str, download: int = Query(default=0)) -> Response:
    file = service.get_frozen_file(download_no, file_no)
    if download:
        filename = quote(file["name"])
        return Response(
            content=file["content"], media_type=file["media_type"],
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
        )
    return Response(
        content=json.dumps({"ok": True, "file": file}, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
    )


# ================= 故障注入（模拟旧下载失败重试） =================
@router.post("/faults/arm")
def arm_fault(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    download_no = str(payload.get("download_no") or "").strip()
    if not download_no:
        raise PackageError(400, "DOWNLOAD_NO_REQUIRED", "武装下载故障需要 download_no")
    return {"ok": True, **service.arm_fetch_fault(download_no, int(payload.get("fail_times") or 1))}


@router.post("/faults/clear")
def clear_fault(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return {"ok": True, **service.clear_fetch_fault(str(payload.get("download_no") or "") or None)}


# ================= 补审联台账（材料包侧） =================
@router.post("/supplement-reviews")
def create_supplement(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    plan_id = payload.get("plan_id")
    result = service.submit_supplement(int(plan_id) if plan_id not in (None, "") else None, payload)
    return result


@router.get("/supplement-reviews")
def list_slips(application_key: str | None = Query(default=None), plan_id: int | None = Query(default=None)) -> dict[str, Any]:
    items = service.repo.list_slips(application_key, plan_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/supplement-reviews/{slip_no}")
def get_slip(slip_no: str) -> dict[str, Any]:
    slip = service.repo.get_slip(slip_no)
    if slip is None:
        raise PackageError(404, "SLIP_NOT_FOUND", f"补审联 {slip_no} 不存在")
    return {"ok": True, "slip": slip}


@router.get("/events")
def list_events(ref: str | None = Query(default=None), limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    return {"ok": True, "items": service.repo.list_events(ref=ref, limit=limit)}


# ================= 修复方案侧实际补审入口 =================
@link_router.get("/remedy_plan/{plan_id}/scope-versions")
def plan_scope_versions(plan_id: int) -> dict[str, Any]:
    return {"ok": True, "items": service.list_scope_versions_for_plan(plan_id)}


@link_router.post("/remedy_plan/{plan_id}/scope-revisions")
def submit_scope_revision(plan_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    scope = service.submit_scope_revision(plan_id, payload)
    return {"ok": True, "message": f"修复方案 {plan_id} 已提交新覆盖范围版本 {scope['version']}", "scope": scope}


@link_router.get("/remedy_plan/{plan_id}/supplement-reviews")
def plan_list_slips(plan_id: int) -> dict[str, Any]:
    items = service.repo.list_slips(plan_id=plan_id)
    return {"ok": True, "items": items, "total": len(items)}


@link_router.post("/remedy_plan/{plan_id}/supplement-reviews")
def plan_submit_supplement(plan_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return service.submit_supplement(plan_id, payload)


# ================= 技术评审侧导出入口别名 =================
@link_router.get("/tech_review/{review_id}/review-packages")
def review_list_packages(review_id: int) -> dict[str, Any]:
    service.seed_scenario()
    app = service.repo.find_application_by_review(review_id)
    if app is None:
        return {"ok": True, "items": [], "total": 0, "application": None}
    items = [_download_summary(r) for r in service.repo.list_downloads(app["application_key"])]
    return {"ok": True, "items": items, "total": len(items), "application": app}


@link_router.post("/tech_review/{review_id}/review-package-downloads")
def review_create_package(review_id: int, payload: dict[str, Any] = Body(default_factory=dict),
                          request: Request = None) -> dict[str, Any]:  # type: ignore[assignment]
    payload = {**payload, "review_id": review_id}
    idem_header = request.headers.get("Idempotency-Key") if request else None
    record, replayed = service.create_download(payload, idem_header=idem_header)
    summary = _download_summary(record)
    return {
        "ok": True,
        "replayed": replayed,
        "message": f"评审 {review_id} 的复审材料包下载联编号 {record['download_no']}"
                  + ("（重复提交，返回同一下载编号）" if replayed else ""),
        "download_no": record["download_no"],
        "download": summary,
        "package_url": f"/api/review-packages/downloads/{record['download_no']}/package",
    }
