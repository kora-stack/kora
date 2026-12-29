"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { AvertissementHttp } from "@/components/avertissement-http";
import { Alerte } from "@/components/ui/alerte";
import { Card, CardContent } from "@/components/ui/card";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import type { LienLu, SessionCourante } from "@/contrats/comptes";
import { envoyer, ErreurApi } from "@/lib/api";
import { CONNEXION } from "@/lib/navigation";
import { continuer } from "@/lib/session";

/** Ce que la page sait du lien. */
type Lien =
  | { genre: "lecture" }
  | { genre: "valable"; jeton: string; compte: LienLu }
  | { genre: "refuse"; message: string };

/**
 * Demande à quel compte sert un lien.
 *
 * @param jeton - Jeton du lien ; vide si l'adresse n'en contient pas.
 * @returns Ce qu'il faut afficher. Un refus en est un, pas une exception.
 * @throws Error pour toute autre erreur : c'est une faute du code.
 */
async function lireLien(jeton: string): Promise<Lien> {
  if (!jeton) {
    return { genre: "refuse", message: "Ouvrez à nouveau le lien que vous avez reçu." };
  }
  try {
    return {
      genre: "valable",
      jeton,
      compte: await envoyer<LienLu>("POST", "/api/liens/lecture", { jeton }),
    };
  } catch (erreur) {
    if (!(erreur instanceof ErreurApi)) throw erreur;
    return { genre: "refuse", message: erreur.message };
  }
}

/**
 * Page d'un lien reçu : la personne donne son nom et choisit son mot de passe.
 *
 * Le jeton suit « # » dans l'adresse. Il en est retiré aussitôt, pour ne rester ni
 * dans l'historique du navigateur ni sur une copie d'écran.
 *
 * @returns Le formulaire, ou la raison pour laquelle le lien ne sert plus.
 */
export function Activation() {
  const [lien, setLien] = useState<Lien>({ genre: "lecture" });

  useEffect(() => {
    let jeton: string | undefined;
    /** Prend le jeton dans l'adresse, l'en retire et demande à quel compte il sert. */
    function prendre() {
      const lu = location.hash.slice(1);
      // Rien de neuf : c'est notre propre changement d'adresse.
      if (!lu && jeton !== undefined) return;
      jeton = lu;
      void lireLien(lu).then((suite) => {
        if (jeton === lu) setLien(suite);
      });
      if (lu) history.replaceState(history.state, "", location.pathname);
    }
    // Après l'affichage : Next.js réécrit l'adresse au démarrage, avec son jeton.
    const attente = setTimeout(prendre);
    // Un second lien ouvert dans le même onglet ne recharge pas la page.
    window.addEventListener("hashchange", prendre);
    return () => {
      clearTimeout(attente);
      window.removeEventListener("hashchange", prendre);
    };
  }, []);

  return (
    <Card>
      <CardContent className="flex flex-col gap-4">
        {lien.genre === "lecture" && <p>Lecture du lien…</p>}
        {lien.genre === "refuse" && (
          <>
            <Alerte genre="erreur">{lien.message}</Alerte>
            <Link href={CONNEXION} className="underline underline-offset-4">
              J&apos;ai déjà un mot de passe
            </Link>
          </>
        )}
        {lien.genre === "valable" && (
          <>
            <AvertissementHttp />
            <Formulaire
              key={lien.jeton}
              bouton="Enregistrer et se connecter"
              envoyer={async ({ nom, mot_de_passe }) => {
                const corps = { jeton: lien.jeton, nom, mot_de_passe };
                continuer(await envoyer<SessionCourante>("POST", "/api/liens/emploi", corps));
              }}
            >
              {/* Un gestionnaire de mots de passe y lit pour quel compte enregistrer. */}
              <Champ
                nom="email"
                libelle="Adresse e-mail"
                type="email"
                autoComplete="username"
                defaultValue={lien.compte.email}
                readOnly
              />
              <Champ
                nom="nom"
                libelle="Votre nom"
                autoComplete="name"
                defaultValue={lien.compte.nom}
                maxLength={200}
                required
              />
              <NouveauMotDePasse />
            </Formulaire>
            {/* Le nom est vide chez qui n'est encore jamais entré. */}
            {lien.compte.nom && (
              <p>
                Vos clés d&apos;accès, si vous en avez, restent : vérifiez-les ensuite dans « Mon
                compte ».
              </p>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Champ où l'on choisit un mot de passe, avec la règle à suivre.
 *
 * @returns Le champ, nommé « mot_de_passe ».
 */
export function NouveauMotDePasse() {
  return (
    <Champ
      nom="mot_de_passe"
      libelle="Nouveau mot de passe"
      aide="12 caractères au moins. Une phrase de quelques mots est facile à retenir."
      type="password"
      autoComplete="new-password"
      required
    />
  );
}
