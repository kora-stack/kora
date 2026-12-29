// L'application n'est plus installable : ce programme prend la place du veilleur déjà posé, puis se retire.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (evenement) => {
  evenement.waitUntil(self.registration.unregister());
});
