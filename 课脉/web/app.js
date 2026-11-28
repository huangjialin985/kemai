const $ = s => document.querySelector(s);
const esc = t => (t || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
let SUBJ = [], LASTQ = '', AI = { enabled: false }, PRESETS = {};

const toast = m => { const t = $('#toast'); t.textContent = m; t.classList.add('on'); clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove('on'), 2400); };
const get = u => fetch(u).then(r => r.json());
const post = (u, b) => fetch(u, { method: 'POST', body: JSON.stringify(b) }).then(r => r.json());

document.querySelectorAll('.tab').forEach(b => b.onclick = () => {
  document.querySelectorAll('.tab').forEach(x => x.classList.remove('on'));
  document.querySelectorAll('.view').forEach(x => x.classList.remove('on'));
  b.classList.add('on'); $('#v-' + b.dataset.v).classList.add('on');
  if (b.dataset.v === 'files') loadFiles();
  if (b.dataset.v === 'concept') loadConcepts();
  if (b.dataset.v === 'set') loadAI();
});

const fillSel = (sel, cur) => sel.innerHTML = SUBJ.map(s =>
  `<option ${s === cur ? 'selected' : ''}>${esc(s)}</option>`).join('');

// ===== 励志句 =====
const LINES = window.KEMAI_LINES || [];
let lineIdx = Math.floor(Math.random() * Math.max(LINES.length, 1));

function paintMotto(box, animate) {
  if (!box || !LINES.length) return;
  const txt = box.querySelector('.mt-text'), from = box.querySelector('.mt-from');
  const put = () => {
    const l = LINES[lineIdx % LINES.length];
    txt.textContent = l.t; from.textContent = l.f || '';
    txt.classList.remove('out'); from.classList.remove('out');
  };
  if (animate) {
    txt.classList.add('out'); from.classList.add('out');
    setTimeout(put, 280);
  } else put();
}

function nextLine() {
  if (!LINES.length) return;
  lineIdx = (lineIdx + 1 + Math.floor(Math.random() * 3)) % LINES.length;
  document.querySelectorAll('.motto').forEach(b => paintMotto(b, true));
}

// ===== 点击水波 =====
document.addEventListener('click', e => {
  const t = e.target.closest('.btn, #go, .tab, .qchip, .chip');
  if (!t) return;
  const r = t.getBoundingClientRect();
  const d = Math.max(r.width, r.height);
  const s = document.createElement('span');
  s.className = 'ripple';
  s.style.width = s.style.height = d + 'px';
  s.style.left = (e.clientX - r.left - d / 2) + 'px';
  s.style.top = (e.clientY - r.top - d / 2) + 'px';
  t.appendChild(s);
  setTimeout(() => s.remove(), 560);
});

async function boot() {
  const s = await get('/api/state');
  SUBJ = s.subjects; AI = s.ai || {}; PRESETS = AI.presets || {};
  const O = s.ocr || {};
  const oc = document.querySelector('#dropzone .ocrline');
  if (oc) oc.innerHTML = O.ok
    ? `<span class="tag tag-ocr">文字识别已就绪</span> <span class="dim">扫描版 PDF、拍的照片也能直接导入</span>`
    : `<span class="dim">（本机文字识别不可用，扫描件需先转成文字版）</span>`;

  ['#subjsel', '#fsubj', '#csubj'].forEach(id => fillSel($(id)));
  $('#aibadge').className = 'aibadge' + (AI.enabled ? ' on' : '');
  $('#aibadge').innerHTML = AI.enabled ? '<span class="pulse"></span> AI 已启用' : '';

  $('#hist').innerHTML = s.history.length
    ? s.history.map((h, i) => `<div style="animation-delay:${i * .03}s">·
       <a href="#" onclick="rerun(this.textContent.trim());return false">${esc(h.q)}</a>
       <span class="dim">[${esc(h.subject || '?')} · ${h.hit}条]</span></div>`).join('')
    : '暂无';

  const total = Object.values(s.stat).reduce((a, b) => a + b.files, 0);
  $('#chips').innerHTML = total
    ? ['这门课重点是什么', '有哪些容易搞混的概念'].map(t =>
      `<span class="qchip" onclick="rerun('${t}')">${t}</span>`).join('')
    : '';
  if (!total) $('#ans').innerHTML = `<div class="guide"><b>第一次使用，三步开始：</b><ol>
    <li>点上方「科目」，把课件 PDF / Word / PPT 拖进去</li>
    <li>它会自己判断是哪一科并归档（归错了点一下就改）</li>
    <li>回到「问」，直接提问，不用说科目</li></ol>
    <p class="dim" style="margin-top:12px">资料和问答记录都存在你电脑本地，关掉再开还在。
    想让 AI 帮忙解读？到「设置」里填一个免费 Key（可选）。</p></div>`;
}

function rerun(q) {
  $('#q').value = q;
  document.querySelector('.tab[data-v=ask]').click();
  ask();
}

async function ask(subject) {
  const q = $('#q').value.trim();
  if (!q) return;
  LASTQ = q;
  $('#go').classList.add('busy');
  $('#ans').innerHTML = `<div class="card"><div class="loading"><span class="spin"></span>
    ${AI.enabled ? 'AI 正在理解问题，并翻你的材料…' : '正在翻你的材料…'}</div></div>`;
  try {
    const r = await get('/api/ask?q=' + encodeURIComponent(q) +
      (subject ? '&subject=' + encodeURIComponent(subject) : ''));
    render(r);
  } catch (e) {
    $('#ans').innerHTML = `<div class="card">没能查成，重试一次试试。</div>`;
  }
  $('#go').classList.remove('busy');
  nextLine();
  boot();
}

function render(r) {
  if (r.status === 'error') { $('#ans').innerHTML = `<div class="card">${esc(r.msg)}</div>`; return; }
  const line = $('#subjline'), ai = r.ai || {};
  if (r.subject) {
    line.classList.remove('hide');
    $('#subjname').textContent = r.subject;
    $('#conf').textContent = r.conf ? `把握 ${Math.round(r.conf * 100)}%` : '';
    const t = $('#aitype');
    if (ai.type || ai.intent) {
      t.classList.remove('hide');
      t.textContent = 'AI 读作：' + (ai.intent || ai.type);
    } else t.classList.add('hide');
    fillSel($('#subjsel'), r.subject);
  } else line.classList.add('hide');

  if (r.status === 'no_subject') {
    $('#ans').innerHTML = `<div class="card"><div class="src empty">
      <div class="meta">认不出科目</div><p>${esc(r.msg)}</p></div></div>`;
    return;
  }

  if (r.status === 'empty') {
    let h = `<div class="card"><div class="src empty"><div class="meta">库里没有</div>
      <p>${esc(r.msg)}<br>这不是答不出，是你还没导入相关材料——<b>没有出处的内容，课脉不编。</b></p></div>`;
    if (r.elsewhere && r.elsewhere.length)
      h += `<p class="dim" style="margin-top:10px">不过 ${r.elsewhere.map(esc).join('、')}
            里有相关内容，可在上方切换科目重问。</p>`;
    $('#ans').innerHTML = h + '</div>';
    return;
  }

  let h = '<div class="card">';
  if (ai.explain) h += `<div class="ai-explain">
      <div class="head"><span class="pulse"></span>AI 基于你的材料解读</div>
      <p>${esc(ai.explain).replace(/\n/g, '<br>')}</p>
      <div class="foot">只依据下面这 ${r.hits.length} 条原文生成，未引入材料之外的知识</div></div>`;
  if (ai.err) h += `<p class="dim" style="margin-bottom:10px">AI 这次没接上（${esc(ai.err)}），
      下面是本地检索结果，不影响使用。</p>`;

  h += `<p class="dim">${esc(r.summary)}</p>`;
  r.hits.forEach((x, i) => {
    h += `<div class="src" style="animation-delay:${i * .05}s">
      <div class="meta"><span class="tag-kind">${esc(x.kind)}</span>${esc(x.name)} · ${esc(x.where || '')}
      ${x.via ? `<span class="dim" style="margin-left:6px">AI 补充检索：${esc(x.via)}</span>` : ''}</div>
      <p>${esc(x.text)}</p></div>`;
  });
  if (r.warn) h += `<div class="src warn"><div class="meta">
      <span class="tag-kind">⚠</span>老师在这里提醒过别搞混</div>
      <p>${esc(r.warn.text)}</p>
      <p class="dim">${esc(r.warn.name)} · ${esc(r.warn.where || '')}</p></div>`;
  if (r.concepts && r.concepts.length)
    h += `<p style="margin-top:14px"><span class="dim">相关概念：</span> ` +
      r.concepts.map(c => `<span class="chip" onclick="openConcept('${esc(c)}','${esc(r.subject)}')">${esc(c)}</span>`).join(' ') + '</p>';
  $('#ans').innerHTML = h + '</div>';
}

$('#go').onclick = () => ask();
$('#q').onkeydown = e => { if (e.key === 'Enter') ask(); };
$('#subjsel').onchange = e => {
  post('/api/correct', { subject: e.target.value, text: LASTQ });
  ask(e.target.value);
  toast('已改为「' + e.target.value + '」，下次它会记住');
};

// ===== 科目 =====
async function loadFiles() {
  const s = $('#fsubj').value;
  const r = await get('/api/files?subject=' + encodeURIComponent(s));
  $('#fdir').textContent = '📁 ' + r.dir;
  $('#flist').innerHTML = r.files.length ? r.files.map((f, i) => `
    <div class="frow" style="animation-delay:${i * .04}s"><div><b>${esc(f.name)}</b>
      <span class="dim"> ${esc(f.kind)} · ${f.chunks} 段</span></div>
      <select onchange="move('${esc(f.file)}',this.value)">
        ${SUBJ.map(x => `<option ${x === s ? 'selected' : ''}>${esc(x)}</option>`).join('')}
      </select></div>`).join('')
    : '<p class="dim">这一科还没有材料，拖文件到上面的虚线框里。</p>';
}
$('#fsubj').onchange = loadFiles;

async function move(file, subject) {
  const r = await post('/api/reclassify', { file, subject });
  toast(r.ok ? '已移到「' + subject + '」，文件也真的移动了' : r.msg);
  loadFiles();
}

async function upload(files) {
  $('#uplog').innerHTML = '';
  for (const f of files) {
    const log = document.createElement('div');
    log.className = 'card';
    const big = f.size > 400000 && /\.pdf$/i.test(f.name);
    log.innerHTML = `<div class="loading"><span class="spin"></span>正在读 <b>${esc(f.name)}</b>…${
      big ? '<span class="dim">（如果是扫描件会自动识别文字，稍慢）</span>' : ''}</div>`;
    $('#uplog').appendChild(log);
    const b64 = await new Promise(res => {
      const fr = new FileReader();
      fr.onload = () => res(fr.result.split(',')[1]);
      fr.readAsDataURL(f);
    });
    const r = await post('/api/upload', { name: f.name, data: b64 });
    log.innerHTML = r.ok
      ? `✅ <b>${esc(f.name)}</b> → <span class="tag tag-subj">${esc(r.subject)}</span>
         <span class="tag tag-kind">${esc(r.kind)}</span>
         ${r.ocr ? '<span class="tag tag-ocr">文字识别</span>' : ''}
         <span class="dim">${r.chunks} 段已入库 · 把握 ${Math.round((r.conf || 0) * 100)}%</span>
         ${r.ocr ? '<div class="dim" style="margin-top:6px">这是扫描件，内容由文字识别得到，个别字可能有误。</div>' : ''}`
      : `❌ ${esc(r.msg || '这个文件没能读进来。')}`;
  }
  nextLine();
  boot(); loadFiles();
}

$('#file').onchange = e => { upload([...e.target.files]); e.target.value = ''; };
const dz = $('#dropzone');
['dragenter', 'dragover'].forEach(k => dz.addEventListener(k, e => {
  e.preventDefault(); dz.classList.add('hot');
}));
['dragleave', 'drop'].forEach(k => dz.addEventListener(k, e => {
  e.preventDefault(); dz.classList.remove('hot');
}));
dz.addEventListener('drop', e => { if (e.dataTransfer.files.length) upload([...e.dataTransfer.files]); });
dz.onclick = () => $('#file').click();

$('#newsubj').onclick = async () => {
  const name = prompt('新科目名称，例如：大学物理');
  if (!name) return;
  const kw = prompt('这一科常见的词，空格分开（可留空，它会自己学）', '') || '';
  await post('/api/subject', { name, keywords: kw });
  await boot(); loadFiles();
  toast('已建好「' + name + '」');
};

// ===== 概念 =====
async function loadConcepts() {
  const s = $('#csubj').value;
  const r = await get('/api/concepts?subject=' + encodeURIComponent(s));
  $('#cdetail').innerHTML = '';
  $('#clist').innerHTML = r.items.length
    ? r.items.map((c, i) => `<span class="chip" style="animation-delay:${i * .02}s"
        onclick="openConcept('${esc(c.term)}','${esc(s)}')">${esc(c.term)}<i>${c.count}</i></span>`).join('')
    : '<p class="dim">这一科材料还太少，先去「科目」导入几份。</p>';
}
$('#csubj').onchange = loadConcepts;

async function openConcept(term, subject) {
  document.querySelector('.tab[data-v=concept]').click();
  fillSel($('#csubj'), subject);
  const r = await get('/api/concept?term=' + encodeURIComponent(term) + '&subject=' + encodeURIComponent(subject));
  let h = `<div class="card"><h4><i class="dot"></i>「${esc(r.term)}」在${esc(subject)}里出现了 ${r.occurrences.length} 次</h4>`;
  r.occurrences.forEach((o, i) => {
    h += `<div class="src" style="animation-delay:${i * .05}s"><div class="meta">
      <span class="tag-kind">${esc(o.kind)}</span>${esc(o.name)} · ${esc(o.where)}</div>
      <p>${esc(o.text)}…</p></div>`;
  });
  r.confusables.forEach(c => {
    h += `<div class="src warn"><div class="meta"><span class="tag-kind">⚠</span>老师提醒过别搞混</div>
      <p>${esc(c.text)}</p><p class="dim">${esc(c.name)} · ${esc(c.where)}</p></div>`;
  });
  if (r.cross.length) h += `<p class="dim" style="margin-top:12px">↩ 这个概念你在
      <b>${esc(r.cross[0].subject)}</b> 的 ${esc(r.cross[0].name)} · ${esc(r.cross[0].where)} 也见过。</p>`;
  if (r.related.length) h += `<p style="margin-top:12px"><span class="dim">常一起出现：</span> ` +
    r.related.map(w => `<span class="chip" onclick="openConcept('${esc(w)}','${esc(subject)}')">${esc(w)}</span>`).join(' ') + '</p>';
  $('#cdetail').innerHTML = h + '</div>';
}

// ===== 设置 =====
async function loadAI() {
  const a = await get('/api/ai');
  AI = a; PRESETS = a.presets || {};
  $('#aiprov').innerHTML = Object.entries(PRESETS).map(([k, v]) =>
    `<option value="${k}" ${k === a.provider ? 'selected' : ''}>${esc(v.label)}</option>`).join('');
  $('#aibase').value = a.base || '';
  $('#aimodel').value = a.model || '';
  $('#aion').checked = !!a.enabled;
  $('#aikey').value = '';
  $('#aikey').placeholder = a.key_set ? '已保存：' + a.key_hint + '（留空=不修改）' : '粘贴你的 Key';
  const p = PRESETS[a.provider] || {};
  $('#aiapply').href = p.apply || '#';
  $('#aiapply').style.display = p.apply ? '' : 'none';
}

$('#aiprov').onchange = e => {
  const p = PRESETS[e.target.value] || {};
  $('#aibase').value = p.base || '';
  $('#aimodel').value = p.model || '';
  $('#aiapply').href = p.apply || '#';
  $('#aiapply').style.display = p.apply ? '' : 'none';
};

const aiPayload = () => ({
  provider: $('#aiprov').value, base: $('#aibase').value.trim(),
  model: $('#aimodel').value.trim(), key: $('#aikey').value.trim(),
  enabled: $('#aion').checked
});

$('#aisave').onclick = async () => {
  await post('/api/ai', aiPayload());
  await loadAI(); await boot();
  toast('已保存');
};

$('#aitest').onclick = async () => {
  $('#airesult').innerHTML = '<div class="loading" style="margin-top:12px"><span class="spin"></span>正在连接…</div>';
  await post('/api/ai', aiPayload());
  const r = await get('/api/ai/test');
  $('#airesult').innerHTML = r.ok
    ? `<div class="result-ok">✅ 连接成功，模型回复：${esc(r.reply)}</div>`
    : `<div class="result-no">❌ ${esc(r.msg || '连接失败')}</div>`;
  await loadAI(); await boot();
};

$('#aiclear').onclick = async () => {
  if (!confirm('确定清除已保存的 API Key？清除后退回纯本地检索。')) return;
  await post('/api/ai', { key: '__clear__', enabled: false });
  await loadAI(); await boot();
  $('#airesult').innerHTML = '';
  toast('已清除，现在是纯本地模式');
};

// ===== 启动 =====
document.querySelectorAll('.motto').forEach(b => {
  paintMotto(b, false);
  b.querySelector('.mt-next').onclick = nextLine;
});
boot();
