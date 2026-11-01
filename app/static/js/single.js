/* 單人模式：跑腳本、填空、計時、殺氣值 */
(function () {
  const G = window.GAME;
  const $ = id => document.getElementById(id);
  const chat = $('chat'), app = $('app');
  const esc = App.esc;
  const RING = 2 * Math.PI * 28;
  const ring = $('ring');
  ring.style.strokeDasharray = RING;
  ring.style.strokeDashoffset = 0;

  let prompt = null;      // 目前的題目
  let timerId = null, deadline = 0, total = 0, busy = false;

  const OPP_READ_MS = 3000;   // 對方講完話後停 3 秒讓玩家看完
  const REPLY_DELAY_MIN = 1000, REPLY_DELAY_MAX = 3000;  // 你傳完訊息後，對方多想 1～3 秒才回
  let justSpoke = false;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const scrollDown = () => requestAnimationFrame(() => { chat.scrollTop = chat.scrollHeight; });

  function addMsg(kind, html, extra = '') {
    const wrap = document.createElement('div');
    wrap.className = `msg ${kind}`;
    const av = /^opp( has-tr)?$/.test(kind) ? `<div class="av">${esc(G.oppName.slice(0, 1))}</div>` : '';
    wrap.innerHTML = `${av}<div class="col"><div class="bubble">${html}</div>${extra}</div>`;
    chat.appendChild(wrap);
    scrollDown();
    return wrap;
  }
  function showTyping(on) {
    let t = chat.querySelector('.typing');
    if (on && !t) {
      t = addMsg('opp typing', '<i></i><i></i><i></i>');
    } else if (!on && t) t.remove();
    $('waitBox').hidden = !on;
  }
  function setAura(v) {
    const val = $('auraVal');
    const old = Number(val.textContent);
    val.textContent = v;
    if (!Number.isNaN(old) && old !== v) {
      const cls = v > old ? 'up' : 'down';
      $('auraBar').parentElement.classList.remove('up', 'down');
      void val.offsetWidth;
      $('auraBar').parentElement.classList.add(cls);
    }
    $('auraFill').style.width = Math.max(0, Math.min(100, (v * 100) / G.auraMax)) + '%';
    $('auraBar').classList.toggle('low', v <= 20);
  }
  function popText(text, bad) {
    const el = document.createElement('div');
    el.className = 'pop' + (bad ? ' bad' : '');
    el.textContent = text;
    el.style.right = (8 + Math.random() * 18) + '%';
    el.style.top = (30 + Math.random() * 20) + '%';
    app.appendChild(el);
    setTimeout(() => el.remove(), 1200);
  }
  function sentenceHTML(parts, words) {
    return parts.map(p => (p.text !== undefined ? esc(p.text) : `<u>${esc(words[p.blank] || '____')}</u>`)).join('');
  }

  // ---------- 計時 ----------
  function startTimer(seconds, remaining) {
    total = seconds;
    deadline = performance.now() + remaining * 1000;
    $('timer').classList.remove('idle');
    clearInterval(timerId);
    timerId = setInterval(tick, 100);
    tick();
  }
  function stopTimer() {
    clearInterval(timerId);
    timerId = null;
    $('timer').classList.add('idle');
    $('timer').classList.remove('danger', 'warn', 'low');
  }
  function tick() {
    const left = Math.max(0, (deadline - performance.now()) / 1000);
    $('timerNum').textContent = left >= 10 ? Math.ceil(left) : left.toFixed(1);
    const frac = total > 0 ? left / total : 0;
    ring.style.strokeDashoffset = RING * (1 - frac);
    // 綠 → 黃（剩一半）→ 紅（剩 25%）
    $('timer').classList.toggle('warn', frac <= 0.5 && frac > 0.25);
    $('timer').classList.toggle('low', frac <= 0.25);
    $('timer').classList.toggle('danger', left <= 2);
    if (left <= 0) { stopTimer(); submit(true); }
  }

  // ---------- 題目 ----------
  let previewing = false, promptToken = 0;

  function buildBlank(part) {
    const head = part.head || '', tail = part.tail || '';
    const mid = Math.max(1, part.len - head.length - tail.length);
    const box = document.createElement('span');
    box.className = 'blank';
    const fix = t => { const f = document.createElement('b'); f.className = 'fix'; f.textContent = t; return f; };
    const inp = document.createElement('input');
    inp.type = 'text';
    inp.id = 'blank-' + part.blank;
    inp.dataset.blank = part.blank;
    inp.dataset.head = head;
    inp.dataset.tail = tail;
    inp.dataset.mid = mid;
    inp.maxLength = 40;
    inp.autocomplete = 'off';
    inp.setAttribute('autocapitalize', 'off');
    inp.setAttribute('autocorrect', 'off');
    inp.spellcheck = false;
    inp.setAttribute('enterkeyhint', 'send');
    inp.setAttribute('aria-label', `第 ${part.blank + 1} 個空格，${head ? '開頭 ' + head + '，' : ''}${tail ? '結尾 ' + tail + '，' : ''}填 ${mid} 個字母`);
    inp.style.setProperty('--len', mid);
    // 打超過格數（例如整個單字打完）時框框跟著變寬
    inp.addEventListener('input', e => {
      inp.style.setProperty('--len', Math.max(mid, inp.value.length));
      const full = inp.value.trim().length >= mid;
      box.classList.toggle('filled', full);
      // 這格的字數打滿了，而且後面還有空格 → 自動跳到下一格（輸入法組字中不跳）
      if (full && !e.isComposing && inp.value.length === mid) {
        const inputs = [...$('sentence').querySelectorAll('input')];
        const next = inputs[inputs.indexOf(inp) + 1];
        if (next) next.focus({ preventScroll: true });
      }
    });
    if (head) box.appendChild(fix(head));
    box.appendChild(inp);
    if (tail) box.appendChild(fix(tail));
    return box;
  }

  async function showPrompt(p) {
    const token = ++promptToken;
    prompt = p;
    showTyping(false);
    $('hint').innerHTML = `你要說：<b>${esc(p.zh)}</b>`;
    const s = $('sentence');
    s.innerHTML = '';
    p.parts.forEach(part => {
      if (part.text !== undefined) {
        const span = document.createElement('span');
        span.textContent = part.text;
        s.appendChild(span);
      } else {
        s.appendChild(buildBlank(part));
      }
    });
    if (p.progress) $('prog').textContent = `第 ${p.progress[0]} / ${p.progress[1]} 句`;

    // 先只秀中文給玩家看（p.preview 秒，不算作答時間），再開始輸入
    const box = $('promptBox');
    box.hidden = false;
    $('sendBtn').disabled = true;
    if (p.preview > 0.05) {
      previewing = true;
      box.classList.add('preview');
      box.style.setProperty('--preview', p.preview + 's');
      box.classList.remove('previewing'); void box.offsetWidth; box.classList.add('previewing');
      scrollDown();
      await sleep(p.preview * 1000);
      if (token !== promptToken) return;
    }
    previewing = false;
    box.classList.remove('preview', 'previewing');
    box.classList.remove('reveal'); void box.offsetWidth; box.classList.add('reveal');
    $('sendBtn').disabled = false;
    const first = s.querySelector('input');
    if (first) first.focus({ preventScroll: true });
    scrollDown();
    startTimer(p.seconds, p.remaining);
  }

  $('sentence').addEventListener('keydown', e => {
    if (e.target.tagName !== 'INPUT') return;
    const inputs = [...$('sentence').querySelectorAll('input')];
    const i = inputs.indexOf(e.target);
    if (e.key === ' ' && e.target.value.trim()) {
      if (i < inputs.length - 1) { e.preventDefault(); inputs[i + 1].focus(); }
    } else if (e.key === 'Backspace' && !e.target.value && i > 0) {
      // 空的格子再按刪除 → 回到上一格繼續改
      e.preventDefault();
      const prev = inputs[i - 1];
      prev.focus();
      prev.setSelectionRange(prev.value.length, prev.value.length);
    }
  });
  // 玩家可以只打中間的字母，也可以整個單字打完
  function fullAnswer(inp) {
    const v = inp.value.trim();
    const { head, tail, mid } = inp.dataset;
    if (!v || (!head && !tail)) return v;
    return v.length === Number(mid) ? head + v + tail : v;
  }
  $('answerForm').addEventListener('submit', e => { e.preventDefault(); submit(false); });

  async function submit(timeout) {
    if (!prompt || busy || previewing) return;
    busy = true;
    stopTimer();
    $('sendBtn').disabled = true;
    const inputs = [...$('sentence').querySelectorAll('input')];
    const answers = inputs.map(fullAnswer);
    let res;
    try {
      res = await App.post(G.answerUrl, { answers, timeout });
    } catch (err) {
      App.toast('連線失敗，重試中…');
      busy = false;
      setTimeout(() => submit(timeout), 1200);
      return;
    }
    const p = prompt;
    prompt = null;
    busy = false;
    if (res.error) { App.toast(res.error); step(); return; }
    $('promptBox').hidden = true;
    if (res.correct) {
      addMsg('me hit', sentenceHTML(p.parts, answers.map(a => a.trim())));
      popText(res.combo >= 3 ? `COMBO x${res.combo} +${res.delta}` : `POW! +${res.delta}`);
    } else {
      const given = answers.map(a => a.trim() || '（空白）').join(' / ');
      addMsg('me miss', sentenceHTML(p.parts, res.blanks || []),
        `<div class="meta">${res.timeout ? '時間到！' : '答錯了，你填：' + esc(given)}</div>`);
      popText(`${res.delta}`, true);
      app.classList.remove('shake'); void app.offsetWidth; app.classList.add('shake');
      if (navigator.vibrate) navigator.vibrate(120);
    }
    setAura(res.aura);
    justSpoke = true;
    if (res.end) return finish(res.end);
    await sleep(500);
    step();
  }

  // ---------- 主流程 ----------
  async function step() {
    showTyping(true);
    let r;
    try {
      r = await App.post(G.nextUrl, {});
    } catch (err) {
      App.toast('連線失敗，重試中…');
      await sleep(1500);
      return step();
    }
    if (r.progress) $('prog').textContent = `第 ${r.progress[0]} / ${r.progress[1]} 句`;
    if (r.type === 'opp') {
      let wait = Math.min(1600, 500 + r.en.length * 18);
      if (justSpoke) wait += REPLY_DELAY_MIN + Math.random() * (REPLY_DELAY_MAX - REPLY_DELAY_MIN);
      justSpoke = false;
      await sleep(wait);
      showTyping(false);
      // 翻譯放在對話框裡面（英文下方），頭像才會跟對話框對齊
      addMsg('opp' + (r.zh ? ' has-tr' : ''), esc(r.en) + (r.zh ? `<div class="zh-tr">${esc(r.zh)}</div>` : ''));
      await sleep(OPP_READ_MS);
      return step();
    }
    if (r.type === 'me_auto') {
      showTyping(false);
      addMsg('me', esc(r.en));
      justSpoke = true;
      await sleep(400);
      return step();
    }
    if (r.type === 'prompt') {
      if (r.aura !== undefined) setAura(r.aura);
      return showPrompt(r);
    }
    if (r.type === 'end') { showTyping(false); return finish(r); }
  }

  // 結束前：對手先講最後一句話（輸了被嗆、贏了認輸），停 2 秒再跳結束畫面
  const END_READ_MS = 2000;
  let finishing = false;
  async function finish(r) {
    if (finishing) return;
    finishing = true;
    stopTimer();
    $('promptBox').hidden = true;
    if (r.last_word) {
      await sleep(600);
      showTyping(true);
      await sleep(900 + Math.random() * 600);
      showTyping(false);
      addMsg('opp ' + (r.result === 'lose' ? 'taunt' : 'concede'), esc(r.last_word));
      await sleep(END_READ_MS);
    }
    showEnd(r);
  }

  function celebrate() {
    if (typeof window.confetti !== 'function') return;
    const base = { disableForReducedMotion: true, zIndex: 120 };
    window.confetti({ ...base, particleCount: 120, spread: 80, origin: { y: 0.65 } });
    setTimeout(() => window.confetti({ ...base, particleCount: 60, angle: 60, spread: 60, origin: { x: 0, y: 0.7 } }), 250);
    setTimeout(() => window.confetti({ ...base, particleCount: 60, angle: 120, spread: 60, origin: { x: 1, y: 0.7 } }), 400);
  }

  // 結束畫面：按任意鍵（電腦）直接去復盤；焦點在按鈕/連結上按 Enter、空白鍵則照常觸發那個按鈕
  function anyKeyToReview() {
    const shownAt = performance.now();
    document.addEventListener('keydown', function onKey(e) {
      if (performance.now() - shownAt < 600) return;  // 避免最後一題按下的 Enter 直接被當成「任意鍵」
      if (['Tab', 'Shift', 'Control', 'Alt', 'Meta', 'CapsLock'].includes(e.key) || e.ctrlKey || e.metaKey || e.altKey) return;
      const el = document.activeElement;
      if (el && el.closest && el.closest('.overlay') && el.matches('a, button') && (e.key === 'Enter' || e.key === ' ')) return;
      e.preventDefault();
      document.removeEventListener('keydown', onKey);
      location.href = G.reviewUrl;
    });
  }

  // 結束畫面倒數 G.endSeconds 秒後自動跳到復盤（贏、輸都一樣）
  function countdownToReview(id) {
    let n = G.endSeconds || 7;
    $(id).textContent = n;
    const t = setInterval(() => {
      n -= 1;
      $(id).textContent = Math.max(0, n);
      if (n <= 0) { clearInterval(t); location.href = G.reviewUrl; }
    }, 1000);
  }

  function showEnd(r) {
    stopTimer();
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    anyKeyToReview();
    $('promptBox').hidden = true;
    $('waitBox').hidden = true;
    $('winReview').href = G.reviewUrl;
    $('loseReview').href = G.reviewUrl;
    if (r.result === 'win') {
      const e = r.exp;
      let html = '';
      if (e) {
        const badge = G.badgeUrl.replace('__B__', encodeURIComponent(e.badge || 'rookie'));
        const pg = e.progress;
        html += `<div class="exp-card${e.new_title ? ' new-title' : ''}">
          <img class="exp-badge" src="${badge}" alt="${esc(e.title || '')}徽章" width="64" height="64">
          <div class="exp-info">
            <div><b class="exp-gain">+${e.gained} EXP</b> <span class="small muted">${e.first_clear ? '首次破關' : '重玩 ×20%'}${e.full_aura ? ` · <b class="exp-fullaura">殺氣滿點 ×${e.full_aura_ratio}</b>` : ''}${e.translator ? ` · 翻譯蒟蒻 ×${G.translatorPct}%` : ''}</span></div>
            ${e.new_title ? `<div class="exp-newtitle">獲得新頭銜「${esc(e.title)}」！</div>` : `<div class="small"><b>${esc(e.title || '')}</b></div>`}
            ${e.leveled_up ? `<div class="small">升級！Lv.${e.old_level} → <b>Lv.${e.new_level}</b></div>` : ''}
            ${pg ? `<div class="levelbar"><i style="width:0" data-pct="${pg.pct}"></i></div>
              <div class="small muted num">Lv.${pg.level}${pg.need ? ` · ${pg.into} / ${pg.need} EXP` : ' · 最高等級'}</div>` : ''}
            ${e.next_title ? `<div class="small">升到 Lv.${e.next_title.min} 解鎖「${esc(e.next_title.name)}」</div>` : ''}
          </div>
        </div>`;
      }
      if (r.all_cleared) html += '<div class="small muted">這個難度全破了！之後可以自選腳本。</div>';
      $('winExp').innerHTML = html;
      $('winTitles').hidden = !e;
      $('winBox').hidden = false;
      setTimeout(() => $('winExp').querySelectorAll('.levelbar i').forEach(i => { i.style.width = i.dataset.pct + '%'; }), 450);
      celebrate();
      countdownToReview('winCount');
    } else {
      $('loseBox').hidden = false;
      countdownToReview('loseCount');
    }
  }

  setTimeout(step, 600);
})();
