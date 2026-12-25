import { createHmac } from "node:crypto";

import type { Page } from "@playwright/test";

// Le téléphone d'une personne qui a activé la double authentification.

/**
 * Calcule le code qu'un téléphone afficherait (TOTP, RFC 6238).
 *
 * @param secret - Secret en base 32, montré sous l'image.
 * @param decalage - Périodes de 30 secondes après maintenant. L'API en accepte une
 * d'avance : de quoi donner un second code sans attendre.
 * @returns Les six chiffres.
 */
export function codeDuTelephone(secret: string, decalage = 0): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const bits = (secret.match(/\S/g) ?? [])
    .map((lettre) => alphabet.indexOf(lettre).toString(2).padStart(5, "0"))
    .join("");
  const cle = Buffer.from((bits.match(/.{8}/g) ?? []).map((octet) => parseInt(octet, 2)));
  const pas = Buffer.alloc(8);
  pas.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000) + decalage));
  const empreinte = createHmac("sha1", cle).update(pas).digest();
  const debut = empreinte.readUInt8(19) & 15;
  const nombre = (empreinte.readUInt32BE(debut) & 0x7fffffff) % 1_000_000;
  return nombre.toString().padStart(6, "0");
}

/**
 * Attend une période de 30 secondes assez longue pour y faire un geste.
 *
 * @param page - La page.
 */
export async function eviterLaBascule(page: Page) {
  const reste = 30_000 - (Date.now() % 30_000);
  if (reste < 5_000) await page.waitForTimeout(reste);
}
