import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

import { beforeEach, describe, expect, it, vi } from "vitest";

const ADRESSE = "/api/installable/veilleur.js";

/**
 * Joue un programme déjà posé dans le navigateur.
 *
 * @param adresse - Son adresse.
 * @returns Le programme.
 */
const pose = (adresse: string) => ({
  active: { scriptURL: `https://salon.test${adresse}` },
  scope: "https://salon.test/",
  unregister: vi.fn(() => Promise.resolve(true)),
});

/**
 * Règle le veilleur dans un navigateur neuf.
 *
 * @param poses - Les programmes déjà posés.
 * @param installables - Les réglages, l'un après l'autre.
 * @returns La fonction qui pose un programme.
 */
async function regler(poses: ReturnType<typeof pose>[], ...installables: boolean[]) {
  const register = vi.fn(() => Promise.resolve());
  const serviceWorker = { getRegistrations: () => Promise.resolve(poses), register };
  Object.defineProperty(navigator, "serviceWorker", { value: serviceWorker, configurable: true });
  const { reglerLeVeilleur } = await import("@/lib/veilleur");
  for (const installable of installables) await reglerLeVeilleur(installable);
  return register;
}

describe("le veilleur", () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it("est posé une fois, pour toute l'application, et jamais gardé en cache", async () => {
    const register = await regler([], true, true);
    expect(register).toHaveBeenCalledExactlyOnceWith(ADRESSE, {
      scope: "/",
      updateViaCache: "none",
    });
  });

  it("est retiré quand la fonction est éteinte, sans toucher à celui du projet", async () => {
    const [notre, autre] = [pose(ADRESSE), pose("/le-mien.js")];
    const register = await regler([notre, autre], false);
    expect(notre.unregister).toHaveBeenCalledOnce();
    expect(autre.unregister).not.toHaveBeenCalled();
    expect(register).not.toHaveBeenCalled();
  });

  it("ne prend pas la place de celui du projet", async () => {
    expect(await regler([pose("/le-mien.js")], true)).not.toHaveBeenCalled();
  });

  it("ne gêne pas l'application si le navigateur le refuse", async () => {
    const register = await regler([], false);
    register.mockRejectedValueOnce(new Error("certificat inconnu"));
    const { reglerLeVeilleur } = await import("@/lib/veilleur");
    await reglerLeVeilleur(true);
    // La page suivante réessaie.
    await reglerLeVeilleur(true);
    expect(register).toHaveBeenCalledTimes(2);
  });
});

describe("le programme qui prend sa place, puis se retire", () => {
  it("demande son retrait dès l'installation, sans l'attendre", () => {
    const ecoutes = new Map<string, (evenement: unknown) => void>();
    const [unregister, skipWaiting, waitUntil] = [pose("").unregister, vi.fn(), vi.fn()];
    const self = {
      addEventListener: (nom: string, suite: (evenement: unknown) => void) =>
        ecoutes.set(nom, suite),
      registration: { unregister },
      skipWaiting,
    };
    runInNewContext(readFileSync("../backend/app/installable/retrait.js", "utf8"), { self });

    // Edge le garde parfois en attente cinq minutes avant de l'activer : le retrait ne doit pas en
    // dépendre.
    ecoutes.get("install")?.({ waitUntil });
    expect(skipWaiting).toHaveBeenCalledOnce();
    expect(unregister).toHaveBeenCalledOnce();
    // Le navigateur ne retire rien pendant une installation : l'attendre ici la bloquerait.
    expect(waitUntil).not.toHaveBeenCalled();

    // Un navigateur qui l'active quand même le retire encore.
    ecoutes.get("activate")?.({ waitUntil });
    expect(unregister).toHaveBeenCalledTimes(2);
    expect(waitUntil).toHaveBeenCalledOnce();
  });
});
