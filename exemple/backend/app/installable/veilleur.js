// Montre une page claire quand le serveur ne répond pas. Il ne garde rien dans le navigateur : ni page, ni réponse de
// l'API. Toute demande va au serveur, et sa réponse passe telle quelle, même une erreur.
const PAGE = "__PAGE__";
const PROTECTION = "__PROTECTION__";

// Il remplace aussitôt le précédent. Il ne sait rien des fichiers de l'application : aucun désaccord n'est possible.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (evenement) => {
  evenement.waitUntil(
    Promise.all([
      // Sans cela, chaque page attendrait le réveil du veilleur avant d'être demandée.
      self.registration.navigationPreload?.enable(),
      self.clients.claim(),
    ]),
  );
});

self.addEventListener("fetch", (evenement) => {
  // Seulement l'ouverture d'une page. Le reste ne passe pas par lui.
  if (evenement.request.mode === "navigate" && evenement.request.method === "GET") {
    evenement.respondWith(ouvrir(evenement));
  }
});

async function ouvrir(evenement) {
  try {
    return (await evenement.preloadResponse) ?? (await fetch(evenement.request));
  } catch {
    return new Response(PAGE, {
      status: 503,
      statusText: "Pas de connexion",
      headers: {
        "content-type": "text/html; charset=utf-8",
        "content-security-policy": PROTECTION,
        "cache-control": "no-store",
        "referrer-policy": "no-referrer",
        "x-content-type-options": "nosniff",
      },
    });
  }
}
