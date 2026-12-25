import { afterEach, describe, expect, it, vi } from "vitest";

import { ErreurApi, envoyer, lire } from "@/lib/api";
import { retourSur } from "@/lib/navigation";
import { nommerNavigateur } from "@/lib/session";

afterEach(() => {
  vi.unstubAllGlobals();
  history.replaceState(null, "", "/");
});

/**
 * Place la page à une adresse, et note les départs vers une autre.
 *
 * @param adresse - Chemin de la page.
 * @returns Les adresses où la page a été menée.
 */
function visiter(adresse: string): string[] {
  const departs: string[] = [];
  const url = new URL(adresse, "http://essai.test");
  vi.stubGlobal("location", {
    origin: url.origin,
    pathname: url.pathname,
    search: url.search,
    hash: url.hash,
    assign: (suivante: string) => departs.push(suivante),
  });
  return departs;
}

/**
 * Fait refuser toute demande par l'API.
 *
 * @param status - Code HTTP.
 * @param type - Genre de l'erreur.
 */
function refuser(status: number, type: string) {
  const corps = JSON.stringify({ type, title: "Refus", status, detail: "Non." });
  const headers = { "content-type": "application/problem+json" };
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response(corps, { status, headers }))),
  );
}

describe("retourSur", () => {
  it.each([
    ["?retour=%2Ffactures%2F%3Fpage%3D2%23bas", "/factures/?page=2#bas"],
    ["", "/"],
    ["?retour=https%3A%2F%2Fpirate.test%2F", "/"],
    ["?retour=%2F%2Fpirate.test", "/"],
    ["?retour=%2F%5Cpirate.test", "/"],
    ["?retour=%2F%09%2Fpirate.test", "/"],
    ["?retour=%2F%2F", "/"],
    // Le navigateur retire « . » et « .. » : il reste « //pirate.test/ ».
    ["?retour=%2F.%2F%2Fpirate.test%2F", "/"],
    ["?retour=%2Fa%2F..%2F%2Fpirate.test%2F", "/"],
    ["?retour=%2F%252e%2F%2Fpirate.test%2F", "/"],
    ["?retour=javascript%3Aalert(1)", "/"],
    // La page de connexion n'est pas une suite : on y resterait.
    ["?retour=%2Fconnexion%2F%3Fretour%3D%252F", "/"],
  ])("de « %s », mène à « %s »", (recherche, attendu) => {
    visiter("/connexion/");
    expect(retourSur(recherche)).toBe(attendu);
  });
});

describe("une demande refusée", () => {
  it("mène à la connexion, et retient la page", async () => {
    const departs = visiter("/factures/?page=2");
    refuser(401, "kora:connexion-necessaire");
    await expect(lire("/api/factures")).rejects.toBeInstanceOf(ErreurApi);
    expect(departs).toEqual(["/connexion/?retour=%2Ffactures%2F%3Fpage%3D2"]);
  });

  it("mène à la double authentification, sans recharger la page qui l'active", async () => {
    const departs = visiter("/factures/");
    refuser(403, "kora:protection-necessaire");
    await expect(envoyer("POST", "/api/factures", {})).rejects.toBeInstanceOf(ErreurApi);
    expect(departs).toEqual(["/compte/"]);

    const surPlace = visiter("/compte/");
    await expect(envoyer("POST", "/api/factures", {})).rejects.toBeInstanceOf(ErreurApi);
    expect(surPlace).toEqual([]);
  });

  it("reste où elle est pour tout autre refus", async () => {
    const departs = visiter("/connexion/");
    refuser(401, "about:blank");
    await expect(envoyer("POST", "/api/session", {})).rejects.toThrow("Non.");
    expect(departs).toEqual([]);
  });
});

describe("envoyer", () => {
  it("envoie du JSON, et accepte une réponse vide", async () => {
    const appel = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal("fetch", appel);
    await expect(envoyer("PUT", "/api/essai", { nom: "Été" })).resolves.toBeUndefined();
    expect(appel).toHaveBeenCalledWith("/api/essai", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: '{"nom":"Été"}',
    });
  });
});

describe("nommerNavigateur", () => {
  it.each([
    ["Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0", "Firefox sur Linux"],
    [
      "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/140.0 Safari/537.36 Edg/140.0",
      "Edge sur Windows",
    ],
    [
      "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605 Version/19 Safari/604",
      "Safari sur iPhone",
    ],
    [
      "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/140.0 Safari/537.36",
      "Chrome sur Android",
    ],
    ["curl/8", "Navigateur inconnu"],
  ])("de « %s », rend « %s »", (annonce, attendu) => {
    expect(nommerNavigateur(annonce)).toBe(attendu);
  });
});
