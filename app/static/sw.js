/* flow-clone 서비스 워커 — 폰 알림(웹 푸시) 전용.
 * 루트(/sw.js)로 등록해야 스코프가 사이트 전체가 된다(/static/sw.js로 등록하면 스코프가 /static/ 밑으로 좁아짐).
 * 여기서 하는 일 둘뿐: ① push 이벤트가 오면 반드시 보이는 알림을 하나 띄운다(showNotification)
 *                     ② 그 알림을 누르면 원인 게시물(또는 알림함)을 새 탭으로 열거나, 이미 열린 탭이 있으면 그리 옮긴다.
 */

self.addEventListener('install', function () {
  self.skipWaiting();
});

self.addEventListener('activate', function (event) {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('push', function (event) {
  var payload = { title: 'flow-clone', body: '', url: '/noti' };
  if (event.data) {
    try {
      var parsed = event.data.json();
      payload.title = parsed.title || payload.title;
      payload.body = parsed.body || payload.body;
      payload.url = parsed.url || payload.url;
    } catch (e) {
      payload.body = event.data.text();
    }
  }
  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      data: { url: payload.url },
      tag: 'flow-clone-noti',
    })
  );
});

self.addEventListener('notificationclick', function (event) {
  event.notification.close();
  var targetUrl = (event.notification.data && event.notification.data.url) || '/noti';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
      for (var i = 0; i < list.length; i++) {
        var client = list[i];
        if ('focus' in client) {
          client.focus();
          if ('navigate' in client) client.navigate(targetUrl);
          return;
        }
      }
      if (self.clients.openWindow) return self.clients.openWindow(targetUrl);
    })
  );
});
