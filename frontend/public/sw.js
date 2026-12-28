/* Shows the stack's notifications and opens the page each one names. It handles nothing else. */
self.addEventListener('push', (event) => {
  let note = { title: 'Home', body: '', url: '/' };
  try {
    note = { ...note, ...event.data.json() };
  } catch {
    /* an empty push still shows something */
  }
  event.waitUntil(
    self.registration.showNotification(note.title, {
      body: note.body,
      tag: note.tag || undefined,
      data: { url: note.url },
    }),
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = new URL(event.notification.data?.url || '/', self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((open) => {
      const same = open.find((c) => c.url === url);
      return same ? same.focus() : self.clients.openWindow(url);
    }),
  );
});
