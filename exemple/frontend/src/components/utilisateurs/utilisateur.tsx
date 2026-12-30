"use client";

import Link from "next/link";
import { useState } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Cases, Formulaire } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import type { EtatDuCompte, RoleADonner, Utilisateur as Personne } from "@/contrats/utilisateurs";
import { COMPTE } from "@/lib/navigation";
import { nomDe, sousLeNom } from "@/lib/personnes";

const ETATS: Record<EtatDuCompte, string> = {
  invite: "Invitation en attente",
  actif: "Actif",
  bloque: "Bloqué après trop d'essais",
  desactive: "Désactivé",
};

/**
 * Ligne d'une personne dans la liste, qui s'ouvre sur ce que l'on peut faire pour elle.
 *
 * @param props - Propriétés du composant.
 * @param props.personne - La personne.
 * @param props.roles - Rôles que l'on peut donner.
 * @param props.changerLesRoles - Donne les rôles dont elle reçoit les clés, et retire les autres.
 * @param props.refaireLeLien - Donne un nouveau lien. Un refus de l'API s'affiche ici.
 * @param props.depanner - Commence le dépannage d'un téléphone perdu.
 * @param props.activer - Désactive le compte, ou le réactive. Un refus s'affiche ici.
 * @returns La ligne.
 */
export function Utilisateur({
  personne,
  roles,
  changerLesRoles,
  refaireLeLien,
  depanner,
  activer,
}: {
  personne: Personne;
  roles: RoleADonner[];
  changerLesRoles: (roles: string[]) => Promise<void>;
  refaireLeLien: () => Promise<void>;
  depanner: () => Promise<void>;
  activer: () => Promise<void>;
}) {
  const { etat, moi } = personne;
  const siens = personne.roles.map((role) => role.cle);
  // Un rôle créé à l'instant peut manquer à la liste : sans case, il serait retiré.
  const manquants = personne.roles.filter(({ cle }) => !roles.some((role) => role.cle === cle));
  const { faire, erreur, occupe } = useGeste();
  // Changer ce nombre remet les cases sur les rôles qui valent.
  const [essais, setEssais] = useState(0);
  const presentation = (
    <span className="flex min-w-0 flex-1 flex-col text-sm">
      <span className="font-medium wrap-anywhere">
        {nomDe(personne)}
        {moi && " (vous)"}
      </span>
      {sousLeNom(personne) && (
        <span className="wrap-anywhere text-muted-foreground">{sousLeNom(personne)}</span>
      )}
      <span className="wrap-anywhere text-muted-foreground">
        {personne.roles.map((role) => role.nom).join(", ")} · {ETATS[etat]}
        {personne.double_active && " · double authentification"}
      </span>
    </span>
  );
  if (!personne.modifiable) {
    return (
      <li className="flex flex-col gap-1 px-4 py-3">
        {presentation}
        <span className="text-sm text-muted-foreground">
          Cette personne a des droits que vous n&apos;avez pas : vous ne pouvez pas la gérer.
        </span>
      </li>
    );
  }
  return (
    <li>
      <details className="group">
        <summary className="flex cursor-pointer items-center gap-3 rounded-xl px-4 py-3 outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50">
          {presentation}
          <span aria-hidden="true" className="transition-transform group-open:rotate-90">
            ›
          </span>
        </summary>
        <div className="flex flex-col gap-4 px-4 pb-4">
          <Formulaire
            bouton="Changer les rôles"
            envoyer={async (_, donnees) => {
              try {
                await changerLesRoles(donnees.getAll("roles") as string[]);
              } finally {
                setEssais((nombre) => nombre + 1);
              }
            }}
          >
            {/* Refaites après chaque essai, même refusé : elles montrent les rôles qui valent. */}
            <Cases
              key={`${siens.join(" ")} ${String(essais)}`}
              nom="roles"
              libelle="Rôles"
              options={[...roles, ...manquants].map(({ cle, nom }) => ({
                valeur: cle,
                texte: nom,
              }))}
              cochees={siens}
              aide="Leurs droits s'ajoutent. Ils valent dès la prochaine page que la personne ouvre."
            />
          </Formulaire>
          {moi ? (
            <Link href={COMPTE} className="text-sm underline underline-offset-4">
              Votre mot de passe et votre téléphone se règlent dans « Mon compte ».
            </Link>
          ) : (
            <div className="flex flex-wrap gap-2">
              {etat !== "desactive" && (
                <Button
                  variant="outline"
                  size="sm"
                  aria-disabled={occupe}
                  onClick={() => {
                    faire(refaireLeLien);
                  }}
                >
                  Nouveau lien
                </Button>
              )}
              {(etat === "actif" || etat === "bloque") && (
                <Button
                  variant="outline"
                  size="sm"
                  aria-disabled={occupe}
                  onClick={() => {
                    faire(depanner);
                  }}
                >
                  Téléphone perdu
                </Button>
              )}
              <Button
                key="activer"
                variant="outline"
                size="sm"
                aria-disabled={occupe}
                onClick={() => {
                  faire(activer);
                }}
              >
                {etat === "desactive" ? "Réactiver" : "Désactiver"}
              </Button>
            </div>
          )}
          {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
        </div>
      </details>
    </li>
  );
}
