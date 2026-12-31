// L'application n'est plus installable : ce programme prend la place du veilleur déjà posé, puis se retire.
self.addEventListener("install", () => {
  self.skipWaiting();
  // Sans attendre d'être actif : le navigateur le fait parfois patienter cinq minutes derrière le veilleur. La demande
  // passe après l'installation : l'attendre ici la bloquerait.
  void self.registration.unregister();
});
self.addEventListener("activate", (evenement) => {
  evenement.waitUntil(self.registration.unregister());
});
