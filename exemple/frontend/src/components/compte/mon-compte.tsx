"use client";

import Link from "next/link";
import { useState } from "react";

import { AvertissementHttp } from "@/components/avertissement-http";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { ClesDAcces } from "@/components/compte/cles-d-acces";
import { DoubleAuthentification } from "@/components/compte/double-authentification";
import { Installation } from "@/components/compte/installation";
import { MotDePasse } from "@/components/compte/mot-de-passe";
import { Navigateurs } from "@/components/compte/navigateurs";
import { Preuve } from "@/components/compte/preuve";
import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Remplacants } from "@/components/validation/remplacants";
import { MODULES } from "@/modules/registre";

/**
 * Tout ce qu'une personne règle elle-même : double authentification, clés d'accès, mot de passe,
 * qui la remplace, installation de l'application et sessions ouvertes. À placer sous `Connecte`.
 *
 * @returns Les cartes, l'une sous l'autre.
 */
export function MonCompte() {
  const { compte, protectionManquante, secours } = usePersonne();
  // Changer ce nombre refait la liste des navigateurs.
  const [changements, setChangements] = useState(0);
  return (
    <Preuve>
      <BarreDuCompte />
      <AvertissementHttp />
      {protectionManquante ? (
        <Alerte>
          Un de vos rôles exige la double authentification. Activez-la pour continuer.
        </Alerte>
      ) : (
        <Link href="/" className="text-sm underline underline-offset-4">
          Retour à l&apos;application
        </Link>
      )}
      {secours && (
        <Card>
          <CardHeader>
            <CardTitle className="wrap-anywhere">{compte.nom}</CardTitle>
            <p className="text-sm wrap-anywhere">
              {compte.email}, {compte.roles.join(", ")}
            </p>
          </CardHeader>
          <CardContent>
            <p>Le reste de votre compte reviendra avec la base de données.</p>
          </CardContent>
        </Card>
      )}
      {/* Cachés et non retirés : un mot de passe en cours de saisie n'est pas perdu. */}
      <div hidden={secours} className="flex flex-col gap-6 [[hidden]]:hidden">
        <DoubleAuthentification />
        {/* Lue dans la base : demandée pendant l'arrêt, la liste resterait vide à son retour. */}
        {/* Activer la double authentification retire les clés : la liste est alors relue. */}
        {!secours && <ClesDAcces key={String(compte.double_active)} />}
        <MotDePasse
          change={() => {
            setChangements(changements + 1);
          }}
        />
      </div>
      {!secours && !protectionManquante && MODULES.some(({ circuit }) => circuit) && (
        <Remplacants />
      )}
      {!protectionManquante && <Installation />}
      {!secours && <Navigateurs key={changements} />}
    </Preuve>
  );
}
