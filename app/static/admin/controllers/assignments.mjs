function showAlert(id, msg, type='danger') {
  if (id === 'alertBox') {
    showToast(msg, type);
    return;
  }
  const el = document.getElementById(id);
  el.className = `alert alert-${type}`;
  el.textContent = msg;
}
let assignments = [];

function isPrivilegedAdmin() {
  return sessionStorage.getItem('isPrivilegedAdmin') === '1';
}

function syncPrivilegedControls() {
  const privileged = isPrivilegedAdmin();
  ['btnSeedPresets', 'btnSendReminders'].forEach((id) => {
    document.getElementById(id)?.classList.toggle('d-none', !privileged);
  });
}

async function loadAssignments() {
  await window._adminReady;
  syncPrivilegedControls();
  const res = await fetch('/api/admin/assignments', { headers: authHeaders() });
  if (res.status === 401) { redirectAdminToLogin(); return; }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    showAlert('alertBox', data.detail || '載入作業列表失敗，請稍後再試。');
    assignments = [];
    renderAssignments();
    return;
  }
  assignments = await res.json();
  if (!Array.isArray(assignments)) {
    showAlert('alertBox', '作業列表格式錯誤，請重新整理後再試。');
    assignments = [];
  }
  renderAssignments();
}

function renderAssignments() {
  const container = document.getElementById('assignmentContainer');
  if (!assignments.length) {
    container.innerHTML = `
      <div class="admin-empty-state text-center py-5 text-muted">
        <i class="bi bi-journal-plus fs-1 opacity-25 d-block mb-3"></i>
        <strong class="d-block mb-1">目前還沒有作業</strong>
        請按「新增作業」建立第一份練習。
      </div>`;
    return;
  }
  const now = new Date();
  container.innerHTML = assignments.map(a => {
    const modBadges = [
      `<span class="badge bg-success fs-xs"><i class="bi bi-pencil-square me-1"></i>寫作</span>`,
      `<span class="badge bg-primary fs-xs"><i class="bi bi-mic me-1"></i>跟讀</span>`,
      `<span class="badge bg-purple fs-xs"><i class="bi bi-people me-1"></i>角色扮演</span>`,
      `<span class="badge bg-info fs-xs"><i class="bi bi-journal-text me-1"></i>心得</span>`,
    ].filter(Boolean).join(' ');
    const overdue = a.is_active && a.due_date && now > new Date(a.due_date);
    const stCls = !a.is_active ? 'bg-secondary' : overdue ? 'bg-danger' : 'bg-success';
    const stTxt = !a.is_active ? '已關閉' : overdue ? '已截止' : '開放中';
    return `
    <div class="assignment-card">
      <div class="card-header flex-wrap">
        <span class="badge ${stCls} me-1">
          <i class="bi bi-circle-fill me-1 fs-xxs"></i>${stTxt}
        </span>
        <strong class="flex-grow-1">${escHtml(a.title)}</strong>
        <div class="d-flex align-items-center gap-1 me-2">${modBadges}</div>
        ${a.due_date ? `<span class="text-muted small"><i class="bi bi-calendar me-1"></i>${new Date(a.due_date).toLocaleDateString('zh-TW')}</span>` : ''}
        <div class="d-flex gap-2 ms-auto flex-wrap assignment-actions">
          <a href="/admin/assignments/${a.id}/results" class="btn btn-sm btn-primary">
            <i class="bi bi-clipboard-check me-1"></i>查看與批改
          </a>
          <a href="/admin/assignments/${a.id}/edit" class="btn btn-sm btn-outline-primary">
            <i class="bi bi-pencil me-1"></i>編輯
          </a>
          <button class="btn btn-sm ${a.is_active ? 'btn-outline-warning' : 'btn-success'}" data-action="toggleActive" data-args='[${a.id}]'>
            <i class="bi bi-${a.is_active ? 'pause' : 'play'}-fill me-1"></i>${a.is_active ? '停用' : '啟用'}
          </button>
          <button class="btn btn-sm btn-outline-danger" data-action="openDeleteAssignmentH" data-id="${a.id}" data-title="${escAttr(a.title)}">
            <i class="bi bi-trash me-1"></i>刪除
          </button>
        </div>
      </div>
      <div class="card-body">
        ${a.description ? `<p class="text-muted small mb-3">${escHtml(a.description)}</p>` : ''}
        ${a.course_nums && a.course_nums.length ? `
          <div class="mb-2">
            <span class="text-muted small fw-semibold me-2"><i class="bi bi-mortarboard me-1"></i>指定班級：</span>
            ${a.course_nums.map(c=>`<span class="badge bg-info text-white me-1">${escHtml(c)}</span>`).join('')}
          </div>` : ''}
        ${a.questions ? `
          <div class="mb-3">
            <div class="text-muted small fw-semibold mb-1">
              <i class="bi bi-question-circle me-1"></i>寫作／跟讀／角色扮演共用題目
              <span class="badge ${a.question_set_key ? 'bg-primary' : 'bg-secondary'} ms-1">${a.question_set_key ? '公版題組' : '自訂題組'}</span>
            </div>
            <ol class="mb-0 ps-3">
              ${(Array.isArray(a.questions)?a.questions:[a.questions]).map(q=>`<li class="small">${escHtml(String(q))}</li>`).join('')}
            </ol>
          </div>` : ''}

      </div>
    </div>`;
  }).join('');

}

async function toggleActive(id) {
  const res = await fetch(`/api/admin/assignments/${id}/toggle`, {
    method: 'PATCH', headers: authHeaders()
  });
  if (res.ok) {
    loadAssignments();
  } else {
    const data = await res.json().catch(() => ({}));
    showAlert('alertBox', data.detail || '操作失敗，請稍後再試。');
  }
}

async function seedPresets() {
  const btn = document.getElementById('btnSeedPresets');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>建立中...';
  try {
    const res = await fetch('/api/admin/assignments/seed-presets', {
      method: 'POST', headers: authHeaders()
    });
    const data = await res.json();
    if (!res.ok) { showAlert('alertBox', data.detail || '建立失敗'); return; }
    const msgs = [];
    if (data.created.length) msgs.push(`已建立：${data.created.join('、')}`);
    if (data.updated.length) msgs.push(`已更新：${data.updated.join('、')}`);
    if (data.skipped.length) msgs.push(`已略過（無變更）：${data.skipped.join('、')}`);
    const hasChange = data.created.length || data.updated.length;
    showAlert('alertBox', msgs.join('　'), hasChange ? 'success' : 'info');
    loadAssignments();
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<i class="bi bi-stars me-1"></i>建立預設五套作業';
  }
}

async function sendDueReminders() {
  if (!confirm('將寄提醒信給「72 小時內截止、尚未繳交」的所有學生，已提醒過的也會再寄一次。確定寄送？')) return;
  const btn = document.getElementById('btnSendReminders');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>寄送中...';
  try {
    const res = await fetch('/api/admin/assignments/send-due-reminders', {
      method: 'POST', headers: authHeaders()
    });
    const data = await res.json();
    if (!res.ok) { showAlert('alertBox', data.detail || '寄送失敗，請稍後再試。'); return; }
    showAlert('alertBox', data.message, data.pending ? 'success' : 'info');
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<i class="bi bi-alarm me-1"></i>寄送截止提醒';
  }
}

let deleteAssignmentId = null;

function openDeleteAssignment(id, title) {
  deleteAssignmentId = id;
  document.getElementById('deleteAssignmentTitle').textContent = title;
  document.getElementById('deleteAssignmentPassword').value = '';
  document.getElementById('deleteAssignmentAlert').className = 'alert d-none';
  new bootstrap.Modal(document.getElementById('deleteAssignmentModal')).show();
}

async function confirmDeleteAssignment() {
  const pw = document.getElementById('deleteAssignmentPassword').value;
  if (!pw) { showAlert('deleteAssignmentAlert', '請輸入密碼'); return; }
  const res = await fetch(`/api/admin/assignments/${deleteAssignmentId}/delete`, {
    method: 'POST', headers: authHeaders(), body: JSON.stringify({ admin_password: pw })
  });
  if (res.status === 403) { showAlert('deleteAssignmentAlert', '密碼錯誤，請重新輸入'); return; }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    showAlert('deleteAssignmentAlert', data.detail || '刪除失敗，請稍後再試');
    return;
  }
  bootstrap.Modal.getInstance(document.getElementById('deleteAssignmentModal')).hide();
  showAlert('alertBox', '作業已成功刪除。', 'success');
  loadAssignments();
}

// ── 寄送多份作業成果 ──────────────────────────────────────────────────────────

let resultBatchOptions = [];
let resultBatchJobId = null;
let resultBatchRetryJobId = null;
let resultBatchPollTimer = null;
const batchEl = (id) => document.getElementById(id);

batchEl('resultBatchModal').addEventListener('hide.bs.modal', () => {
  // Stop updating the view; delivery continues on the server.
  clearTimeout(resultBatchPollTimer);
  resultBatchJobId = null;
});

function setResultBatchError(message) {
  batchEl('resultBatchError').textContent = message || '';
  batchEl('resultBatchError').classList.toggle('d-none', !message);
}

async function resultBatchRequest(path, fallback, body) {
  const res = await fetch(`/api/admin/result-batch${path}`, {
    method: body ? 'POST' : 'GET',
    headers: authHeaders(),
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  if (res.status === 401) { redirectAdminToLogin(); throw new Error(fallback); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail;
    const error = new Error(typeof detail === 'string' ? detail : detail?.message || fallback);
    error.jobId = detail?.job_id;
    throw error;
  }
  return data;
}

function showResultBatchView(progress) {
  batchEl('resultBatchSelect').classList.toggle('d-none', progress);
  batchEl('resultBatchProgress').classList.toggle('d-none', !progress);
  batchEl('btnConfirmResultBatch').classList.toggle('d-none', progress);
  if (!progress) batchEl('btnRetryResultBatch').classList.add('d-none');
  batchEl('btnCloseResultBatch').textContent = progress ? '關閉' : '取消';
}

async function openResultBatchModal() {
  clearTimeout(resultBatchPollTimer);
  resultBatchJobId = null;
  resultBatchOptions = [];
  setResultBatchError('');
  showResultBatchView(false);
  batchEl('resultBatchRetryNotice').classList.add('d-none');
  batchEl('resultBatchOptions').innerHTML = '<div class="p-3 text-muted small">載入中…</div>';
  updateResultBatchSummary();
  bootstrap.Modal.getOrCreateInstance(batchEl('resultBatchModal')).show();
  try {
    const data = await resultBatchRequest('/options', '無法載入可寄送的作業');
    if (data.active_job_id) { await followResultBatch(data.active_job_id); return; }
    resultBatchOptions = data.assignments;
    resultBatchRetryJobId = data.retry_job_id;
    batchEl('resultBatchRetryText').textContent = `上次寄送有 ${data.retryable} 位學生未完整寄達。`;
    batchEl('resultBatchRetryNotice').classList.toggle('d-none', !data.retry_job_id);
    batchEl('resultBatchOptions').innerHTML = resultBatchOptions.map((a, index) => {
      const count = a.eligible_user_ids.length;
      return `
        <label class="d-flex align-items-center gap-2 px-3 py-2 ${index ? 'border-top' : ''} ${count ? '' : 'text-muted'}">
          <input type="checkbox" class="form-check-input mt-0 flex-shrink-0" value="${a.id}"
                 data-action-change="updateResultBatchSummary" ${count ? '' : 'disabled'} />
          <span class="flex-grow-1">${escHtml(a.title)}</span>
          <span class="small text-muted text-nowrap">已批改 ${count} 人</span>
        </label>`;
    }).join('') || '<div class="p-3 text-muted small">目前沒有作業</div>';
  } catch (error) {
    batchEl('resultBatchOptions').innerHTML = '';
    setResultBatchError(error.message);
  }
}

function selectedResultBatchIds() {
  return [...batchEl('resultBatchOptions').querySelectorAll('input:checked')].map(el => Number(el.value));
}

function updateResultBatchSummary() {
  const ids = selectedResultBatchIds();
  const chosen = resultBatchOptions.filter(a => ids.includes(a.id));
  const receivers = new Set(chosen.flatMap(a => a.eligible_user_ids));
  const missing = new Set(chosen.flatMap(a => a.missing_user_ids));
  const partial = [...receivers].filter(id => missing.has(id)).length;
  batchEl('resultBatchSummary').textContent = !ids.length
    ? '請選擇要寄送的作業。'
    : `將寄給 ${receivers.size} 位學生${partial ? `，其中 ${partial} 位只會收到部分作業（其餘尚未完成或批改）` : ''}。`;
  batchEl('btnConfirmResultBatch').disabled = !receivers.size;
}

function renderResultBatchJob(job) {
  showResultBatchView(true);
  const running = ['queued', 'running'].includes(job.state);
  const { processed, total, succeeded, failed, details } = job;
  const bar = batchEl('resultBatchProgressBar');
  bar.style.width = `${total ? Math.round((processed / total) * 100) : 0}%`;
  bar.classList.toggle('progress-bar-animated', running);
  bar.classList.toggle('progress-bar-striped', running);
  bar.classList.toggle('bg-danger', job.state === 'failed');
  bar.classList.toggle('bg-success', job.state === 'completed' && !failed);
  batchEl('resultBatchProgressTitle').textContent = running
    ? '寄送中，可關閉視窗'
    : job.state === 'failed' ? '寄送中斷' : failed ? '寄送完成，部分失敗' : '全部寄送完成';
  batchEl('resultBatchProgressCount').textContent = `${processed} / ${total}`;
  batchEl('resultBatchSucceeded').textContent = succeeded;
  batchEl('resultBatchFailed').textContent = failed;
  batchEl('resultBatchMailboxes').textContent = `${details.mailboxes_succeeded} / ${details.mailboxes_total}`;
  batchEl('resultBatchFailures').innerHTML = (details.failures || []).map(item => `
    <div class="border-top py-2">
      <strong>${escHtml(item.name)}（${escHtml(item.student_id)}）</strong>
      <div>${escHtml(item.error)}</div>
      <div class="text-muted">${escHtml((item.failed_addresses || []).join('、'))}</div>
    </div>`).join('');
  batchEl('btnRetryResultBatch').classList.toggle('d-none', running || (!failed && job.state !== 'failed'));
  setResultBatchError(job.error);
}

async function followResultBatch(jobId) {
  clearTimeout(resultBatchPollTimer);
  resultBatchJobId = jobId;
  let running = true;
  try {
    const job = await resultBatchRequest(`/${encodeURIComponent(jobId)}`, '無法取得寄送進度');
    if (resultBatchJobId !== jobId) return;
    renderResultBatchJob(job);
    running = ['queued', 'running'].includes(job.state);
  } catch (error) {
    if (resultBatchJobId !== jobId) return;
    setResultBatchError(error.message);
  }
  if (running) {
    resultBatchPollTimer = setTimeout(() => followResultBatch(jobId), 2000);
  }
}

function showResultBatchRetry() {
  if (resultBatchRetryJobId) followResultBatch(resultBatchRetryJobId);
}

async function confirmResultBatch() {
  const button = batchEl('btnConfirmResultBatch');
  button.disabled = true;
  setResultBatchError('');
  try {
    const job = await resultBatchRequest('', '無法開始寄送', { assignment_ids: selectedResultBatchIds() });
    await followResultBatch(job.job_id);
  } catch (error) {
    if (error.jobId) { await followResultBatch(error.jobId); return; }
    setResultBatchError(error.message);
    button.disabled = false;
  }
}

async function retryResultBatch() {
  const jobId = resultBatchJobId;
  const button = batchEl('btnRetryResultBatch');
  button.disabled = true;
  setResultBatchError('');
  try {
    await resultBatchRequest(`/${encodeURIComponent(jobId)}/retry`, '無法重寄失敗項目', {});
    await followResultBatch(jobId);
  } catch (error) {
    setResultBatchError(error.message);
  } finally {
    button.disabled = false;
  }
}

loadAssignments();
const pageParams = new URLSearchParams(location.search);
if (pageParams.get('created')) {
  showAlert('alertBox', '作業已建立。', 'success');
  history.replaceState(null, '', location.pathname);
}

Object.assign(window, {
  showAlert,
  isPrivilegedAdmin,
  syncPrivilegedControls,
  loadAssignments,
  renderAssignments,
  toggleActive,
  seedPresets,
  sendDueReminders,
  openDeleteAssignment,
  confirmDeleteAssignment,
  openResultBatchModal,
  updateResultBatchSummary,
  showResultBatchRetry,
  confirmResultBatch,
  retryResultBatch,
});
