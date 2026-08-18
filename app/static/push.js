/* flow-clone 폰 알림(웹 푸시) 켜기/끄기 — noti.html에서만 로드(공용 app.js는 안 건드림).
 * 계약: #push-panel[data-vapid-key] · #push-panel-desc(안내문) · #push-toggle-btn[hidden](켜기/끄기 버튼).
 * 알림 권한 요청(Notification.requestPermission)은 반드시 이 버튼 클릭 안에서만 일어난다 — 자동 요청 금지.
 */

function pushUrlBase64ToUint8Array(base64String) {
  var padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  var base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  var raw = window.atob(base64);
  var out = new Uint8Array(raw.length);
  for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

function pushIsStandalone() {
  return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
    window.navigator.standalone === true;
}

function pushIsIos() {
  var ua = navigator.userAgent || '';
  var isIphoneIpad = /iPad|iPhone|iPod/.test(ua);
  var isIpadOs13Plus = navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1;
  return isIphoneIpad || isIpadOs13Plus;
}

document.addEventListener('DOMContentLoaded', function () {
  var panel = document.getElementById('push-panel');
  var desc = document.getElementById('push-panel-desc');
  var btn = document.getElementById('push-toggle-btn');
  if (!panel || !desc || !btn) return;
  var vapidKey = panel.dataset.vapidKey || '';

  function setDesc(text) {
    desc.textContent = text;
  }

  function showButton(label, off) {
    btn.hidden = false;
    btn.disabled = false;
    btn.textContent = label;
    btn.classList.toggle('push-btn-off', !!off);
  }

  var supported = ('serviceWorker' in navigator) && ('PushManager' in window) && ('Notification' in window);
  if (!supported) {
    setDesc('이 브라우저는 폰 알림(웹 푸시)을 지원하지 않습니다.');
    return;
  }
  if (pushIsIos() && !pushIsStandalone()) {
    setDesc('아이폰에서는 이 화면을 홈 화면에 추가한 뒤, 그 앱에서 켜 주세요.');
    return;
  }
  if (Notification.permission === 'denied') {
    setDesc('알림 권한이 차단되어 있습니다. 브라우저(또는 기기) 알림 설정에서 허용해 주세요.');
    return;
  }

  var registration = null;
  var currentSub = null;

  function refreshUi() {
    if (currentSub) {
      setDesc('이 기기에서 폰 알림이 켜져 있습니다.');
      showButton('폰 알림 끄기', true);
    } else {
      setDesc('버튼을 누르면 담당자 지정·댓글 알림을 이 기기로 받습니다.');
      showButton('폰 알림 켜기', false);
    }
  }

  navigator.serviceWorker.register('/sw.js')
    .then(function (reg) {
      registration = reg;
      return registration.pushManager.getSubscription();
    })
    .then(function (sub) {
      currentSub = sub;
      refreshUi();
    })
    .catch(function () {
      setDesc('알림 준비 중 문제가 발생했습니다. 잠시 후 다시 시도해 주세요.');
    });

  btn.addEventListener('click', function () {
    if (currentSub) {
      pushTurnOff();
    } else {
      pushTurnOn();
    }
  });

  function pushTurnOn() {
    btn.disabled = true;
    Notification.requestPermission().then(function (perm) {
      if (perm !== 'granted') {
        setDesc('알림 권한을 허용해야 폰 알림을 켤 수 있습니다.');
        btn.disabled = false;
        return;
      }
      if (!vapidKey) {
        setDesc('서버 알림 키가 준비되지 않았습니다.');
        btn.disabled = false;
        return;
      }
      registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: pushUrlBase64ToUint8Array(vapidKey),
      }).then(function (sub) {
        return fetch('/api/push/subscribe', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(sub.toJSON()),
        }).then(function () {
          currentSub = sub;
          refreshUi();
        });
      }).catch(function () {
        setDesc('폰 알림을 켜지 못했습니다. 잠시 후 다시 시도해 주세요.');
        btn.disabled = false;
      });
    });
  }

  function pushTurnOff() {
    btn.disabled = true;
    var endpoint = currentSub ? currentSub.endpoint : '';
    currentSub.unsubscribe().then(function () {
      return fetch('/api/push/unsubscribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ endpoint: endpoint }),
      });
    }).then(function () {
      currentSub = null;
      refreshUi();
    }).catch(function () {
      setDesc('폰 알림을 끄지 못했습니다. 잠시 후 다시 시도해 주세요.');
      btn.disabled = false;
    });
  }
});
