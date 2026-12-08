/* ==========================================================================
   CLIO FILES STUDIO — Frontend Application Logic (v1.1)
   ========================================================================== */

const state = {
  token: localStorage.getItem('clio_token') || '',
  user: null,
  productTypes: [],
  shapes: [],
  queuedMotherFile: null,
  queuedExtraFiles: [],
  currentFamilyId: null,
  currentBaseRef: '',
  motherData: null,
  step2Mode: 'single',
  selectedProductType: 'lunchbag',
  batchSelectedTypes: [],
  batchShapeChoices: {},
  selectedShapeId: null,
  batchQueue: [],
  activeBatchSheetId: null,
  activeSheetVersionNum: 0,
  pendingGlossarySheet: null,
  versionsModalContext: null,
  sheet: null,
  calloutPage: 1,
  currentStep: 1,
  currentEditorTab: 1,
  currentLibTab: 'shapes',
  lastExportedRef: '',
  lastWarnings: [],
  dragging: null,
  requireAuth: false,
  hasUnsavedEdits: false,
};

function escapeHtml(val) {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function escapeJsArg(val) {
  return String(val ?? '')
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/"/g, '&quot;')
    .replace(/\r|\n/g, ' ');
}

// Interceptador resiliente para chamadas /api/:
// - Injeta Authorization automaticamente (suporte total a CLIO_REQUIRE_AUTH=1)
// - Aplica timeout de segurança via AbortController
// - Faz retry automático em cold-start do Render (502/503/504) e evita erro "Unexpected token '<'"
const _nativeFetch = window.fetch.bind(window);
window.fetch = async function resilientApiFetch(input, init = {}) {
  const url = typeof input === 'string' ? input : (input && input.url) || '';
  if (!url.startsWith('/api/')) {
    return _nativeFetch(input, init);
  }
  const method = ((init && init.method) || 'GET').toUpperCase();
  const isHeavy = url.includes('upload') || url.includes('generate') || url.includes('extract') || url.includes('propagate') || url.includes('backup');
  const timeoutMs = isHeavy ? 180000 : 35000;

  const attempt = async () => {
    const headers = new Headers(init.headers || {});
    if (state.token && !headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${state.token}`);
    }
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      return await _nativeFetch(input, { ...init, headers, signal: init.signal || ctrl.signal });
    } catch (err) {
      if (err && err.name === 'AbortError') {
        throw new Error('Tempo limite excedido ao comunicar com o servidor. Tente novamente.');
      }
      throw new Error('Falha de conexão com o servidor. Verifique sua internet ou aguarde o servidor iniciar.');
    } finally {
      clearTimeout(timer);
    }
  };

  let res = await attempt();
  if ((res.status === 502 || res.status === 503 || res.status === 504) && method === 'GET') {
    toast('Servidor acordando... reconectando em instantes.');
    await new Promise((r) => setTimeout(r, 2500));
    res = await attempt();
  }

  // Protege res.json() contra páginas HTML de erro (502/503/timeout de proxy)
  const ct = (res.headers.get('content-type') || '').toLowerCase();
  if (!ct.includes('application/json') && res.status >= 500) {
    const origJson = res.json.bind(res);
    res.json = async () => {
      try {
        return await origJson();
      } catch {
        return { detail: 'Servidor temporariamente indisponível ou reiniciando. Tente novamente em alguns segundos.' };
      }
    };
  }
  return res;
};

function apiHeaders(extra = {}) {
  const h = { ...extra };
  if (state.token) h['Authorization'] = `Bearer ${state.token}`;
  return h;
}

function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('is-show');
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.remove('is-show'), 3200);
}

function setProgress(visible, pct = 0, label = '') {
  const wrap = document.getElementById('upload-progress');
  wrap.classList.toggle('is-visible', visible);
  if (visible) {
    document.getElementById('progress-fill').style.width = `${Math.min(100, Math.max(0, pct))}%`;
    document.getElementById('progress-pct').textContent = `${Math.round(pct)}%`;
    if (label) document.getElementById('progress-label').textContent = label;
  }
}

// ============================================================================
// INIT
// ============================================================================
async function init() {
  await loadMe();
  await Promise.all([loadProductTypes(), loadShapes(), loadDriveStatus()]);
  setupDropzones();
  setupForms();
  setupCanvasDragging();
  setupUnsavedEditsGuard();
  renderProductTypes();
  renderStep2Shapes();
  checkSavedDraftRecovery();
}

function setupUnsavedEditsGuard() {
  const step3 = document.getElementById('step-3');
  if (step3) {
    step3.addEventListener('input', () => { state.hasUnsavedEdits = true; });
    step3.addEventListener('change', () => { state.hasUnsavedEdits = true; });
  }
  window.addEventListener('beforeunload', (e) => {
    if (state.currentStep === 3 && state.sheet && state.hasUnsavedEdits) {
      saveDraft();
      e.preventDefault();
      e.returnValue = '';
    }
  });
}

function checkSavedDraftRecovery() {
  try {
    const raw = localStorage.getItem('clio_draft');
    if (!raw) return;
    const draft = JSON.parse(raw);
    if (!draft || !draft.sheet || !draft.familyId) return;
    const ageMs = Date.now() - new Date(draft.savedAt || 0).getTime();
    if (ageMs > 24 * 60 * 60 * 1000) {
      localStorage.removeItem('clio_draft');
      return;
    }
    const step1 = document.getElementById('step-1');
    if (!step1 || document.getElementById('draft-recovery-banner')) return;
    const ref = (draft.sheet.header && draft.sheet.header.reference) || draft.baseRef || 'Ficha';
    const banner = document.createElement('div');
    banner.id = 'draft-recovery-banner';
    banner.style.cssText = 'margin-bottom:14px;padding:12px 14px;border-radius:12px;background:#FFF7ED;border:1px solid #FDBA74;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;font-size:0.84rem;';
    banner.innerHTML = `
      <span>💾 Encontramos um rascunho não finalizado de <strong>${escapeHtml(ref)}</strong>. Deseja continuar de onde parou?</span>
      <div style="display:flex;gap:8px;">
        <button type="button" class="btn btn--primary btn--sm" onclick="recoverSavedDraft()">Recuperar Rascunho</button>
        <button type="button" class="btn btn--ghost btn--sm" onclick="discardSavedDraft()">Descartar</button>
      </div>`;
    step1.prepend(banner);
  } catch {}
}

function recoverSavedDraft() {
  try {
    const draft = JSON.parse(localStorage.getItem('clio_draft') || 'null');
    if (!draft || !draft.sheet) return;
    state.currentFamilyId = draft.familyId;
    state.currentBaseRef = draft.baseRef || '';
    state.sheet = draft.sheet;
    state.hasUnsavedEdits = true;
    const b = document.getElementById('draft-recovery-banner');
    if (b) b.remove();
    populateEditorFromSheet();
    goStep(3);
    switchEditorTab(1);
    toast('Rascunho recuperado com sucesso!');
  } catch {
    toast('Não foi possível recuperar o rascunho.');
  }
}

function discardSavedDraft() {
  localStorage.removeItem('clio_draft');
  const b = document.getElementById('draft-recovery-banner');
  if (b) b.remove();
}

async function loadMe() {
  try {
    const res = await fetch('/api/auth/me', { headers: apiHeaders() });
    const data = await res.json();
    state.user = data.user || null;
    state.requireAuth = Boolean(data.require_auth);
  } catch {
    state.user = null;
  }
  updateAuthUI();
  if (state.requireAuth && !state.user) {
    openLoginModal();
  }
}

function updateAuthUI() {
  const nameEl = document.getElementById('header-user-name');
  const statusEl = document.getElementById('topbar-user-status');
  const logoutBtn = document.getElementById('btn-logout');
  if (state.user) {
    nameEl.textContent = `${state.user.full_name} (${state.user.role})`;
    statusEl.textContent = `Logado: ${state.user.username}`;
    logoutBtn.style.display = 'inline-flex';
  } else {
    nameEl.textContent = 'Entrar';
    statusEl.textContent = 'Modo Teste';
    logoutBtn.style.display = 'none';
  }
  refreshAdminUsersView();
}

async function loadProductTypes() {
  const res = await fetch('/api/product-types');
  const data = await res.json();
  state.productTypes = data.product_types || [];
  const optsHtml = state.productTypes
    .map((p) => `<option value="${p.id}">${p.label_pt} (${p.name})</option>`)
    .join('');
  document.getElementById('shape-type-select').innerHTML = optsHtml;
  const daSel = document.getElementById('da-product-type');
  if (daSel) daSel.innerHTML = optsHtml;
}

async function loadShapes() {
  const res = await fetch('/api/shapes');
  const data = await res.json();
  state.shapes = data.shapes || [];
}

async function loadDriveStatus() {
  const res = await fetch('/api/settings/drive');
  const d = await res.json();
  const topLink = document.getElementById('topbar-drive-link');
  if (d.folder_url) topLink.href = d.folder_url;
  const box = document.getElementById('drive-status-box');
  document.getElementById('drive-folder-input').value = d.folder_url || d.folder_id || '';
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
      <div>
        <span class="badge ${d.configured ? 'badge--green' : 'badge--orange'}">
          ${d.configured ? '✓ Conectado ao Google Drive' : '⏳ Aguardando credenciais .JSON (Salvando localmente)'}
        </span>
        <div style="margin-top:6px;font-size:0.86rem;">
          <strong>Pasta configurada:</strong>
          <a href="${d.folder_url}" target="_blank" rel="noopener">${d.folder_id}</a>
        </div>
        ${
          d.service_account_email
            ? `<div style="font-size:0.78rem;color:var(--text-muted);">Service Account: <code>${d.service_account_email}</code></div>`
            : `<div style="font-size:0.78rem;color:var(--text-muted);">Todos os arquivos ficam organizados localmente na pasta da família e disponíveis para download imediato.</div>`
        }
      </div>
      <a class="btn btn--outline btn--sm" href="${d.folder_url}" target="_blank" rel="noopener">Abrir Pasta ↗</a>
    </div>`;
}

// ============================================================================
// NAVIGATION
// ============================================================================
function switchView(viewId) {
  document.querySelectorAll('.view-panel').forEach((v) => v.classList.remove('is-active'));
  document.querySelectorAll('.nav-btn').forEach((b) => b.classList.remove('is-active'));
  document.getElementById(`view-${viewId}`).classList.add('is-active');
  const btn = document.querySelector(`.nav-btn[data-nav="${viewId}"]`);
  if (btn) btn.classList.add('is-active');

  if (viewId === 'families') loadFamiliesView();
  if (viewId === 'shapes') switchLibTab(state.currentLibTab || 'shapes');
  if (viewId === 'users') refreshAdminUsersView();
  if (viewId === 'drive') loadDriveStatus();
}

function updateStepperUI(activeStep) {
  state.currentStep = activeStep;
  const maxAllowed = state.lastExportedRef ? 4 : state.sheet ? 3 : state.currentFamilyId ? 2 : 1;

  [1, 2, 3, 4].forEach((n) => {
    const st = document.querySelector(`.step-item[data-step="${n}"]`);
    const numEl = document.getElementById(`step-num-${n}`);
    st.classList.remove('is-active', 'is-done', 'is-locked');
    if (n === activeStep) {
      st.classList.add('is-active');
      if (numEl) numEl.textContent = String(n);
    } else if (n < activeStep && n <= maxAllowed) {
      st.classList.add('is-done');
      if (numEl) numEl.textContent = '✓';
    } else if (n > maxAllowed) {
      st.classList.add('is-locked');
      if (numEl) numEl.textContent = String(n);
    } else {
      if (numEl) numEl.textContent = String(n);
    }
  });

  // Subtítulos contextuais no stepper
  const s1 = document.getElementById('step-sub-1');
  if (s1) s1.textContent = state.currentBaseRef ? `${state.currentBaseRef} carregada` : 'Subir .AI ou .PDF';
  const curProd = state.productTypes.find((p) => p.id === state.selectedProductType);
  const s2 = document.getElementById('step-sub-2');
  if (s2) s2.textContent = state.currentFamilyId && curProd ? curProd.label_pt : 'Escolher item';
  const s3 = document.getElementById('step-sub-3');
  if (s3) s3.textContent = state.sheet ? state.sheet.header.reference : 'Conferir files e cores';
  const s4 = document.getElementById('step-sub-4');
  if (s4) s4.textContent = state.lastExportedRef ? `${state.lastExportedRef} pronta` : '.AI, PDF e Files';
}

function goStep(stepNum) {
  if (stepNum > 1 && !state.currentFamilyId) {
    toast('Suba uma Ficha Mãe (ou clique em Testar com exemplo) primeiro.');
    return;
  }
  if (stepNum > 2 && !state.sheet) {
    toast('Escolha o produto e clique em Preencher Ficha primeiro.');
    return;
  }
  if (stepNum === 4 && !state.lastExportedRef) {
    toast('Clique em Validar e Gerar Ficha na Etapa 3 primeiro.');
    return;
  }
  [1, 2, 3, 4].forEach((n) => {
    const card = document.getElementById(`step-${n}`);
    card.style.display = n === stepNum ? 'block' : 'none';
  });
  updateStepperUI(stepNum);
  window.scrollTo({ top: 0, behavior: 'smooth' });

  if (stepNum === 2) {
    document.getElementById('step2-family-ref').textContent = state.currentBaseRef;
    renderProductTypes();
    renderStep2Shapes();
  }
}

function resetToMotherUpload() {
  state.queuedMotherFile = null;
  state.queuedExtraFiles = [];
  document.getElementById('step1-upload-phase').style.display = 'block';
  document.getElementById('step1-result-phase').style.display = 'none';
  document.getElementById('mother-dropzone').classList.remove('is-ready');
  document.getElementById('selected-mother-label').textContent = '';
  document.getElementById('step1-upload-hint').textContent = 'Selecione uma Ficha Mãe (.AI ou .PDF) para começar.';
  document.getElementById('btn-process-mother').disabled = true;
  document.getElementById('btn-select-mother-lbl').childNodes[0].textContent = 'Selecionar Ficha Mãe ';
  renderQueuedExtras();
}

// ============================================================================
// STEP 1: MOTHER SHEET + ORIGINAL FILES UPLOAD WITH PROGRESS BAR
// ============================================================================
function setupDropzones() {
  const mDz = document.getElementById('mother-dropzone');
  const mInp = document.getElementById('mother-file-input');
  const eDz = document.getElementById('extra-files-dropzone');
  const eInp = document.getElementById('extra-files-input');
  const lateInp = document.getElementById('late-extra-files-input');

  const queueMother = (file) => {
    state.queuedMotherFile = file;
    document.getElementById('mother-dropzone').classList.add('is-ready');
    document.getElementById('selected-mother-label').textContent = `✓ ${file.name} (${(file.size / 1024 / 1024).toFixed(1)} MB)`;
    document.getElementById('btn-select-mother-lbl').childNodes[0].textContent = 'Trocar arquivo ';
    const procBtn = document.getElementById('btn-process-mother');
    procBtn.disabled = false;
    updateStep1UploadHint();
  };

  const queueExtras = (fileList) => {
    for (const f of fileList) state.queuedExtraFiles.push(f);
    renderQueuedExtras();
    updateStep1UploadHint();
  };

  mDz.addEventListener('dragover', (e) => { e.preventDefault(); mDz.classList.add('is-dragover'); });
  mDz.addEventListener('dragleave', () => mDz.classList.remove('is-dragover'));
  mDz.addEventListener('drop', (e) => {
    e.preventDefault();
    mDz.classList.remove('is-dragover');
    if (e.dataTransfer.files.length) queueMother(e.dataTransfer.files[0]);
  });
  mInp.addEventListener('change', () => {
    if (mInp.files.length) queueMother(mInp.files[0]);
    mInp.value = '';
  });

  eDz.addEventListener('dragover', (e) => { e.preventDefault(); eDz.classList.add('is-dragover'); });
  eDz.addEventListener('dragleave', () => eDz.classList.remove('is-dragover'));
  eDz.addEventListener('drop', (e) => {
    e.preventDefault();
    eDz.classList.remove('is-dragover');
    if (e.dataTransfer.files.length) queueExtras(e.dataTransfer.files);
  });
  eInp.addEventListener('change', () => {
    if (eInp.files.length) queueExtras(eInp.files);
    eInp.value = '';
  });

  lateInp.addEventListener('change', async () => {
    if (!lateInp.files.length || !state.currentFamilyId) return;
    await uploadLateExtraFiles(lateInp.files);
    lateInp.value = '';
  });
}

function renderQueuedExtras() {
  const wrap = document.getElementById('queued-extra-files');
  wrap.innerHTML = state.queuedExtraFiles
    .map(
      (f, i) => `
      <span class="queued-chip">
        ${f.name}
        <button type="button" style="border:none;background:none;color:var(--text-muted);margin-left:4px;padding:0;" onclick="removeQueuedExtra(${i})">✕</button>
      </span>`
    )
    .join('');
}

function updateStep1UploadHint() {
  const el = document.getElementById('step1-upload-hint');
  if (!el) return;
  if (!state.queuedMotherFile) {
    el.textContent = 'Selecione uma Ficha Mãe (.AI ou .PDF) para começar.';
    return;
  }
  const extraCount = state.queuedExtraFiles.length;
  el.innerHTML = `Pronto para extrair: <strong>${state.queuedMotherFile.name}</strong>${extraCount ? ` + ${extraCount} file(s) original(is)` : ''}.`;
}

function removeQueuedExtra(idx) {
  state.queuedExtraFiles.splice(idx, 1);
  renderQueuedExtras();
  updateStep1UploadHint();
}

function submitMotherAndFiles() {
  if (!state.queuedMotherFile) {
    toast('Selecione a Ficha Mãe (.pdf ou .ai) primeiro.');
    return;
  }
  const procBtn = document.getElementById('btn-process-mother');
  if (procBtn) {
    procBtn.disabled = true;
    procBtn.textContent = 'Processando...';
  }

  // Envia primeiro SOMENTE a Ficha Mãe (evita timeout e estouro de RAM em .AI pesados)
  // e depois envia cada File Original sequencialmente com progresso real!
  const extrasToUpload = [...state.queuedExtraFiles];
  const fd = new FormData();
  fd.append('file', state.queuedMotherFile);

  const hasExtras = extrasToUpload.length > 0;
  setProgress(true, 6, `Enviando ${state.queuedMotherFile.name}...`);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/families/upload-mother', true);
  if (state.token) xhr.setRequestHeader('Authorization', `Bearer ${state.token}`);

  const restoreBtn = () => {
    if (procBtn) {
      procBtn.disabled = false;
      procBtn.textContent = 'Processar Ficha Mãe →';
    }
  };

  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable) {
      const pct = Math.min(60, (e.loaded / e.total) * 60);
      setProgress(true, pct, `Enviando Ficha Mãe (${Math.round((e.loaded / e.total) * 100)}%)...`);
    }
  };
  xhr.upload.onload = () => {
    setProgress(true, 70, 'Extraindo cabeçalho, quadros e cores da Ficha Mãe...');
  };
  xhr.onload = async () => {
    try {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch {}

      if (xhr.status < 200 || xhr.status >= 300 || !data) {
        setProgress(false);
        restoreBtn();
        if (xhr.status === 413) {
          toast('Arquivo excedeu o limite do servidor (413). Reduza o tamanho ou suba sem embeds pesados.');
        } else if (xhr.status === 502 || xhr.status === 503 || xhr.status === 504) {
          toast(`Servidor demorou ou reiniciou por memória (${xhr.status}). Em .AI > 100 MB, prefira instância com 2 GB RAM no Render ou salve sem compatibilidade pesada.`);
        } else {
          toast((data && data.detail) || `Erro ao processar Ficha Mãe (HTTP ${xhr.status}).`);
        }
        return;
      }

      // Se houver Files Originais na fila, envia um por um com progresso real (75% -> 98%)!
      let latestMotherData = data.mother_data;
      if (hasExtras) {
        for (let i = 0; i < extrasToUpload.length; i++) {
          const ef = extrasToUpload[i];
          const stepPct = 74 + Math.round(((i + 0.5) / extrasToUpload.length) * 24);
          setProgress(true, stepPct, `Anexando file ${i + 1} de ${extrasToUpload.length}: ${ef.name}...`);
          try {
            const isLast = i === extrasToUpload.length - 1;
            const efd = new FormData();
            efd.append('extra_files', ef);
            const r = await fetch(`/api/families/${data.family_id}/upload-files?skip_export=${isLast ? 'false' : 'true'}`, {
              method: 'POST',
              headers: apiHeaders(),
              body: efd,
            });
            if (r.ok) {
              const ed = await r.json();
              if (ed.mother_data) latestMotherData = ed.mother_data;
            }
          } catch {}
        }
        data.mother_data = latestMotherData;
      }

      setProgress(true, 100, 'Concluído!');
      setTimeout(() => setProgress(false), 300);
      restoreBtn();
      state.queuedExtraFiles = [];
      renderQueuedExtras();
      applyMotherResult(data);
    } catch (err) {
      setProgress(false);
      restoreBtn();
      toast(err.message || 'Erro inesperado ao processar arquivo.');
    }
  };
  xhr.onerror = () => {
    setProgress(false);
    restoreBtn();
    toast('Falha de conexão durante o upload. Se o arquivo for > 100 MB no plano Free do Render, a memória pode ter reiniciado o container.');
  };
  xhr.send(fd);
}

async function uploadLateExtraFiles(fileList) {
  const fd = new FormData();
  for (const f of fileList) fd.append('extra_files', f);
  setProgress(true, 55, 'Processando files originais e calculando medidas em cm...');
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/upload-files`, {
      method: 'POST',
      headers: apiHeaders(),
      body: fd,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao anexar files.');
    state.motherData = data.mother_data;
    renderMotherFilesGallery(state.motherData.files_assets || [], data.files_zip_url);
    toast(`${(data.uploaded || []).length} file(s) original(is) anexado(s) à pasta files/!`);
  } catch (err) {
    toast(err.message);
  } finally {
    setProgress(false);
  }
}

async function loadSampleMother() {
  setProgress(true, 45, 'Lendo AV02.1.pdf e montando pasta files/...');
  try {
    const res = await fetch('/api/families/load-sample', { method: 'POST', headers: apiHeaders() });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao carregar exemplo.');
    applyMotherResult(data);
  } catch (err) {
    toast(err.message);
  } finally {
    setProgress(false);
  }
}

function applyMotherResult(data) {
  state.currentFamilyId = data.family_id;
  state.currentBaseRef = data.base_ref;
  state.motherData = data.mother_data;
  state.sheet = null;
  state.batchQueue = [];
  state.activeBatchSheetId = null;
  state.lastExportedRef = '';
  renderBatchQueueBar();

  const h = data.mother_data.header || {};
  // Progressive disclosure: oculta o bloco de upload + botão Processar, e mostra apenas o resultado + CTA Avançar!
  document.getElementById('step1-upload-phase').style.display = 'none';
  document.getElementById('step1-result-phase').style.display = 'block';

  document.getElementById('mother-thumb-img').src = data.mother_data.technical_drawing_image || '';
  document.getElementById('mother-summary-title').textContent = `${data.mother_ref} — ${h.series || ''} (${h.item || ''})`;

  const assetsCount = (data.mother_data.files_assets || []).length;
  const cntBadge = document.getElementById('mother-files-count');
  if (cntBadge) cntBadge.textContent = `${assetsCount} asset${assetsCount === 1 ? '' : 's'}`;

  const layout = data.mother_data.header_layout || '3col';
  const fields =
    layout === '4col'
      ? [
          ['Reference:', h.reference], ['Collection:', h.collection], ['Series:', h.series],
          ['Item:', h.item], ['Size:', h.size], ['Date:', h.date],
          ['Designer:', h.designer], ['Responsible:', h.responsible], ['Modification Date:', h.modification_date],
          ['Approved by:', h.approved_by], ['Sent to china:', h.sent_to_china],
        ]
      : layout === '3col_mod'
      ? [
          ['Reference:', h.reference], ['Collection:', h.collection], ['Series:', h.series],
          ['Item:', h.item], ['Size:', h.size], ['Date:', h.date],
          ['Designer:', h.designer], ['Responsible:', h.responsible], ['Modification Date:', h.modification_date],
        ]
      : [
          ['Reference:', h.reference], ['Collection:', h.collection], ['Series:', h.series],
          ['Item:', h.item], ['Size:', h.size], ['Date:', h.date],
          ['Designer:', h.designer], ['Designer File:', h.designer_file], ['Responsible:', h.responsible],
        ];

  document.getElementById('mother-header-grid').innerHTML = fields
    .map(([k, v]) => `<div class="kv-box"><small>${k}</small><strong>${v || '—'}</strong></div>`)
    .join('');

  renderMotherFilesGallery(data.mother_data.files_assets || [], data.files_zip_url);
  updateStepperUI(1);
  toast(`Ficha mãe ${data.mother_ref} extraída! Clique em Avançar para escolher o produto.`);
}

function renderMotherFilesGallery(assets, zipUrl) {
  document.getElementById('btn-dl-files-zip-step1').href = zipUrl || `/api/download/family/${state.currentFamilyId}/files-zip`;
  renderFilesAudit();
  renderUnlinkedOriginals();
  const grid = document.getElementById('mother-files-grid');
  if (!assets.length) {
    grid.innerHTML = `<p style="color:var(--text-muted);font-size:0.84rem;">Nenhum asset encontrado.</p>`;
    return;
  }
  grid.innerHTML = assets
    .map(
      (a) => `
      <div class="file-asset-card">
        <div class="file-asset-card__img">
          <img src="${a.preview}" alt="${a.title}" />
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
          <span class="badge ${a.is_original ? 'badge--green' : 'badge--dark'}">${a.code}</span>
          ${a.is_original ? '<span style="font-size:0.68rem;font-weight:700;color:var(--success);">Vetor Original</span>' : ''}
        </div>
        <div class="file-asset-card__title">${a.title}</div>
        <div class="file-asset-card__dim">${a.dimensions}</div>
      </div>`
    )
    .join('');
}

function renderFilesAudit() {
  const box = document.getElementById('files-audit-box');
  if (!box) return;
  const audit = state.motherData && state.motherData.files_audit;
  if (!audit || !audit.items || !audit.items.length) {
    box.style.display = 'none';
    box.innerHTML = '';
    return;
  }
  const s = audit.summary || {};
  const mismatches = audit.items.filter((i) => i.status === 'mismatch');
  const missing = audit.items.filter((i) => i.status === 'missing_file');

  box.style.display = 'block';
  box.innerHTML = `
    <div style="padding:12px 14px;border-radius:10px;background:var(--bg-subtle);border:1px solid var(--border-subtle);">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <strong style="font-size:0.82rem;color:var(--text-strong);">Checklist de Conferência (Ficha Mãe × Pasta Files/)</strong>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <span class="badge badge--green">✓ ${s.ok || 0} Conferido${(s.ok || 0) === 1 ? '' : 's'}</span>
          ${s.mismatch ? `<span class="badge" style="background:#FEF3C7;color:#B45309;">⚠ ${s.mismatch} Divergência${s.mismatch === 1 ? '' : 's'} de Medida</span>` : ''}
          ${s.missing_file ? `<span class="badge badge--dark">${s.missing_file} Sem File Original</span>` : ''}
        </div>
      </div>
      ${
        mismatches.length
          ? `<div style="margin-top:10px;display:flex;flex-direction:column;gap:6px;">
              ${mismatches
                .map(
                  (m) => `
                <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;background:#FFFBEB;border:1px solid #FDE68A;padding:8px 10px;border-radius:8px;font-size:0.78rem;">
                  <div>
                    <strong>[${m.code}] ${m.title}</strong>
                    <span style="color:var(--text-muted);margin-left:6px;">Ficha Mãe: <strong>${m.mother_dimensions}</strong> × File Original: <strong style="color:var(--clio-orange);">${m.file_dimensions}</strong></span>
                  </div>
                  <div style="display:flex;gap:6px;">
                    <button type="button" class="btn btn--primary btn--sm" style="padding:4px 10px;font-size:0.72rem;" onclick="resolveDimension('${m.code}', '${(m.file_dimensions || '').replace(/'/g, "\\'")}')">Usar medida do File</button>
                    <button type="button" class="btn btn--outline btn--sm" style="padding:4px 10px;font-size:0.72rem;" onclick="resolveDimension('${m.code}', '${(m.mother_dimensions || '').replace(/'/g, "\\'")}')">Manter da Mãe</button>
                  </div>
                </div>`
                )
                .join('')}
            </div>`
          : ''
      }
      ${
        missing.length
          ? `<details style="margin-top:8px;font-size:0.76rem;color:var(--text-secondary);">
              <summary style="cursor:pointer;font-weight:600;">Ver ${missing.length} quadro(s) ativo(s) ainda sem arquivo original da pasta Files/</summary>
              <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;">
                ${missing.map((m) => `<span class="queued-chip">${m.code}: ${m.title}</span>`).join('')}
              </div>
            </details>`
          : ''
      }
    </div>`;
}

async function resolveDimension(code, dimensions) {
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/resolve-dimension`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ code, dimensions }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao atualizar medida.');
    state.motherData = data.mother_data;
    renderMotherFilesGallery(state.motherData.files_assets || [], null);
    toast(`Medida do quadro ${code} confirmada como "${dimensions}".`);
  } catch (err) {
    toast(err.message);
  }
}

function renderUnlinkedOriginals() {
  const box = document.getElementById('unlinked-originals-box');
  const origs = (state.motherData && state.motherData.uploaded_originals) || [];
  if (!origs.length) {
    box.style.display = 'none';
    return;
  }
  const slots = [...(state.motherData.page1_slots || []), ...(state.motherData.applications || [])];
  const slotOpts = slots
    .map((s) => `<option value="${s.code}">${s.code}: ${s.title || 'Quadro'}</option>`)
    .join('');

  box.style.display = 'block';
  box.innerHTML = `
    <div style="font-size:0.8rem;font-weight:700;color:var(--text-strong);margin-bottom:8px;">
      Files Originais Enviados (${origs.length}) — Vincular manualmente a qualquer quadro:
    </div>
    <div style="display:flex;flex-direction:column;gap:6px;">
      ${origs
        .map(
          (o) => `
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:#fff;padding:7px 10px;border-radius:8px;border:1px solid var(--border-subtle);">
            <strong style="font-size:0.8rem;">${o.filename}</strong>
            <span style="font-size:0.74rem;color:var(--clio-orange);font-weight:700;">${o.dimensions || ''}</span>
            <span style="font-size:0.74rem;color:var(--text-muted);flex:1;">${o.linked_to ? `✓ Vinculado a ${o.linked_to}` : 'Não vinculado'}</span>
            <select id="link-sel-${o.id}" style="padding:4px 8px;border:1px solid var(--border-light);border-radius:6px;font-size:0.76rem;">${slotOpts}</select>
            <button type="button" class="btn btn--outline btn--sm" style="padding:4px 10px;" onclick="linkOriginalToSlot('${o.id}')">Vincular</button>
          </div>`
        )
        .join('')}
    </div>`;
}

async function linkOriginalToSlot(origId) {
  const code = document.getElementById(`link-sel-${origId}`).value;
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/link-file`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ original_id: origId, target_code: code }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao vincular.');
    state.motherData = data.mother_data;
    renderMotherFilesGallery(state.motherData.files_assets || [], null);
    toast(`File vinculado ao quadro ${code}!`);
  } catch (err) {
    toast(err.message);
  }
}

// ============================================================================
// STEP 2: PRODUCT TYPE & SHAPE SELECTION (1 PRODUTO OU EM LOTE)
// ============================================================================
function setStep2Mode(mode) {
  state.step2Mode = mode === 'batch' ? 'batch' : 'single';
  const btnS = document.getElementById('btn-mode-single');
  const btnB = document.getElementById('btn-mode-batch');
  if (btnS) btnS.classList.toggle('is-active', state.step2Mode === 'single');
  if (btnB) btnB.classList.toggle('is-active', state.step2Mode === 'batch');

  const shapeSec = document.getElementById('step2-shape-section');
  if (shapeSec) shapeSec.style.display = state.step2Mode === 'single' ? 'block' : 'none';
  const batchShapeSec = document.getElementById('step2-batch-shapes-section');
  if (batchShapeSec) batchShapeSec.style.display = state.step2Mode === 'batch' && state.batchSelectedTypes.length ? 'block' : 'none';

  const titleEl = document.getElementById('step2-passoa-title');
  if (titleEl) {
    titleEl.textContent =
      state.step2Mode === 'batch'
        ? 'Marque todos os produtos da família que deseja gerar em lote:'
        : 'Qual produto você vai desmembrar?';
  }
  renderProductTypes();
  if (state.step2Mode === 'single') renderStep2Shapes();
  else renderBatchShapeSelectors();
  updateStep2Footer();
}

function renderBatchShapeSelectors() {
  const sec = document.getElementById('step2-batch-shapes-section');
  const list = document.getElementById('step2-batch-shapes-list');
  if (!sec || !list) return;
  if (state.step2Mode !== 'batch' || !state.batchSelectedTypes.length) {
    sec.style.display = 'none';
    list.innerHTML = '';
    return;
  }
  sec.style.display = 'block';
  list.innerHTML = state.batchSelectedTypes
    .map((pt, idx) => {
      const prod = state.productTypes.find((p) => p.id === pt) || { label_pt: pt, name: pt };
      const matching = state.shapes.filter((s) => s.product_type === pt);
      if (!state.batchShapeChoices[pt] && matching.length) {
        state.batchShapeChoices[pt] = matching[0].id;
      }
      const chosenId = state.batchShapeChoices[pt] || '';
      const chosenShape = matching.find((s) => s.id === Number(chosenId)) || matching[0];
      return `
        <div style="background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:12px;padding:12px;display:flex;gap:10px;align-items:center;">
          <div style="width:52px;height:52px;border-radius:8px;background:#fff;border:1px solid var(--border-subtle);display:grid;place-items:center;padding:4px;flex-shrink:0;">
            ${chosenShape ? `<img src="${chosenShape.preview_url}" alt="${chosenShape.name}" style="max-width:44px;max-height:44px;object-fit:contain;" />` : '<span style="font-size:0.7rem;color:#999;">—</span>'}
          </div>
          <div style="flex:1;min-width:0;">
            <div style="font-size:0.8rem;font-weight:700;color:var(--text-strong);margin-bottom:4px;">#${idx + 1} ${prod.label_pt}</div>
            <select style="width:100%;padding:6px 8px;border:1px solid var(--border-light);border-radius:8px;font-size:0.78rem;background:#fff;" onchange="setBatchShapeChoice('${pt}', this.value)">
              ${
                matching.length
                  ? matching
                      .map(
                        (s) =>
                          `<option value="${s.id}" ${Number(chosenId) === s.id ? 'selected' : ''}>${s.name}${shapeHasSavedAnchors(s) ? ' 🎯' : ''}</option>`
                      )
                      .join('')
                  : '<option value="">Sem shape cadastrado</option>'
              }
            </select>
          </div>
        </div>`;
    })
    .join('');
}

function setBatchShapeChoice(pt, val) {
  state.batchShapeChoices[pt] = val ? Number(val) : null;
  renderBatchShapeSelectors();
}

function updateStep2Footer() {
  const ctx = document.getElementById('step2-footer-context');
  const btn = document.getElementById('btn-step2-continue');
  if (state.step2Mode === 'batch') {
    const n = state.batchSelectedTypes.length;
    if (ctx) {
      ctx.innerHTML = n
        ? `Família <strong>${state.currentBaseRef}</strong> • <strong>${n}</strong> produto${n > 1 ? 's' : ''} na fila`
        : `Selecione um ou mais produtos acima para gerar a fila em lote.`;
    }
    if (btn) {
      btn.textContent = n ? `Gerar Fila de ${n} Ficha${n > 1 ? 's' : ''} e Abrir Editor →` : 'Selecione produtos para o lote →';
      btn.disabled = n === 0;
    }
  } else {
    const curProd = state.productTypes.find((p) => p.id === state.selectedProductType);
    if (ctx && curProd) {
      ctx.innerHTML = `Família <strong>${state.currentBaseRef}</strong> • Produto: <strong>${curProd.label_pt}</strong>`;
    }
    if (btn) {
      btn.textContent = 'Preencher Ficha e Ir para Editor →';
      btn.disabled = false;
    }
  }
}

function renderProductTypes() {
  const grid = document.getElementById('product-types-grid');
  const isBatch = state.step2Mode === 'batch';
  grid.innerHTML = state.productTypes
    .map((p) => {
      const selected = isBatch
        ? state.batchSelectedTypes.includes(p.id)
        : state.selectedProductType === p.id;
      const orderIdx = isBatch ? state.batchSelectedTypes.indexOf(p.id) + 1 : 0;
      return `
      <button type="button" class="product-card ${selected ? 'is-selected' : ''}" onclick="selectProductType('${p.id}')" style="position:relative;">
        ${
          isBatch && selected
            ? `<span style="position:absolute;top:8px;right:8px;background:var(--clio-orange);color:#fff;font-size:0.7rem;font-weight:700;padding:2px 8px;border-radius:999px;">✓ #${orderIdx}</span>`
            : ''
        }
        <div class="product-card__name">${p.label_pt}</div>
        <div class="product-card__en">${p.name}</div>
        <div class="product-card__size">Tam. padrão: ${p.default_size}</div>
      </button>`;
    })
    .join('');

  const cur = state.productTypes.find((p) => p.id === state.selectedProductType);
  if (cur) document.getElementById('selected-product-label').textContent = cur.label_pt;
  updateStep2Footer();
}

function selectProductType(ptype) {
  if (state.step2Mode === 'batch') {
    const idx = state.batchSelectedTypes.indexOf(ptype);
    if (idx >= 0) state.batchSelectedTypes.splice(idx, 1);
    else state.batchSelectedTypes.push(ptype);
    renderProductTypes();
    renderBatchShapeSelectors();
    return;
  }
  state.selectedProductType = ptype;
  state.selectedShapeId = null;
  renderProductTypes();
  renderStep2Shapes();
}

function shapeHasSavedAnchors(s) {
  if (!s || !s.anchors_json) return false;
  try {
    const a = typeof s.anchors_json === 'string' ? JSON.parse(s.anchors_json) : s.anchors_json;
    return Boolean((a.page1_callouts && a.page1_callouts.length) || (a.page2_callouts && a.page2_callouts.length));
  } catch {
    return false;
  }
}

function renderStep2Shapes() {
  const grid = document.getElementById('step2-shapes-grid');
  const matching = state.shapes.filter((s) => s.product_type === state.selectedProductType);
  if (!state.selectedShapeId && matching.length) state.selectedShapeId = matching[0].id;

  const addTile = `
    <button type="button" class="shape-add-card" onclick="openUploadShapeModal()">
      <span class="shape-add-card__plus">+</span>
      <strong style="font-size:0.86rem;">Subir Novo Shape</strong>
      <span style="font-size:0.74rem;color:var(--text-muted);">.AI, .PDF, .SVG ou .PNG</span>
    </button>`;

  grid.innerHTML =
    matching
      .map(
        (s) => `
      <div class="shape-card ${state.selectedShapeId === s.id ? 'is-selected' : ''}" onclick="selectShape(${s.id})">
        <div class="shape-card__img"><img src="${s.preview_url}" alt="${s.name}" /></div>
        <div class="shape-card__body">
          <div style="min-width:0;">
            <span class="shape-card__title" style="display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${s.name}</span>
            ${shapeHasSavedAnchors(s) ? '<span style="font-size:0.68rem;font-weight:700;color:var(--success);">🎯 Setas salvas</span>' : ''}
          </div>
          <span class="shape-card__ext">${s.file_ext}</span>
        </div>
      </div>`
      )
      .join('') + addTile;

  updateStep2Footer();
}

function selectShape(id) {
  state.selectedShapeId = id;
  renderStep2Shapes();
}

function handleStep2Continue() {
  if (state.step2Mode === 'batch') {
    prepareBatchAndEdit();
  } else {
    prepareDerivedAndEdit();
  }
}

async function prepareDerivedAndEdit() {
  toast('Herdando files e aplicando regras do produto...');
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/prepare-derived`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        product_type: state.selectedProductType,
        shape_id: state.selectedShapeId,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao preparar ficha.');
    state.batchQueue = [];
    state.activeBatchSheetId = null;
    state.activeSheetVersionNum = 0;
    state.sheet = data.sheet;
    populateEditorFromSheet();
    renderBatchQueueBar();
    goStep(3);
    switchEditorTab(1);
    toast(`Ficha ${state.sheet.header.reference} preenchida com regras e files da ficha mãe!`);
  } catch (err) {
    toast(err.message);
  }
}

async function prepareBatchAndEdit() {
  if (!state.batchSelectedTypes.length) {
    toast('Selecione pelo menos um produto para gerar em lote.');
    return;
  }
  toast(`Gerando fila de ${state.batchSelectedTypes.length} ficha(s)...`);
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/prepare-batch`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        items: state.batchSelectedTypes.map((pt) => ({
          product_type: pt,
          shape_id: state.batchShapeChoices[pt] || null,
        })),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao preparar lote.');
    state.batchQueue = data.queue || [];
    state.activeBatchSheetId = state.batchQueue.length ? state.batchQueue[0].id : null;
    state.activeSheetVersionNum = 0;
    state.sheet = data.first_sheet;
    state.batchSelectedTypes = [];
    const resBanner = document.getElementById('batch-result-banner');
    if (resBanner) resBanner.style.display = 'none';
    populateEditorFromSheet();
    renderBatchQueueBar();
    goStep(3);
    switchEditorTab(1);
    toast(`Fila com ${state.batchQueue.length} ficha(s) criada! Revise ou clique em "Gerar Todas da Fila".`);
  } catch (err) {
    toast(err.message);
  }
}

async function saveActiveBatchDraft() {
  if (!state.activeBatchSheetId || !state.sheet) return;
  syncHeaderFieldsToState();
  try {
    await fetch(`/api/sheets/${state.activeBatchSheetId}/draft`, {
      method: 'PUT',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ sheet: state.sheet }),
    });
  } catch {}
}

function renderBatchQueueBar() {
  const bar = document.getElementById('batch-queue-bar');
  const chips = document.getElementById('batch-queue-chips');
  if (!bar || !chips) return;
  if (!state.batchQueue || !state.batchQueue.length) {
    bar.style.display = 'none';
    chips.innerHTML = '';
    return;
  }
  bar.style.display = 'block';
  chips.innerHTML = state.batchQueue
    .map((item) => {
      const isCur = item.id === state.activeBatchSheetId;
      const isDone = item.status === 'generated';
      const cls = isCur ? 'btn--dark' : 'btn--outline';
      const style = isDone && !isCur
        ? 'border-color:var(--success);color:var(--success);background:#F0FDF4;'
        : '';
      return `
        <button type="button" class="btn ${cls} btn--sm" style="${style}" onclick="openBatchQueueItem(${item.id})">
          ${isDone ? '✓ ' : ''}${item.reference} • ${item.item_name}
        </button>`;
    })
    .join('');
}

async function openBatchQueueItem(sheetId) {
  if (state.activeBatchSheetId && state.activeBatchSheetId !== sheetId) {
    await saveActiveBatchDraft();
  }
  try {
    const res = await fetch(`/api/sheets/${sheetId}`);
    const data = await res.json();
    if (!res.ok) {
      if (res.status === 404) {
        throw new Error('Ficha não encontrada — o servidor pode ter sido reiniciado/atualizado. Recarregue a página (Cmd+Shift+R) e suba a ficha novamente.');
      }
      throw new Error(data.detail || 'Erro ao carregar ficha da fila.');
    }
    state.activeBatchSheetId = sheetId;
    state.activeSheetVersionNum = data.status === 'generated' ? (data.version_num || 1) : 0;
    state.sheet = data.sheet;
    populateEditorFromSheet();
    renderBatchQueueBar();
    goStep(3);
    switchEditorTab(1);
    toast(`Editando ${data.reference} da fila.`);
  } catch (err) {
    toast(err.message);
  }
}

async function attemptGenerateBatch(ignoreWarnings = false) {
  if (!state.batchQueue || !state.batchQueue.length) return;
  await saveActiveBatchDraft();
  const btn = document.getElementById('btn-generate-batch-all');
  if (btn) {
    btn.disabled = true;
    btn.textContent = ignoreWarnings ? 'Gerando todas as fichas...' : 'Validando fila do lote...';
  }
  toast(ignoreWarnings ? `Gerando ${state.batchQueue.length} ficha(s) em lote...` : 'Validando fichas da fila...');
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/generate-batch`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        sheet_ids: state.batchQueue.map((q) => q.id),
        ignore_warnings: ignoreWarnings,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao gerar lote.');

    if (data.blocked_by_warnings) {
      openBatchWarningsModal(data.batch_warnings || []);
      return;
    }

    closeBatchWarningsModal();
    state.batchQueue.forEach((q) => (q.status = 'generated'));
    renderBatchQueueBar();
    const banner = document.getElementById('batch-result-banner');
    if (banner) {
      banner.style.display = 'flex';
      banner.style.justifyContent = 'space-between';
      banner.style.alignItems = 'center';
      banner.style.flexWrap = 'wrap';
      banner.style.gap = '10px';
      banner.innerHTML = `
        <span><strong>✓ Lote concluído!</strong> ${data.generated_count} ficha(s) gerada(s) em .AI e .PDF.</span>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <a class="btn btn--primary btn--sm" href="${data.download_zip}" download>Baixar Família Completa (.ZIP)</a>
          <button type="button" class="btn btn--outline btn--sm" onclick="switchView('families')">Ver na aba Famílias</button>
        </div>`;
    }
    toast(`Lote de ${data.generated_count} ficha(s) gerado com sucesso!`);
  } catch (err) {
    toast(err.message);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = '⚡ Gerar Todas da Fila (.AI + .PDF)';
    }
  }
}

function openBatchWarningsModal(batchWarnings) {
  const list = document.getElementById('batch-warnings-list');
  list.innerHTML = batchWarnings
    .map(
      (bw) => `
      <div style="border:1px solid var(--border-subtle);border-radius:10px;padding:12px;background:var(--bg-subtle);">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <strong style="font-size:0.9rem;color:var(--text-strong);">${bw.reference} — ${bw.item_name}</strong>
          <button type="button" class="btn btn--outline btn--sm" style="padding:4px 10px;font-size:0.74rem;" onclick="closeBatchWarningsModal(); openBatchQueueItem(${bw.sheet_id});">Abrir no Editor</button>
        </div>
        <ul style="margin:0;padding-left:18px;font-size:0.8rem;color:var(--text-secondary);">
          ${(bw.warnings || []).map((w) => `<li><strong>${w.category}:</strong> ${w.title}</li>`).join('')}
        </ul>
      </div>`
    )
    .join('');
  document.getElementById('batch-warnings-modal').classList.add('is-open');
}

function closeBatchWarningsModal() {
  document.getElementById('batch-warnings-modal').classList.remove('is-open');
}

// ============================================================================
// STEP 3: FULL EDITOR & LINKED CALLOUTS
// ============================================================================
function switchEditorTab(tabNum) {
  state.currentEditorTab = tabNum;
  document.querySelectorAll('#step-3 .editor-tab').forEach((t) => t.classList.remove('is-active'));
  document.querySelectorAll('#step-3 .editor-pane').forEach((p) => p.classList.remove('is-active'));
  const tabBtn = document.querySelector(`#step-3 .editor-tab[data-etab="${tabNum}"]`);
  if (tabBtn) tabBtn.classList.add('is-active');
  const pane = document.getElementById(`etab-${tabNum}`);
  if (pane) pane.classList.add('is-active');

  const nextBtn = document.getElementById('btn-next-editor-tab');
  if (nextBtn) {
    const names = { 1: 'Aviamentos', 2: 'Cores', 3: 'Materiais' };
    if (tabNum < 4) {
      nextBtn.style.display = 'inline-flex';
      nextBtn.textContent = `Próxima aba: ${names[tabNum]} →`;
    } else {
      nextBtn.style.display = 'none';
    }
  }
  if (tabNum === 1) {
    populateCalloutTargetSelect();
    renderCallouts();
  }
}

function nextEditorTab() {
  if (state.currentEditorTab < 4) switchEditorTab(state.currentEditorTab + 1);
}

function updateEditorTabCounts() {
  if (!state.sheet) return;
  const activeP1 = (state.sheet.page1_slots || []).filter((s) => s.active).length;
  const activeP2 = (state.sheet.applications || []).filter((a) => a.active).length;
  const activeColors = ((state.sheet.colors && state.sheet.colors.colorways) || []).filter((c) => c.active).length;
  const activeMats = (state.sheet.materials || []).filter((m) => m.active !== false).length;

  const sEl = document.getElementById('tab-cnt-slots');
  const cEl = document.getElementById('tab-cnt-colors');
  const mEl = document.getElementById('tab-cnt-mats');
  if (sEl) sEl.textContent = String(activeP1 + activeP2);
  if (cEl) cEl.textContent = String(activeColors);
  if (mEl) mEl.textContent = String(activeMats);
}

function populateEditorFromSheet() {
  const s = state.sheet;
  const h = s.header;
  const layout = s.header_layout || '3col';
  document.getElementById('editor-title').textContent = `${h.reference} — ${h.item} (${h.series || ''})`;
  const vBadge = document.getElementById('editor-version-badge');
  if (vBadge) {
    if (state.activeSheetVersionNum >= 1) {
      const nextEnv = String(state.activeSheetVersionNum + 1).padStart(2, '0');
      vBadge.textContent = `Editando v${state.activeSheetVersionNum} → próxima geração salva ENVIO ${nextEnv}`;
      vBadge.style.display = 'inline-flex';
    } else {
      vBadge.style.display = 'none';
    }
  }

  // Adapta os campos do cabeçalho ao layout real da Ficha Mãe (sem campos desnecessários!)
  const grid = document.getElementById('header-fields-grid');
  grid.classList.toggle('form-grid--4', layout === '4col');
  document.getElementById('wrap-approved-by').style.display = layout === '4col' ? 'block' : 'none';
  document.getElementById('wrap-sent-to-china').style.display = layout === '4col' ? 'block' : 'none';
  document.getElementById('wrap-designer-file').style.display = layout === '3col' ? 'block' : 'none';
  document.getElementById('wrap-mod-date').style.display = layout === '3col' ? 'none' : 'block';

  document.getElementById('ed-ref').value = h.reference || '';
  document.getElementById('ed-collection').value = h.collection || '';
  document.getElementById('ed-series').value = h.series || '';
  document.getElementById('ed-approved-by').value = h.approved_by || '';
  document.getElementById('ed-item').value = h.item || '';
  document.getElementById('ed-size').value = h.size || '';
  document.getElementById('ed-date').value = h.date || '';
  document.getElementById('ed-sent-to-china').value = h.sent_to_china || '';
  document.getElementById('ed-designer').value = h.designer || '';
  document.getElementById('ed-designer-file').value = h.designer_file || '';
  document.getElementById('ed-responsible').value = h.responsible || '';
  document.getElementById('ed-mod-date').value = h.modification_date || '';

  document.getElementById('ed-p1-obs').value = s.page1_observation || '';
  document.getElementById('ed-similar-img').src = s.similar_sample_image || '';
  document.getElementById('ed-p2-obs').value = s.page2_observation_text || '';
  document.getElementById('ed-p2-obs-img').src = s.page2_observation_image || '';

  setCalloutPage(1);
  renderSlotsEditors();
  renderColorwaysEditor();
  renderMaterialsEditor();
  updateEditorTabCounts();
}

function syncHeaderFieldsToState() {
  if (!state.sheet) return;
  const h = state.sheet.header;
  h.reference = document.getElementById('ed-ref').value.trim();
  h.collection = document.getElementById('ed-collection').value.trim();
  h.series = document.getElementById('ed-series').value.trim();
  h.approved_by = document.getElementById('ed-approved-by').value.trim();
  h.item = document.getElementById('ed-item').value.trim();
  h.size = document.getElementById('ed-size').value.trim();
  h.date = document.getElementById('ed-date').value.trim();
  h.sent_to_china = document.getElementById('ed-sent-to-china').value.trim();
  h.designer = document.getElementById('ed-designer').value.trim();
  h.designer_file = document.getElementById('ed-designer-file').value.trim();
  h.responsible = document.getElementById('ed-responsible').value.trim();
  h.modification_date = document.getElementById('ed-mod-date').value.trim();
  state.sheet.page1_observation = document.getElementById('ed-p1-obs').value;
  state.sheet.page2_observation_text = document.getElementById('ed-p2-obs').value;
}

// --- CALLOUTS LINKED TO CORRESPONDING FILES ---
function getReindexedMaterials() {
  let idx = 0;
  return (state.sheet.materials || [])
    .filter((m) => m.active !== false)
    .map((m) => ({
      code: String.fromCharCode(65 + idx++),
      title: m.name,
      image: (m.images || [])[0] || '',
      dimensions: '',
    }));
}

function resolveCalloutTargetInfo(co) {
  const code = (co.ref_code || co.label || '').toUpperCase();
  if (co.kind === 'material') {
    const mat = getReindexedMaterials().find((m) => m.code === code);
    return mat || { code, title: 'Material', image: '', dimensions: '' };
  }
  const all = [...(state.sheet.page1_slots || []), ...(state.sheet.applications || [])];
  const found = all.find((s) => s.code === code);
  return found || { code, title: 'Detalhe', image: '', dimensions: '' };
}

function populateCalloutTargetSelect() {
  const sel = document.getElementById('callout-target-select');
  if (!state.sheet) return;
  const opts = [];
  if (state.calloutPage === 1) {
    for (const s of state.sheet.page1_slots || []) {
      if (s.active) {
        opts.push(`<option value="detail|${s.code}">[${s.code}] ${s.title || 'Aviamento'} ${s.dimensions ? `(${s.dimensions})` : ''}</option>`);
      }
    }
    for (const m of getReindexedMaterials()) {
      opts.push(`<option value="material|${m.code}">[Material ${m.code}] ${m.title}</option>`);
    }
  } else {
    for (const a of state.sheet.applications || []) {
      if (a.active) {
        opts.push(`<option value="app|${a.code}">[${a.code}] ${a.title || 'Aplicação'} ${a.dimensions ? `(${a.dimensions})` : ''}</option>`);
      }
    }
  }
  sel.innerHTML = opts.length ? opts.join('') : '<option value="">Nenhum file ativo nesta página</option>';
}

function setCalloutPage(pageNum) {
  state.calloutPage = pageNum;
  document.getElementById('btn-canvas-p1').className = pageNum === 1 ? 'btn btn--sm btn--dark' : 'btn btn--sm btn--outline';
  document.getElementById('btn-canvas-p2').className = pageNum === 2 ? 'btn btn--sm btn--dark' : 'btn btn--sm btn--outline';
  const imgUrl = pageNum === 1 ? state.sheet.technical_drawing_image : (state.sheet.color_distribution_image || state.sheet.technical_drawing_image);
  document.getElementById('callout-stage-img').src = imgUrl || '';
  populateCalloutTargetSelect();
  renderCallouts();
}

function getActiveCallouts() {
  return state.calloutPage === 1 ? state.sheet.page1_callouts : state.sheet.page2_callouts;
}

function addLinkedCallout() {
  const val = document.getElementById('callout-target-select').value;
  if (!val) {
    toast('Ative pelo menos um file ou material para vincular uma seta.');
    return;
  }
  const [kind, code] = val.split('|');
  getActiveCallouts().push({
    label: code,
    kind,
    ref_code: code,
    x: 0.12 + Math.random() * 0.16,
    y: 0.15 + Math.random() * 0.18,
    tx: 0.42 + Math.random() * 0.16,
    ty: 0.42 + Math.random() * 0.16,
  });
  renderCallouts();
}

function removeCallout(idx) {
  getActiveCallouts().splice(idx, 1);
  renderCallouts();
}

async function saveCurrentShapeAnchors() {
  if (!state.sheet || !state.sheet.shape_id) {
    toast('Nenhum shape vinculado a esta ficha para salvar posições.');
    return;
  }
  try {
    const res = await fetch(`/api/shapes/${state.sheet.shape_id}/anchors`, {
      method: 'PUT',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        page1_callouts: state.sheet.page1_callouts || [],
        page2_callouts: state.sheet.page2_callouts || [],
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao salvar posições.');
    await loadShapes();
    toast('Posições das setas salvas neste Shape! Próximas coleções já abrirão ajustadas.');
  } catch (err) {
    toast(err.message);
  }
}

function renderCallouts() {
  const list = getActiveCallouts();
  const svg = document.getElementById('callout-stage-svg');
  const rect = svg.getBoundingClientRect();
  const W = rect.width || 680;
  const H = rect.height || 390;

  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.innerHTML = list
    .map((co, i) => {
      const color = co.kind === 'material' ? '#D92323' : '#0095D9';
      const lx = co.x * W;
      const ly = co.y * H;
      const tx = co.tx * W;
      const ty = co.ty * H;
      return `
        <g data-co="${i}">
          <line x1="${lx}" y1="${ly}" x2="${tx}" y2="${ty}" stroke="${color}" stroke-width="2" />
          <circle cx="${tx}" cy="${ty}" r="6" fill="${color}" stroke="#fff" stroke-width="2" style="cursor:grab;" data-drag-type="target" data-idx="${i}" />
          <g transform="translate(${lx},${ly})" style="cursor:grab;" data-drag-type="label" data-idx="${i}">
            <rect x="-18" y="-12" width="36" height="24" rx="6" fill="#fff" stroke="${color}" stroke-width="1.8" />
            <text x="0" y="4" text-anchor="middle" font-family="Poppins,sans-serif" font-size="12" font-weight="700" fill="#111">${co.label}</text>
          </g>
        </g>`;
    })
    .join('');

  document.getElementById('callout-list').innerHTML = list
    .map((co, i) => {
      const info = resolveCalloutTargetInfo(co);
      const color = co.kind === 'material' ? '#D92323' : '#0095D9';
      return `
      <div class="callout-chip">
        <div class="callout-chip__thumb">
          ${info.image ? `<img src="${info.image}" alt="${info.title}" />` : `<span style="font-size:0.7rem;color:#999;">${co.label}</span>`}
        </div>
        <div style="flex:1;min-width:0;">
          <div style="display:flex;align-items:center;gap:5px;">
            <span class="callout-dot" style="background:${color};"></span>
            <strong style="color:var(--text-strong);">${co.label}</strong>
            <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${info.title || ''}</span>
          </div>
          ${info.dimensions ? `<div style="font-size:0.7rem;color:var(--clio-orange);font-weight:700;">${info.dimensions}</div>` : ''}
        </div>
        <button type="button" class="btn btn--ghost btn--sm" style="padding:3px 7px;" onclick="removeCallout(${i})">✕</button>
      </div>`;
    })
    .join('');
}

function setupCanvasDragging() {
  const svg = document.getElementById('callout-stage-svg');
  svg.addEventListener('pointerdown', (e) => {
    const target = e.target.closest('[data-drag-type]');
    if (!target) return;
    state.dragging = { idx: Number(target.dataset.idx), type: target.dataset.dragType };
    svg.setPointerCapture(e.pointerId);
  });
  svg.addEventListener('pointermove', (e) => {
    if (!state.dragging) return;
    const rect = svg.getBoundingClientRect();
    const nx = Math.max(0.03, Math.min(0.97, (e.clientX - rect.left) / rect.width));
    const ny = Math.max(0.04, Math.min(0.96, (e.clientY - rect.top) / rect.height));
    const co = getActiveCallouts()[state.dragging.idx];
    if (!co) return;
    if (state.dragging.type === 'label') { co.x = nx; co.y = ny; }
    else { co.tx = nx; co.ty = ny; }
    renderCallouts();
  });
  svg.addEventListener('pointerup', () => { state.dragging = null; });
}

const THERMAL_LINNING_PRESETS = [
  { label: 'Forro Térmico Branco (White)', url: '/storage/assets/thermal_linning/thermal_white.jpg' },
  { label: 'Forro Térmico Cinza (Gray)', url: '/storage/assets/thermal_linning/thermal_gray.jpg' },
];

const FOLE_DEFAULT_IMAGE = '/storage/assets/fole/fole_default.png';

function selectThermalPreset(kind, idx, url) {
  if (!url) return;
  const arr = kind === 'p1' ? state.sheet.page1_slots : state.sheet.applications;
  arr[idx].image = url;
  arr[idx].source_file = '';
  arr[idx].source_clip = null;
  arr[idx].active = true;
  renderSlotsEditors();
  toast('Opção de Thermal Linning aplicada!');
}

function applyDefaultFoleImage(kind, idx) {
  const arr = kind === 'p1' ? state.sheet.page1_slots : state.sheet.applications;
  arr[idx].image = FOLE_DEFAULT_IMAGE;
  arr[idx].source_file = '';
  arr[idx].source_clip = null;
  arr[idx].active = true;
  renderSlotsEditors();
  updateEditorTabCounts();
  toast('Imagem padrão de Fole carregada!');
}

// --- SLOTS (PÁG. 1 E PÁG. 2) ---
function renderSlotsEditors() {
  const renderGrid = (items, containerId, kind) => {
    const container = document.getElementById(containerId);
    container.innerHTML = items
      .map(
        (item, idx) => {
          const isThermal = /THERMAL/i.test(item.title || '');
          const isFole = /FOLE/i.test(item.title || '');
          const thermalSelect = isThermal
            ? `<div class="field">
                <label>Modelo de Thermal Linning</label>
                <select onchange="selectThermalPreset('${kind}', ${idx}, this.value)">
                  <option value="">Selecionar modelo padrão...</option>
                  ${THERMAL_LINNING_PRESETS.map(
                    (p) => `<option value="${p.url}" ${item.image === p.url ? 'selected' : ''}>${p.label}</option>`
                  ).join('')}
                </select>
              </div>`
            : '';
          const foleHelper = isFole
            ? `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:0.75rem;color:var(--text-muted);background:var(--bg-subtle);padding:6px 8px;border-radius:8px;">
                <span>${item.active ? 'Fole ativo (opcional)' : 'Opcional — marque se esta lancheira tiver Fole'}</span>
                ${item.active && item.image !== FOLE_DEFAULT_IMAGE ? `<button type="button" class="btn btn--ghost btn--sm" style="padding:2px 6px;font-size:0.72rem;" onclick="applyDefaultFoleImage('${kind}', ${idx})">Usar foto padrão</button>` : ''}
              </div>`
            : '';
          const switchLabel = isFole
            ? (item.active ? 'Possui Fole' : 'Sem Fole (X)')
            : (item.active ? 'Ativo' : 'Marcado com X');
          return `
        <div class="slot-card ${item.active ? '' : 'is-crossed'}">
          <div class="slot-card__top">
            <span class="slot-code">${item.code}</span>
            <label class="switch">
              <input type="checkbox" ${item.active ? 'checked' : ''} onchange="toggleSlot('${kind}', ${idx}, this.checked)" />
              <span>${switchLabel}</span>
            </label>
          </div>
          <div class="slot-preview">
            ${item.active ? (item.image ? `<img src="${item.image}" alt="${item.title}" />` : '<span style="font-size:0.78rem;color:#999;">Sem imagem</span>') : '<span class="slot-preview__x">✕</span>'}
          </div>
          ${thermalSelect}
          ${foleHelper}
          <div class="field">
            <label>Título</label>
            <input type="text" value="${(item.title || '').replace(/"/g, '&quot;')}" oninput="updateSlotField('${kind}', ${idx}, 'title', this.value)" />
          </div>
          <div style="display:flex;gap:8px;align-items:flex-end;">
            <div class="field" style="flex:1;">
              <label>Medidas</label>
              <input type="text" value="${(item.dimensions || '').replace(/"/g, '&quot;')}" placeholder="ex: 2,3 x 1,9 cm" oninput="updateSlotField('${kind}', ${idx}, 'dimensions', this.value)" />
            </div>
            <label class="btn btn--outline btn--sm" style="margin-bottom:1px;">
              Trocar File
              <input type="file" accept=".png,.jpg,.jpeg,.webp,.pdf,.ai,.svg" hidden onchange="uploadSlotImage('${kind}', ${idx}, this)" />
            </label>
          </div>
        </div>`;
        }
      )
      .join('');
  };
  renderGrid(state.sheet.page1_slots, 'p1-slots-grid', 'p1');
  renderGrid(state.sheet.applications, 'p2-apps-grid', 'p2');
}

function toggleSlot(kind, idx, val) {
  const arr = kind === 'p1' ? state.sheet.page1_slots : state.sheet.applications;
  arr[idx].active = val;
  if (val && /FOLE/i.test(arr[idx].title || '') && !arr[idx].image) {
    arr[idx].image = FOLE_DEFAULT_IMAGE;
    arr[idx].source_file = '';
    arr[idx].source_clip = null;
    toast('Fole ativado com a imagem padrão!');
  }
  renderSlotsEditors();
  updateEditorTabCounts();
}

function updateSlotField(kind, idx, field, val) {
  const arr = kind === 'p1' ? state.sheet.page1_slots : state.sheet.applications;
  arr[idx][field] = val;
}

async function uploadAuxImageFile(file) {
  const fd = new FormData();
  fd.append('file', file);
  const res = await fetch('/api/upload-image', { method: 'POST', headers: apiHeaders(), body: fd });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || 'Erro no upload.');
  return data;
}

async function uploadSlotImage(kind, idx, input) {
  if (!input.files.length) return;
  try {
    const res = await uploadAuxImageFile(input.files[0]);
    const arr = kind === 'p1' ? state.sheet.page1_slots : state.sheet.applications;
    arr[idx].image = res.url;
    arr[idx].source_file = res.vector_url || '';
    arr[idx].source_page = 0;
    arr[idx].source_clip = res.source_clip || null;
    arr[idx].active = true;
    if (res.dimensions && !arr[idx].dimensions) arr[idx].dimensions = res.dimensions;
    renderSlotsEditors();
    toast('File atualizado com sucesso!');
  } catch (err) {
    toast(err.message);
  }
}

// --- COLORS & ZIPPER Y ---
function zipperSvgHTML(fabHex, teethHex) {
  return `
    <svg width="56" height="66" viewBox="0 0 60 72">
      <line x1="12" y1="8" x2="30" y2="36" stroke="${fabHex}" stroke-width="10" stroke-linecap="butt"/>
      <line x1="48" y1="8" x2="30" y2="36" stroke="${fabHex}" stroke-width="10" stroke-linecap="butt"/>
      <line x1="30" y1="36" x2="30" y2="66" stroke="${fabHex}" stroke-width="10" stroke-linecap="butt"/>
      <line x1="13" y1="9" x2="30" y2="36" stroke="${teethHex}" stroke-width="2.5" stroke-dasharray="3 2"/>
      <line x1="47" y1="9" x2="30" y2="36" stroke="${teethHex}" stroke-width="2.5" stroke-dasharray="3 2"/>
      <line x1="30" y1="36" x2="30" y2="65" stroke="${teethHex}" stroke-width="2.5" stroke-dasharray="3 2"/>
    </svg>`;
}

function renderColorwaysEditor() {
  const grid = document.getElementById('colorways-grid');
  const cws = state.sheet.colors.colorways || [];
  grid.innerHTML = cws
    .map(
      (cw, ci) => `
      <div class="colorway-card">
        <div class="colorway-card__head">
          <span>${cw.name}</span>
          <label class="switch" style="color:#fff;">
            <input type="checkbox" ${cw.active ? 'checked' : ''} onchange="toggleColorway(${ci}, this.checked)" />
            <span>${cw.active ? 'Ativa' : 'Vazia'}</span>
          </label>
        </div>
        <div class="colorway-card__body" style="${cw.active ? '' : 'opacity:0.45;pointer-events:none;'}">
          <div style="display:flex;gap:12px;align-items:center;margin-bottom:12px;">
            <div style="width:130px;height:96px;border:1px solid var(--border-subtle);border-radius:10px;background:#fff;padding:6px;display:grid;place-items:center;flex-shrink:0;">
              <img id="cw-preview-img-${ci}" src="${cw.preview_image || ''}" alt="${cw.name}" style="max-width:118px;max-height:84px;object-fit:contain;" />
            </div>
            <div style="display:flex;flex-direction:column;gap:6px;flex:1;">
              <button type="button" class="btn btn--outline btn--sm" onclick="recolorColorwayVector(${ci})">🎨 Colorir Vetor com Pantones</button>
              <label class="btn btn--ghost btn--sm" style="justify-content:flex-start;padding-left:8px;">
                Subir arte colorida pronta
                <input type="file" accept=".png,.jpg,.jpeg,.webp,.pdf,.ai,.svg" hidden onchange="uploadColorwayImage(${ci}, this)" />
              </label>
            </div>
          </div>
          <div class="zipper-preview-box">
            <div id="zipper-svg-${ci}">${zipperSvgHTML(cw.zipper_fabric_hex || '#1D1D1B', cw.zipper_teeth_hex || '#97999B')}</div>
            <div style="flex:1;display:flex;flex-direction:column;gap:6px;">
              <div style="font-size:0.74rem;font-weight:700;color:var(--text-dark);">Zíper Y (Coloração Automática)</div>
              <div style="display:flex;gap:6px;align-items:center;">
                <input type="color" data-zip-color="${ci}-zipper_fabric_hex" value="${cw.zipper_fabric_hex || '#1D1D1B'}" onchange="updateZipper(${ci}, 'zipper_fabric_hex', this.value)" />
                <input type="text" value="${cw.zipper_fabric_pantone || 'PANTONE BLACK C'}" style="flex:1;padding:4px 8px;border:1px solid var(--border-light);border-radius:6px;font-size:0.78rem;" oninput="updateZipper(${ci}, 'zipper_fabric_pantone', this.value)" />
              </div>
              <div style="display:flex;gap:6px;align-items:center;">
                <input type="color" data-zip-color="${ci}-zipper_teeth_hex" value="${cw.zipper_teeth_hex || '#97999B'}" onchange="updateZipper(${ci}, 'zipper_teeth_hex', this.value)" />
                <input type="text" value="${cw.zipper_teeth_pantone || 'PANTONE COOL GRAY 7 C'}" style="flex:1;padding:4px 8px;border:1px solid var(--border-light);border-radius:6px;font-size:0.78rem;" oninput="updateZipper(${ci}, 'zipper_teeth_pantone', this.value)" />
              </div>
            </div>
          </div>
          ${(cw.rows || [])
            .map(
              (r, ri) => `
              <div class="pantone-row">
                <input type="color" data-row-color="${ci}-${ri}" value="${r.hex || '#222222'}" onchange="updateColorRow(${ci}, ${ri}, 'hex', this.value)" />
                <input type="text" value="${(r.pantone || '').replace(/"/g, '&quot;')}" placeholder="PANTONE..." style="padding:6px 8px;border:1px solid var(--border-light);border-radius:6px;font-size:0.8rem;" oninput="updateColorRow(${ci}, ${ri}, 'pantone', this.value)" />
                <input type="text" value="${(r.description || '').replace(/"/g, '&quot;')}" placeholder="Onde aplica..." style="padding:6px 8px;border:1px solid var(--border-light);border-radius:6px;font-size:0.8rem;" oninput="updateColorRow(${ci}, ${ri}, 'description', this.value)" />
                <button type="button" class="btn btn--ghost btn--sm" style="padding:2px;" onclick="removeColorRow(${ci}, ${ri})">✕</button>
              </div>`
            )
            .join('')}
          <button type="button" class="btn btn--outline btn--sm" style="margin-top:6px;" onclick="addColorRow(${ci})">+ Adicionar Pantone</button>
        </div>
      </div>`
    )
    .join('');
}

function toggleColorway(ci, val) {
  state.sheet.colors.colorways[ci].active = val;
  if (val && (!state.sheet.colors.colorways[ci].rows || !state.sheet.colors.colorways[ci].rows.length)) {
    state.sheet.colors.colorways[ci].rows = [{ pantone: 'PANTONE BLACK C', hex: '#1D1D1B', description: '' }];
  }
  renderColorwaysEditor();
  updateEditorTabCounts();
}
function updateZipper(ci, field, val) {
  const cw = state.sheet.colors.colorways[ci];
  cw[field] = val;
  if (field === 'zipper_fabric_pantone' || field === 'zipper_teeth_pantone') {
    const hexField = field === 'zipper_fabric_pantone' ? 'zipper_fabric_hex' : 'zipper_teeth_hex';
    lookupPantoneLive(val, (hex) => {
      cw[hexField] = hex;
      const svgWrap = document.getElementById(`zipper-svg-${ci}`);
      if (svgWrap) svgWrap.innerHTML = zipperSvgHTML(cw.zipper_fabric_hex || '#1D1D1B', cw.zipper_teeth_hex || '#97999B');
      const colorInp = document.querySelector(`[data-zip-color="${ci}-${hexField}"]`);
      if (colorInp) colorInp.value = hex;
    });
  }
  const svgWrap = document.getElementById(`zipper-svg-${ci}`);
  if (svgWrap) svgWrap.innerHTML = zipperSvgHTML(cw.zipper_fabric_hex || '#1D1D1B', cw.zipper_teeth_hex || '#97999B');
}

function updateColorRow(ci, ri, field, val) {
  const row = state.sheet.colors.colorways[ci].rows[ri];
  row[field] = val;
  if (field === 'pantone') {
    lookupPantoneLive(val, (hex) => {
      row.hex = hex;
      const inp = document.querySelector(`[data-row-color="${ci}-${ri}"]`);
      if (inp) inp.value = hex;
    });
  }
}

let _pantoneTimers = {};
function lookupPantoneLive(name, onFound) {
  const key = (name || '').trim();
  if (key.length < 3) return;
  clearTimeout(_pantoneTimers[key]);
  _pantoneTimers[key] = setTimeout(async () => {
    try {
      const res = await fetch(`/api/pantone/lookup?name=${encodeURIComponent(key)}`);
      const data = await res.json();
      if (data.found && data.hex) onFound(data.hex);
    } catch {}
  }, 220);
}
function addColorRow(ci) {
  const rows = state.sheet.colors.colorways[ci].rows;
  if (rows.length >= 5) { toast('Máximo de 5 Pantones por bloco.'); return; }
  rows.push({ pantone: 'PANTONE ', hex: '#F08226', description: '' });
  renderColorwaysEditor();
}
function removeColorRow(ci, ri) {
  state.sheet.colors.colorways[ci].rows.splice(ri, 1);
  renderColorwaysEditor();
}

async function recolorColorwayVector(ci) {
  const cw = state.sheet.colors.colorways[ci];
  const palette = (cw.rows || []).map((r) => r.hex).filter(Boolean);
  if (!palette.length) { toast('Adicione ao menos um Pantone primeiro.'); return; }
  toast('Colorindo vetor com os Pantones...');
  try {
    const res = await fetch('/api/colorize-preview', {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        shape_vector_path: state.sheet.shape_vector_path || '',
        shape_preview_path: state.sheet.technical_drawing_image || '',
        palette,
        color_rows: cw.rows || [],
      }),
    });
    const data = await res.json();
    if (data.preview_url) {
      cw.preview_image = data.preview_url;
      cw.custom_image = false;
      const img = document.getElementById(`cw-preview-img-${ci}`);
      if (img) img.src = `${data.preview_url}?t=${Date.now()}`;
      if (ci === 0) {
        state.sheet.color_distribution_image = data.preview_url;
        state.sheet.color_distribution_vector = data.vector_url || '';
        state.sheet.color_distribution_custom = false;
      }
      toast(`${cw.name} colorida com sucesso!`);
    }
  } catch (err) { toast(err.message); }
}

async function uploadColorwayImage(ci, input) {
  if (!input.files.length) return;
  try {
    const res = await uploadAuxImageFile(input.files[0]);
    state.sheet.colors.colorways[ci].preview_image = res.url;
    state.sheet.colors.colorways[ci].custom_vector = res.vector_url || '';
    state.sheet.colors.colorways[ci].custom_image = true;
    renderColorwaysEditor();
    toast(`Arte da ${state.sheet.colors.colorways[ci].name} atualizada!`);
  } catch (err) { toast(err.message); }
}

// --- AUTO-SAVE RASCUNHO EM LOCALSTORAGE ---
function saveDraft() {
  if (!state.sheet || !state.currentFamilyId) return;
  try {
    syncHeaderFieldsToState();
    localStorage.setItem('clio_draft', JSON.stringify({
      familyId: state.currentFamilyId,
      baseRef: state.currentBaseRef,
      sheet: state.sheet,
      savedAt: new Date().toISOString(),
    }));
  } catch {}
}
setInterval(saveDraft, 8000);

// --- MATERIALS ---
function renderMaterialsEditor() {
  const container = document.getElementById('materials-list');
  let activeCounter = 0;
  container.innerHTML = (state.sheet.materials || [])
    .map((m, idx) => {
      const isActive = m.active !== false;
      const letter = isActive ? String.fromCharCode(65 + activeCounter++) : '—';
      return `
        <div class="material-card ${isActive ? '' : 'is-inactive'}">
          <div style="display:flex;align-items:center;gap:10px;">
            <div class="material-letter">${letter}</div>
            <input type="checkbox" ${isActive ? 'checked' : ''} style="width:17px;height:17px;accent-color:var(--clio-orange);" onchange="toggleMaterial(${idx}, this.checked)" />
          </div>
          <div class="field">
            <label>Descrição do Material</label>
            <input type="text" value="${(m.name || '').replace(/"/g, '&quot;')}" oninput="updateMaterialName(${idx}, this.value)" />
          </div>
          <div class="material-thumbs">
            ${(m.images || []).map((im) => `<img src="${im}" alt="${m.name}" />`).join('')}
            <label class="btn btn--outline btn--sm" style="align-self:center;">
              + Foto
              <input type="file" accept=".png,.jpg,.jpeg,.webp" hidden onchange="uploadMaterialPhoto(${idx}, this)" />
            </label>
          </div>
        </div>`;
    })
    .join('');
}

function toggleMaterial(idx, val) { state.sheet.materials[idx].active = val; renderMaterialsEditor(); updateEditorTabCounts(); }
function updateMaterialName(idx, val) { state.sheet.materials[idx].name = val; }
async function uploadMaterialPhoto(idx, input) {
  if (!input.files.length) return;
  try {
    const res = await uploadAuxImageFile(input.files[0]);
    state.sheet.materials[idx].images = state.sheet.materials[idx].images || [];
    state.sheet.materials[idx].images.push(res.url);
    renderMaterialsEditor();
    toast('Foto do material adicionada!');
  } catch (err) { toast(err.message); }
}

// ============================================================================
// VALIDATION POPUP & GENERATION
// ============================================================================
async function attemptGenerateSheet(ignoreWarnings = false) {
  syncHeaderFieldsToState();
  toast(ignoreWarnings ? 'Gerando PDF editável e .AI...' : 'Validando diretrizes da ficha...');
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/generate-sheet`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ sheet: state.sheet, ignore_warnings: ignoreWarnings }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao gerar ficha.');

    if (data.blocked_by_warnings) {
      state.lastWarnings = data.warnings || [];
      openWarningsModal(state.lastWarnings);
      return;
    }

    closeWarningsModal();
    showExportResult(data);
  } catch (err) {
    toast(err.message);
  }
}

function openWarningsModal(warnings) {
  document.getElementById('warnings-list').innerHTML = warnings
    .map(
      (w, idx) => `
      <div class="warning-item" id="warn-card-${idx}">
        <div class="warning-item__cat">${w.category}</div>
        <div class="warning-item__title">${w.title}</div>
        <p class="warning-item__msg">${w.message}</p>
        <div class="warning-item__actions">
          <button type="button" class="btn btn--primary btn--sm" onclick="applyWarningFix(${idx})">${w.action_label || 'Corrigir'}</button>
          <button type="button" class="btn btn--outline btn--sm" onclick="dismissWarningCard(${idx})">Ignorar</button>
        </div>
      </div>`
    )
    .join('');
  document.getElementById('warnings-modal').classList.add('is-open');
}
function closeWarningsModal() { document.getElementById('warnings-modal').classList.remove('is-open'); }
function dismissWarningCard(idx) { const el = document.getElementById(`warn-card-${idx}`); if (el) el.style.display = 'none'; }

function applyWarningFix(idx) {
  const w = state.lastWarnings[idx];
  if (!w) return;
  if (w.suggested_action === 'disable_material') {
    state.sheet.materials[w.target_index].active = false;
    renderMaterialsEditor();
    toast('Material desativado.');
  } else if (w.suggested_action === 'cross_p1_slot') {
    state.sheet.page1_slots[w.target_index].active = false;
    renderSlotsEditors();
    toast('Quadro marcado com X.');
  } else if (w.suggested_action === 'cross_app_slot') {
    state.sheet.applications[w.target_index].active = false;
    renderSlotsEditors();
    toast('Aplicação marcada com X.');
  } else if (w.suggested_action === 'fix_color_desc') {
    const row = state.sheet.colors.colorways[w.target_colorway].rows[w.target_row];
    row.description = (row.description || '').replace(/BACKPACK/gi, w.replacement_item);
    renderColorwaysEditor();
    toast(`Descrição atualizada para ${w.replacement_item}.`);
  } else if (w.suggested_action === 'translate_pt_en') {
    closeWarningsModal();
    runGlossaryCheck();
    return;
  } else if (w.suggested_action === 'goto_tab_1') { closeWarningsModal(); switchEditorTab(1); return; }
  else if (w.suggested_action === 'goto_tab_2') { closeWarningsModal(); switchEditorTab(2); return; }
  dismissWarningCard(idx);
}
function ignoreAndGenerate() { attemptGenerateSheet(true); }

// ============================================================================
// PRÉ-VISUALIZAÇÃO AO VIVO & GLOSSÁRIO PT -> EN
// ============================================================================
async function openLivePreview() {
  if (!state.sheet) return;
  syncHeaderFieldsToState();
  toast('Montando pré-visualização da ficha...');
  try {
    const res = await fetch('/api/sheets/preview', {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ sheet: state.sheet }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao gerar pré-visualização.');
    document.getElementById('preview-modal-title').textContent = `Pré-visualização — ${state.sheet.header.reference} (${state.sheet.header.item})`;
    document.getElementById('live-preview-iframe').src = `${data.pdf_url}?t=${Date.now()}`;
    document.getElementById('preview-sheet-modal').classList.add('is-open');
  } catch (err) {
    toast(err.message);
  }
}

function closeLivePreview() {
  document.getElementById('preview-sheet-modal').classList.remove('is-open');
}

async function runGlossaryCheck() {
  if (!state.sheet) return;
  syncHeaderFieldsToState();
  toast('Verificando termos em português...');
  try {
    const res = await fetch('/api/glossary/translate-sheet', {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ sheet: state.sheet }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao verificar glossário.');
    if (!data.changes_count) {
      toast('Tudo padronizado em inglês técnico! Nenhum termo em português encontrado.');
      return;
    }
    state.pendingGlossarySheet = data.sheet;
    document.getElementById('glossary-changes-list').innerHTML = (data.changes || [])
      .map(
        (c) => `
        <div style="background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:10px;padding:10px 12px;font-size:0.82rem;">
          <div style="font-size:0.72rem;font-weight:700;color:var(--clio-orange);text-transform:uppercase;">${c.location}</div>
          <div style="margin-top:4px;">
            <span style="color:var(--text-muted);text-decoration:line-through;">${c.original}</span>
            <span style="margin:0 6px;font-weight:700;">→</span>
            <strong style="color:var(--success);">${c.translated}</strong>
          </div>
        </div>`
      )
      .join('');
    document.getElementById('btn-apply-glossary').textContent = `Aplicar ${data.changes_count} Tradução(ões)`;
    document.getElementById('glossary-modal').classList.add('is-open');
  } catch (err) {
    toast(err.message);
  }
}

function applyGlossaryTranslations() {
  if (!state.pendingGlossarySheet) return;
  state.sheet = state.pendingGlossarySheet;
  state.pendingGlossarySheet = null;
  populateEditorFromSheet();
  closeGlossaryModal();
  toast('Termos padronizados para inglês técnico Clio!');
}

function closeGlossaryModal() {
  document.getElementById('glossary-modal').classList.remove('is-open');
}

function showExportResult(data) {
  state.lastExportedRef = data.reference;
  state.activeSheetVersionNum = data.version_num || 1;
  if (data.modification_date && state.sheet && state.sheet.header) {
    state.sheet.header.modification_date = data.modification_date;
  }

  // Atualiza status na fila de lote, se ativa
  if (state.batchQueue && state.batchQueue.length) {
    const qItem = state.batchQueue.find(
      (q) => q.id === data.sheet_id || q.id === state.activeBatchSheetId || q.reference === data.reference
    );
    if (qItem) qItem.status = 'generated';
    renderBatchQueueBar();
  }

  const envioTag = data.envio_label ? ` (${data.envio_label})` : '';
  document.getElementById('export-title').textContent = `Ficha ${data.reference}${envioTag} Gerada!`;
  const diffNote = data.change_summary ? ` • ${data.change_summary}` : '';
  document.getElementById('export-subtitle').textContent = `Salva em ${state.currentBaseRef}/${data.reference}/ — editável no Adobe Illustrator${diffNote}.`;
  document.getElementById('export-pdf-preview').src = `${data.pdf_url}?t=${Date.now()}`;
  document.getElementById('dl-pdf').href = data.download_pdf;
  document.getElementById('dl-ai').href = data.download_ai;
  const dlSvg = document.getElementById('dl-svg');
  if (dlSvg) dlSvg.href = data.download_svg || `/api/download/sheet/${data.sheet_id}/svg`;
  document.getElementById('dl-files-zip').href = data.download_files_zip;
  document.getElementById('dl-zip').href = data.download_zip;

  const ds = data.drive_sync || {};
  document.getElementById('export-drive-status').innerHTML = ds.synced
    ? `<strong style="color:var(--success);">☁️ Enviado para o Google Drive!</strong> <a href="${ds.file_url}" target="_blank">Abrir ↗</a>`
    : `<strong>Registro Drive:</strong> ${ds.reason || 'Salvo localmente.'} <a href="${ds.folder_url || '#'}" target="_blank">Pasta Drive ↗</a>`;

  const nextBtn = document.getElementById('btn-step4-next');
  const nextPending = (state.batchQueue || []).find((q) => q.status !== 'generated');
  if (nextBtn) {
    nextBtn.textContent = nextPending
      ? `Próximo da Fila: ${nextPending.reference} (${nextPending.item_name}) →`
      : '+ Desmembrar Próximo Produto →';
  }

  goStep(4);
  state.hasUnsavedEdits = false;
  try { localStorage.removeItem('clio_draft'); } catch {}
  toast(`Ficha ${data.reference} pronta para download!`);
}

function handleStep4Next() {
  const nextPending = (state.batchQueue || []).find((q) => q.status !== 'generated');
  if (nextPending) {
    openBatchQueueItem(nextPending.id);
    return;
  }
  goStep(2);
}

// ============================================================================
// FAMILIES VIEW
// ============================================================================
async function loadFamiliesView() {
  const res = await fetch('/api/families');
  const data = await res.json();
  const container = document.getElementById('families-container');
  const fams = data.families || [];
  if (!fams.length) {
    container.innerHTML = `<p style="color:var(--text-muted);">Nenhuma família criada ainda. Suba a primeira Ficha Mãe na aba "Nova Ficha".</p>`;
    return;
  }
  container.innerHTML = fams
    .map(
      (f) => `
      <div class="family-card">
        <div class="family-card__top">
          <div>
            <span class="badge badge--orange">Pasta ${escapeHtml(f.base_ref)}/</span>
            <h3 style="margin-top:4px;">${escapeHtml(f.base_ref)} — ${escapeHtml(f.series || '')} (${escapeHtml(f.collection || '')})</h3>
            <small style="color:var(--text-muted);">Designer: ${escapeHtml(f.designer || '-')} • Responsável: ${escapeHtml(f.responsible || '-')}</small>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button class="btn btn--primary btn--sm" onclick="openFamilyToDissect(${f.id})">+ Desmembrar</button>
            <a class="btn btn--outline btn--sm" href="/api/download/family/${f.id}/files-zip">Pasta files/ (.ZIP)</a>
            <a class="btn btn--dark btn--sm" href="/api/download/family/${f.id}/zip">Família (.ZIP)</a>
            <button class="btn btn--ghost btn--sm" style="color:var(--danger);" onclick="deleteFamily(${f.id}, '${escapeJsArg(f.base_ref)}')">Excluir</button>
          </div>
        </div>
        <div class="folder-tree">
          ${(f.sheets || [])
            .map(
              (s) => `
              <div class="folder-item">
                <div class="folder-item__ref">
                  <span>${escapeHtml(s.reference)}</span>
                  <span class="badge ${s.status === 'mother' ? 'badge--dark' : s.status === 'draft' ? 'badge--orange' : 'badge--green'}">${s.status === 'mother' ? 'Ficha Mãe' : s.status === 'draft' ? 'Rascunho' : `ENVIO ${String(s.version_num || 1).padStart(2, '0')}`}</span>
                </div>
                <div style="font-size:0.8rem;color:var(--text-muted);">${escapeHtml(s.item_name)} • ${escapeHtml(s.size || '')}</div>
                <div style="display:flex;gap:6px;margin-top:4px;flex-wrap:wrap;">
                  ${s.status === 'generated' ? `<a class="btn btn--primary btn--sm" style="padding:4px 10px;font-size:0.74rem;" href="/api/download/sheet/${s.id}/svg" download>.SVG</a>` : ''}
                  ${s.ai_path ? `<a class="btn btn--outline btn--sm" style="padding:4px 10px;font-size:0.74rem;" href="/api/download/sheet/${s.id}/ai" download>.AI</a>` : ''}
                  ${s.pdf_path ? `<a class="btn btn--outline btn--sm" style="padding:4px 10px;font-size:0.74rem;" href="/api/download/sheet/${s.id}/pdf" download>PDF</a>` : ''}
                  ${s.status === 'generated' ? `<button class="btn btn--outline btn--sm" style="padding:4px 10px;font-size:0.74rem;" onclick="openVersionsModal(${s.id}, ${f.id}, '${escapeJsArg(f.base_ref)}')">Histórico</button>` : ''}
                  ${s.status !== 'mother' ? `<button class="btn btn--ghost btn--sm" style="padding:4px 10px;font-size:0.74rem;" onclick="reopenSheetInEditor(${s.id}, ${f.id}, '${escapeJsArg(f.base_ref)}')">Editar</button>` : ''}
                  ${s.status !== 'mother' ? `<button class="btn btn--ghost btn--sm" style="padding:4px 8px;font-size:0.74rem;color:var(--danger);" onclick="deleteSheet(${s.id}, '${escapeJsArg(s.reference)}')">✕</button>` : ''}
                </div>
              </div>`
            )
            .join('')}
        </div>
      </div>`
    )
    .join('');
}

async function openFamilyToDissect(familyId) {
  const res = await fetch(`/api/families/${familyId}`);
  const data = await res.json();
  state.currentFamilyId = data.family.id;
  state.currentBaseRef = data.family.base_ref;
  state.motherData = data.family.mother_data;
  state.batchQueue = [];
  state.activeBatchSheetId = null;
  renderBatchQueueBar();
  switchView('wizard');
  goStep(2);
}

async function reopenSheetInEditor(sheetId, familyId, baseRef) {
  const res = await fetch(`/api/sheets/${sheetId}`);
  const data = await res.json();
  state.currentFamilyId = familyId;
  state.currentBaseRef = baseRef;
  state.sheet = data.sheet;
  state.batchQueue = [];
  state.activeBatchSheetId = sheetId;
  state.activeSheetVersionNum = data.status === 'generated' ? (data.version_num || 1) : 0;
  renderBatchQueueBar();
  switchView('wizard');
  populateEditorFromSheet();
  goStep(3);
  switchEditorTab(1);
}

async function openVersionsModal(sheetId, familyId, baseRef) {
  state.versionsModalContext = { sheetId, familyId, baseRef };
  try {
    const res = await fetch(`/api/sheets/${sheetId}/versions`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao carregar histórico.');
    const sh = data.sheet || {};
    document.getElementById('versions-modal-title').textContent = `Histórico — ${sh.reference || ''} (${sh.item_name || ''})`;
    const versions = data.versions || [];
    const list = document.getElementById('versions-list');
    if (!versions.length) {
      list.innerHTML = `<p style="color:var(--text-muted);font-size:0.84rem;">Esta ficha foi gerada antes do sistema de versionamento. Ao editar e gerar novamente, o ENVIO 02 já ficará salvo aqui.</p>`;
    } else {
      list.innerHTML = versions
        .map(
          (v) => `
          <div style="background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:10px;padding:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <div>
                <span class="badge badge--orange">${escapeHtml(v.envio_label)}</span>
                <strong style="margin-left:6px;font-size:0.86rem;">v${v.version_num}</strong>
                <span style="font-size:0.74rem;color:var(--text-muted);margin-left:8px;">${escapeHtml((v.created_at || '').replace('T', ' ').slice(0, 16))} • ${escapeHtml(v.created_by || 'guest')}</span>
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <a class="btn btn--primary btn--sm" style="padding:4px 10px;font-size:0.74rem;" href="${v.download_svg || `/api/download/version/${v.id}/svg`}" download>.SVG</a>
                <a class="btn btn--outline btn--sm" style="padding:4px 10px;font-size:0.74rem;" href="${v.download_ai}" download>.AI</a>
                <a class="btn btn--outline btn--sm" style="padding:4px 10px;font-size:0.74rem;" href="${v.download_pdf}" download>PDF</a>
                <button type="button" class="btn btn--dark btn--sm" style="padding:4px 10px;font-size:0.74rem;" onclick="restoreSheetVersion(${sheetId}, ${v.id})">Restaurar</button>
              </div>
            </div>
            <div style="margin-top:6px;font-size:0.8rem;color:var(--text-secondary);">${escapeHtml(v.change_summary || 'Sem notas de alteração')}</div>
          </div>`
        )
        .join('');
    }
    document.getElementById('versions-modal').classList.add('is-open');
  } catch (err) {
    toast(err.message);
  }
}

function closeVersionsModal() {
  document.getElementById('versions-modal').classList.remove('is-open');
}

async function restoreSheetVersion(sheetId, versionId) {
  try {
    const res = await fetch(`/api/sheets/${sheetId}/versions/${versionId}/restore`, {
      method: 'POST',
      headers: apiHeaders(),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao restaurar versão.');
    const ctx = state.versionsModalContext || {};
    state.currentFamilyId = ctx.familyId || state.currentFamilyId;
    state.currentBaseRef = ctx.baseRef || state.currentBaseRef;
    state.sheet = data.sheet;
    state.batchQueue = [];
    state.activeBatchSheetId = sheetId;
    state.activeSheetVersionNum = data.version_num || 1;
    closeVersionsModal();
    renderBatchQueueBar();
    switchView('wizard');
    populateEditorFromSheet();
    goStep(3);
    switchEditorTab(1);
    toast(`${data.envio_label} carregado no editor! Ao gerar, salvará como nova revisão.`);
  } catch (err) {
    toast(err.message);
  }
}

function handleProtectedError(res, data, fallbackMsg = 'Erro na operação.') {
  const detail = (data && data.detail) || fallbackMsg;
  toast(detail);
  if (res && (res.status === 401 || res.status === 403) && !state.user) {
    openLoginModal();
  }
}

async function deleteFamily(familyId, baseRef) {
  if (!confirm(`Tem certeza que deseja excluir toda a família ${baseRef} e suas fichas?`)) return;
  const res = await fetch(`/api/families/${familyId}`, { method: 'DELETE', headers: apiHeaders() });
  const data = await res.json().catch(() => ({}));
  if (res.ok) {
    toast(`Família ${baseRef} excluída.`);
    loadFamiliesView();
  } else {
    handleProtectedError(res, data, 'Erro ao excluir família.');
  }
}

async function deleteSheet(sheetId, ref) {
  if (!confirm(`Excluir a ficha ${ref}?`)) return;
  const res = await fetch(`/api/sheets/${sheetId}`, { method: 'DELETE', headers: apiHeaders() });
  const data = await res.json().catch(() => ({}));
  if (res.ok) {
    toast(`Ficha ${ref} excluída.`);
    loadFamiliesView();
  } else {
    handleProtectedError(res, data, 'Erro ao excluir ficha.');
  }
}

async function loadDefaultAssets() {
  const res = await fetch('/api/default-assets');
  const data = await res.json();
  const grid = document.getElementById('default-assets-grid');
  const assets = data.assets || [];
  if (!assets.length) {
    grid.innerHTML = `<p style="color:var(--text-muted);font-size:0.84rem;">Nenhum asset padrão cadastrado ainda. Use o formulário acima para cadastrar Thermal Linning, Fole, Interior do Estojo, etc.</p>`;
    return;
  }
  grid.innerHTML = assets
    .map(
      (a) => `
      <div class="file-asset-card">
        <div class="file-asset-card__img"><img src="${a.image_url}" alt="${a.title}" /></div>
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="badge badge--orange">${a.product_type} • ${a.slot_code}</span>
          <button type="button" class="btn btn--ghost btn--sm" style="padding:2px 6px;color:var(--danger);" onclick="deleteDefaultAsset(${a.id})">✕</button>
        </div>
        <div class="file-asset-card__title">${a.title}</div>
        ${a.dimensions ? `<div class="file-asset-card__dim">${a.dimensions}</div>` : ''}
      </div>`
    )
    .join('');
}

async function deleteDefaultAsset(id) {
  const res = await fetch(`/api/default-assets/${id}`, { method: 'DELETE', headers: apiHeaders() });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) return handleProtectedError(res, data, 'Erro ao remover asset padrão.');
  loadDefaultAssets();
  toast('Asset padrão removido.');
}

// ============================================================================
// BIBLIOTECA & REGRAS (SUB-TABS: SHAPES, ASSETS, MATERIAIS, REGRAS)
// ============================================================================
function switchLibTab(tabName) {
  state.currentLibTab = tabName;
  document.querySelectorAll('#view-shapes .editor-tab').forEach((t) => t.classList.remove('is-active'));
  document.querySelectorAll('#view-shapes .editor-pane').forEach((p) => p.classList.remove('is-active'));
  const btn = document.querySelector(`#view-shapes .editor-tab[data-libtab="${tabName}"]`);
  if (btn) btn.classList.add('is-active');
  const pane = document.getElementById(`libtab-${tabName}`);
  if (pane) pane.classList.add('is-active');

  if (tabName === 'shapes') renderLibraryShapes();
  if (tabName === 'defaults') loadDefaultAssets();
  if (tabName === 'materials') loadMaterialLibrary();
  if (tabName === 'rules') loadProductRules();
}

async function loadMaterialLibrary() {
  const grid = document.getElementById('material-library-grid');
  if (!grid) return;
  try {
    const res = await fetch('/api/material-library');
    const data = await res.json();
    const mats = data.materials || [];
    if (!mats.length) {
      grid.innerHTML = `<p style="color:var(--text-muted);font-size:0.84rem;">Nenhum material cadastrado ainda. Adicione tecidos como CRINKLE, POLIESTER 600D, PU ou DOUBLE MESH acima para preenchimento automático na Página 4.</p>`;
      return;
    }
    grid.innerHTML = mats
      .map(
        (m) => `
        <div class="file-asset-card">
          <div class="file-asset-card__img"><img src="${m.image_url}" alt="${m.material_name}" /></div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
            <span class="badge badge--dark">Material</span>
            <button type="button" class="btn btn--ghost btn--sm" style="padding:2px 6px;color:var(--danger);" onclick="deleteMaterialLibraryItem(${m.id})">✕</button>
          </div>
          <div class="file-asset-card__title">${m.material_name}</div>
          ${m.keywords ? `<div class="file-asset-card__dim" style="color:var(--text-muted);font-weight:500;">${m.keywords}</div>` : ''}
        </div>`
      )
      .join('');
  } catch (err) {
    toast(err.message);
  }
}

async function deleteMaterialLibraryItem(id) {
  if (!confirm('Remover este material da biblioteca?')) return;
  const res = await fetch(`/api/material-library/${id}`, { method: 'DELETE', headers: apiHeaders() });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) return handleProtectedError(res, data, 'Erro ao remover material.');
  loadMaterialLibrary();
  toast('Material removido da biblioteca.');
}

async function loadProductRules() {
  const container = document.getElementById('product-rules-list');
  if (!container) return;
  try {
    const res = await fetch('/api/product-rules');
    const data = await res.json();
    const rules = data.rules || [];
    container.innerHTML = rules
      .map(
        (r) => `
        <div style="background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:12px;padding:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px;flex-wrap:wrap;">
            <div>
              <strong style="font-size:0.96rem;color:var(--text-strong);">${r.label_pt}</strong>
              <span class="badge badge--dark" style="margin-left:6px;">${r.name}</span>
            </div>
            <button type="button" class="btn btn--primary btn--sm" onclick="saveProductRule('${r.product_type}')">Salvar Regra</button>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Quadros marcados com X automaticamente (vírgula)</label>
              <input type="text" id="rule-cross-${r.product_type}" value="${(r.auto_cross_slots || []).join(', ').replace(/"/g, '&quot;')}" placeholder="Ex: PLASTIC BUCKLE, LUGGAGE STRAP" />
            </div>
            <div class="field">
              <label>Materiais desativados automaticamente (vírgula)</label>
              <input type="text" id="rule-mats-${r.product_type}" value="${(r.auto_disable_materials || []).join(', ').replace(/"/g, '&quot;')}" placeholder="Ex: DOUBLE MESH, SPECIAL MESH" />
            </div>
            <div class="field">
              <label>Substitui "BACKPACK" na Pág. 3 por</label>
              <input type="text" id="rule-rep-${r.product_type}" value="${(r.color_item_replacement || '').replace(/"/g, '&quot;')}" placeholder="Ex: LUNCHBAG" />
            </div>
            <div class="field">
              <label>Proporção sugerida de medidas (ex: 0.80 = 80%)</label>
              <input type="number" step="0.05" min="0.4" max="1.5" id="rule-scale-${r.product_type}" value="${Number(r.scale_factor || 1).toFixed(2)}" />
            </div>
          </div>
        </div>`
      )
      .join('');
  } catch (err) {
    toast(err.message);
  }
}

async function saveProductRule(productType) {
  const splitCsv = (id) =>
    (document.getElementById(id).value || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);

  const payload = {
    auto_cross_slots: splitCsv(`rule-cross-${productType}`),
    auto_disable_materials: splitCsv(`rule-mats-${productType}`),
    color_item_replacement: (document.getElementById(`rule-rep-${productType}`).value || '').trim(),
    scale_factor: parseFloat(document.getElementById(`rule-scale-${productType}`).value) || 1.0,
  };
  try {
    const res = await fetch(`/api/product-rules/${productType}`, {
      method: 'PUT',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return handleProtectedError(res, data, 'Erro ao salvar regra.');
    toast('Regra salva! Já será aplicada nos próximos desmembramentos.');
  } catch (err) {
    toast(err.message);
  }
}

// ============================================================================
// SHAPES, AUTH & FORMS
// ============================================================================
function renderLibraryShapes() {
  const pMap = {};
  (state.productTypes || []).forEach((p) => (pMap[p.id] = p.label_pt));
  document.getElementById('library-shapes-grid').innerHTML = state.shapes
    .map(
      (s) => `
      <div class="shape-card" style="cursor:default;">
        <div class="shape-card__img"><img src="${escapeHtml(s.preview_url)}?t=${Date.now()}" alt="${escapeHtml(s.name)}" /></div>
        <div class="shape-card__body" style="flex-direction:column;align-items:stretch;gap:10px;">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
            <div style="min-width:0;">
              <div class="shape-card__title" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(s.name)}</div>
              <small style="color:var(--text-muted);">${escapeHtml(pMap[s.product_type] || s.product_type)}</small>
              ${shapeHasSavedAnchors(s) ? '<div style="font-size:0.68rem;font-weight:700;color:var(--success);margin-top:2px;">🎯 Setas salvas</div>' : ''}
            </div>
            <span class="shape-card__ext">${escapeHtml(s.file_ext)}</span>
          </div>
          <div style="display:flex;gap:6px;border-top:1px solid var(--border-subtle);padding-top:8px;">
            <button type="button" class="btn btn--outline btn--sm" style="flex:1;padding:6px 10px;" onclick="openEditShapeModal(${s.id})">Editar</button>
            <button type="button" class="btn btn--ghost btn--sm" style="padding:6px 10px;color:var(--danger);" onclick="deleteShape(${s.id}, '${escapeJsArg(s.name)}')">Excluir</button>
          </div>
        </div>
      </div>`
    )
    .join('');
}

function openUploadShapeModal() {
  document.getElementById('shape-edit-id').value = '';
  document.getElementById('shape-modal-title').textContent = 'Carregar Novo Shape';
  document.getElementById('shape-submit-btn').textContent = 'Salvar no Banco';
  document.getElementById('shape-name-input').value = '';
  document.getElementById('shape-type-select').value = state.selectedProductType;
  document.getElementById('shape-file-input').value = '';
  document.getElementById('shape-file-input').required = true;
  document.getElementById('shape-file-label').textContent = 'Arquivo (.AI, .PDF, .SVG ou .PNG)';
  document.getElementById('shape-edit-preview-wrap').style.display = 'none';
  document.getElementById('shape-modal').classList.add('is-open');
}

function openEditShapeModal(shapeId) {
  const s = state.shapes.find((x) => x.id === shapeId);
  if (!s) return;
  document.getElementById('shape-edit-id').value = String(s.id);
  document.getElementById('shape-modal-title').textContent = 'Editar Shape';
  document.getElementById('shape-submit-btn').textContent = 'Salvar Alterações';
  document.getElementById('shape-name-input').value = s.name || '';
  document.getElementById('shape-type-select').value = s.product_type || 'lunchbag';
  document.getElementById('shape-file-input').value = '';
  document.getElementById('shape-file-input').required = false;
  document.getElementById('shape-file-label').textContent = 'Trocar Arquivo / Imagem (Opcional)';
  document.getElementById('shape-edit-preview-img').src = `${s.preview_url}?t=${Date.now()}`;
  document.getElementById('shape-edit-preview-wrap').style.display = 'block';
  document.getElementById('shape-modal').classList.add('is-open');
}

async function deleteShape(shapeId, shapeName) {
  if (!confirm(`Excluir o shape "${shapeName}"?`)) return;
  try {
    const res = await fetch(`/api/shapes/${shapeId}`, { method: 'DELETE', headers: apiHeaders() });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return handleProtectedError(res, data, 'Erro ao excluir shape.');
    if (state.selectedShapeId === shapeId) state.selectedShapeId = null;
    await loadShapes();
    renderLibraryShapes();
    renderStep2Shapes();
    toast(`Shape "${shapeName}" excluído.`);
  } catch (err) {
    toast(err.message);
  }
}
function closeUploadShapeModal() { document.getElementById('shape-modal').classList.remove('is-open'); }
function openLoginModal() { document.getElementById('login-modal').classList.add('is-open'); }
function closeLoginModal() { document.getElementById('login-modal').classList.remove('is-open'); }

async function doLogout() {
  await fetch('/api/auth/logout', { method: 'POST', headers: apiHeaders() });
  state.token = '';
  state.user = null;
  localStorage.removeItem('clio_token');
  updateAuthUI();
  closeLoginModal();
  toast('Sessão encerrada.');
}

async function refreshAdminUsersView() {
  const isAdmin = state.user && state.user.role === 'admin';
  document.getElementById('admin-users-panel').style.display = isAdmin ? 'block' : 'none';
  document.getElementById('admin-locked-msg').style.display = isAdmin ? 'none' : 'block';
  if (!isAdmin) return;
  const res = await fetch('/api/users', { headers: apiHeaders() });
  if (!res.ok) return;
  const data = await res.json();
  document.getElementById('users-table-body').innerHTML = (data.users || [])
    .map(
      (u) => `
      <tr>
        <td><strong>${u.username}</strong></td>
        <td>${u.full_name}</td>
        <td>${u.email || '-'}</td>
        <td><span class="badge ${u.role === 'admin' ? 'badge--orange' : 'badge--dark'}">${u.role}</span></td>
        <td>${u.active ? 'Ativo' : 'Desativado'}</td>
        <td>
          ${u.username !== 'admin' ? `<button class="btn btn--outline btn--sm" onclick="toggleUserActive(${u.id}, ${u.active ? 'false' : 'true'})">${u.active ? 'Desativar' : 'Ativar'}</button>` : '-'}
        </td>
      </tr>`
    )
    .join('');
}

async function toggleUserActive(id, active) {
  await fetch(`/api/users/${id}`, {
    method: 'PATCH',
    headers: apiHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ active }),
  });
  refreshAdminUsersView();
  toast('Status atualizado.');
}

function setupForms() {
  document.getElementById('upload-shape-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const editId = document.getElementById('shape-edit-id').value.trim();
    const fd = new FormData();
    fd.append('name', document.getElementById('shape-name-input').value.trim());
    fd.append('product_type', document.getElementById('shape-type-select').value);
    const fileInp = document.getElementById('shape-file-input');
    if (fileInp.files.length) fd.append('file', fileInp.files[0]);

    toast(editId ? 'Atualizando shape...' : 'Salvando shape no banco...');
    try {
      const url = editId ? `/api/shapes/${editId}` : '/api/shapes';
      const method = editId ? 'PUT' : 'POST';
      const res = await fetch(url, { method, headers: apiHeaders(), body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Erro ao salvar shape.');
      await loadShapes();
      state.selectedShapeId = data.shape.id;
      renderStep2Shapes();
      renderLibraryShapes();
      closeUploadShapeModal();
      e.target.reset();
      toast(editId ? `Shape "${data.shape.name}" atualizado!` : `Shape "${data.shape.name}" salvo!`);
    } catch (err) { toast(err.message); }
  });

  document.getElementById('canvas-img-upload').addEventListener('change', async (e) => {
    if (!e.target.files.length) return;
    try {
      const res = await uploadAuxImageFile(e.target.files[0]);
      if (state.calloutPage === 1) {
        state.sheet.technical_drawing_image = res.url;
        state.sheet.shape_vector_path = res.vector_url || '';
      } else {
        state.sheet.color_distribution_image = res.url;
        state.sheet.color_distribution_vector = res.vector_url || '';
        state.sheet.color_distribution_custom = true;
      }
      setCalloutPage(state.calloutPage);
      toast('Desenho atualizado!');
    } catch (err) { toast(err.message); }
  });

  document.getElementById('similar-sample-upload').addEventListener('change', async (e) => {
    if (!e.target.files.length) return;
    try {
      const res = await uploadAuxImageFile(e.target.files[0]);
      state.sheet.similar_sample_image = res.url;
      document.getElementById('ed-similar-img').src = res.url;
      toast('Similar Sample atualizado!');
    } catch (err) { toast(err.message); }
  });

  document.getElementById('p2-obs-img-upload').addEventListener('change', async (e) => {
    if (!e.target.files.length) return;
    try {
      const res = await uploadAuxImageFile(e.target.files[0]);
      state.sheet.page2_observation_image = res.url;
      document.getElementById('ed-p2-obs-img').src = res.url;
      toast('Imagem atualizada!');
    } catch (err) { toast(err.message); }
  });

  document.getElementById('login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          username: document.getElementById('login-user').value.trim(),
          password: document.getElementById('login-pass').value,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Credenciais inválidas.');
      state.token = data.token;
      state.user = data.user;
      localStorage.setItem('clio_token', data.token);
      updateAuthUI();
      closeLoginModal();
      toast(`Bem-vindo, ${data.user.full_name}!`);
    } catch (err) { toast(err.message); }
  });

  document.getElementById('create-user-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const res = await fetch('/api/users', {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          username: document.getElementById('nu-username').value.trim(),
          full_name: document.getElementById('nu-fullname').value.trim(),
          email: document.getElementById('nu-email').value.trim(),
          password: document.getElementById('nu-password').value,
          role: document.getElementById('nu-role').value,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Erro ao criar usuário.');
      e.target.reset();
      refreshAdminUsersView();
      toast(`Usuário ${data.username} criado!`);
    } catch (err) { toast(err.message); }
  });

  document.getElementById('default-asset-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData();
    fd.append('product_type', document.getElementById('da-product-type').value);
    fd.append('slot_code', document.getElementById('da-slot-code').value);
    fd.append('title', document.getElementById('da-title').value.trim());
    fd.append('dimensions', document.getElementById('da-dimensions').value.trim());
    fd.append('file', document.getElementById('da-file').files[0]);
    toast('Salvando asset padrão...');
    try {
      const res = await fetch('/api/default-assets', { method: 'POST', headers: apiHeaders(), body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Erro ao salvar asset padrão.');
      e.target.reset();
      loadDefaultAssets();
      toast('Asset padrão salvo! Será preenchido automaticamente.');
    } catch (err) { toast(err.message); }
  });

  const matLibForm = document.getElementById('material-lib-form');
  if (matLibForm) {
    matLibForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData();
      fd.append('material_name', document.getElementById('ml-name').value.trim());
      fd.append('keywords', document.getElementById('ml-keywords').value.trim());
      fd.append('file', document.getElementById('ml-file').files[0]);
      toast('Salvando material na biblioteca...');
      try {
        const res = await fetch('/api/material-library', { method: 'POST', headers: apiHeaders(), body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Erro ao salvar material.');
        e.target.reset();
        loadMaterialLibrary();
        toast('Material salvo! Fotos faltantes na Pág. 4 serão preenchidas automaticamente.');
      } catch (err) { toast(err.message); }
    });
  }

  const extractInp = document.getElementById('extract-shapes-input');
  if (extractInp) {
    extractInp.addEventListener('change', async () => {
      if (!extractInp.files.length) return;
      const fd = new FormData();
      for (const f of extractInp.files) fd.append('files', f);
      toast(`Extraindo ${extractInp.files.length} shape(s) vetorial(is) das fichas...`);
      try {
        const res = await fetch('/api/shapes/extract-from-sheets', {
          method: 'POST',
          headers: apiHeaders(),
          body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Erro ao extrair shapes.');
        await loadShapes();
        switchLibTab('shapes');
        renderStep2Shapes();
        const errMsg = (data.errors || []).length ? ` (${data.errors.length} com erro)` : '';
        toast(`${data.count || 0} shape(s) extraído(s) e salvo(s) na biblioteca!${errMsg}`);
      } catch (err) {
        toast(err.message);
      } finally {
        extractInp.value = '';
      }
    });
  }

  document.getElementById('drive-config-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData();
    fd.append('folder_id', document.getElementById('drive-folder-input').value.trim());
    const fInput = document.getElementById('drive-creds-input');
    if (fInput.files.length) fd.append('credentials_file', fInput.files[0]);
    try {
      const res = await fetch('/api/settings/drive', { method: 'POST', headers: apiHeaders(), body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) return handleProtectedError(res, data, 'Erro ao salvar.');
      await loadDriveStatus();
      toast('Configurações do Google Drive salvas!');
    } catch (err) { toast(err.message); }
  });
}

// ============================================================================
// BACKUP & RESTORE DO CATÁLOGO (ADMIN)
// ============================================================================
async function downloadCatalogBackup() {
  try {
    const res = await fetch('/api/backup/export', { headers: apiHeaders() });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      return handleProtectedError(res, data, 'Erro ao exportar backup.');
    }
    const blob = await res.blob();
    const disp = res.headers.get('Content-Disposition') || '';
    const m = disp.match(/filename="?([^"]+)"?/);
    const fname = m ? m[1] : `clio_backup_${Date.now()}.zip`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast('Backup baixado com sucesso!');
  } catch (err) {
    toast(err.message);
  }
}

async function restoreCatalogBackup(input) {
  if (!input.files || !input.files.length) return;
  if (!confirm('Restaurar este backup vai substituir o banco atual e atualizar shapes/materiais. Continuar?')) {
    input.value = '';
    return;
  }
  const fd = new FormData();
  fd.append('file', input.files[0]);
  try {
    const res = await fetch('/api/backup/restore', { method: 'POST', headers: apiHeaders(), body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return handleProtectedError(res, data, 'Erro ao restaurar backup.');
    await Promise.all([loadShapes(), loadDriveStatus()]);
    renderStep2Shapes();
    toast(`Backup restaurado! (${data.restored_files || 0} arquivo(s) recuperado(s))`);
  } catch (err) {
    toast(err.message);
  } finally {
    input.value = '';
  }
}

// ============================================================================
// PROPAGAR ALTERAÇÕES PARA TODA A FAMÍLIA (BLOCO 3 — IDEIA 2)
// ============================================================================
const PROPAGATE_HEADER_LABELS = [
  ['collection', 'Collection'],
  ['series', 'Series'],
  ['designer', 'Designer'],
  ['designer_file', 'Designer File'],
  ['responsible', 'Responsible'],
  ['date', 'Date'],
  ['modification_date', 'Modification Date'],
  ['approved_by', 'Approved by'],
  ['sent_to_china', 'Sent to china'],
];

async function openPropagateModal() {
  if (!state.sheet || !state.currentFamilyId) {
    toast('Abra uma ficha de uma família primeiro.');
    return;
  }
  if (typeof syncEditorToSheet === 'function') syncEditorToSheet();

  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}`, { headers: apiHeaders() });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Erro ao carregar fichas da família.');

    const currentRef = (state.sheet.header && state.sheet.header.reference) || '';
    const allSheets = (data.family && data.family.sheets) || [];
    const siblings = allSheets.filter(
      (s) => s.status !== 'mother' && s.id !== state.activeBatchSheetId && s.reference !== currentRef
    );

    const targetsEl = document.getElementById('prop-targets-list');
    if (!siblings.length) {
      targetsEl.innerHTML = `<span style="font-size:0.84rem;color:var(--text-muted);">Ainda não há outras fichas desmembradas nesta família além de <strong>${escapeHtml(currentRef)}</strong>. Desmembre os demais produtos primeiro para propagar alterações.</span>`;
    } else {
      targetsEl.innerHTML = siblings
        .map(
          (s) => `
          <label style="display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border-radius:8px;border:1px solid var(--border-subtle);background:#fff;font-size:0.82rem;cursor:pointer;">
            <input type="checkbox" class="prop-target-cb" value="${s.id}" checked />
            <strong>${escapeHtml(s.reference)}</strong> <span style="color:var(--text-muted);">${escapeHtml(s.item_name || '')}</span>
          </label>`
        )
        .join('');
    }

    const headerEl = document.getElementById('prop-header-list');
    headerEl.innerHTML = PROPAGATE_HEADER_LABELS.map(([k, lbl]) => {
      const val = (state.sheet.header && state.sheet.header[k]) || '';
      return `
        <label style="display:inline-flex;align-items:center;gap:6px;padding:5px 9px;border-radius:8px;border:1px solid var(--border-subtle);background:#fff;font-size:0.8rem;cursor:pointer;">
          <input type="checkbox" class="prop-header-cb" value="${k}" />
          <span>${escapeHtml(lbl)}${val ? `: <em>${escapeHtml(String(val).slice(0, 18))}</em>` : ''}</span>
        </label>`;
    }).join('');

    const p1El = document.getElementById('prop-p1-list');
    p1El.innerHTML = (state.sheet.page1_slots || [])
      .map(
        (s) => `
        <label style="display:inline-flex;align-items:center;gap:6px;padding:5px 9px;border-radius:8px;border:1px solid var(--border-subtle);background:#fff;font-size:0.8rem;cursor:pointer;">
          <input type="checkbox" class="prop-p1-cb" value="${escapeHtml(s.code)}" />
          <strong>${escapeHtml(s.code)}</strong> <span>${escapeHtml((s.title || (s.active ? 'Ativo' : 'X')).slice(0, 22))}</span>
        </label>`
      )
      .join('');

    const appsEl = document.getElementById('prop-apps-list');
    appsEl.innerHTML = (state.sheet.applications || [])
      .filter((a) => a.title || a.active)
      .map(
        (a) => `
        <label style="display:inline-flex;align-items:center;gap:6px;padding:5px 9px;border-radius:8px;border:1px solid var(--border-subtle);background:#fff;font-size:0.8rem;cursor:pointer;">
          <input type="checkbox" class="prop-app-cb" value="${escapeHtml(a.code)}" />
          <strong>${escapeHtml(a.code)}</strong> <span>${escapeHtml((a.title || 'Aplicação').slice(0, 22))}</span>
        </label>`
      )
      .join('') || `<span style="font-size:0.82rem;color:var(--text-muted);">Nenhuma aplicação ativa nesta ficha.</span>`;

    document.getElementById('prop-colors').checked = false;
    document.getElementById('prop-materials').checked = false;
    document.getElementById('prop-regen').checked = true;
    document.getElementById('propagate-modal').classList.add('is-open');
  } catch (err) {
    toast(err.message);
  }
}

function closePropagateModal() {
  document.getElementById('propagate-modal').classList.remove('is-open');
}

async function submitPropagateFamily() {
  if (!state.sheet || !state.currentFamilyId) return;
  if (typeof syncEditorToSheet === 'function') syncEditorToSheet();

  const targetIds = Array.from(document.querySelectorAll('.prop-target-cb:checked')).map((el) => parseInt(el.value, 10));
  const headerFields = Array.from(document.querySelectorAll('.prop-header-cb:checked')).map((el) => el.value);
  const p1Codes = Array.from(document.querySelectorAll('.prop-p1-cb:checked')).map((el) => el.value);
  const appCodes = Array.from(document.querySelectorAll('.prop-app-cb:checked')).map((el) => el.value);
  const propColors = document.getElementById('prop-colors').checked;
  const propMats = document.getElementById('prop-materials').checked;
  const regen = document.getElementById('prop-regen').checked;

  if (!targetIds.length) {
    toast('Selecione ao menos uma ficha de destino.');
    return;
  }
  if (!headerFields.length && !p1Codes.length && !appCodes.length && !propColors && !propMats) {
    toast('Marque ao menos um item para propagar.');
    return;
  }

  const btn = document.getElementById('btn-run-propagate');
  btn.disabled = true;
  btn.textContent = regen ? 'Propagando e regerando arquivos...' : 'Propagando...';
  try {
    const res = await fetch(`/api/families/${state.currentFamilyId}/propagate`, {
      method: 'POST',
      headers: apiHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        source_sheet: state.sheet,
        target_sheet_ids: targetIds,
        header_fields: headerFields,
        p1_slot_codes: p1Codes,
        app_codes: appCodes,
        propagate_colors: propColors,
        propagate_materials: propMats,
        regenerate_files: regen,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return handleProtectedError(res, data, 'Erro ao propagar alterações.');
    closePropagateModal();
    const refs = (data.updated || []).map((u) => u.reference).join(', ');
    toast(`Alterações aplicadas em ${data.updated_count} ficha(s): ${refs}`);
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '⇄ Aplicar nas Fichas Selecionadas';
  }
}

window.addEventListener('DOMContentLoaded', init);
