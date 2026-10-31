/* 多人房間：聊天、輪流、彈幕、投票、檢舉 */
(function () {
  const R = window.ROOM, ME = window.ME, socket = App.socket, esc = App.esc;
  const $ = id => document.getElementById(id);
  const chat = $('chat'), panel = $('panel'), side = $('side');
  const RING = 2 * Math.PI * 27;
  $('ring').style.strokeDasharray = RING;

  let S = null;               // 最新房間狀態
  let presets = [];
  let shownIds = new Set();
  let deadline = 0, total = 60, timerId = null;
  let panelKey = '';
  let resultShown = false;
  let draft = '';

  const badge = b => `<img src="${R.badgeBase}${b.badge}.svg" alt="" width="22" height="22">`;
  const nameOf = id => (S.host && S.host.id === id ? S.host : S.challenger && S.challenger.id === id ? S.challenger : null);
  const amPlayer = () => S && (S.host?.id === ME.id || S.challenger?.id === ME.id);
  const myRole = () => !S ? R.role : S.host?.id === ME.id ? 'host' : S.challenger?.id === ME.id ? 'challenger' : 'judge';

  // ---------- 連線 ----------
  function join() {
    socket.emit('join_room', { code: R.code }, res => {
      if (!res || !res.ok) {
        App.toast((res && res.error) || '無法進入房間');
        setTimeout(() => (location.href = R.lobbyUrl), 1500);
        return;
      }
      presets = res.danmaku || [];
      panelKey = '';
      if (S) renderPanel();
    });
  }
  socket.on('connect', join);
  if (socket.connected) join();
  socket.on('disconnect', () => App.toast('連線中斷，重新連線中…'));

  socket.on('room_state', s => { S = s; render(); });
  socket.on('new_line', addLine);
  socket.on('danmaku_fx', d => flyDanmaku(d.text, d.by));
  socket.on('vote_result', () => {});

  // ---------- 畫面 ----------
  function render() {
    $('topic').textContent = S.topic;
    $('statusName').textContent = S.status_name;
    $('judgeCount').textContent = `評審 ${S.judges.length}/${S.judges_max}`;
    $('seqText').textContent = S.status === 'battle' || S.status === 'voting' ? `第 ${Math.min(S.seq + (S.status === 'battle' ? 1 : 0), S.total_lines)}/${S.total_lines} 句` : `房號 ${S.code}`;
    $('hostName').innerHTML = S.host ? `${badge(S.host)} ${esc(S.host.name)}${S.turn_user === S.host.id ? ' ◀' : ''}` : '';
    $('chalName').innerHTML = S.challenger ? `${S.turn_user === S.challenger.id ? '▶ ' : ''}${esc(S.challenger.name)} ${badge(S.challenger)}` : '等待挑戰者';
    if (!chat.childElementCount) {
      sys(`房間 ${S.code} · 主題「${S.topic}」。雙方各 ${S.total_lines / 2} 句，每句 60 秒，只能用英文！`);
    }
    S.lines.forEach(addLine);
    // 計時
    if (S.status === 'battle' && S.deadline_in != null) startTimer(60, S.deadline_in);
    else if (S.status === 'voting' && S.vote_deadline_in != null) startTimer(30, S.vote_deadline_in);
    else stopTimer();
    renderPanel();
    renderSide();
    if ((S.status === 'result' || S.status === 'cancelled') && !resultShown) showResult();
  }

  function sys(text) {
    const d = document.createElement('div');
    d.className = 'sys';
    d.textContent = text;
    chat.appendChild(d);
    scrollDown();
  }
  const scrollDown = () => requestAnimationFrame(() => { chat.scrollTop = chat.scrollHeight; });

  function addLine(l) {
    if (shownIds.has(l.id) || !S) return;
    shownIds.add(l.id);
    const sender = nameOf(l.sender_id) || { name: '?', badge: 'rookie' };
    // 玩家：自己在右邊；評審：房主左、挑戰者右
    const right = amPlayer() ? l.sender_id === ME.id : l.sender_id === S.challenger?.id;
    const wrap = document.createElement('div');
    wrap.className = `msg ${right ? 'me' : 'opp'}${l.auto ? ' miss' : ''}`;
    const canReport = !l.auto && l.sender_id !== ME.id;
    wrap.innerHTML = `
      <div class="av"><img src="${R.badgeBase}${sender.badge}.svg" alt=""></div>
      <div class="col">
        <div class="name">${esc(sender.name)}</div>
        <div class="bubble">${esc(l.text)}</div>
        <div class="meta"><span class="num">#${l.seq}</span>${l.masked ? '<span>已過濾</span>' : ''}${canReport ? `<button class="report" type="button" data-id="${l.id}">檢舉</button>` : ''}</div>
      </div>`;
    chat.appendChild(wrap);
    scrollDown();
  }

  // ---------- 底部操作區 ----------
  function renderPanel() {
    const role = myRole();
    const myTurn = S.status === 'battle' && S.turn_user === ME.id;
    const voted = S.voted_ids.includes(ME.id);
    const key = [S.status, role, myTurn, voted, S.judges.length, !!S.challenger, S.online.join(','), presets.length].join('|');
    if (key === panelKey) return;
    const ta = $('lineInput');
    if (ta) draft = ta.value;
    panelKey = key;
    let html = '';
    const jmin = S.judges_min;
    const judgeBar = role === 'judge' && presets.length && ['battle', 'voting', 'waiting_judges'].includes(S.status)
      ? `<div class="judge-bar">${presets.map((p, i) => `<button class="btn small alt dm-btn" type="button" data-i="${i}">${esc(p)}</button>`).join('')}</div>` : '';

    if (S.status === 'waiting_opponent') {
      html = `<div class="answer"><div class="wait">等待挑戰者加入…（房號 <b>${S.code}</b>）<br>對手可以從多人大廳的房間列表接受挑戰。</div></div>`;
    } else if (S.status === 'waiting_judges') {
      const need = Math.max(0, jmin - S.judges.length);
      const chalOnline = S.challenger && S.online.includes(S.challenger.id);
      if (role === 'host') {
        html = `<div class="answer"><div class="wait">${need ? `還差 <b>${need}</b> 位評審才能開始（評審 ${S.judges.length}/${S.judges_max}）` : chalOnline ? '評審到齊了，隨時可以開始！' : '對手暫時離線，等他回來…'}</div>
          <button class="btn block" id="startBtn" type="button" ${need || !chalOnline ? 'disabled' : ''}>開始對嗆</button></div>`;
      } else {
        html = `<div class="answer"><div class="wait">${need ? `等待評審加入（還差 ${need} 位）` : '評審到齊，等房主按開始…'}</div></div>`;
      }
      html += judgeBar;
    } else if (S.status === 'battle') {
      if (role === 'judge') {
        html = judgeBar + `<div class="answer"><div class="wait">你是評審：看他們吵，按上面的彈幕炒熱氣氛，最後投票！</div></div>`;
      } else if (myTurn) {
        html = `<form class="answer" id="lineForm" autocomplete="off">
          <div class="hint">輪到你了！用英文嗆回去（English only）</div>
          <div class="line"><textarea id="lineInput" maxlength="${S.max_chars}" placeholder="Type your comeback in English…" enterkeyhint="send" autocapitalize="sentences" spellcheck="true"></textarea>
          <button class="btn send" type="submit">送出</button></div>
          <div class="counter"><span id="cnt" class="num">0</span>/${S.max_chars}</div></form>`;
      } else {
        const opp = nameOf(S.turn_user);
        html = `<div class="answer"><div class="wait">${esc(opp ? opp.name : '對手')} 正在想怎麼嗆你…</div></div>`;
      }
    } else if (S.status === 'voting') {
      if (role === 'judge') {
        html = judgeBar + (voted
          ? `<div class="answer"><div class="wait">已投票，等待其他評審（${S.voted_ids.length}/${S.judges.length}）</div></div>`
          : `<div class="answer"><div class="hint">誰吵贏了？投下你神聖的一票</div>
              <div class="grid-2" style="gap:10px">
                <button class="btn vote-btn" type="button" data-v="${S.host.id}">${esc(S.host.name)}</button>
                <button class="btn alt vote-btn" type="button" data-v="${S.challenger.id}">${esc(S.challenger.name)}</button>
              </div></div>`);
      } else {
        html = `<div class="answer"><div class="wait">評審投票中…（${S.voted_ids.length}/${S.judges.length}）</div></div>`;
      }
    } else if (S.status === 'result' || S.status === 'cancelled') {
      html = `<div class="answer"><div class="row" style="justify-content:center">
        <a class="btn" href="${R.resultUrl}">看完整紀錄</a><a class="btn ghost" href="${R.lobbyUrl}">回多人大廳</a></div></div>`;
    }
    panel.innerHTML = html;

    const form = $('lineForm');
    if (form) {
      const input = $('lineInput');
      input.value = draft;
      $('cnt').textContent = input.value.length;
      input.addEventListener('input', () => { $('cnt').textContent = input.value.length; });
      input.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
      });
      form.addEventListener('submit', e => {
        e.preventDefault();
        const text = input.value.trim();
        if (!text) return;
        if (/[　-〿㐀-鿿＀-￯]/.test(text)) { App.toast('English only! 只能用英文嗆'); return; }
        socket.emit('send_line', { code: R.code, text }, res => {
          if (res && res.ok) { draft = ''; }
          else App.toast((res && res.error) || '送出失敗');
        });
      });
      input.focus({ preventScroll: true });
    }
    const start = $('startBtn');
    if (start) start.addEventListener('click', () => {
      start.disabled = true;
      socket.emit('start_battle', { code: R.code }, res => { if (!res || !res.ok) { App.toast(res?.error || '無法開始'); start.disabled = false; } });
    });
    panel.querySelectorAll('.dm-btn').forEach(b => b.addEventListener('click', () => socket.emit('danmaku', { code: R.code, preset: Number(b.dataset.i) })));
    panel.querySelectorAll('.vote-btn').forEach(b => b.addEventListener('click', () => {
      panel.querySelectorAll('.vote-btn').forEach(x => (x.disabled = true));
      socket.emit('cast_vote', { code: R.code, voted_for: Number(b.dataset.v) }, res => {
        if (!res || !res.ok) { App.toast(res?.error || '投票失敗'); panel.querySelectorAll('.vote-btn').forEach(x => (x.disabled = false)); }
        else App.toast('投票成功！');
      });
    }));
  }

  function renderSide() {
    const p = u => u ? `<div class="side"><img src="${R.badgeBase}${u.badge}.svg" alt="" width="44" height="44"><b>${esc(u.name)}</b><span class="small muted">Lv.${u.level} ${esc(u.title)}</span></div>` : '<div class="side"><b class="muted">等待中</b></div>';
    side.innerHTML = `
      <div class="stack">
        <div class="card stack" style="padding:14px">
          <div class="small muted">主題</div><b>${esc(S.topic)}</b>
          <div class="vs">${p(S.host)}<div class="x">VS</div>${p(S.challenger)}</div>
        </div>
        <div class="card stack" style="padding:14px">
          <div class="spread"><b>評審席</b><span class="pill num">${S.judges.length}/${S.judges_max}</span></div>
          <ul class="judge-list">${S.judges.map(j => `<li><span class="dot ${S.online.includes(j.id) ? 'on' : ''}"></span><img src="${R.badgeBase}${j.badge}.svg" alt="">${esc(j.name)}${S.voted_ids.includes(j.id) ? ' <span class="pill ok">已投</span>' : ''}</li>`).join('') || '<li class="muted small">還沒有評審</li>'}</ul>
          <div class="small muted">至少 ${S.judges_min} 位評審才能開始，評審由系統隨機分配。</div>
        </div>
        <div class="small muted">房號 ${S.code}</div>
      </div>`;
  }

  // ---------- 計時 ----------
  function startTimer(t, left) {
    total = t;
    deadline = performance.now() + left * 1000;
    $('timer').classList.remove('idle');
    if (!timerId) timerId = setInterval(tick, 200);
    tick();
  }
  function stopTimer() {
    clearInterval(timerId); timerId = null;
    $('timer').classList.add('idle'); $('timer').classList.remove('danger');
    $('timerNum').textContent = '–';
    $('ring').style.strokeDashoffset = 0;
  }
  function tick() {
    const left = Math.max(0, (deadline - performance.now()) / 1000);
    $('timerNum').textContent = Math.ceil(left);
    $('ring').style.strokeDashoffset = RING * (1 - left / total);
    $('timer').classList.toggle('danger', left <= 10 && S && S.status === 'battle' && S.turn_user === ME.id);
  }

  // ---------- 彈幕 ----------
  function flyDanmaku(text, by) {
    const layer = $('dmLayer');
    const el = document.createElement('div');
    el.className = 'dm';
    el.textContent = text;
    el.title = by;
    el.style.top = (12 + Math.random() * 60) + '%';
    el.style.animationDuration = (4 + Math.random() * 2) + 's';
    layer.appendChild(el);
    setTimeout(() => el.remove(), 6500);
  }

  // ---------- 結果 ----------
  function showResult() {
    resultShown = true;
    stopTimer();
    const r = S.result || {};
    const ov = document.createElement('div');
    let head, body = '', cls = '';
    if (S.status === 'cancelled') {
      head = '房間解散'; body = `<p>${esc(r.cancel_reason || '')}</p>`; cls = 'lose';
    } else {
      const winner = r.winner_id ? nameOf(r.winner_id) : null;
      const role = myRole();
      if (!winner) head = 'DRAW';
      else if (role !== 'judge') { head = r.winner_id === ME.id ? 'YOU WIN!' : '被嗆爆了…'; cls = r.winner_id === ME.id ? '' : 'lose'; }
      else head = `${winner.name} 勝`;
      body = `<p class="num" style="margin:0">${esc(S.host.name)} <b>${r.votes_host}</b> 票 : <b>${r.votes_challenger}</b> 票 ${esc(S.challenger.name)}</p>`;
      if (r.forfeit_by) body += `<p class="small muted" style="margin:0">${esc(nameOf(r.forfeit_by)?.name || '')} 中途逃跑，判輸</p>`;
      const e = r.exp && r.exp[String(ME.id)];
      if (e) body += `<div class="expbox"><b>+${e.gained} EXP</b>${e.leveled_up ? `<div>升級！Lv.${e.old_level} → <b>Lv.${e.new_level}</b>${e.new_title ? `，獲得頭銜「${esc(e.title)}」` : ''}</div>` : ''}</div>`;
    }
    ov.className = 'overlay ' + cls;
    const loseImg = (cls === 'lose' && S.status !== 'cancelled' && R.loseGif) ? `<div class="react"><img class="react-gif" src="${esc(R.loseGif)}" alt="失敗圖"></div>` : '';
    ov.innerHTML = `<div class="panel">${loseImg}<div class="headline">${esc(head)}</div>${body}
      <div class="btns"><a class="btn" href="${R.resultUrl}">看完整紀錄</a><button class="btn ghost" type="button" id="closeOv">留在房間</button></div></div>`;
    document.body.appendChild(ov);
    $('closeOv').addEventListener('click', () => ov.remove());
  }

  // ---------- 離開 ----------
  $('leaveBtn').addEventListener('click', () => {
    if (S && S.status === 'battle' && amPlayer() && !confirm('對戰中離開會直接判輸，確定要逃跑嗎？')) return;
    if (S && ['waiting_opponent', 'waiting_judges'].includes(S.status) && myRole() === 'host' && !confirm('房主離開會解散房間，確定嗎？')) return;
    socket.emit('leave_room', { code: R.code }, () => (location.href = R.lobbyUrl));
    setTimeout(() => (location.href = R.lobbyUrl), 800);
  });

  // ---------- 檢舉 ----------
  let reportId = null;
  chat.addEventListener('click', e => {
    const b = e.target.closest('.report');
    if (!b) return;
    reportId = Number(b.dataset.id);
    $('reportQuote').textContent = '「' + b.closest('.col').querySelector('.bubble').textContent + '」';
    $('reportReason').value = '';
    $('reportModal').hidden = false;
  });
  $('reportCancel').addEventListener('click', () => ($('reportModal').hidden = true));
  $('reportForm').addEventListener('submit', async e => {
    e.preventDefault();
    try {
      const res = await App.post(R.reportUrl, { message_id: reportId, reason: $('reportReason').value });
      App.toast(res.ok ? (res.already ? '你已經檢舉過這句了' : '已送出檢舉，服主會盡快處理') : res.error || '檢舉失敗');
    } catch (err) { App.toast('檢舉失敗'); }
    $('reportModal').hidden = true;
  });
})();
