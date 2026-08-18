/* flow-clone 공용 프런트 부품 — P0가 만들고 A~D가 그대로 가져다 쓴다.
 * 이름 계약(계획.md "P0 상세" 4절): flowFetch(url, data) · toast(msg) · openComposer(type) · closeComposer()
 * 덤으로 notReady(label) — "이번에 안 만들었습니다" 안내를 한 군데서 통일해서 띄우는 도우미.
 * 브라우저 기본 경고창이나 전체 새로고침으로 때우는 코드는 기준표 [자동] 검사에서 전부 금지라 이 파일 어디에도 없다.
 */

/* ---------- flowFetch — JSON POST 도우미 ----------
 * 사용법: const created = await flowFetch('/api/projects/1/posts', {type:'task', title:'...'});
 * 실패하면 toast로 알리고 에러를 던진다(호출부에서 필요하면 잡아서 추가 처리). */
async function flowFetch(url, data) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data || {}),
  });
  const text = await res.text();
  let payload = null;
  if (text) {
    try { payload = JSON.parse(text); } catch (e) { payload = null; }
  }
  if (!res.ok) {
    const msg = (payload && (payload.detail || payload.message)) || ('요청이 실패했습니다 (' + res.status + ')');
    toast(msg);
    const err = new Error(msg);
    err.status = res.status;
    err.payload = payload;
    throw err;
  }
  return payload;
}

/* ---------- toast — 화면 안 알림(alert 대체) ----------
 * 사용법: toast('저장했습니다') */
let _toastBox = null;
function toast(msg) {
  if (!_toastBox) {
    _toastBox = document.createElement('div');
    _toastBox.className = 'toast-box';
    document.body.appendChild(_toastBox);
  }
  const el = document.createElement('div');
  el.className = 'toast-item';
  el.textContent = msg;
  _toastBox.appendChild(el);
  requestAnimationFrame(function () { el.classList.add('show'); });
  setTimeout(function () {
    el.classList.remove('show');
    setTimeout(function () { el.remove(); }, 220);
  }, 2600);
}

/* "이번에 안 만들었습니다" 계열 안내 문구를 한 군데서 통일 — 북마크·다시 알림·서식·첨부·위치·
 * 임시저장·필터·그룹화·숨김 등 여러 버튼이 전부 같은 문구를 쓰므로 이름 계약에 얹어 둔다. */
function notReady(label) {
  toast((label ? label + ' — ' : '') + '이 기능은 이번에 안 만들었습니다.');
}

/* ---------- 글쓰기 모달 ----------
 * 계약(B가 _composer.html에서 이 id/class/data속성으로 마크업할 것):
 *   #composer-modal[hidden]        모달 루트. 기본 hidden 속성으로 닫혀 있다.
 *     .composer-backdrop           클릭하면 닫힘(반투명 어둡기는 style.css가 그림)
 *     .composer-dialog             가운데 뜨는 카드 — 이 안 클릭은 안 닫힘
 *       [data-composer-type="post|task|schedule|todo|vote"]  유형 탭 — openComposer(type)이 .on 토글
 *       [data-composer-panel="post|task|schedule|todo|vote"] 유형별 입력 패널 — 안 맞는 건 hidden 처리
 */
function openComposer(type) {
  const modal = document.getElementById('composer-modal');
  if (!modal) return;
  modal.hidden = false;
  document.body.classList.add('modal-open');
  if (type) {
    modal.dataset.activeType = type;
    modal.querySelectorAll('[data-composer-type]').forEach(function (el) {
      el.classList.toggle('on', el.dataset.composerType === type);
    });
    modal.querySelectorAll('[data-composer-panel]').forEach(function (el) {
      el.hidden = el.dataset.composerPanel !== type;
    });
  }
  const firstInput = modal.querySelector('.composer-dialog input, .composer-dialog textarea');
  if (firstInput) firstInput.focus();
}

function closeComposer() {
  const modal = document.getElementById('composer-modal');
  if (!modal) return;
  modal.hidden = true;
  document.body.classList.remove('modal-open');
}

document.addEventListener('click', function (e) {
  if (e.target.classList && e.target.classList.contains('composer-backdrop')) closeComposer();
});
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') {
    const modal = document.getElementById('composer-modal');
    if (modal && !modal.hidden) closeComposer();
  }
});

/* ---------- 모바일 서랍 메뉴 (좁은 화면에서 좌측 사이드바 대신 쓰는 슬라이드 서랍) ----------
 * 폭 900px 이하에서만 의미가 있다(그 위에서는 CSS가 항상 열린 사이드바를 그대로 보여준다).
 * 열림/닫힘 = body.drawer-open 클래스 하나로 제어(app-rail.css/style.css가 그 클래스를 보고 그린다). */
function toggleDrawer() {
  if (document.body.classList.contains('drawer-open')) closeDrawer();
  else openDrawer();
}
function openDrawer() {
  document.body.classList.add('drawer-open');
  const btn = document.getElementById('hamburger-btn');
  if (btn) btn.setAttribute('aria-expanded', 'true');
}
function closeDrawer() {
  document.body.classList.remove('drawer-open');
  const btn = document.getElementById('hamburger-btn');
  if (btn) btn.setAttribute('aria-expanded', 'false');
}
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closeDrawer();
});
window.addEventListener('resize', function () {
  if (window.innerWidth > 900) closeDrawer();
});

/* ---------- 만들기 + 버튼(FAB) 스피드 다이얼 (feed.html 전용, 폰 폭에서만 보임) ----------
 * 계약: #fab-btn(누르면 토글) · #fab-dial[hidden](5유형 버튼 묶음).
 * 각 다이얼 버튼은 자기 onclick 안에서 closeFabDial() 후 openComposer(type)을 부른다(이름 계약 재사용).
 * 바깥 탭·ESC로 닫힘 — alert류 없이 hidden 속성 하나로 여닫는다. */
function toggleFabDial() {
  const dial = document.getElementById('fab-dial');
  if (!dial) return;
  if (dial.hidden) openFabDial(); else closeFabDial();
}
function openFabDial() {
  const dial = document.getElementById('fab-dial');
  const btn = document.getElementById('fab-btn');
  if (!dial) return;
  dial.hidden = false;
  if (btn) { btn.classList.add('open'); btn.setAttribute('aria-expanded', 'true'); }
}
function closeFabDial() {
  const dial = document.getElementById('fab-dial');
  const btn = document.getElementById('fab-btn');
  if (!dial) return;
  dial.hidden = true;
  if (btn) { btn.classList.remove('open'); btn.setAttribute('aria-expanded', 'false'); }
}
document.addEventListener('click', function (e) {
  const dial = document.getElementById('fab-dial');
  const btn = document.getElementById('fab-btn');
  if (!dial || dial.hidden) return;
  if (dial.contains(e.target) || (btn && btn.contains(e.target))) return;
  closeFabDial();
});
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closeFabDial();
});

/* ---------- 초대 링크 팝오버 (_tabs.html "초대하기" 버튼 전용) ----------
 * 계약: .invite-wrap 안에 #invite-popover[hidden] · #invite-link-input · .invite-copy-btn.
 * 클릭하면 그 자리에서 fetch로 초대 토큰을 만들고 링크만 보여준다 — 새 페이지 이동·새로고침 없음. */
async function openInvitePopover(pid) {
  const pop = document.getElementById('invite-popover');
  const input = document.getElementById('invite-link-input');
  if (!pop || !input) return;
  pop.hidden = false;
  input.value = '링크를 만드는 중입니다…';
  try {
    const created = await flowFetch('/api/projects/' + pid + '/invites', {});
    input.value = created.url;
    input.focus();
    input.select();
  } catch (e) {
    closeInvitePopover();
  }
}
function closeInvitePopover() {
  const pop = document.getElementById('invite-popover');
  if (pop) pop.hidden = true;
}
async function copyInviteLink() {
  const input = document.getElementById('invite-link-input');
  if (!input || !input.value) return;
  try {
    await navigator.clipboard.writeText(input.value);
    toast('초대 링크를 복사했습니다');
  } catch (e) {
    input.focus();
    input.select();
    toast('자동 복사가 막혀 있습니다 — 링크가 선택돼 있으니 Ctrl+C로 복사해 주세요');
  }
}
document.addEventListener('click', function (e) {
  const pop = document.getElementById('invite-popover');
  const wrap = document.querySelector('.invite-wrap');
  if (!pop || pop.hidden) return;
  if (wrap && wrap.contains(e.target)) return;
  closeInvitePopover();
});
document.addEventListener('keydown', function (e) {
  if (e.key === 'Escape') closeInvitePopover();
});
