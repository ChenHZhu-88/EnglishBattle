/* 共用：CSRF、toast、Socket 連線、好友戰鬥邀請 */
window.App = (function () {
  const csrf = (document.querySelector('meta[name=csrf-token]') || {}).content || '';
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function toast(msg, ms = 3200) {
    const box = document.getElementById('toasts');
    if (!box) return;
    const el = document.createElement('div');
    el.className = 'toast';
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => el.remove(), ms);
  }

  async function post(url, body) {
    const r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify(body || {}),
      credentials: 'same-origin'
    });
    if (!r.ok && r.status !== 400 && r.status !== 403 && r.status !== 404) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  let socket = null;
  if (window.io && window.ME) {
    socket = io();
    socket.on('kicked', d => {
      toast('你已被登出：' + ((d && d.reason) || '帳號已被封禁'), 5000);
      setTimeout(() => (location.href = '/login'), 1800);
    });
    socket.on('invite_accepted', d => { location.href = window.URLS.room.replace('__CODE__', d.code); });
    socket.on('invite_declined', d => toast(`${d.by} 婉拒了你的戰鬥邀請`));

    // ---- 收到戰鬥邀請 ----
    const modal = document.getElementById('inviteModal');
    let current = null, timer = null;
    function closeInvite() { modal.hidden = true; current = null; clearInterval(timer); }
    socket.on('battle_invite', inv => {
      current = inv;
      document.getElementById('inviteText').innerHTML =
        `<b>${esc(inv.from.name)}</b>（Lv.${inv.from.level} ${esc(inv.from.title)}）想跟你吵：<br><b>「${esc(inv.topic)}」</b>`;
      let left = inv.seconds || 60;
      const leftEl = document.getElementById('inviteLeft');
      leftEl.textContent = left;
      clearInterval(timer);
      timer = setInterval(() => { left -= 1; leftEl.textContent = left; if (left <= 0) closeInvite(); }, 1000);
      modal.hidden = false;
    });
    document.getElementById('inviteAccept').addEventListener('click', () => {
      if (!current) return;
      const id = current.invite_id;
      closeInvite();
      socket.emit('invite_reply', { invite_id: id, accept: true }, res => {
        if (res && res.ok && res.code) location.href = window.URLS.room.replace('__CODE__', res.code);
        else toast((res && res.error) || '邀請已失效');
      });
    });
    document.getElementById('inviteDecline').addEventListener('click', () => {
      if (!current) return;
      socket.emit('invite_reply', { invite_id: current.invite_id, accept: false });
      closeInvite();
    });
  }

  return { csrf, esc, toast, post, socket };
})();
