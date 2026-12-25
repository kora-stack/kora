"use client";

import { useCallback, useEffect, useState } from "react";

import { useGeste } from "@/components/ui/geste";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { Navigateur } from "@/contrats/comptes";
import { envoyer, lire } from "@/lib/api";
import { nommerNavigateur } from "@/lib/session";

const enHeureLocale = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short" });

/**
 * Carte des navigateurs où la personne est connectée, avec de quoi fermer les autres.
 *
 * @returns La carte.
 */
export function Navigateurs() {
  const [liste, setListe] = useState<Navigateur[]>([]);
  const { faire, erreur, occupe } = useGeste();
  const actualiser = useCallback(async () => {
    setListe(await lire<Navigateur[]>("/api/compte/sessions"));
  }, []);

  useEffect(() => {
    faire(actualiser);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- une fois, à l'affichage
  }, []);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Sessions ouvertes</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ul className="flex flex-col divide-y">
          {liste.map((navigateur) => (
            <li key={navigateur.id} className="flex items-center justify-between gap-3 py-2">
              <div className="min-w-0">
                <p title={navigateur.navigateur}>
                  {nommerNavigateur(navigateur.navigateur)}
                  {navigateur.courant && " (celui-ci)"}
                </p>
                <p className="wrap-anywhere text-muted-foreground">
                  {navigateur.adresse}, vu le{" "}
                  <time dateTime={navigateur.vue_le}>
                    {enHeureLocale.format(new Date(navigateur.vue_le))}
                  </time>
                </p>
              </div>
              {!navigateur.courant && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={occupe}
                  aria-label={`Déconnecter ${nommerNavigateur(navigateur.navigateur)}, ${navigateur.adresse}`}
                  onClick={() => {
                    faire(async () => {
                      await envoyer("DELETE", `/api/compte/sessions/${navigateur.id}`);
                      await actualiser();
                    });
                  }}
                >
                  Déconnecter
                </Button>
              )}
            </li>
          ))}
        </ul>
        {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      </CardContent>
    </Card>
  );
}
