/**
 * Clés d'accès : fait créer une clé à l'appareil, et lui fait signer un défi.
 *
 * Le navigateur demande lui-même le doigt, le visage ou le code de l'appareil ; la page n'en voit
 * rien. Elle ne fait que traduire entre l'API, qui écrit les octets en texte, et le navigateur.
 */
import { useSyncExternalStore } from "react";

import type {
  CleACreer,
  CreationDeCle,
  DefiASigner,
  SignatureDeCle,
} from "@/contrats/cles_d_acces";
import { ErreurApi } from "@/lib/api";
import { nomDe } from "@/lib/personnes";

/** Pourquoi les clés ne peuvent pas servir ici, dit à la personne. */
const OBSTACLES = {
  http: "Les clés d'accès demandent une page chiffrée (HTTPS). Parlez-en à votre administrateur.",
  ip: "Les clés d'accès demandent une adresse avec un nom. Cette page est ouverte par une adresse IP.",
  poste:
    "Les clés d'accès demandent une adresse avec un nom. Sur ce poste, ouvrez l'application avec « localhost » à la place de « 127.0.0.1 ».",
  navigateur:
    "Ce navigateur ne connaît pas les clés d'accès. Mettez-le à jour, ou essayez-en un autre.",
} as const;

/**
 * Dit ce qui empêche d'employer une clé d'accès sur cette page.
 *
 * @returns La raison à montrer, `null` si rien ne l'empêche, ou `undefined` tant que la page ne le
 * sait pas : compilée d'avance, elle ignore d'où elle sera servie.
 */
export function useObstacleAuxCles(): string | null | undefined {
  return useSyncExternalStore(
    () => () => undefined,
    obstacleAuxCles,
    () => undefined,
  );
}

/**
 * Cherche ce qui empêche les clés de servir.
 *
 * @returns La raison, ou `null`.
 */
function obstacleAuxCles(): string | null {
  if (!window.isSecureContext) return OBSTACLES.http;
  if (location.hostname === "127.0.0.1") return OBSTACLES.poste;
  // Une adresse IPv6 est entre crochets.
  if (/^(\d+(\.\d+){3}|\[.*\])$/.test(location.hostname)) return OBSTACLES.ip;
  return "PublicKeyCredential" in window ? null : OBSTACLES.navigateur;
}

/**
 * Fait créer une clé à l'appareil de la personne.
 *
 * @param aCreer - Réponse de « POST /api/compte/cles/defi ».
 * @param nom - Nom que la personne donne à la clé.
 * @returns La demande à envoyer à « POST /api/compte/cles ».
 * @throws {@link ErreurApi} si la personne renonce, ou si l'appareil a déjà une clé.
 */
export async function creerLaCle(aCreer: CleACreer, nom: string): Promise<CreationDeCle> {
  const cle = await demander(() =>
    navigator.credentials.create({
      publicKey: {
        challenge: enOctets(aCreer.defi),
        rp: { id: aCreer.domaine, name: aCreer.application },
        user: {
          id: enOctets(aCreer.personne),
          name: aCreer.email,
          displayName: nomDe(aCreer),
        },
        pubKeyCredParams: aCreer.algorithmes.map((alg) => ({ type: "public-key", alg })),
        excludeCredentials: aCreer.deja.map(designer),
        authenticatorSelection: {
          // Gardée dans l'appareil avec le nom du compte : rien n'est à taper pour entrer.
          residentKey: "required",
          requireResidentKey: true,
          userVerification: "required",
        },
        attestation: "none",
      },
    }),
  );
  const reponse = cle.response as AuthenticatorAttestationResponse;
  return {
    nom,
    client: enTexte(reponse.clientDataJSON),
    attestation: enTexte(reponse.attestationObject),
  };
}

/**
 * Fait signer un défi par une clé de la personne.
 *
 * @param aSigner - Réponse de « GET /api/session/cle » ou de « GET /api/session/preuve/cle ».
 * @returns La demande à renvoyer à la même adresse.
 * @throws {@link ErreurApi} si la personne renonce, ou si l'appareil n'a pas de clé.
 */
export async function signerLeDefi(aSigner: DefiASigner): Promise<SignatureDeCle> {
  const cle = await demander(() =>
    navigator.credentials.get({
      publicKey: {
        challenge: enOctets(aSigner.defi),
        rpId: aSigner.domaine,
        allowCredentials: aSigner.cles.map(designer),
        userVerification: "required",
      },
    }),
  );
  const reponse = cle.response as AuthenticatorAssertionResponse;
  return {
    cle: enTexte(cle.rawId),
    client: enTexte(reponse.clientDataJSON),
    appareil: enTexte(reponse.authenticatorData),
    signature: enTexte(reponse.signature),
    personne: reponse.userHandle && enTexte(reponse.userHandle),
  };
}

/**
 * Attend la réponse de l'appareil, et traduit ses refus.
 *
 * @param geste - L'appel au navigateur.
 * @returns La clé créée ou employée.
 * @throws {@link ErreurApi} si l'appareil n'a rien rendu.
 */
async function demander(geste: () => Promise<Credential | null>): Promise<PublicKeyCredential> {
  let cle: Credential | null;
  try {
    cle = await geste();
  } catch (erreur) {
    if (!(erreur instanceof DOMException)) throw erreur;
    throw new ErreurApi(expliquer(erreur.name), undefined, { cause: erreur });
  }
  if (!cle) throw new ErreurApi(expliquer(""));
  return cle as PublicKeyCredential;
}

/**
 * Dit à la personne pourquoi l'appareil n'a rien rendu.
 *
 * @param genre - Nom de l'erreur, donné par le navigateur.
 * @returns La phrase à montrer.
 */
function expliquer(genre: string): string {
  switch (genre) {
    case "InvalidStateError":
      return "Cet appareil a déjà une clé d'accès pour votre compte.";
    case "SecurityError":
      return "Le navigateur refuse les clés d'accès à cette adresse. Le certificat du serveur n'est peut-être pas reconnu.";
    case "NotSupportedError":
      return "Cet appareil ne sait pas garder de clé d'accès. Choisissez votre téléphone, ou un autre appareil.";
    default:
      // Le navigateur ne distingue pas un refus, une attente trop longue et une clé absente.
      return "Aucune clé d'accès n'a servi : le geste a été annulé, ou cet appareil n'en a pas pour cette application.";
  }
}

/**
 * Désigne une clé au navigateur.
 *
 * @param numero - Numéro de la clé, donné par l'API.
 * @returns Sa description.
 */
function designer(numero: string): PublicKeyCredentialDescriptor {
  return { type: "public-key", id: enOctets(numero) };
}

/**
 * Lit des octets écrits en base64url.
 *
 * @param texte - Le texte, sans « = ».
 * @returns Les octets.
 */
function enOctets(texte: string): Uint8Array<ArrayBuffer> {
  const lu = atob(texte.replaceAll("-", "+").replaceAll("_", "/"));
  return Uint8Array.from(lu, (caractere) => caractere.charCodeAt(0));
}

/**
 * Écrit des octets en base64url.
 *
 * @param octets - Les octets.
 * @returns Le texte, sans « = ».
 */
function enTexte(octets: ArrayBuffer): string {
  const lu = Array.from(new Uint8Array(octets), (octet) => String.fromCharCode(octet)).join("");
  return btoa(lu).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}
