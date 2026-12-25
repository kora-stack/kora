// Ce composant réagit aux clics et garde un état : il s'exécute dans le navigateur.
"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import type { LireEtatResponse } from "@/contrats/systeme";
import { ErreurApi, lire } from "@/lib/api";
import { cn } from "@/lib/utils";

/**
 * Ce que la carte sait de l'API. Un seul des trois à la fois : la réponse n'existe
 * que si l'API a répondu, le message que si elle est en panne.
 */
type Etat =
  | { genre: "chargement" }
  | { genre: "pret"; reponse: LireEtatResponse }
  | { genre: "panne"; message: string };

// Le texte dit la même chose que la couleur, pour qui ne distingue pas les couleurs.
const LIBELLES = { chargement: "Chargement", pret: "En marche", panne: "Ne répond pas" };
const COULEURS = { chargement: "bg-muted-foreground", pret: "bg-success", panne: "bg-destructive" };

// L'application marche même sans sa base : seules les données manquent alors.
const BASES: Record<LireEtatResponse["base"], string> = {
  prete: "prête",
  indisponible: "indisponible ; les données reviendront dès qu'elle répondra",
};

// Dans le fuseau du visiteur ; l'API donne l'heure en temps universel.
const enHeureLocale = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "medium" });

/**
 * Demande son état à l'API.
 *
 * @param signal - Permet d'abandonner la demande.
 * @returns L'état à afficher. Une panne en est un, pas une exception.
 * @throws Error pour toute autre erreur : c'est une faute du code, qui doit se
 * voir.
 */
async function interroger(signal: AbortSignal): Promise<Etat> {
  try {
    return { genre: "pret", reponse: await lire<LireEtatResponse>("/api/etat", signal) };
  } catch (erreur) {
    if (!(erreur instanceof ErreurApi)) throw erreur;
    return { genre: "panne", message: erreur.message };
  }
}

/**
 * Carte qui dit si l'API répond, si sa base de données est prête, et à quelle
 * heure vit le serveur.
 *
 * Elle interroge l'API à l'affichage, puis à chaque clic sur « Actualiser » ou
 * « Réessayer ». Elle sert d'exemple de composant qui lit l'API : chargement,
 * réussite et panne y sont traités.
 *
 * @returns La carte.
 * @example
 * ```tsx
 * <EtatApi />
 * ```
 */
export function EtatApi() {
  const [etat, setEtat] = useState<Etat>({ genre: "chargement" });
  // Changer ce nombre relance la demande ci-dessous.
  const [essai, setEssai] = useState(1);

  useEffect(() => {
    // La demande est annulée si la page change ou si une autre la remplace :
    // une réponse en retard n'efface pas la plus récente.
    const demande = new AbortController();
    void interroger(demande.signal).then((suite) => {
      if (!demande.signal.aborted) setEtat(suite);
    });
    return () => {
      demande.abort();
    };
  }, [essai]);

  return (
    <Card>
      <CardHeader>
        <CardTitle>API</CardTitle>
        {/* role="status" : un lecteur d'écran annonce chaque changement. */}
        <p role="status" className="flex items-center gap-2 text-sm">
          <span aria-hidden className={cn("size-2.5 rounded-full", COULEURS[etat.genre])} />
          {LIBELLES[etat.genre]}
        </p>
      </CardHeader>
      {/* La hauteur minimale évite que la carte saute pendant le chargement. */}
      <CardContent className="min-h-10">
        {etat.genre === "pret" && (
          <>
            <p>Base de données : {BASES[etat.reponse.base]}</p>
            <p>
              Heure du serveur :{" "}
              <time dateTime={etat.reponse.heure} className="tabular-nums">
                {enHeureLocale.format(new Date(etat.reponse.heure))}
              </time>
            </p>
          </>
        )}
        {etat.genre === "panne" && <p>{etat.message}</p>}
      </CardContent>
      <CardFooter>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setEtat({ genre: "chargement" });
            setEssai(essai + 1);
          }}
        >
          {etat.genre === "panne" ? "Réessayer" : "Actualiser"}
        </Button>
      </CardFooter>
    </Card>
  );
}
