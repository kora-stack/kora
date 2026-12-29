import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ClesDAcces } from "@/components/compte/cles-d-acces";
import { Preuve } from "@/components/compte/preuve";
import { Connecte } from "@/components/connecte";
import { Connexion } from "@/components/connexion";

import {
  cliquer,
  CONNECTEE,
  essai,
  json,
  PERSONNE,
  refus,
  remplir,
  vide,
  visiter,
} from "./fausse-api";

/** Octets dont l'écriture change entre base64 et base64url : « -_8 ». */
const OCTETS = new Uint8Array([251, 255]).buffer;
const SIGNEE = {
  rawId: OCTETS,
  response: {
    clientDataJSON: OCTETS,
    authenticatorData: OCTETS,
    signature: OCTETS,
    userHandle: null,
  },
};
const A_SIGNER = { defi: "-_8", domaine: "essai.test", cles: ["-_8"] };
const A_CREER = {
  defi: "-_8",
  domaine: "essai.test",
  application: "Clinique",
  personne: "-_8",
  email: "awa@exemple.ci",
  nom: "Awa",
  algorithmes: [-7],
  deja: ["-_8"],
};
const CLE = {
  id: "0198",
  nom: "Téléphone",
  domaine: "essai.test",
  ici: true,
  cree_le: "2026-12-28T08:00:00Z",
  employee_le: null,
};

const appareil = { create: vi.fn(), get: vi.fn() };

beforeEach(() => {
  appareil.create.mockReset();
  appareil.get.mockReset();
  vi.stubGlobal("PublicKeyCredential", vi.fn());
  Object.defineProperty(navigator, "credentials", { value: appareil, configurable: true });
});

/** Affiche la carte des clés, dans la page « Mon compte ». */
function afficher() {
  visiter("/compte/");
  render(
    <Connecte>
      <Preuve>
        <ClesDAcces />
      </Preuve>
    </Connecte>,
  );
}

/** Contrôle que le curseur n'est pas perdu : un lecteur d'écran repartirait du haut de la page. */
async function curseurSurAjouter() {
  await waitFor(() => {
    expect(document.activeElement?.textContent).toBe("Ajouter une clé d'accès");
  });
}

describe("Connexion avec une clé d'accès", () => {
  beforeEach(() => {
    visiter("/connexion/?retour=%2Fpatients%2F");
    essai.reponses["GET /api/session"] = json(PERSONNE);
    essai.reponses["GET /api/session/cle"] = json({ ...A_SIGNER, cles: [] });
  });

  it("entre sans rien taper, et ramène à la page demandée", async () => {
    appareil.get.mockResolvedValue(SIGNEE);
    essai.reponses["POST /api/session/cle"] = json(CONNECTEE);
    render(<Connexion />);
    await cliquer("Entrer avec une clé d'accès");

    await waitFor(() => {
      expect(essai.departs).toEqual(["/patients/"]);
    });
    const [{ publicKey }] = appareil.get.mock.calls[0] as [CredentialRequestOptions];
    expect(publicKey).toMatchObject({
      rpId: "essai.test",
      allowCredentials: [],
      userVerification: "required",
    });
    expect([...new Uint8Array(publicKey?.challenge as ArrayBuffer)]).toEqual([251, 255]);
    expect(essai.recues.at(-1)).toEqual([
      "POST /api/session/cle",
      { cle: "-_8", client: "-_8", appareil: "-_8", signature: "-_8", personne: null },
    ]);
  });

  it("dit ce qui s'est passé si l'appareil ou l'API refuse, et laisse le mot de passe", async () => {
    appareil.get
      .mockRejectedValueOnce(new DOMException("", "NotAllowedError"))
      .mockResolvedValueOnce(SIGNEE);
    essai.reponses["POST /api/session/cle"] = refus(401, "Cette clé n'ouvre aucun compte ici.");
    render(<Connexion />);
    await cliquer("Entrer avec une clé d'accès");
    expect((await screen.findByRole("alert")).textContent).toMatch("Aucune clé d'accès n'a servi");

    await cliquer("Entrer avec une clé d'accès");
    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe("Cette clé n'ouvre aucun compte ici.");
    });
    expect(essai.departs).toEqual([]);
    expect(screen.getByLabelText("Mot de passe")).toBeDefined();
  });

  it.each([
    ["en HTTP", () => vi.stubGlobal("isSecureContext", false)],
    ["par une adresse IP", () => Object.assign(location, { hostname: "192.168.1.10" })],
    ["dans un vieux navigateur", () => Reflect.deleteProperty(window, "PublicKeyCredential")],
  ])("ne propose rien %s", async (_ou, preparer) => {
    preparer();
    render(<Connexion />);
    expect(await screen.findByRole("button", { name: "Se connecter" })).toBeDefined();
    expect(screen.queryByRole("button", { name: /clé d'accès/ })).toBeNull();
  });
});

describe("ClesDAcces", () => {
  it("crée une clé, puis la montre", async () => {
    essai.reponses["GET /api/compte/cles"] = [json([]), json([CLE])];
    essai.reponses["POST /api/compte/cles/defi"] = json(A_CREER);
    essai.reponses["POST /api/compte/cles"] = json(CLE);
    appareil.create.mockResolvedValue({
      response: { clientDataJSON: OCTETS, attestationObject: OCTETS },
    });
    afficher();
    await cliquer("Ajouter une clé d'accès");
    // Refusé avant l'appareil : il garderait une clé que l'API n'a pas.
    remplir("Nom de la clé", "  ");
    await cliquer("Créer la clé");
    expect((await screen.findByRole("alert")).textContent).toBe("Donnez un nom à cette clé.");
    expect(appareil.create).not.toHaveBeenCalled();
    remplir("Nom de la clé", "Téléphone");
    await cliquer("Créer la clé");

    expect(await screen.findByText(/jamais employée/)).toBeDefined();
    await curseurSurAjouter();
    expect(screen.getByRole("status").textContent).toMatch("Clé créée");
    const [{ publicKey }] = appareil.create.mock.calls[0] as [CredentialCreationOptions];
    expect(publicKey).toMatchObject({
      rp: { id: "essai.test", name: "Clinique" },
      user: { name: "awa@exemple.ci", displayName: "Awa" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }],
      authenticatorSelection: { residentKey: "required", userVerification: "required" },
      attestation: "none",
    });
    expect(publicKey?.excludeCredentials).toHaveLength(1);
    expect(essai.recues).toContainEqual([
      "POST /api/compte/cles",
      { nom: "Téléphone", client: "-_8", attestation: "-_8" },
    ]);
  });

  it("dit qu'un appareil a déjà sa clé, et garde le formulaire", async () => {
    essai.reponses["GET /api/compte/cles"] = json([CLE]);
    essai.reponses["POST /api/compte/cles/defi"] = json(A_CREER);
    appareil.create.mockRejectedValue(new DOMException("", "InvalidStateError"));
    afficher();
    await cliquer("Ajouter une clé d'accès");
    await cliquer("Créer la clé");
    expect((await screen.findByRole("alert")).textContent).toMatch("a déjà une clé");
    await cliquer("Annuler");
    expect(screen.queryByLabelText("Nom de la clé")).toBeNull();
    await curseurSurAjouter();
  });

  it("retire une clé, après une preuve donnée par une autre", async () => {
    const PREUVE = refus(403, "Redonnez votre mot de passe.", { type: "kora:preuve-necessaire" });
    const ancienne = {
      ...CLE,
      id: "0199",
      nom: "Vieux portable",
      domaine: "ancien.test",
      ici: false,
    };
    essai.reponses["GET /api/compte/cles"] = [json([CLE, ancienne]), json([CLE])];
    essai.reponses["DELETE /api/compte/cles/0199"] = [PREUVE, vide];
    essai.reponses["GET /api/session/preuve/cle"] = json(A_SIGNER);
    essai.reponses["POST /api/session/preuve/cle"] = vide;
    appareil.get.mockResolvedValue(SIGNEE);
    afficher();
    expect(await screen.findByText(/Créée pour ancien.test/)).toBeDefined();
    await cliquer("Retirer la clé Vieux portable");
    await cliquer("Employer une clé d'accès");

    await waitFor(() => {
      expect(screen.queryByText("Vieux portable")).toBeNull();
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("status").textContent).toMatch("Clé retirée");
    await curseurSurAjouter();
  });

  it("ne propose que le mot de passe à qui n'a pas de clé", async () => {
    const PREUVE = refus(403, "Redonnez votre mot de passe.", { type: "kora:preuve-necessaire" });
    essai.reponses["GET /api/compte/cles"] = json([]);
    essai.reponses["POST /api/compte/cles/defi"] = PREUVE;
    essai.reponses["GET /api/session/preuve/cle"] = json({ ...A_SIGNER, cles: [] });
    afficher();
    await cliquer("Ajouter une clé d'accès");
    await cliquer("Créer la clé");
    await screen.findByRole("dialog");
    await waitFor(() => {
      expect(essai.recues.at(-1)?.[0]).toBe("GET /api/session/preuve/cle");
    });
    expect(screen.queryByRole("button", { name: "Employer une clé d'accès" })).toBeNull();
  });

  it("dit pourquoi, là où les clés ne marchent pas", async () => {
    vi.stubGlobal("isSecureContext", false);
    essai.reponses["GET /api/compte/cles"] = json([]);
    afficher();
    expect(await screen.findByText(/demandent une page chiffrée/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Ajouter une clé d'accès" })).toBeNull();
  });
});
