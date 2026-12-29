"use client";

import { useEffect, useState } from "react";

import { AvertissementHttp } from "@/components/avertissement-http";
import { RELECTURE } from "@/components/bandeau-de-secours";
import { MotDePasseOublie } from "@/components/oubli";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import type { DefiASigner } from "@/contrats/cles_d_acces";
import type { SessionCourante } from "@/contrats/comptes";
import { envoyer, ErreurApi, lire, SECOURS } from "@/lib/api";
import { signerLeDefi, useObstacleAuxCles } from "@/lib/cles";
import { retourSur } from "@/lib/navigation";
import { continuer } from "@/lib/session";

/**
 * Connexion : e-mail et mot de passe, puis le code du téléphone s'il en faut un. Une clé d'accès
 * remplace les trois. Qui a oublié son mot de passe y demande un lien.
 *
 * Elle ramène ensuite à la page demandée, lue dans « ?retour=… ».
 *
 * @returns Le formulaire de l'étape en cours.
 */
export function Connexion() {
  const [etape, setEtape] = useState<"mot de passe" | "code" | "oubli">("mot de passe");
  // Déjà saisie, l'adresse n'est pas à refaire d'une étape à l'autre.
  const [email, setEmail] = useState("");
  // Vrai si la personne revient à la première étape : le bouton qu'elle a employé a disparu, et le
  // curseur va au premier champ. À l'ouverture, la page le laisse où il est.
  const [revenue, setRevenue] = useState(false);
  // Pourquoi la première étape est à refaire. Le formulaire du code, lui, a disparu.
  const [retour, setRetour] = useState<string>();
  const [secours, setSecours] = useState(false);

  /**
   * Passe à la suite, selon ce qui manque encore.
   *
   * @param session - Réponse de l'API.
   */
  function suivre(session: SessionCourante) {
    setRetour(undefined);
    if (session.manque === "code") setEtape("code");
    else if (session.manque !== "connexion") continuer(session, retourSur(location.search));
  }

  useEffect(() => {
    // Déjà connecté dans un autre onglet, ou page rechargée avant de donner le code.
    // Sans réponse, le formulaire est là : c'est son envoi qui dira la panne.
    void lire<SessionCourante>("/api/session").then(
      (session) => {
        setSecours(session.secours);
        suivre(session);
      },
      () => undefined,
    );
  }, []);

  useEffect(() => {
    if (!secours) return;
    const minuterie = setInterval(() => {
      // Sans « suivre » : la personne est peut-être en train d'écrire.
      void lire<SessionCourante>("/api/session").then(
        (session) => {
          setSecours(session.secours);
        },
        () => undefined,
      );
    }, RELECTURE);
    return () => {
      clearInterval(minuterie);
    };
  }, [secours]);

  return (
    <Card>
      <CardContent className="flex flex-col gap-4">
        <AvertissementHttp />
        {secours && (
          <Alerte role="alert">
            La base de données est arrêtée. Vous pourrez vous connecter dès son retour.
          </Alerte>
        )}
        {etape === "mot de passe" ? (
          <>
            {retour && <Alerte genre="erreur">{retour}</Alerte>}
            <Formulaire
              bouton="Se connecter"
              envoyer={async ({ email, mot_de_passe }) => {
                suivre(await envoyer("POST", "/api/session", { email, mot_de_passe }));
              }}
            >
              <Champ
                nom="email"
                libelle="Adresse e-mail"
                type="email"
                autoComplete="username"
                defaultValue={email}
                autoFocus={revenue}
                onChange={(evenement) => {
                  setEmail(evenement.currentTarget.value);
                }}
                required
              />
              <Champ
                nom="mot_de_passe"
                libelle="Mot de passe"
                type="password"
                autoComplete="current-password"
                required
              />
            </Formulaire>
            <ParCle suivre={suivre} />
            <div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setRetour(undefined);
                  setEtape("oubli");
                }}
              >
                Mot de passe oublié ?
              </Button>
            </div>
          </>
        ) : etape === "oubli" ? (
          <MotDePasseOublie
            email={email}
            revenir={() => {
              setRevenue(true);
              setEtape("mot de passe");
            }}
          />
        ) : (
          <EtapeDuCode
            suivre={suivre}
            recommencer={(raison) => {
              setRevenue(true);
              setRetour(raison);
              setEtape("mot de passe");
            }}
          />
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Bouton qui connecte avec une clé d'accès, sans rien taper.
 *
 * @param props - Propriétés du composant.
 * @param props.suivre - Reçoit la réponse de l'API quand la clé est acceptée.
 * @returns Le bouton, ou rien si les clés ne peuvent pas servir à cette adresse.
 */
function ParCle({ suivre }: { suivre: (session: SessionCourante) => void }) {
  const obstacle = useObstacleAuxCles();
  const { faire, erreur, occupe } = useGeste();
  if (obstacle !== null) return null;
  return (
    <>
      <Button
        variant="outline"
        aria-disabled={occupe}
        onClick={() => {
          faire(async () => {
            // Demandé au dernier moment : un défi ne dure que cinq minutes.
            const defi = await lire<DefiASigner>("/api/session/cle");
            suivre(await envoyer("POST", "/api/session/cle", await signerLeDefi(defi)));
          });
        }}
      >
        Entrer avec une clé d&apos;accès
      </Button>
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
    </>
  );
}

/**
 * Seconde étape : le code du téléphone, ou un code de secours.
 *
 * @param props - Propriétés du composant.
 * @param props.suivre - Reçoit la réponse de l'API quand le code est accepté.
 * @param props.recommencer - Revient au mot de passe. Reçoit la raison à montrer, si ce
 * n'est pas la personne qui l'a demandé.
 * @returns Le formulaire.
 */
function EtapeDuCode({
  suivre,
  recommencer,
}: {
  suivre: (session: SessionCourante) => void;
  recommencer: (raison?: string) => void;
}) {
  const [secours, setSecours] = useState(false);
  return (
    <>
      <Formulaire
        bouton="Continuer"
        envoyer={async ({ code }) => {
          try {
            suivre(await envoyer("POST", "/api/session/code", { code }));
          } catch (erreur) {
            // Trop tard : la première étape est à refaire, et l'API ne dit rien de plus.
            // Base arrêtée : le même code pourra servir à son retour.
            const genre = erreur instanceof ErreurApi ? erreur.probleme?.type : undefined;
            if (genre?.startsWith("kora:") && genre !== SECOURS) {
              recommencer((erreur as ErreurApi).message);
            }
            throw erreur;
          }
        }}
      >
        {secours ? (
          <Champ
            key="secours"
            nom="code"
            libelle="Code de secours"
            aide="Un des dix codes gardés en activant la double authentification."
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            autoFocus
            required
          />
        ) : (
          <Champ
            key="telephone"
            nom="code"
            libelle="Code du téléphone"
            aide="Six chiffres, donnés par votre application de codes."
            inputMode="numeric"
            autoComplete="one-time-code"
            autoFocus
            required
          />
        )}
      </Formulaire>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setSecours(!secours);
          }}
        >
          {secours ? "Utiliser le téléphone" : "Téléphone perdu ?"}
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            recommencer();
          }}
        >
          Changer de compte
        </Button>
      </div>
    </>
  );
}
