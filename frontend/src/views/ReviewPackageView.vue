<template>
  <section class="rp-page" data-testid="review-package-view">
    <header class="page-head">
      <div>
        <h2>复审材料包</h2>
        <p class="page-desc">
          从技术评审退改意见导出可提交的复审材料：退改章节、证据摘录与方案范围冻结为同一可复核版本套，
          凭材料包原下载编号（下载联）到修复方案补审入口提交对应版本补审。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="rp-refresh" type="button" @click="reloadAll">刷新台账</button>
        <button class="btn ghost" data-testid="rp-reset" type="button" @click="resetScenario">重置演示场景</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">退改申请</span><strong class="stat-value">{{ apps.length }}</strong></article>
      <article class="stat-card"><span class="stat-label">下载联 / 材料包</span><strong class="stat-value">{{ totalDownloads }}</strong></article>
      <article class="stat-card"><span class="stat-label">已受理补审联</span><strong class="stat-value">{{ totalSlips }}</strong></article>
      <article class="stat-card">
        <span class="stat-label">当前包一致性</span>
        <strong class="stat-value" :class="verify?.consistent ? 'rp-text-ok' : 'rp-text-warn'">
          {{ verify ? (verify.consistent ? '通过' : '异常') : pkg ? '待校验' : '—' }}
        </strong>
      </article>
    </div>

    <form class="filter-bar rp-select-bar" @submit.prevent="onSelectSubmit">
      <label class="filter-item rp-app-select">
        <span>退改申请（同一申请的两版边界资料）</span>
        <select v-model="currentKey" data-testid="rp-app-select" @change="selectApp">
          <option value="" disabled>请选择退改申请</option>
          <option v-for="item in apps" :key="item.application.application_key" :value="item.application.application_key">
            {{ item.application.application_no || item.application.application_key }} ·
            {{ item.application.plot_number }} · {{ item.application.title }}
          </option>
        </select>
      </label>
      <button class="btn primary" data-testid="rp-create-download" type="submit" :disabled="creating || !currentKey">
        {{ creating ? '导出中…' : '导出退改复审材料包' }}
      </button>
      <span v-if="errorMessage" class="error-text rp-inline-error" data-testid="rp-error">{{ errorMessage }}</span>
    </form>

    <template v-if="detail">
      <div class="rp-grid">
        <!-- 申请与范围版本 -->
        <section class="rp-card" data-testid="rp-application-card">
          <h3>申请与方案范围版本</h3>
          <dl class="rp-meta">
            <div><dt>申请编号</dt><dd>{{ detail.application.application_no || detail.application.application_key }}</dd></div>
            <div><dt>关联地块</dt><dd>{{ detail.application.plot_number }}</dd></div>
            <div><dt>技术评审</dt><dd>tech_review#{{ detail.application.tech_review_id }}（{{ detail.application.review_status }}）</dd></div>
            <div><dt>修复方案</dt><dd>{{ detail.application.plan_code }} / remedy_plan#{{ detail.application.remedy_plan_id }}，编制人 {{ detail.application.preparer }}</dd></div>
            <div><dt>技术负责人</dt><dd>{{ detail.application.tech_owner }}</dd></div>
          </dl>

          <div class="rp-scope-list">
            <article
              v-for="version in detail.scope_versions"
              :key="version.version"
              class="rp-scope-item"
              :class="{ current: version.is_current || version.version === latestScopeVersion }"
              :data-testid="`rp-scope-${version.version}`"
            >
              <div class="rp-scope-head">
                <strong>{{ version.version }}</strong>
                <code>{{ version.scope_code }}</code>
                <span class="rp-badge" :class="version.is_current || version.version === latestScopeVersion ? 'ok' : 'muted'">
                  {{ version.is_current || version.version === latestScopeVersion ? '当前生效' : '历史版本' }}
                </span>
              </div>
              <p>{{ version.coverage }}</p>
              <small>{{ version.submitted_by }} · {{ version.submitted_at }} · {{ version.change_note }}</small>
            </article>
          </div>

          <button class="btn" data-testid="rp-scope-revise-open" type="button" @click="openScopeModal">
            技术负责人提交新覆盖范围（另一操作端）
          </button>
        </section>

        <!-- 下载联台账 -->
        <section class="rp-card" data-testid="rp-downloads-card">
          <h3>下载联台账（复审材料包原下载编号）</h3>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr><th>原下载编号</th><th>绑定版本</th><th>同次处理号</th><th>生成时间</th><th>补审联</th><th>操作</th></tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in detail.downloads"
                  :key="row.download_no"
                  :class="{ 'rp-row-selected': row.download_no === selectedDownloadNo }"
                  :data-testid="`rp-download-row-${row.download_no}`"
                >
                  <td>
                    <button class="link rp-mono" type="button" @click="selectDownload(row.download_no)">{{ row.download_no }}</button>
                    <span v-if="(row.replay_count ?? 0) > 0" class="rp-badge warn">重复重放×{{ row.replay_count }}</span>
                  </td>
                  <td><span class="rp-badge info">{{ row.pinned_version }}</span></td>
                  <td><code class="rp-small">{{ row.processing_id }}</code></td>
                  <td><small>{{ row.created_at }}</small></td>
                  <td>{{ row.slip_no || '—' }}</td>
                  <td class="row-actions rp-row-actions">
                    <button class="link" type="button" :data-testid="`rp-fetch-package-${row.download_no}`" @click="selectDownload(row.download_no)">取包</button>
                    <button class="link" type="button" :data-testid="`rp-verify-${row.download_no}`" @click="selectAndVerify(row.download_no)">校验</button>
                    <button class="link rp-link-danger" type="button" :data-testid="`rp-arm-fault-${row.download_no}`" @click="armFaultAndRetry(row.download_no)">模拟失败重试</button>
                  </td>
                </tr>
                <tr v-if="!detail.downloads.length">
                  <td colspan="6" class="empty-state">尚未导出复审材料包，点击上方「导出退改复审材料包」生成下载联</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <!-- 材料包回包 -->
      <section v-if="selectedDownloadNo" class="rp-card rp-package" data-testid="rp-package-panel">
        <div class="rp-panel-head">
          <h3>复审材料包回包 <code class="rp-mono">{{ selectedDownloadNo }}</code></h3>
          <div class="rp-head-badges">
            <span class="rp-badge" :class="verify ? (verify.consistent ? 'ok' : 'danger') : 'muted'" data-testid="rp-consistency">
              {{ verify ? (verify.consistent ? '资料一致性通过' : '一致性异常') : '未校验' }}
            </span>
            <button class="btn" type="button" data-testid="rp-verify-current" :disabled="verifying" @click="verifyPackage(selectedDownloadNo)">
              {{ verifying ? '校验中…' : '校验同次处理' }}
            </button>
            <button class="btn" type="button" data-testid="rp-export-json" @click="exportPackageJson">导出包JSON</button>
          </div>
        </div>

        <div v-if="fetching" class="rp-muted" data-testid="rp-fetching">正在取包…</div>
        <div v-else-if="fetchError" class="rp-alert error" data-testid="rp-fetch-error">
          <strong>取包失败：</strong>{{ fetchError }}
          <button class="btn primary" type="button" data-testid="rp-retry-fetch" @click="fetchPackage(selectedDownloadNo)">用同一编号重试取包</button>
        </div>

        <template v-else-if="pkg">
          <div v-if="pkg.adjustment" class="rp-alert warn" data-testid="rp-adjustment">
            <strong>包取数时碰到范围调整：</strong>{{ pkg.adjustment.message }}
            <div class="rp-adjust-actions">
              <span>
                接续哪版材料：本下载联仍可提交 <b>{{ pkg.adjustment.pinned_scope_version }}</b> 对应补审；
                当前 <b>{{ pkg.adjustment.current_scope_version }}</b> 边界章节请使用新版材料包。
              </span>
              <button class="btn primary" type="button" data-testid="rp-create-v2-package" @click="createVersionPackage(pkg.adjustment.current_scope_version)">
                按 {{ pkg.adjustment.current_scope_version }} 新建材料包
              </button>
            </div>
          </div>

          <p class="rp-hash">
            版本套 <code>{{ pkg.version_set_id }}</code>
            ｜ bundle_sha256 <code>{{ pkg.bundle_sha256.slice(0, 20) }}…</code>
            ｜ package_sha256 <code>{{ (pkg.package_sha256 || '').slice(0, 20) }}…</code>
          </p>

          <div v-if="verify" class="rp-checks" data-testid="rp-checks">
            <span v-for="check in verify.checks" :key="check.name" class="rp-check" :class="check.ok ? 'ok' : 'danger'">
              {{ check.ok ? '✓' : '✗' }} {{ check.name }}<small v-if="check.detail">：{{ check.detail }}</small>
            </span>
          </div>

          <div class="rp-tabs" role="tablist">
            <button type="button" :class="{ active: tab === 'chapters' }" data-testid="rp-tab-chapters" @click="tab = 'chapters'">
              退改章节（{{ pkg.chapters.length }}）
            </button>
            <button type="button" :class="{ active: tab === 'evidence' }" data-testid="rp-tab-evidence" @click="tab = 'evidence'">
              证据摘录（{{ pkg.evidence_excerpts.length }}）
            </button>
            <button type="button" :class="{ active: tab === 'scope' }" data-testid="rp-tab-scope" @click="tab = 'scope'">方案范围</button>
            <button type="button" :class="{ active: tab === 'files' }" data-testid="rp-tab-files" @click="tab = 'files'">
              包内文件（{{ pkg.files.length }}）
            </button>
          </div>

          <div v-show="tab === 'chapters'" class="rp-chapter-list">
            <article
              v-for="chapter in pkg.chapters"
              :key="chapter.chapter_no"
              class="rp-chapter-card"
              :data-testid="`rp-chapter-row-${chapter.chapter_no}`"
            >
              <div class="rp-chapter-head">
                <button class="link rp-chapter-title" type="button" @click="openChapter(chapter)">
                  {{ chapter.chapter_no }} · {{ chapter.title }}
                </button>
                <span class="rp-badge" :class="chapterBadgeClass(chapter)">{{ chapterBadgeText(chapter) }}</span>
                <span v-if="chapter.scope_related" class="rp-badge info">范围相关</span>
              </div>
              <p class="rp-opinion">{{ chapter.opinion }}</p>
              <div class="rp-chapter-foot">
                <span>证据 {{ chapter.evidence_excerpts.length }} 条</span>
                <span :class="hasMissingAttachment(chapter) ? 'rp-text-danger' : 'rp-text-ok'">
                  附件 {{ chapter.attachments.filter((a) => a.present).length }}/{{ chapter.attachments.length }}
                  <template v-if="hasMissingAttachment(chapter)">（含缺失必备件）</template>
                </span>
                <button class="link" type="button" :data-testid="`rp-open-chapter-${chapter.chapter_no}`" @click="openChapter(chapter)">查看章节与证据</button>
              </div>
            </article>
          </div>

          <div v-show="tab === 'evidence'" class="rp-evidence-list">
            <article v-for="ev in pkg.evidence_excerpts" :key="ev.evidence_no" class="rp-evidence-card" :data-testid="`rp-evidence-${ev.evidence_no}`">
              <div class="rp-evidence-head">
                <strong>{{ ev.evidence_no }}</strong>
                <span class="rp-badge muted">{{ ev.chapter_no }} · {{ ev.source_module }}</span>
              </div>
              <blockquote>{{ ev.quote }}</blockquote>
              <small>来源：{{ ev.source_ref }}；{{ ev.note }}</small>
            </article>
          </div>

          <div v-show="tab === 'scope'" class="rp-scope-detail" data-testid="rp-scope-detail">
            <h4>{{ pkg.scope.name }}（{{ pkg.scope.version }}）</h4>
            <p><strong>覆盖范围：</strong>{{ pkg.scope.coverage }}</p>
            <p><strong>边界描述：</strong>{{ pkg.scope.boundary_text }}</p>
            <table class="data-table">
              <thead><tr><th>分区</th><th>面积(hm²)</th><th>说明</th></tr></thead>
              <tbody>
                <tr v-for="area in pkg.scope.areas || []" :key="area.zone">
                  <td>{{ area.zone }}</td><td>{{ area.area_hm2 }}</td><td>{{ area.note }}</td>
                </tr>
              </tbody>
            </table>
            <p><small>{{ pkg.scope.submitted_by }} · {{ pkg.scope.submitted_at }} · {{ pkg.scope.change_note }}</small></p>
          </div>

          <div v-show="tab === 'files'" class="rp-files-list" data-testid="rp-files-list">
            <div v-for="file in pkg.files" :key="file.file_no" class="rp-file-row" :data-testid="`rp-file-row-${file.file_no}`">
              <div>
                <strong>{{ file.file_no }} {{ file.name }}</strong>
                <small>{{ file.section }} · {{ file.bytes }} bytes · sha256 <code>{{ file.sha256.slice(0, 16) }}…</code></small>
              </div>
              <div class="row-actions">
                <button class="link" type="button" :data-testid="`rp-view-file-${file.file_no}`" @click="openFile(file)">复查内容</button>
                <a class="link" :href="rpApi.fileDownloadUrl(selectedDownloadNo, file.file_no)" :data-testid="`rp-download-file-${file.file_no}`">下载文件</a>
              </div>
            </div>
          </div>
        </template>
      </section>

      <!-- 修复方案补审页面 -->
      <section class="rp-card" data-testid="rp-supplement-card">
        <h3>修复方案补审 · 提交时核验复审材料包原下载编号</h3>
        <p class="page-desc">方案编制人凭下载联补审；服务端核验下载联存在、方案一致、版本套未混装，并按章节检查确认结论与必备附件。</p>
        <form class="rp-supplement-form" data-testid="rp-supplement-form" @submit.prevent="submitSupplement">
          <div class="rp-form-row rp-form-top">
            <label class="rp-field">
              <span>下载联 / 原下载编号 *</span>
              <input v-model="supplement.download_no" data-testid="rp-download-no" placeholder="RMP-DL-YYYYMMDD-XXXX" required />
            </label>
            <label class="rp-field">
              <span>方案编制人</span>
              <input v-model="supplement.submitted_by" data-testid="rp-submitted-by" />
            </label>
            <label class="rp-field rp-field-readonly">
              <span>提交锚定范围版本</span>
              <input v-model="supplement.scope_version" data-testid="rp-scope-version" readonly placeholder="取包后自动绑定" />
            </label>
          </div>

          <div
            v-for="chapter in supplementChapters"
            :key="chapter.chapter_no"
            class="rp-chapter-form"
            :data-testid="`rp-chapter-form-${chapter.chapter_no}`"
          >
            <div class="rp-chapter-head">
              <strong>{{ chapter.chapter_no }} · {{ chapter.title }}</strong>
              <span class="rp-badge" :class="chapterBadgeClass(chapter)">{{ chapterBadgeText(chapter) }}</span>
              <span v-if="chapter.scope_related" class="rp-badge info">范围相关</span>
            </div>
            <p class="rp-opinion">退改意见：{{ chapter.opinion }}</p>

            <template v-if="isCarriedChapter(chapter)">
              <p class="rp-carried" data-testid="`rp-carried-${chapter.chapter_no}`">
                ✓ 范围修订前已单独确认的符合章节，沿原结论办理：{{ chapter.confirmation.conclusion }}
                （{{ chapter.confirmation.confirmed_by }}，{{ chapter.confirmation.confirmed_at }}）
              </p>
            </template>

            <template v-else>
              <div class="rp-form-row">
                <label class="rp-field rp-decision-field">
                  <span>处理结论</span>
                  <select v-model="formOf(chapter).decision" :data-testid="`rp-decision-${chapter.chapter_no}`">
                    <option value="remediated">已整改并补充材料</option>
                    <option value="compliant">核对符合原要求</option>
                    <option value="supplemented">补充说明</option>
                  </select>
                </label>
                <label class="rp-field rp-grow">
                  <span>补审说明 *</span>
                  <textarea v-model="formOf(chapter).response" rows="2" :data-testid="`rp-response-${chapter.chapter_no}`"
                    placeholder="说明针对退改意见的修改、佐证与对应版本"></textarea>
                </label>
              </div>

              <div
                v-for="att in missingAttachments(chapter)"
                :key="att.attachment_no"
                class="rp-attach-missing"
                :data-testid="`rp-attach-missing-${chapter.chapter_no}`"
              >
                <p class="rp-missing-title">★ 未确认章节缺少必备附件：{{ att.name }}<small v-if="att.missing_reason">（{{ att.missing_reason }}）</small></p>
                <div class="rp-form-row">
                  <input
                    v-model="formOf(chapter).attachName[att.attachment_no]"
                    :data-testid="`rp-attach-name-${chapter.chapter_no}-${att.attachment_no}`"
                    :placeholder="`补交文件名（默认 ${att.name}）`"
                  />
                  <textarea
                    v-model="formOf(chapter).attachContent[att.attachment_no]"
                    rows="2"
                    :data-testid="`rp-attach-content-${chapter.chapter_no}-${att.attachment_no}`"
                    placeholder="录入/粘贴补交文件内容或关键摘录，提交时计算 sha256 留痕"
                  ></textarea>
                </div>
              </div>

              <div v-for="att in presentAttachments(chapter)" :key="att.attachment_no" class="rp-att-present">
                📎 {{ att.name }} <small>{{ att.kind }} · 附件已具备</small>
              </div>
            </template>
          </div>

          <div class="rp-submit-bar">
            <button class="btn primary" type="submit" data-testid="rp-submit-supplement" :disabled="submitting">
              {{ submitting ? '核验提交中…' : '核验下载联并提交补审' }}
            </button>
            <span class="rp-key-hint" data-testid="rp-idem-key">本次提交请求号：{{ supplement.idempotency_key }}（回包丢失重试沿用，只受理一次）</span>
          </div>

          <div v-if="submitError" class="rp-alert error" data-testid="rp-submit-error">
            <strong>补审核验未通过{{ submitErrorCode ? `（${submitErrorCode}）` : '' }}：</strong>{{ submitError }}
            <ul v-if="submitBlockers.length" class="rp-blocker-list" data-testid="rp-blockers">
              <li v-for="(blocker, index) in submitBlockers" :key="index" :data-testid="`rp-blocker-${blocker.chapter_no}-${blocker.code}`">
                <code>{{ blocker.chapter_no }}</code> · {{ blocker.code }}：{{ blocker.message }}
              </li>
            </ul>
          </div>

          <div v-if="submitResult" class="rp-alert success" data-testid="rp-slip-result">
            <strong>{{ submitResult.replayed ? '重复提交未重复受理，返回原补审联' : '补审已受理' }}</strong>
            <p>{{ submitResult.message }}</p>
            <p>
              补审联编号：<code data-testid="rp-slip-no">{{ submitResult.slip.slip_no }}</code>
              ｜ 沿原结论章节：{{ submitResult.slip.carried_chapter_nos.join('、') || '无' }}
              ｜ 本次补审章节：{{ submitResult.slip.accepted_chapter_nos.join('、') || '无' }}
            </p>
          </div>
        </form>
      </section>

      <!-- 补审联台账 -->
      <section class="rp-card" data-testid="rp-slips-card">
        <h3>补审联台账与历史文件复查</h3>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>补审联编号</th><th>原下载编号</th><th>锚定版本</th><th>编制人</th><th>受理时间</th><th>携带/补审章节</th><th>操作</th></tr>
            </thead>
            <tbody>
              <tr v-for="slip in detail.slips" :key="slip.slip_no" :data-testid="`rp-slip-row-${slip.slip_no}`">
                <td><strong class="rp-mono">{{ slip.slip_no }}</strong></td>
                <td><button class="link rp-mono" type="button" @click="selectDownload(slip.download_no)">{{ slip.download_no }}</button></td>
                <td><span class="rp-badge info">{{ slip.scope_version }}</span>
                  <span v-if="slip.scope_adjusted_at_submit" class="rp-badge warn">提交时当前 {{ slip.current_scope_version_at_submit }}</span>
                </td>
                <td>{{ slip.submitted_by }}</td>
                <td><small>{{ slip.submitted_at }}</small></td>
                <td><small>携带 {{ slip.carried_chapter_nos.join('、') || '—' }}<br />补审 {{ slip.accepted_chapter_nos.join('、') || '—' }}</small></td>
                <td class="row-actions">
                  <button class="link" type="button" :data-testid="`rp-recheck-archive-${slip.slip_no}`" @click="recheckArchive(slip)">复查当时文件</button>
                  <button class="link" type="button" :data-testid="`rp-view-slip-${slip.slip_no}`" @click="slipModal.slip = slip">补审联详情</button>
                </td>
              </tr>
              <tr v-if="!detail.slips.length">
                <td colspan="7" class="empty-state">尚无已受理补审联；通过上方补审表单核验提交后生成</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- 范围修订弹窗 -->
    <div v-if="scopeModal.open" class="modal-backdrop" data-testid="rp-scope-modal" @click.self="scopeModal.open = false">
      <form class="modal rp-modal-wide" @submit.prevent="submitScope">
        <h3>技术负责人提交新修复覆盖范围</h3>
        <label class="create-field">
          <span>覆盖范围说明 *</span>
          <textarea v-model="scopeForm.coverage" rows="3" data-testid="rp-scope-coverage" required></textarea>
        </label>
        <label class="create-field">
          <span>边界描述</span>
          <textarea v-model="scopeForm.boundary_text" rows="2" data-testid="rp-scope-boundary"></textarea>
        </label>
        <div class="rp-form-row">
          <label class="create-field rp-field">
            <span>总面积(hm²)</span>
            <input v-model="scopeForm.total_area_hm2" data-testid="rp-scope-area" placeholder="如 1.30" />
          </label>
          <label class="create-field rp-field">
            <span>提交人</span>
            <input v-model="scopeForm.submitted_by" data-testid="rp-scope-by" />
          </label>
        </div>
        <label class="create-field">
          <span>修订说明</span>
          <input v-model="scopeForm.change_note" data-testid="rp-scope-note" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="scopeModal.open = false">取消</button>
          <button class="btn primary" type="submit" data-testid="rp-scope-submit">提交新范围版本</button>
        </div>
      </form>
    </div>

    <!-- 章节详情弹窗 -->
    <div v-if="chapterModal.chapter" class="modal-backdrop" data-testid="rp-chapter-modal" @click.self="chapterModal.chapter = null">
      <div class="modal rp-modal-wide">
        <h3>{{ chapterModal.chapter.chapter_no }} · {{ chapterModal.chapter.title }}</h3>
        <p><strong>退改意见：</strong>{{ chapterModal.chapter.opinion }}</p>
        <p><strong>补审要求：</strong>{{ chapterModal.chapter.requirement }}</p>
        <div class="rp-modal-section">
          <h4>确认结论</h4>
          <p v-if="chapterModal.chapter.confirmation.state === 'confirmed'" class="rp-carried">
            {{ chapterModal.chapter.confirmation.conclusion }}
            （{{ chapterModal.chapter.confirmation.confirmed_by }}，{{ chapterModal.chapter.confirmation.confirmed_at }}
            <template v-if="chapterModal.chapter.confirmation.confirmed_before_scope_revision">；范围修订前确认</template>）
          </p>
          <p v-else class="rp-muted">尚未单独确认。</p>
          <ul v-if="chapterModal.chapter.confirmation_history?.length" class="rp-history">
            <li v-for="(item, index) in chapterModal.chapter.confirmation_history" :key="index">
              {{ item.at }} · {{ item.by }} · {{ item.conclusion }}（当时范围 {{ item.scope_version_at_time }}）
            </li>
          </ul>
        </div>
        <div class="rp-modal-section">
          <h4>附件</h4>
          <ul>
            <li v-for="att in chapterModal.chapter.attachments" :key="att.attachment_no" :class="{ 'rp-text-danger': att.required && !att.present }">
              {{ att.present ? '📎' : '★缺失' }} {{ att.name }}（{{ att.kind }}，{{ att.required ? '必备' : '可选' }}）
              <span v-if="!att.present && att.missing_reason">——{{ att.missing_reason }}</span>
            </li>
          </ul>
        </div>
        <div class="rp-modal-section">
          <h4>证据摘录</h4>
          <article v-for="ev in chapterModal.chapter.evidence_excerpts" :key="ev.evidence_no" class="rp-evidence-card">
            <blockquote>{{ ev.quote }}</blockquote>
            <small>{{ ev.source_module }} · {{ ev.source_ref }}</small>
          </article>
        </div>
        <div class="page-actions">
          <button
            v-if="chapterModal.chapter.confirmation.state !== 'confirmed'"
            class="btn primary"
            type="button"
            data-testid="rp-chapter-confirm"
            @click="confirmChapter(chapterModal.chapter.chapter_no)"
          >单独确认符合</button>
          <button class="btn" type="button" data-testid="rp-chapter-modal-close" @click="chapterModal.chapter = null">关闭</button>
        </div>
      </div>
    </div>

    <!-- 文件内容弹窗 -->
    <div v-if="fileModal.file" class="modal-backdrop" data-testid="rp-file-modal" @click.self="fileModal.file = null">
      <div class="modal rp-modal-wide">
        <h3>{{ fileModal.file.file_no }} · {{ fileModal.file.name }}</h3>
        <p class="rp-hash">sha256：<code>{{ fileModal.file.sha256 }}</code></p>
        <pre class="rp-file-content" data-testid="rp-file-content">{{ fileModal.file.content }}</pre>
        <div class="page-actions">
          <a class="btn primary" :href="rpApi.fileDownloadUrl(selectedDownloadNo, fileModal.file.file_no)" data-testid="rp-file-download">下载该文件</a>
          <button class="btn" type="button" @click="fileModal.file = null">关闭</button>
        </div>
      </div>
    </div>

    <!-- 补审联详情弹窗 -->
    <div v-if="slipModal.slip" class="modal-backdrop" data-testid="rp-slip-modal" @click.self="slipModal.slip = null">
      <div class="modal rp-modal-wide">
        <h3>补审联 {{ slipModal.slip.slip_no }}</h3>
        <dl class="rp-meta">
          <div><dt>原下载编号</dt><dd>{{ slipModal.slip.download_no }}</dd></div>
          <div><dt>同次处理号</dt><dd>{{ slipModal.slip.processing_id }}</dd></div>
          <div><dt>版本套</dt><dd>{{ slipModal.slip.version_set_id }}</dd></div>
          <div><dt>受理时间</dt><dd>{{ slipModal.slip.submitted_at }}</dd></div>
          <div><dt>编制人</dt><dd>{{ slipModal.slip.submitted_by }}</dd></div>
          <div><dt>状态</dt><dd><span class="rp-badge ok">{{ slipModal.slip.status }}</span></dd></div>
        </dl>
        <h4>章节结论</h4>
        <ul class="rp-outcome-list">
          <li v-for="outcome in slipModal.slip.chapter_outcomes" :key="outcome.chapter_no">
            <code>{{ outcome.chapter_no }}</code>
            <span class="rp-badge" :class="outcome.outcome === 'carried_original_conclusion' ? 'ok' : 'info'">
              {{ outcome.outcome === 'carried_original_conclusion' ? '沿原结论' : '本次补审' }}
            </span>
            {{ outcome.title }} — {{ outcome.conclusion || outcome.response }}
          </li>
        </ul>
        <div class="page-actions">
          <button class="btn primary" type="button" data-testid="rp-slip-recheck" @click="recheckArchive(slipModal.slip); slipModal.slip = null">复查当时材料文件</button>
          <button class="btn" type="button" @click="slipModal.slip = null">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  rpApi,
  type ApplicationDetail,
  type ReviewChapter,
  type ReviewPackage,
  type SupplementSlip,
  type Verification,
  type PackageFile,
} from '@/api/review-package'

const route = useRoute()

type Blocker = { chapter_no: string; code: string; message: string }

function queryString(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

function newRequestKey(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

function errorMessageOf(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败'
}

const apps = ref<ApplicationDetail[]>([])
const currentKey = ref('')
const detail = ref<ApplicationDetail | null>(null)
const errorMessage = ref('')
const creating = ref(false)
const loading = ref(false)

const selectedDownloadNo = ref('')
const pkg = ref<ReviewPackage | null>(null)
const verify = ref<Verification | null>(null)
const verifying = ref(false)
const fetching = ref(false)
const fetchError = ref('')
const tab = ref<'chapters' | 'evidence' | 'scope' | 'files'>('chapters')

const submitting = ref(false)
const submitError = ref('')
const submitErrorCode = ref('')
const submitBlockers = ref<Blocker[]>([])
const submitResult = ref<{ replayed: boolean; message: string; slip: SupplementSlip } | null>(null)

const supplement = reactive({
  download_no: '',
  submitted_by: '周海涛',
  scope_version: '',
  idempotency_key: newRequestKey('UI-SUB'),
})

type ChapterForm = { decision: string; response: string; attachName: Record<string, string>; attachContent: Record<string, string> }
const forms = reactive<Record<string, ChapterForm>>({})

const scopeModal = reactive({ open: false })
const scopeForm = reactive({ coverage: '', boundary_text: '', total_area_hm2: '', submitted_by: '秦立峰', change_note: '' })

const chapterModal = reactive<{ chapter: ReviewChapter | null }>({ chapter: null })
const fileModal = reactive<{ file: PackageFile | null }>({ file: null })
const slipModal = reactive<{ slip: SupplementSlip | null }>({ slip: null })

const totalDownloads = computed(() => apps.value.reduce((sum, item) => sum + item.downloads.length, 0))
const totalSlips = computed(() => apps.value.reduce((sum, item) => sum + item.slips.length, 0))
const latestScopeVersion = computed<string>(() => {
  const versions = detail.value?.scope_versions ?? []
  return versions.length ? versions.reduce((a, b) => (b.seq >= a.seq ? b : a)).version : ''
})
const supplementChapters = computed<ReviewChapter[]>(() => pkg.value?.chapters ?? detail.value?.chapters ?? [])

function formOf(chapter: ReviewChapter): ChapterForm {
  if (!forms[chapter.chapter_no]) {
    forms[chapter.chapter_no] = {
      decision: 'remediated',
      response: '',
      attachName: {},
      attachContent: {},
    }
  }
  return forms[chapter.chapter_no]
}

function isCarriedChapter(chapter: ReviewChapter): boolean {
  return chapter.confirmation?.state === 'confirmed' && Boolean(chapter.confirmation.confirmed_before_scope_revision)
}

function missingAttachments(chapter: ReviewChapter) {
  return chapter.attachments.filter((att) => att.required && !att.present)
}

function presentAttachments(chapter: ReviewChapter) {
  return chapter.attachments.filter((att) => att.present)
}

function hasMissingAttachment(chapter: ReviewChapter): boolean {
  return missingAttachments(chapter).length > 0
}

function chapterBadgeClass(chapter: ReviewChapter): string {
  if (isCarriedChapter(chapter)) return 'ok'
  if (chapter.confirmation?.state === 'confirmed') return 'ok'
  if (hasMissingAttachment(chapter)) return 'danger'
  return 'warn'
}

function chapterBadgeText(chapter: ReviewChapter): string {
  if (isCarriedChapter(chapter)) return '修订前已确认·沿原结论'
  if (chapter.confirmation?.state === 'confirmed') return '已确认'
  if (hasMissingAttachment(chapter)) return '未确认·缺必备附件'
  return '未确认·待补审'
}

async function loadApps(): Promise<void> {
  const result = await rpApi.listApplications()
  apps.value = result.items
}

async function loadDetail(key: string): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    detail.value = await rpApi.applicationDetail(key)
    if (!supplement.submitted_by && detail.value.application.preparer) {
      supplement.submitted_by = detail.value.application.preparer
    }
  } catch (error) {
    errorMessage.value = errorMessageOf(error)
  } finally {
    loading.value = false
  }
}

async function reloadAll(): Promise<void> {
  await loadApps()
  if (currentKey.value) await loadDetail(currentKey.value)
}

async function selectApp(): Promise<void> {
  pkg.value = null
  verify.value = null
  submitResult.value = null
  submitError.value = ''
  selectedDownloadNo.value = ''
  await loadDetail(currentKey.value)
  const latest = detail.value?.downloads[0]
  if (latest) await selectDownload(latest.download_no)
}

function onSelectSubmit(): void {
  void createDownload()
}

async function createDownload(): Promise<void> {
  if (!currentKey.value || creating.value) return
  creating.value = true
  errorMessage.value = ''
  try {
    const requestKey = newRequestKey('UI-DL')
    const result = await rpApi.createDownload(
      {
        application_key: currentKey.value,
        review_id: detail.value?.application.tech_review_id ?? null,
        plan_id: detail.value?.application.remedy_plan_id ?? null,
        request_id: requestKey,
        actor: supplement.submitted_by || '编制人',
      },
      requestKey,
    )
    await loadDetail(currentKey.value)
    await selectDownload(result.download_no)
  } catch (error) {
    errorMessage.value = errorMessageOf(error)
  } finally {
    creating.value = false
  }
}

async function selectDownload(downloadNo: string): Promise<void> {
  selectedDownloadNo.value = downloadNo
  supplement.download_no = downloadNo
  supplement.idempotency_key = newRequestKey('UI-SUB')
  submitResult.value = null
  submitError.value = ''
  submitBlockers.value = []
  verify.value = null
  await fetchPackage(downloadNo)
}

async function selectAndVerify(downloadNo: string): Promise<void> {
  if (selectedDownloadNo.value !== downloadNo) {
    await selectDownload(downloadNo)
  }
  await verifyPackage(downloadNo)
}

async function fetchPackage(downloadNo: string): Promise<void> {
  fetching.value = true
  fetchError.value = ''
  try {
    const result = await rpApi.package(downloadNo)
    pkg.value = result.package
    supplement.scope_version = result.package.version_set.scope_version
    supplement.download_no = downloadNo
    for (const chapter of result.package.chapters) formOf(chapter)
    await verifyPackage(downloadNo)
  } catch (error) {
    pkg.value = null
    fetchError.value = errorMessageOf(error)
  } finally {
    fetching.value = false
  }
}

async function verifyPackage(downloadNo: string): Promise<void> {
  verifying.value = true
  try {
    const result = await rpApi.verify(downloadNo)
    verify.value = result.verification
  } catch {
    verify.value = null
  } finally {
    verifying.value = false
  }
}

async function armFaultAndRetry(downloadNo: string): Promise<void> {
  selectedDownloadNo.value = downloadNo
  supplement.download_no = downloadNo
  pkg.value = null
  verify.value = null
  fetchError.value = ''
  try {
    await rpApi.armFault(downloadNo, 1)
  } catch (error) {
    fetchError.value = errorMessageOf(error)
    return
  }
  await fetchPackage(downloadNo)
}

function openChapter(chapter: ReviewChapter): void {
  chapterModal.chapter = chapter
}

async function confirmChapter(chapterNo: string): Promise<void> {
  try {
    const result = await rpApi.confirmChapter(chapterNo, {
      confirmed_by: '评审专家',
      conclusion: '符合：该章节退改意见已核对并达到补审要求，可按确认结论办理。',
    })
    chapterModal.chapter = result.chapter
    if (currentKey.value) await loadDetail(currentKey.value)
    if (pkg.value) {
      const refreshed = pkg.value.chapters.find((c) => c.chapter_no === chapterNo)
      if (refreshed) Object.assign(refreshed, result.chapter)
    }
  } catch (error) {
    window.alert(errorMessageOf(error))
  }
}

function openFile(file: PackageFile): void {
  fileModal.file = file
}

function exportPackageJson(): void {
  if (!pkg.value) return
  const blob = new Blob([JSON.stringify(pkg.value, null, 2)], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${selectedDownloadNo.value || 'review-package'}.json`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

function openScopeModal(): void {
  scopeForm.coverage = ''
  scopeForm.boundary_text = ''
  scopeForm.total_area_hm2 = ''
  scopeForm.submitted_by = detail.value?.application.tech_owner || '秦立峰'
  scopeForm.change_note = ''
  scopeModal.open = true
}

async function submitScope(): Promise<void> {
  if (!detail.value) return
  try {
    await rpApi.submitScopeRevision(detail.value.application.remedy_plan_id, {
      coverage: scopeForm.coverage,
      boundary_text: scopeForm.boundary_text,
      total_area_hm2: scopeForm.total_area_hm2 || null,
      submitted_by: scopeForm.submitted_by,
      change_note: scopeForm.change_note,
    })
    scopeModal.open = false
    await loadDetail(currentKey.value)
    if (selectedDownloadNo.value) await fetchPackage(selectedDownloadNo.value)
  } catch (error) {
    window.alert(errorMessageOf(error))
  }
}

async function createVersionPackage(version: string): Promise<void> {
  if (!detail.value) return
  try {
    const requestKey = newRequestKey('UI-DL-V')
    const result = await rpApi.createDownload(
      {
        application_key: currentKey.value,
        review_id: detail.value.application.tech_review_id ?? null,
        plan_id: detail.value.application.remedy_plan_id,
        scope_version: version,
        request_id: requestKey,
        actor: supplement.submitted_by || '编制人',
      },
      requestKey,
    )
    await loadDetail(currentKey.value)
    tab.value = 'chapters'
    await selectDownload(result.download_no)
  } catch (error) {
    errorMessage.value = errorMessageOf(error)
  }
}

function buildSupplementPayload(): Record<string, unknown> {
  const chapterResults = supplementChapters.value.map((chapter) => {
    const form = formOf(chapter)
    if (isCarriedChapter(chapter)) {
      return {
        chapter_no: chapter.chapter_no,
        decision: 'carry_confirmed',
        response: chapter.confirmation.conclusion || '',
      }
    }
    const supplementAttachments = missingAttachments(chapter).map((att) => ({
      attachment_no: att.attachment_no,
      name: form.attachName[att.attachment_no] || att.name,
      kind: att.kind || '补充附件',
      content: form.attachContent[att.attachment_no] || '',
    }))
    return {
      chapter_no: chapter.chapter_no,
      decision: form.decision,
      response: form.response,
      supplement_attachments: supplementAttachments,
    }
  })
  return {
    download_no: supplement.download_no.trim(),
    submitted_by: supplement.submitted_by.trim(),
    idempotency_key: supplement.idempotency_key,
    scope_version: supplement.scope_version || undefined,
    chapter_results: chapterResults,
  }
}

async function submitSupplement(): Promise<void> {
  submitting.value = true
  submitError.value = ''
  submitErrorCode.value = ''
  submitBlockers.value = []
  submitResult.value = null
  try {
    const planId = detail.value?.application.remedy_plan_id ?? null
    const result = await rpApi.submitSupplement(planId, buildSupplementPayload())
    submitResult.value = { replayed: result.replayed, message: result.message, slip: result.slip }
    await loadDetail(currentKey.value)
  } catch (error) {
    const rpError = error as Error & { code?: string; report?: { blockers?: Array<{ chapter_no: string; code: string; message: string }> } }
    submitError.value = errorMessageOf(error)
    submitErrorCode.value = rpError.code || ''
    submitBlockers.value = rpError.report?.blockers || []
  } finally {
    submitting.value = false
  }
}

async function recheckArchive(slip: SupplementSlip): Promise<void> {
  try {
    const result = await rpApi.archive(slip.download_no)
    selectedDownloadNo.value = slip.download_no
    pkg.value = result.archive.package
    supplement.download_no = slip.download_no
    supplement.scope_version = result.archive.package.version_set.scope_version
    tab.value = 'files'
    await verifyPackage(slip.download_no)
    const f02 = result.archive.package.files.find((file) => file.file_no === 'F02')
    if (f02) fileModal.file = f02
    if (currentKey.value) await loadDetail(currentKey.value)
  } catch (error) {
    window.alert(errorMessageOf(error))
  }
}

async function resetScenario(): Promise<void> {
  if (!window.confirm('重置复审材料包演示场景？将清空本机全部下载联与补审联并恢复 V1 种子。')) return
  await rpApi.reset()
  apps.value = []
  detail.value = null
  currentKey.value = ''
  pkg.value = null
  selectedDownloadNo.value = ''
  submitResult.value = null
  await initFromQuery()
}

async function initFromQuery(): Promise<void> {
  await loadApps()
  const queryKey = queryString(route.query.application_key)
  const queryReview = queryString(route.query.review_id)
  const queryPlan = queryString(route.query.plan_id)
  const queryDownload = queryString(route.query.download_no)

  let key = queryKey || ''
  if (!key) {
    const match = apps.value.find((item) =>
      (queryReview && String(item.application.tech_review_id) === queryReview)
      || (queryPlan && String(item.application.remedy_plan_id) === queryPlan))
    key = match?.application.application_key || ''
  }
  if (!key && apps.value.length) key = apps.value[0].application.application_key
  if (!key) return

  currentKey.value = key
  await loadDetail(key)
  if (queryDownload && detail.value?.downloads.some((row) => row.download_no === queryDownload)) {
    await selectDownload(queryDownload)
  } else if (detail.value?.downloads.length) {
    await selectDownload(detail.value.downloads[0].download_no)
  }
}

onMounted(initFromQuery)
</script>

<style scoped>
.rp-page { display: block; }
.rp-select-bar { align-items: flex-end; }
.rp-app-select { min-width: min(520px, 100%); flex: 1; }
.rp-app-select select { width: 100%; font: inherit; padding: 8px; border: 1px solid #9eafa4; border-radius: 6px; background: #fff; }
.rp-inline-error { margin-left: 8px; font-size: 13px; }

.rp-grid { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1.2fr); gap: 14px; align-items: start; }
@media (max-width: 1100px) { .rp-grid { grid-template-columns: 1fr; } }
.rp-card { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 14px; }
.rp-card h3 { margin: 0 0 12px; font-size: 17px; }
.rp-meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 6px 18px; margin: 0 0 12px; }
.rp-meta dt { font-size: 12px; color: var(--muted); }
.rp-meta dd { margin: 0 0 4px; font-size: 13px; }
.rp-mono { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: 12.5px; }
.rp-small { font-size: 11.5px; }

.rp-scope-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 12px; }
.rp-scope-item { border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; background: #fafbf8; }
.rp-scope-item.current { border-color: #708c70; background: #f1f6ec; box-shadow: inset 3px 0 0 #175849; }
.rp-scope-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; }
.rp-scope-item p { margin: 4px 0; font-size: 13px; line-height: 1.6; }
.rp-scope-item small { color: var(--muted); }

.rp-badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; line-height: 1.7; border: 1px solid transparent; white-space: nowrap; }
.rp-badge.ok { background: #e7f3e4; color: #1d5c2e; border-color: #bfe0b6; }
.rp-badge.warn { background: #fdf3e0; color: #8a5a00; border-color: #f0d9a8; }
.rp-badge.danger { background: #fdeceb; color: #b42318; border-color: #f3c2bd; }
.rp-badge.info { background: #e8f0fb; color: #1f4e96; border-color: #c4d8f4; }
.rp-badge.muted { background: #eef1ee; color: #50665e; border-color: #d5ddd7; }
.rp-text-ok { color: #1d5c2e; }
.rp-text-warn { color: #8a5a00; }
.rp-text-danger { color: #b42318; }
.rp-link-danger { color: #b42318 !important; }
.rp-row-selected { background: #f1f6ec; }
.rp-row-actions { flex-wrap: wrap; }
.rp-page :deep(.link) { min-height: auto; padding: 2px 0; font-size: 13px; }

.rp-panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.rp-head-badges { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rp-hash { font-size: 12px; color: var(--muted); margin: 10px 0; word-break: break-all; }
.rp-hash code, .rp-meta code { font-size: 11.5px; }
.rp-alert { border-radius: 10px; padding: 12px 14px; margin: 10px 0; font-size: 13px; line-height: 1.7; }
.rp-alert.warn { background: #fdf6e7; border: 1px solid #ecd9ae; color: #6b4708; }
.rp-alert.error { background: #fdeceb; border: 1px solid #f0c4c0; color: #8a1c12; }
.rp-alert.success { background: #eaf6e6; border: 1px solid #bfe0b6; color: #1d5c2e; }
.rp-alert .btn { margin-top: 8px; }
.rp-adjust-actions { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-top: 8px; }
.rp-checks { display: flex; flex-wrap: wrap; gap: 6px 14px; margin: 8px 0 12px; }
.rp-check { font-size: 12.5px; }
.rp-check.ok { color: #1d5c2e; }
.rp-check.danger { color: #b42318; }
.rp-check small { color: var(--muted); }

.rp-tabs { display: flex; gap: 6px; border-bottom: 1px solid var(--border); margin-bottom: 12px; flex-wrap: wrap; }
.rp-tabs button { border: 1px solid var(--border); border-bottom: none; background: #f4f7f2; border-radius: 8px 8px 0 0; padding: 8px 14px; cursor: pointer; font-size: 13px; }
.rp-tabs button.active { background: #fff; font-weight: 700; color: #175849; box-shadow: 0 -2px 0 #175849 inset; }

.rp-chapter-list { display: flex; flex-direction: column; gap: 10px; }
.rp-chapter-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; background: #fcfdfb; }
.rp-chapter-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rp-chapter-title { font-size: 14.5px; font-weight: 700; color: #175849; text-align: left; }
.rp-opinion { margin: 6px 0; font-size: 13px; line-height: 1.7; color: #27403a; }
.rp-chapter-foot { display: flex; gap: 14px; align-items: center; flex-wrap: wrap; font-size: 12.5px; color: var(--muted); }

.rp-evidence-list { display: flex; flex-direction: column; gap: 10px; }
.rp-evidence-card { border-left: 3px solid #708c70; background: #f6f9f3; border-radius: 0 8px 8px 0; padding: 10px 14px; }
.rp-evidence-head { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.rp-evidence-card blockquote { margin: 6px 0; font-size: 13px; line-height: 1.7; }
.rp-evidence-card small { color: var(--muted); }

.rp-scope-detail h4 { margin: 4px 0 8px; }
.rp-scope-detail p { font-size: 13px; line-height: 1.7; }

.rp-files-list { display: flex; flex-direction: column; gap: 8px; }
.rp-file-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px; flex-wrap: wrap; }
.rp-file-row small { display: block; color: var(--muted); margin-top: 2px; }

.rp-supplement-form { display: flex; flex-direction: column; gap: 12px; }
.rp-form-row { display: flex; gap: 12px; flex-wrap: wrap; align-items: flex-start; }
.rp-form-top { align-items: flex-end; }
.rp-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); flex: 1; min-width: 200px; }
.rp-field input, .rp-field select, .rp-field textarea,
.rp-attach-missing input, .rp-attach-missing textarea {
  font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; background: #fff; color: #192e27; width: 100%; box-sizing: border-box;
}
.rp-field-readonly input { background: #f1f4ef; color: #175849; font-weight: 600; }
.rp-grow { flex: 2; }
.rp-decision-field { flex: 0 0 180px; }
.rp-chapter-form { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; background: #fcfdfb; display: flex; flex-direction: column; gap: 8px; }
.rp-carried { background: #eaf6e6; border: 1px solid #bfe0b6; border-radius: 8px; padding: 8px 12px; font-size: 13px; line-height: 1.7; color: #1d5c2e; margin: 0; }
.rp-attach-missing { border: 1px dashed #e0a39c; background: #fdf3f2; border-radius: 8px; padding: 10px 12px; }
.rp-missing-title { margin: 0 0 8px; font-size: 13px; color: #b42318; font-weight: 600; }
.rp-missing-title small { font-weight: 400; }
.rp-attach-missing .rp-form-row input { margin-bottom: 6px; }
.rp-att-present { font-size: 12.5px; color: #1d5c2e; }
.rp-att-present small { color: var(--muted); }
.rp-submit-bar { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.rp-key-hint { font-size: 12px; color: var(--muted); word-break: break-all; }
.rp-blocker-list { margin: 8px 0 0; padding-left: 18px; }
.rp-blocker-list li { font-size: 13px; line-height: 1.8; }

.rp-modal-wide { width: min(860px, 100%); }
.rp-modal-section { margin: 12px 0; }
.rp-modal-section h4 { margin: 0 0 6px; }
.rp-history { padding-left: 18px; font-size: 12.5px; line-height: 1.9; color: var(--muted); }
.rp-file-content { background: #1e293b; color: #e2e8f0; border-radius: 8px; padding: 14px; font-size: 12px; line-height: 1.6; max-height: 52vh; overflow: auto; white-space: pre-wrap; word-break: break-word; }
.rp-outcome-list { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 8px; }
.rp-outcome-list li { font-size: 13px; line-height: 1.7; border-bottom: 1px solid #eef1ee; padding-bottom: 6px; }
.rp-muted { color: var(--muted); font-size: 13px; }
</style>
