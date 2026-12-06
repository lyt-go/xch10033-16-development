"""复审材料包领域服务：下载幂等、版本套冻结、并发修订感知、补审核验与补审联。

不变量（对应评审场景验收）：
1. 同一原下载请求（幂等键或相同请求指纹）重复提交只产生一条下载记录、一个原下载编号。
2. 材料包在创建时冻结「退改章节 + 证据摘录 + 方案范围」同一版本套（processing_id /
   version_set_id / bundle_sha256），后续范围修订不回改旧包，杜绝旧意见混新版编号。
3. 旧包取数时若方案范围已修订，返回调整提示与接续指引；按下载联提交的补审以包内版本为准，
   声明其他范围版本一律拒绝（VERSION_MIXED）。
4. 范围修订前已单独确认的符合章节可沿原结论办理；未确认且缺必备附件的章节，
   即使导出成功也不能受理补审。
5. 一个下载联至多产生一张「已受理」补审联；重复提交（含回包丢失重试）返回原补审联。
6. 历史下载的冻结文件与补审联指纹可随时复查。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from copy import deepcopy
from typing import Any

from app.store import store
from app.review_package.repository import (
    ReviewPackageRepo,
    now_iso,
    today_compact,
    repo as default_repo,
)
from app.review_package.seed_scenario import seed_bundle


class PackageError(Exception):
    """业务核验错误：携带 HTTP 状态、机器码与结构化报告。"""

    def __init__(self, status_code: int, code: str, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_obj(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


class ReviewPackageService:
    def __init__(self, repository: ReviewPackageRepo | None = None) -> None:
        self.repo = repository or default_repo
        self._create_lock = threading.Lock()
        self._submit_lock = threading.Lock()
        self._fault_lock = threading.Lock()
        # 模拟下载回包失败：download_no -> 剩余失败次数（进程内故障注入）。
        self.fetch_faults: dict[str, int] = {}
        self._seeded = False

    # ---------------- 场景种子 ----------------
    def seed_scenario(self, *, force: bool = False) -> None:
        if self._seeded and not force:
            return
        bundle = seed_bundle()
        existing = self.repo.get_application(bundle["application"]["application_key"])
        if existing is not None and not force:
            self._seeded = True
            return
        if force:
            self.repo.reset_scenario_tables()
        self.repo.upsert_application(bundle["application"])
        for scope in bundle["scope_versions"]:
            self.repo.insert_scope_version(scope, current=bool(scope.get("is_current")))
        for chapter in bundle["chapters"]:
            self.repo.upsert_chapter(chapter)
        self.repo.add_event("scenario_seeded", bundle["application"]["application_key"],
                            {"chapters": len(bundle["chapters"]), "scope_versions": len(bundle["scope_versions"])})
        self._seeded = True

    def reset_scenario(self) -> dict[str, Any]:
        with self._fault_lock:
            self.fetch_faults.clear()
        self.seed_scenario(force=True)
        return {"ok": True, "message": "复审材料包演示场景已重置为 V1 边界与四个退改章节"}

    # ---------------- 故障注入（模拟旧下载失败后重试） ----------------
    def arm_fetch_fault(self, download_no: str, fail_times: int = 1) -> dict[str, Any]:
        if self.repo.get_download(download_no) is None:
            raise PackageError(404, "DOWNLOAD_NOT_FOUND", f"下载编号 {download_no} 不存在，无法注入失败")
        with self._fault_lock:
            self.fetch_faults[download_no] = max(1, int(fail_times))
        self.repo.add_event("fetch_fault_armed", download_no, {"fail_times": fail_times})
        return {"armed": True, "download_no": download_no, "fail_times": max(1, int(fail_times))}

    def clear_fetch_fault(self, download_no: str | None = None) -> dict[str, Any]:
        with self._fault_lock:
            if download_no:
                self.fetch_faults.pop(download_no, None)
            else:
                self.fetch_faults.clear()
        return {"cleared": True, "download_no": download_no}

    def _consume_fetch_fault(self, download_no: str) -> bool:
        with self._fault_lock:
            remaining = self.fetch_faults.get(download_no, 0)
            if remaining > 0:
                self.fetch_faults[download_no] = remaining - 1
                if self.fetch_faults[download_no] <= 0:
                    self.fetch_faults.pop(download_no, None)
                return True
        return False

    # ---------------- 申请解析与动态派生 ----------------
    def _resolve_application(self, body: dict[str, Any]) -> dict[str, Any]:
        key = (body.get("application_key") or "").strip()
        if key:
            app = self.repo.get_application(key)
            if app is None:
                raise PackageError(404, "APPLICATION_NOT_FOUND", f"退改申请 {key} 不存在")
            return app
        review_id = body.get("review_id")
        plan_id = body.get("plan_id")
        if review_id not in (None, ""):
            review_id = int(review_id)
            app = self.repo.find_application_by_review(review_id)
            if app is not None:
                return app
            return self._derive_application(review_id=review_id, plan_id=int(plan_id) if plan_id else None)
        if plan_id not in (None, ""):
            plan_id = int(plan_id)
            app = self.repo.find_application_by_plan(plan_id)
            if app is not None:
                return app
            return self._derive_application(review_id=None, plan_id=plan_id)
        raise PackageError(400, "TARGET_REQUIRED",
                           "发起复审材料包导出需要提供 application_key、review_id 或 plan_id 之一")

    def _derive_application(self, *, review_id: int | None, plan_id: int | None) -> dict[str, Any]:
        review = store.find("tech_review", review_id) if review_id else None
        plan = store.find("remedy_plan", plan_id) if plan_id else None
        plot_number = ""
        if review is not None:
            match = re.search(r"PLOT-\d+", str(review.get("评审项目", "")))
            plot_number = match.group(0) if match else ""
        if plan is None and plot_number:
            candidates = [p for p in store.rows("remedy_plan") if p.get("关联地块") == plot_number]
            if candidates:
                plan = candidates[0]
                plan_id = int(plan["id"])
        if plan is None and review is None:
            raise PackageError(404, "TARGET_NOT_FOUND", "关联的技术评审或修复方案不存在，无法构建复审材料包")
        if plan is None and review is not None:
            # 评审项目里没有可解析地块时，仍允许仅按评审生成材料。
            plan_id = plan_id or 0
        app_key = f"RA-DYN-R{review_id or f'P{plan_id}'}"
        app = {
            "application_key": app_key,
            "application_no": app_key,
            "title": (review or {}).get("评审项目", f"REMEDY-{plan_id:03d} 退改复审"),
            "plot_number": (plan or {}).get("关联地块", plot_number),
            "tech_review_id": review_id,
            "remedy_plan_id": plan_id or int((plan or {}).get("id", 0)),
            "plan_code": f"REMEDY-{int((plan or {}).get('id', plan_id or 0)):03d}",
            "preparer": (plan or {}).get("编制人", "方案编制人"),
            "tech_owner": "技术负责人",
            "review_status": (review or {}).get("status", "需修改"),
            "review_date": (review or {}).get("评审日期", ""),
            "created_at": now_iso(),
            "remark": "由退改意见直接派生的复审材料申请",
            "derived": True,
        }
        self.repo.upsert_application(app)

        scope = {
            "application_key": app_key,
            "plan_id": app["remedy_plan_id"],
            "version": "V1",
            "seq": 1,
            "scope_code": f"SCOPE-{app['plan_code']}-V1",
            "name": f"{app['plan_code']}覆盖范围（导出时当前版本）",
            "coverage": "；".join(str(plan.get(k, "")) for k in ("修复技术", "备注说明") if plan and plan.get(k)),
            "boundary_text": str(plan.get("备注说明", "")) if plan else "",
            "areas": [],
            "total_area_hm2": None,
            "submitted_by": app["tech_owner"],
            "submitted_at": now_iso(),
            "change_note": "导出时按修复方案当前字段冻结的范围版本",
            "revision_of": None,
            "is_current": True,
        }
        self.repo.insert_scope_version(scope, current=True)

        code = app["plan_code"]
        excerpts: list[dict[str, Any]] = []
        ev_no = 1
        for module, ref_field, label in (
            ("remedy_progress", "关联方案", "修复进展"),
            ("effect_assess", "关联方案", "效果评估"),
        ):
            for row in store.rows(module):
                if row.get(ref_field) != code:
                    continue
                quote = "；".join(
                    f"{k}:{v}" for k, v in row.items()
                    if k in ("施工阶段", "完成进度", "阶段验收", "评估指标", "修复前值", "修复后值", "达标情况") and v
                )
                if quote:
                    excerpts.append({
                        "evidence_no": f"EV-DYN-{ev_no:02d}",
                        "source_module": module,
                        "source_ref": f"{module}#{row.get('id')} / {code}",
                        "quote": quote,
                        "note": label,
                    })
                    ev_no += 1
        chapter = {
            "chapter_no": "CH-01",
            "application_key": app_key,
            "review_id": review_id or 0,
            "order": 1,
            "title": "退改意见章节",
            "opinion": (review or {}).get("评审意见", "") or "（该评审档案未填写结构化退改意见，请在补审时补充说明）",
            "requirement": (review or {}).get("处理建议", "") or "按退改意见补充修改材料",
            "scope_related": False,
            "confirmation": {"state": "unconfirmed", "conclusion": "", "confirmed_by": "",
                             "confirmed_at": "", "confirmed_before_scope_revision": False},
            "confirmation_history": [],
            "attachments": [
                {"attachment_no": "ATT-DYN-01", "name": "退改意见原件.pdf", "kind": "退改意见",
                 "required": True, "present": False, "size_bytes": 0, "content_excerpt": "",
                 "missing_reason": "通用导出场景未登记附件，请在补审提交时随附材料。"},
            ],
            "evidence_excerpts": excerpts[:6],
        }
        self.repo.upsert_chapter(chapter)
        self.repo.add_event("application_derived", app_key, {"review_id": review_id, "plan_id": plan_id})
        return app

    # ---------------- 下载请求（幂等） ----------------
    @staticmethod
    def _fingerprint(app_key: str, review_id: int | None, plan_id: int,
                     requested_version: str | None, actor: str | None, remark: str | None) -> str:
        return sha256_obj({
            "application_key": app_key,
            "review_id": review_id,
            "plan_id": plan_id,
            "requested_scope_version": requested_version,
            "actor": actor or "",
            "remark": remark or "",
        })

    def create_download(self, body: dict[str, Any], idem_header: str | None = None) -> tuple[dict[str, Any], bool]:
        self.seed_scenario()
        with self._create_lock:
            app = self._resolve_application(body)
            review_id = body.get("review_id")
            review_id = int(review_id) if review_id not in (None, "") else app.get("tech_review_id")
            plan_id = int(body.get("plan_id") or app["remedy_plan_id"])
            requested_version = (str(body.get("scope_version") or "")).strip() or None
            request_key = (
                body.get("idempotency_key") or body.get("request_id")
                or body.get("client_request_id") or idem_header or ""
            )
            request_key = str(request_key).strip() or None
            fingerprint = self._fingerprint(
                app["application_key"], review_id, plan_id, requested_version,
                body.get("actor"), body.get("remark"),
            )

            existing: dict[str, Any] | None = None
            if request_key:
                existing = self.repo.find_download_by_key(request_key)
            if existing is None:
                existing = self.repo.find_download_by_fingerprint(fingerprint)
            if existing is not None:
                existing["replay_count"] = int(existing.get("replay_count", 0)) + 1
                self.repo.update_download(existing["download_no"], existing)
                self.repo.add_event(
                    "download_request_replayed", existing["download_no"],
                    {"request_key": request_key, "replay_count": existing["replay_count"],
                     "fingerprint": fingerprint},
                )
                return existing, True

            if requested_version:
                scope = self.repo.get_scope_version(app["application_key"], requested_version)
                if scope is None:
                    raise PackageError(
                        400, "SCOPE_VERSION_NOT_FOUND",
                        f"申请 {app['application_key']} 不存在范围版本 {requested_version}，"
                        f"可选：{[v['version'] for v in self.repo.list_scope_versions(app['application_key'])]}",
                    )
            else:
                scope = self.repo.current_scope_version(app["application_key"])
                if scope is None:
                    raise PackageError(409, "SCOPE_VERSION_MISSING", "该申请尚无方案范围版本，无法构建材料包")

            chapters = self.repo.list_chapters(app["application_key"])
            if not chapters:
                raise PackageError(409, "CHAPTERS_MISSING", "该申请缺少退改章节数据，无法构建材料包")

            seq = self.repo.next_download_seq()
            download_no = f"RMP-DL-{today_compact()}-{seq:04d}"
            processing_id = f"PROC-{download_no}"
            version_set_id = f"VS-{app['application_key']}-{scope['version']}"
            created_at = now_iso()
            package = self._assemble_package(
                download_no=download_no, processing_id=processing_id, version_set_id=version_set_id,
                app=app, scope=scope, chapters=chapters, assembled_at=created_at,
            )
            record: dict[str, Any] = {
                "download_no": download_no,
                "package_no": download_no,
                "request_key": request_key,
                "fingerprint": fingerprint,
                "application_key": app["application_key"],
                "review_id": review_id,
                "plan_id": plan_id,
                "pinned_version": scope["version"],
                "processing_id": processing_id,
                "version_set_id": version_set_id,
                "status": "ready",
                "replay_count": 0,
                "actor": body.get("actor") or app.get("preparer") or "",
                "remark": body.get("remark"),
                "created_at": created_at,
                "fetched_at": None,
                "read_at": None,
                "fetch_count": 0,
                "slip_no": None,
                "package": package,
                "package_sha256": package["package_sha256"],
            }
            try:
                self.repo.insert_download(record)
            except sqlite3.IntegrityError:
                winner = (self.repo.find_download_by_key(request_key) if request_key else None)
                winner = winner or self.repo.find_download_by_fingerprint(fingerprint)
                if winner is not None:
                    winner["replay_count"] = int(winner.get("replay_count", 0)) + 1
                    self.repo.update_download(winner["download_no"], winner)
                    return winner, True
                raise
            self.repo.add_event("download_requested", download_no, {
                "application_key": app["application_key"], "review_id": review_id, "plan_id": plan_id,
                "pinned_version": scope["version"], "request_key": request_key,
            })
            self.repo.add_event("package_assembled", download_no, {
                "version_set_id": version_set_id, "bundle_sha256": package["bundle_sha256"],
                "chapter_count": len(chapters),
            })
            return record, False

    # ---------------- 材料包装配（冻结同版三件套） ----------------
    def _assemble_package(self, *, download_no: str, processing_id: str, version_set_id: str,
                          app: dict[str, Any], scope: dict[str, Any], chapters: list[dict[str, Any]],
                          assembled_at: str) -> dict[str, Any]:
        app_snap = deepcopy(app)
        app_snap.update({"processing_id": processing_id, "version_set_id": version_set_id, "snapshot_at": assembled_at})

        scope_snap = deepcopy(scope)
        scope_snap.update({"processing_id": processing_id, "version_set_id": version_set_id, "snapshot_at": assembled_at})

        frozen_chapters: list[dict[str, Any]] = []
        for chapter in chapters:
            ch = deepcopy(chapter)
            ch.update({"processing_id": processing_id, "version_set_id": version_set_id, "snapshot_at": assembled_at})
            frozen_chapters.append(ch)

        evidence: list[dict[str, Any]] = []
        for ch in frozen_chapters:
            for excerpt in ch.get("evidence_excerpts", []):
                item = deepcopy(excerpt)
                item.update({
                    "chapter_no": ch["chapter_no"], "chapter_title": ch["title"],
                    "processing_id": processing_id, "version_set_id": version_set_id,
                })
                evidence.append(item)

        version_set = {
            "version_set_id": version_set_id,
            "application_key": app["application_key"],
            "scope_version": scope["version"],
            "scope_code": scope.get("scope_code", ""),
            "assembled_at": assembled_at,
        }
        core = {
            "application": app_snap,
            "version_set": version_set,
            "scope": scope_snap,
            "chapters": frozen_chapters,
            "evidence_excerpts": evidence,
        }
        bundle_hash = sha256_obj(core)
        files = self._render_package_files(
            download_no=download_no, processing_id=processing_id, core=core,
            bundle_hash=bundle_hash, assembled_at=assembled_at,
        )
        manifest_files = [
            {k: f[k] for k in ("file_no", "name", "section", "media_type", "bytes", "sha256")}
            for f in files
        ]
        package: dict[str, Any] = {
            "package_no": download_no,
            "download_no": download_no,
            "processing_id": processing_id,
            "version_set_id": version_set_id,
            "bundle_sha256": bundle_hash,
            "created_at": assembled_at,
            "application": app_snap,
            "version_set": version_set,
            "scope": scope_snap,
            "chapters": frozen_chapters,
            "evidence_excerpts": evidence,
            "manifest": {"bundle_sha256": bundle_hash, "files": manifest_files},
            "files": files,
        }
        package["package_sha256"] = sha256_obj({k: v for k, v in package.items() if k != "package_sha256"})
        return package

    @staticmethod
    def _render_package_files(*, download_no: str, processing_id: str, core: dict[str, Any],
                              bundle_hash: str, assembled_at: str) -> list[dict[str, Any]]:
        app = core["application"]
        scope = core["scope"]
        chapters = core["chapters"]
        evidence = core["evidence_excerpts"]

        manifest = {
            "package_no": download_no,
            "processing_id": processing_id,
            "version_set_id": core["version_set"]["version_set_id"],
            "bundle_sha256": bundle_hash,
            "generated_at": assembled_at,
            "application_key": app["application_key"],
            "sections": ["application", "scope", "chapters", "evidence_excerpts"],
            "files": [],
        }

        def make(file_no: str, name: str, section: str, media_type: str, content: str) -> dict[str, Any]:
            return {
                "file_no": file_no, "name": name, "section": section, "media_type": media_type,
                "content": content, "bytes": len(content.encode("utf-8")), "sha256": sha256_text(content),
            }

        files: list[dict[str, Any]] = []

        manifest_content = json.dumps(manifest, ensure_ascii=False, indent=2)
        f_manifest = make("F01", "复审材料包清单.json", "manifest", "application/json; charset=utf-8", manifest_content)
        files.append(f_manifest)
        manifest["files"] = [
            {"file_no": f["file_no"], "name": f["name"], "section": f["section"],
             "media_type": f["media_type"], "bytes": f["bytes"], "sha256": f["sha256"]}
            for f in files
        ]
        # 清单文件内容需要包含自身与后续文件的元数据，重新生成 F01。
        f_manifest["content"] = json.dumps(manifest, ensure_ascii=False, indent=2)
        f_manifest["bytes"] = len(f_manifest["content"].encode("utf-8"))
        f_manifest["sha256"] = sha256_text(f_manifest["content"])

        md: list[str] = [
            f"# 退改章节汇编（{app['application_key']}）",
            "",
            f"- 材料包原下载编号：{download_no}",
            f"- 同次处理号：{processing_id}",
            f"- 版本套：{core['version_set']['version_set_id']}（方案范围 {scope['version']} / {scope.get('scope_code','')}）",
            f"- 冻结时间：{assembled_at}",
            f"- 版本指纹 bundle_sha256：{bundle_hash}",
            "",
        ]
        for ch in chapters:
            conf = ch.get("confirmation", {})
            state_text = "已单独确认（符合）" if conf.get("state") == "confirmed" else "未确认"
            carry = "（范围修订前确认，可沿原结论办理）" if conf.get("confirmed_before_scope_revision") else ""
            md += [
                f"## {ch['chapter_no']} {ch['title']}{'  [范围相关]' if ch.get('scope_related') else ''}",
                "",
                f"- 确认状态：{state_text}{carry}",
                f"- 退改意见：{ch.get('opinion','')}",
                f"- 补审要求：{ch.get('requirement','')}",
            ]
            if conf.get("conclusion"):
                md.append(f"- 原确认结论：{conf['conclusion']}（{conf.get('confirmed_by','')}，{conf.get('confirmed_at','')}）")
            md.append("- 附件：")
            for att in ch.get("attachments", []):
                flag = "已具备" if att.get("present") else "★缺失（必备）" if att.get("required") else "缺失"
                md.append(f"  - [{flag}] {att.get('attachment_no','')} {att.get('name','')}（{att.get('kind','')}）")
                if not att.get("present") and att.get("missing_reason"):
                    md.append(f"    - 缺失原因：{att['missing_reason']}")
            md.append("")
        f_chapters = make("F02", "退改章节汇编.md", "chapters", "text/markdown; charset=utf-8", "\n".join(md))
        files.append(f_chapters)

        ev_md = [
            f"# 证据摘录汇编（{app['application_key']}）",
            "",
            f"- 版本套：{core['version_set']['version_set_id']}；指纹：{bundle_hash}",
            "",
        ]
        for ev in evidence:
            ev_md += [
                f"## {ev.get('evidence_no','')} / {ev.get('chapter_no','')} {ev.get('chapter_title','')}",
                f"- 来源：{ev.get('source_module','')} — {ev.get('source_ref','')}",
                f"- 摘录：{ev.get('quote','')}",
                f"- 说明：{ev.get('note','')}",
                "",
            ]
        files.append(make("F03", "证据摘录汇编.md", "evidence_excerpts", "text/markdown; charset=utf-8", "\n".join(ev_md)))

        def area_text(value: Any) -> str:
            try:
                return f"{float(value):.2f}"
            except (TypeError, ValueError):
                return str(value if value is not None else "—")

        scope_txt = "\n".join([
            f"方案范围边界说明（{app['application_key']}）",
            f"范围版本：{scope['version']}（{scope.get('scope_code','')}）",
            f"版本名称：{scope.get('name','')}",
            f"提交人：{scope.get('submitted_by','')}　提交时间：{scope.get('submitted_at','')}",
            f"修订说明：{scope.get('change_note','')}",
            f"面积合计：{area_text(scope.get('total_area_hm2'))} hm²",
            "",
            "覆盖范围：",
            scope.get("coverage", ""),
            "",
            "边界描述：",
            scope.get("boundary_text", ""),
            "",
            "分区明细：",
            *[f"- {a.get('zone','')}：{area_text(a.get('area_hm2'))} hm²；{a.get('note','')}"
              for a in scope.get("areas", [])],
            "",
            f"同次处理号/版本套：{core['version_set']['version_set_id']}",
            f"指纹：{bundle_hash}",
        ])
        files.append(make("F04", "方案范围边界说明.txt", "scope", "text/plain; charset=utf-8", scope_txt))

        full_json = json.dumps({**core, "bundle_sha256": bundle_hash}, ensure_ascii=False, indent=2)
        files.append(make("F05", "复审材料包.json", "package", "application/json; charset=utf-8", full_json))
        return files

    # ---------------- 取包 / 复查 / 校验 ----------------
    def _scope_adjustment(self, record: dict[str, Any]) -> dict[str, Any] | None:
        current = self.repo.current_scope_version(record["application_key"])
        if current is None or current["version"] == record["pinned_version"]:
            return None
        return {
            "type": "SCOPE_REVISED",
            "message": f"材料包冻结于范围 {record['pinned_version']}，方案当前范围已修订至 {current['version']}；"
                       f"旧包仍是 {record['pinned_version']} 同版可复核材料，不会被新范围回改。",
            "pinned_scope_version": record["pinned_version"],
            "pinned_scope_code": record["package"]["version_set"].get("scope_code", ""),
            "current_scope_version": current["version"],
            "current_scope_code": current.get("scope_code", ""),
            "revised_at": current.get("submitted_at", ""),
            "submitted_by": current.get("submitted_by", ""),
            "change_note": current.get("change_note", ""),
        }

    def _continuation(self, record: dict[str, Any]) -> dict[str, Any]:
        pkg = record["package"]
        missing: list[dict[str, Any]] = []
        carried: list[str] = []
        complete_unconfirmed: list[str] = []
        scope_related: list[str] = []
        for ch in pkg["chapters"]:
            no = ch["chapter_no"]
            conf = ch.get("confirmation", {})
            if conf.get("state") == "confirmed" and conf.get("confirmed_before_scope_revision"):
                carried.append(no)
            if ch.get("scope_related"):
                scope_related.append(no)
            miss = [a["name"] for a in ch.get("attachments", []) if a.get("required") and not a.get("present")]
            if miss:
                missing.append({"chapter_no": no, "chapter_title": ch["title"], "missing_attachments": miss})
            elif conf.get("state") != "confirmed":
                complete_unconfirmed.append(no)
        adjustment = self._scope_adjustment(record)
        return {
            "pinned_scope_version": record["pinned_version"],
            "current_scope_version": (adjustment or {}).get("current_scope_version", record["pinned_version"]),
            "scope_adjusted": adjustment is not None,
            "carried_chapter_nos": carried,
            "complete_unconfirmed_chapter_nos": complete_unconfirmed,
            "missing_attachment_chapters": missing,
            "scope_related_chapter_nos": scope_related,
            "can_submit_pinned_version": True,
            "rule": "补审提交必须使用本下载联并以包内绑定版本为准；声明其他范围版本将按混装拒绝。",
            "new_version_package": {
                "available": adjustment is not None,
                "target_scope_version": (adjustment or {}).get("current_scope_version"),
                "create_endpoint": "/api/review-packages/download-requests",
                "payload_hint": {"review_id": record.get("review_id"), "plan_id": record["plan_id"],
                                 "scope_version": (adjustment or {}).get("current_scope_version")},
            },
        }

    def fetch_package(self, download_no: str) -> dict[str, Any]:
        record = self.repo.get_download(download_no)
        if record is None:
            raise PackageError(404, "DOWNLOAD_NOT_FOUND", f"下载编号 {download_no} 不存在")
        if self._consume_fetch_fault(download_no):
            self.repo.add_event("package_fetch_failed", download_no, {"simulated": True})
            raise PackageError(
                503, "DOWNLOAD_PACKAGE_FETCH_FAILED",
                "模拟旧下载回包失败：本次取包未完成；请使用同一原下载编号重试，材料包不会重复生成",
                extra={"download_no": download_no, "retry_same_download_no": True},
            )
        record["fetch_count"] = int(record.get("fetch_count", 0)) + 1
        record["fetched_at"] = now_iso()
        if not record.get("read_at"):
            record["read_at"] = record["fetched_at"]
        self.repo.update_download(download_no, record)
        self.repo.add_event("package_fetched", download_no, {"fetch_count": record["fetch_count"]})
        package = deepcopy(record["package"])
        package["adjustment"] = self._scope_adjustment(record)
        package["continuation"] = self._continuation(record)
        package["fetch"] = {
            "fetched_at": record["fetched_at"], "fetch_count": record["fetch_count"],
            "read_at": record["read_at"], "replayed_download": int(record.get("replay_count", 0)) > 0,
        }
        slip = self.repo.find_slip_by_download(download_no)
        package["linked_slip_no"] = slip["slip_no"] if slip else record.get("slip_no")
        return package

    def get_download_detail(self, download_no: str) -> dict[str, Any]:
        record = self.repo.get_download(download_no)
        if record is None:
            raise PackageError(404, "DOWNLOAD_NOT_FOUND", f"下载编号 {download_no} 不存在")
        detail = {k: v for k, v in record.items() if k != "package"}
        detail["package_summary"] = {
            "package_no": record["package"]["package_no"],
            "bundle_sha256": record["package"]["bundle_sha256"],
            "package_sha256": record.get("package_sha256"),
            "chapter_count": len(record["package"]["chapters"]),
            "file_count": len(record["package"]["manifest"]["files"]),
            "manifest": record["package"]["manifest"],
        }
        detail["adjustment"] = self._scope_adjustment(record)
        detail["continuation"] = self._continuation(record)
        detail["slip"] = self.repo.find_slip_by_download(download_no)
        return detail

    def verify_package(self, download_no: str) -> dict[str, Any]:
        record = self.repo.get_download(download_no)
        if record is None:
            raise PackageError(404, "DOWNLOAD_NOT_FOUND", f"下载编号 {download_no} 不存在")
        pkg = record["package"]
        checks: list[dict[str, Any]] = []

        core = {"application": pkg["application"], "version_set": pkg["version_set"], "scope": pkg["scope"],
                "chapters": pkg["chapters"], "evidence_excerpts": pkg["evidence_excerpts"]}
        recomputed_bundle = sha256_obj(core)
        checks.append({"name": "bundle_hash", "ok": recomputed_bundle == pkg["bundle_sha256"],
                      "expected": pkg["bundle_sha256"], "actual": recomputed_bundle,
                      "detail": "退改章节/证据摘录/方案范围同版指纹"})

        recomputed_package = sha256_obj({k: v for k, v in pkg.items() if k != "package_sha256"})
        checks.append({"name": "package_hash", "ok": recomputed_package == record.get("package_sha256"),
                      "expected": record.get("package_sha256"), "actual": recomputed_package,
                      "detail": "冻结材料包整体指纹（历史复查依据）"})

        proc = record["processing_id"]
        vs = record["version_set_id"]
        proc_components = [
            ("application", pkg["application"].get("processing_id")),
            ("scope", pkg["scope"].get("processing_id")),
            *[(f"chapter:{ch['chapter_no']}", ch.get("processing_id")) for ch in pkg["chapters"]],
            *[(f"evidence:{ev.get('evidence_no')}", ev.get("processing_id")) for ev in pkg["evidence_excerpts"]],
        ]
        bad_proc = [name for name, value in proc_components if value != proc]
        checks.append({"name": "same_processing", "ok": not bad_proc,
                      "detail": f"全部资料指向同次处理 {proc}", "mismatches": bad_proc})

        vs_components = [
            ("scope", pkg["scope"].get("version_set_id")),
            ("version_set", pkg["version_set"].get("version_set_id")),
            *[(f"chapter:{ch['chapter_no']}", ch.get("version_set_id")) for ch in pkg["chapters"]],
            *[(f"evidence:{ev.get('evidence_no')}", ev.get("version_set_id")) for ev in pkg["evidence_excerpts"]],
        ]
        bad_vs = [name for name, value in vs_components if value != vs]
        version_ok = pkg["scope"]["version"] == record["pinned_version"] == pkg["version_set"]["scope_version"]
        checks.append({"name": "same_version_set", "ok": not bad_vs and version_ok,
                       "detail": f"三件套从属同一版本套 {vs}（范围版本 {record['pinned_version']}）",
                       "mismatches": bad_vs})

        file_bad: list[str] = []
        for f in pkg["files"]:
            if sha256_text(f["content"]) != f["sha256"] or len(f["content"].encode("utf-8")) != f["bytes"]:
                file_bad.append(f["file_no"])
        checks.append({"name": "frozen_files", "ok": not file_bad, "detail": "清单/章节/证据/范围文件内容哈希自洽",
                       "mismatches": file_bad})

        chapter_nos = {ch["chapter_no"] for ch in pkg["chapters"]}
        orphan_evidence = [ev.get("evidence_no") for ev in pkg["evidence_excerpts"]
                           if ev.get("chapter_no") not in chapter_nos]
        checks.append({"name": "evidence_references", "ok": not orphan_evidence,
                       "detail": "每条证据摘录都回指包内退改章节", "mismatches": orphan_evidence})

        consistent = all(c["ok"] for c in checks)
        return {
            "download_no": download_no,
            "processing_id": proc,
            "version_set_id": vs,
            "pinned_scope_version": record["pinned_version"],
            "bundle_sha256": pkg["bundle_sha256"],
            "package_sha256": record.get("package_sha256"),
            "consistent": consistent,
            "checks": checks,
        }

    def get_frozen_file(self, download_no: str, file_no: str) -> dict[str, Any]:
        record = self.repo.get_download(download_no)
        if record is None:
            raise PackageError(404, "DOWNLOAD_NOT_FOUND", f"下载编号 {download_no} 不存在")
        for f in record["package"]["files"]:
            if f["file_no"] == file_no:
                return {**f, "download_no": download_no, "package_sha256": record.get("package_sha256"),
                        "processing_id": record["processing_id"], "version_set_id": record["version_set_id"]}
        raise PackageError(404, "FILE_NOT_FOUND", f"材料包 {download_no} 中没有文件 {file_no}")

    def archive(self, download_no: str) -> dict[str, Any]:
        record = self.repo.get_download(download_no)
        if record is None:
            raise PackageError(404, "DOWNLOAD_NOT_FOUND", f"下载编号 {download_no} 不存在")
        slip = self.repo.find_slip_by_download(download_no)
        return {
            "download": self.get_download_detail(download_no),
            "package": deepcopy(record["package"]),
            "slip": slip,
            "archive_note": "历史下载的冻结材料包；补审联引用的 package_sha256 与本包一致即可复查当时文件。",
        }

    # ---------------- 范围修订（另一操作端） ----------------
    def submit_scope_revision(self, plan_id: int, body: dict[str, Any]) -> dict[str, Any]:
        self.seed_scenario()
        app = self.repo.find_application_by_plan(int(plan_id))
        if app is None:
            app = self._derive_application(review_id=None, plan_id=int(plan_id))
        current = self.repo.current_scope_version(app["application_key"])
        seq = int(current["seq"]) + 1 if current else 1
        version = str(body.get("version") or f"V{seq}").strip()
        if self.repo.get_scope_version(app["application_key"], version) is not None:
            raise PackageError(409, "SCOPE_VERSION_EXISTS", f"范围版本 {version} 已存在，不能重复提交")
        coverage = str(body.get("coverage") or body.get("scope_text") or "").strip()
        if not coverage:
            raise PackageError(400, "COVERAGE_REQUIRED", "提交新修复范围必须填写覆盖范围说明 coverage/scope_text")
        scope = {
            "application_key": app["application_key"],
            "plan_id": int(plan_id),
            "version": version,
            "seq": seq,
            "scope_code": str(body.get("scope_code") or f"SCOPE-{app.get('plan_code', f'REMEDY-{plan_id:03d}')}-{version}"),
            "name": str(body.get("name") or f"{app.get('plan_code', plan_id)}修复覆盖范围（{version}）"),
            "coverage": coverage,
            "boundary_text": str(body.get("boundary_text") or body.get("boundary") or ""),
            "areas": body.get("areas") if isinstance(body.get("areas"), list) else [],
            "total_area_hm2": body.get("total_area_hm2"),
            "submitted_by": str(body.get("submitted_by") or "技术负责人"),
            "submitted_at": now_iso(),
            "change_note": str(body.get("change_note") or "技术负责人提交新修复范围"),
            "revision_of": current["version"] if current else None,
            "is_current": True,
        }
        self.repo.insert_scope_version(scope, current=True)
        self.repo.add_event("scope_revision_submitted", f"plan-{plan_id}", {
            "application_key": app["application_key"], "version": version,
            "revision_of": scope["revision_of"], "submitted_by": scope["submitted_by"],
        })
        self._sync_plan_scope_field(int(plan_id), version, coverage)
        return scope

    @staticmethod
    def _sync_plan_scope_field(plan_id: int, version: str, coverage: str) -> None:
        """把当前范围版本回写到修复方案台账行（与主仓库同一个 SQLite，单事务读改写）。"""
        conn = sqlite3.connect(str(default_repo.path), timeout=15)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT records FROM modules WHERE name='remedy_plan'").fetchone()
            if row is None:
                conn.rollback()
                return
            rows = json.loads(row[0])
            for plan in rows:
                if int(plan.get("id", 0)) == plan_id:
                    plan["覆盖范围版本"] = version
                    plan["覆盖范围摘要"] = coverage[:120]
            conn.execute("UPDATE modules SET records=? WHERE name='remedy_plan'",
                         (json.dumps(rows, ensure_ascii=False),))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def list_scope_versions_for_plan(self, plan_id: int) -> list[dict[str, Any]]:
        self.seed_scenario()
        app = self.repo.find_application_by_plan(int(plan_id))
        if app is None:
            return []
        return self.repo.list_scope_versions(app["application_key"])

    # ---------------- 章节单独确认 / 附件登记 ----------------
    def confirm_chapter(self, chapter_no: str, body: dict[str, Any]) -> dict[str, Any]:
        chapter = self.repo.get_chapter(chapter_no)
        if chapter is None:
            raise PackageError(404, "CHAPTER_NOT_FOUND", f"退改章节 {chapter_no} 不存在")
        app = self.repo.get_application(chapter["application_key"])
        current_scope = self.repo.current_scope_version(chapter["application_key"]) if app else None
        conclusion = str(body.get("conclusion") or "符合：该章节意见已核对，可按原结论办理").strip()
        by = str(body.get("confirmed_by") or "评审专家").strip()
        at = now_iso()
        history_entry = {
            "action": body.get("action", "单独确认符合"),
            "at": at, "by": by, "conclusion": conclusion,
            "scope_version_at_time": current_scope["version"] if current_scope else None,
        }
        chapter["confirmation"] = {
            "state": "confirmed", "conclusion": conclusion, "confirmed_by": by, "confirmed_at": at,
            # 运行时确认发生在当前最新范围版本之后，不自动标记为修订前确认；
            # 种子 CH-01 的历史确认带显式 True。
            "confirmed_before_scope_revision": bool(body.get("confirmed_before_scope_revision", False)),
        }
        chapter.setdefault("confirmation_history", []).append(history_entry)
        self.repo.upsert_chapter(chapter)
        self.repo.add_event("chapter_confirmed", chapter_no, {"by": by, "conclusion": conclusion})
        return chapter

    def register_attachment(self, chapter_no: str, body: dict[str, Any]) -> dict[str, Any]:
        chapter = self.repo.get_chapter(chapter_no)
        if chapter is None:
            raise PackageError(404, "CHAPTER_NOT_FOUND", f"退改章节 {chapter_no} 不存在")
        name = str(body.get("name") or "").strip()
        if not name:
            raise PackageError(400, "ATTACHMENT_NAME_REQUIRED", "登记附件必须提供文件名 name")
        attachment = {
            "attachment_no": body.get("attachment_no") or f"ATT-{chapter_no}-NEW-{len(chapter.get('attachments', [])) + 1:02d}",
            "name": name,
            "kind": body.get("kind", "补充附件"),
            "required": bool(body.get("required", False)),
            "present": True,
            "size_bytes": int(body.get("size_bytes") or len(str(body.get("content_excerpt", "")))),
            "content_excerpt": str(body.get("content_excerpt") or ""),
        }
        attachments = chapter.setdefault("attachments", [])
        replaced = False
        for i, att in enumerate(attachments):
            if att.get("attachment_no") == attachment["attachment_no"] or att.get("name") == name:
                attachments[i] = attachment
                replaced = True
                break
        if not replaced:
            attachments.append(attachment)
        self.repo.upsert_chapter(chapter)
        self.repo.add_event("attachment_registered", chapter_no, {"name": name, "replaced": replaced})
        return chapter

    # ---------------- 补审提交（核验 + 补审联幂等） ----------------
    def submit_supplement(self, plan_id: int | None, body: dict[str, Any]) -> dict[str, Any]:
        self.seed_scenario()
        download_no = str(body.get("download_no") or body.get("package_no") or body.get("download_slip_no") or "").strip()
        if not download_no:
            raise PackageError(400, "DOWNLOAD_NO_REQUIRED",
                               "修复方案补审提交必须核验关联复审材料包的原下载编号（下载联 download_no）")
        record = self.repo.get_download(download_no)
        if record is None:
            raise PackageError(404, "DOWNLOAD_NOT_FOUND", f"原下载编号 {download_no} 不存在，无法核验补审关联")
        if plan_id is not None and int(plan_id) != int(record["plan_id"]):
            raise PackageError(
                409, "PLAN_MISMATCH",
                f"补审入口属于方案 REMEDY-{int(plan_id):03d}，但下载联 {download_no} 关联的是 "
                f"REMEDY-{int(record['plan_id']):03d}，不能跨方案补审",
                extra={"path_plan_id": plan_id, "download_plan_id": record["plan_id"]},
            )

        idem_key = str(body.get("idempotency_key") or body.get("request_id") or "").strip() or None
        with self._submit_lock:
            if idem_key:
                old = self.repo.find_slip_by_key(idem_key)
                if old is not None:
                    return self._replay_slip(old, "idempotency_key")
            old_slip = self.repo.find_slip_by_download(download_no)
            if old_slip is not None:
                return self._replay_slip(old_slip, "download_no")

            verification = self.verify_package(download_no)
            if not verification["consistent"]:
                raise PackageError(500, "PACKAGE_INCONSISTENT",
                                   "材料包一致性校验未通过，不能作为补审依据",
                                   extra={"verification": verification})

            claimed_version = str(body.get("scope_version") or "").strip() or None
            if claimed_version and claimed_version != record["pinned_version"]:
                raise PackageError(
                    409, "VERSION_MIXED",
                    f"提交声明的范围版本 {claimed_version} 与下载联 {download_no} 绑定的 "
                    f"{record['pinned_version']} 不一致：包内退改章节、证据摘录与方案范围同属 "
                    f"{record['version_set_id']}，不允许旧意见与新版编号混装后直接补审",
                    extra={"claimed_scope_version": claimed_version,
                           "pinned_scope_version": record["pinned_version"],
                           "version_set_id": record["version_set_id"],
                           "continuation": self._continuation(record)},
                )

            pkg = record["package"]
            results = {
                str(r.get("chapter_no")): r
                for r in (body.get("chapter_results") or [])
                if isinstance(r, dict) and r.get("chapter_no")
            }
            chapter_nos = {ch["chapter_no"] for ch in pkg["chapters"]}
            blockers: list[dict[str, Any]] = []
            outcomes: list[dict[str, Any]] = []

            for ch in pkg["chapters"]:
                no = ch["chapter_no"]
                title = ch.get("title", "")
                conf = ch.get("confirmation", {}) or {}
                result = results.get(no)
                carried_before_revision = (
                    conf.get("state") == "confirmed" and bool(conf.get("confirmed_before_scope_revision"))
                )
                decision = str((result or {}).get("decision") or "").strip()
                is_carry = carried_before_revision and (
                    result is None or decision in ("", "carry_confirmed", "carry", "沿用原结论")
                )

                missing_attachments = [
                    att for att in ch.get("attachments", [])
                    if att.get("required") and not att.get("present")
                ]
                supplied = (result or {}).get("supplement_attachments") or []
                resolved_supplies: list[dict[str, Any]] = []
                unresolved_names: list[str] = []
                for att in missing_attachments:
                    match = next(
                        (s for s in supplied
                         if isinstance(s, dict) and (
                             s.get("attachment_no") == att.get("attachment_no")
                             or s.get("name") == att.get("name")
                         ) and str(s.get("content") or s.get("content_excerpt") or "").strip()),
                        None,
                    )
                    if match is not None:
                        content = str(match.get("content") or match.get("content_excerpt") or "")
                        resolved_supplies.append({
                            "attachment_no": att.get("attachment_no"),
                            "name": match.get("name") or att.get("name"),
                            "kind": match.get("kind") or att.get("kind"),
                            "sha256": sha256_text(content),
                            "bytes": len(content.encode("utf-8")),
                        })
                    else:
                        unresolved_names.append(att.get("name", att.get("attachment_no")))

                chapter_issues: list[dict[str, str]] = []
                if result is None and not is_carry:
                    chapter_issues.append({"code": "CHAPTER_RESULT_MISSING",
                                           "message": f"章节 {no} 未提交补审处理结果"})
                response = str((result or {}).get("response") or "").strip()
                if result is not None and not response and not is_carry:
                    chapter_issues.append({"code": "CHAPTER_RESPONSE_MISSING",
                                           "message": f"章节 {no} 缺少补审说明 response"})
                if unresolved_names:
                    chapter_issues.append({
                        "code": "ATTACHMENT_MISSING",
                        "message": f"章节 {no}《{title}》缺少必备附件：{'、'.join(unresolved_names)}；"
                                   f"导出成功不能替代附件交卷",
                    })
                for issue in chapter_issues:
                    blockers.append({"chapter_no": no, "chapter_title": title, **issue})

                if is_carry:
                    outcomes.append({
                        "chapter_no": no, "title": title,
                        "outcome": "carried_original_conclusion",
                        "decision": "carry_confirmed",
                        "conclusion": conf.get("conclusion", ""),
                        "confirmed_by": conf.get("confirmed_by", ""),
                        "confirmed_at": conf.get("confirmed_at", ""),
                        "carried_before_scope_revision": True,
                        "response": response or conf.get("conclusion", ""),
                        "supplied_attachments": resolved_supplies,
                        "issues": chapter_issues,
                    })
                else:
                    outcomes.append({
                        "chapter_no": no, "title": title,
                        "outcome": "accepted_supplement" if not chapter_issues else "incomplete",
                        "decision": decision or "remediated",
                        "conclusion": str((result or {}).get("conclusion") or response)[:500],
                        "response": response,
                        "supplied_attachments": resolved_supplies,
                        "issues": chapter_issues,
                    })

            for no in results:
                if no not in chapter_nos:
                    blockers.append({"chapter_no": no, "chapter_title": "", "code": "UNKNOWN_CHAPTER",
                                     "message": f"补审结果包含材料包中不存在的章节编号 {no}"})

            current_scope = self.repo.current_scope_version(record["application_key"])
            report = {
                "accepted": not blockers,
                "download_no": download_no,
                "processing_id": record["processing_id"],
                "version_set_id": record["version_set_id"],
                "pinned_scope_version": record["pinned_version"],
                "current_scope_version": current_scope["version"] if current_scope else record["pinned_version"],
                "scope_adjusted": bool(current_scope and current_scope["version"] != record["pinned_version"]),
                "consistency": {"consistent": verification["consistent"], "bundle_sha256": verification["bundle_sha256"]},
                "chapter_checks": outcomes,
                "blockers": blockers,
                "continuation": self._continuation(record),
            }

            if blockers:
                self.repo.add_event("supplement_rejected", download_no,
                                    {"codes": sorted({b["code"] for b in blockers}), "blockers": blockers})
                raise PackageError(
                    422, "SUPPLEMENT_VALIDATION_FAILED",
                    "补审核验未通过：存在未满足受理条件的章节，未生成补审联",
                    extra={"report": report},
                )

            seq = self.repo.next_slip_seq()
            slip_no = f"RMP-BS-{today_compact()}-{seq:04d}"
            submitted_at = now_iso()
            slip: dict[str, Any] = {
                "slip_no": slip_no,
                "slip_label": "补审联",
                "download_no": download_no,
                "package_no": download_no,
                "idempotency_key": idem_key,
                "processing_id": record["processing_id"],
                "version_set_id": record["version_set_id"],
                "application_key": record["application_key"],
                "review_id": record.get("review_id"),
                "plan_id": record["plan_id"],
                "submitted_by": str(body.get("submitted_by") or record.get("actor") or "方案编制人").strip(),
                "submitted_at": submitted_at,
                "status": "已受理",
                "scope_version": record["pinned_version"],
                "current_scope_version_at_submit": report["current_scope_version"],
                "scope_adjusted_at_submit": report["scope_adjusted"],
                "bundle_sha256": pkg["bundle_sha256"],
                "package_sha256": record.get("package_sha256"),
                "chapter_outcomes": outcomes,
                "carried_chapter_nos": [o["chapter_no"] for o in outcomes
                                        if o["outcome"] == "carried_original_conclusion"],
                "accepted_chapter_nos": [o["chapter_no"] for o in outcomes
                                         if o["outcome"] == "accepted_supplement"],
                "remark": body.get("remark"),
                "report": report,
                "replayed": False,
            }
            try:
                self.repo.insert_slip(slip)
            except sqlite3.IntegrityError:
                winner = self.repo.find_slip_by_key(idem_key) if idem_key else None
                winner = winner or self.repo.find_slip_by_download(download_no)
                if winner is not None:
                    return self._replay_slip(winner, "unique_constraint")
                raise
            record["slip_no"] = slip_no
            self.repo.update_download(download_no, record)
            self.repo.add_event("supplement_accepted", slip_no, {
                "download_no": download_no, "processing_id": record["processing_id"],
                "carried_chapters": slip["carried_chapter_nos"],
                "accepted_chapters": slip["accepted_chapter_nos"],
            })
            return {"ok": True, "replayed": False, "replay_reason": None,
                    "message": f"补审已受理，补审联编号 {slip_no}（关联原下载编号 {download_no}）",
                    "slip": slip, "report": report}

    @staticmethod
    def _replay_slip(slip: dict[str, Any], reason: str) -> dict[str, Any]:
        return {
            "ok": True,
            "replayed": True,
            "replay_reason": reason,
            "message": f"同一下载联的补审已受理（补审联 {slip['slip_no']}）；本次重复提交不产生第二项已受理补审",
            "slip": slip,
            "report": slip.get("report"),
        }

    # ---------------- 查询台账 ----------------
    def list_applications_detail(self) -> list[dict[str, Any]]:
        self.seed_scenario()
        result = []
        for app in self.repo.list_applications():
            result.append({
                "application": app,
                "scope_versions": self.repo.list_scope_versions(app["application_key"]),
                "chapters": self.repo.list_chapters(app["application_key"]),
                "downloads": self.repo.list_downloads(app["application_key"]),
                "slips": self.repo.list_slips(app["application_key"]),
            })
        return result

    def application_detail(self, application_key: str) -> dict[str, Any]:
        self.seed_scenario()
        app = self.repo.get_application(application_key)
        if app is None:
            raise PackageError(404, "APPLICATION_NOT_FOUND", f"退改申请 {application_key} 不存在")
        return {
            "application": app,
            "scope_versions": self.repo.list_scope_versions(application_key),
            "chapters": self.repo.list_chapters(application_key),
            "downloads": [self._download_summary(r) for r in self.repo.list_downloads(application_key)],
            "slips": self.repo.list_slips(application_key),
            "events": self.repo.list_events(ref=application_key, limit=100),
        }

    @staticmethod
    def _download_summary(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "download_no": record["download_no"],
            "package_no": record["package_no"],
            "processing_id": record["processing_id"],
            "version_set_id": record["version_set_id"],
            "application_key": record["application_key"],
            "review_id": record.get("review_id"),
            "plan_id": record["plan_id"],
            "pinned_version": record["pinned_version"],
            "status": record["status"],
            "replay_count": record.get("replay_count", 0),
            "created_at": record["created_at"],
            "fetched_at": record.get("fetched_at"),
            "fetch_count": record.get("fetch_count", 0),
            "slip_no": record.get("slip_no"),
            "package_sha256": record.get("package_sha256"),
        }


review_package_service = ReviewPackageService()
