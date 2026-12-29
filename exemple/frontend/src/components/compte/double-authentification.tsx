"use client";

import Image from "next/image";
import { useState } from "react";

import { useGeste } from "@/components/ui/geste";
import { usePreuve } from "@/components/compte/preuve";
import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import type { CodesDeSecours, ReglageDuTelephone } from "@/contrats/comptes";
import { envoyer } from "@/lib/api";

const ROUTE = "/api/compte/double-authentification";

/** Ce que montre la carte. */
type Vue =
  | { genre: "repos" }
  | { genre: "telephone"; reglage: ReglageDuTelephone }
  | { genre: "codes"; codes: string[] };

/**
 * Carte de la double authentification : l'activer, changer de téléphone, refaire les
 * codes de secours ou la retirer.
 *
 * @returns La carte.
 */
export function DoubleAuthentification() {
  const { compte, actualiser } = usePersonne();
  const avecPreuve = usePreuve();
  const [vue, setVue] = useState<Vue>({ genre: "repos" });
  const { faire, erreur, occupe } = useGeste();

  /** Demande un secret à mettre dans le téléphone. L'ancien sert encore. */
  async function preparer() {
    const reglage = await avecPreuve(() => envoyer<ReglageDuTelephone>("POST", ROUTE));
    setVue({ genre: "telephone", reglage });
  }

  /** Remplace les codes de secours, et les montre. */
  async function refaire() {
    const { codes } = await avecPreuve(() => envoyer<CodesDeSecours>("POST", `${ROUTE}/codes`));
    setVue({ genre: "codes", codes });
  }

  /** Retire la double authentification. */
  async function retirer() {
    await avecPreuve(() => envoyer("DELETE", ROUTE));
    await actualiser();
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Double authentification</CardTitle>
        <p className="text-sm">
          {compte.double_active || vue.genre === "codes" ? "Active" : "Inactive"}
        </p>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {vue.genre === "repos" && (
          <>
            {compte.double_active ? (
              <p>Codes de secours restants : {compte.codes_restants}.</p>
            ) : (
              <p>
                Un code donné par votre téléphone s&apos;ajoute au mot de passe : le connaître ne
                suffit plus pour entrer.
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              <Button
                variant={compte.double_active ? "outline" : "default"}
                disabled={occupe}
                onClick={() => {
                  faire(preparer);
                }}
              >
                {compte.double_active ? "Changer de téléphone" : "Activer"}
              </Button>
              {compte.double_active && (
                <Button
                  variant="outline"
                  disabled={occupe}
                  onClick={() => {
                    faire(refaire);
                  }}
                >
                  Refaire les codes de secours
                </Button>
              )}
              {compte.double_active && !compte.double_obligatoire && (
                <Button
                  variant="outline"
                  disabled={occupe}
                  onClick={() => {
                    faire(retirer);
                  }}
                >
                  Retirer
                </Button>
              )}
            </div>
          </>
        )}
        {vue.genre === "telephone" && (
          <Telephone
            reglage={vue.reglage}
            premiereFois={!compte.double_active}
            activer={async (code) => {
              const { codes } = await avecPreuve(() =>
                envoyer<CodesDeSecours>("POST", `${ROUTE}/activation`, { code }),
              );
              setVue({ genre: "codes", codes });
            }}
            renoncer={() => {
              setVue({ genre: "repos" });
            }}
          />
        )}
        {vue.genre === "codes" && (
          <Codes
            codes={vue.codes}
            finir={() => {
              setVue({ genre: "repos" });
              faire(actualiser);
            }}
          />
        )}
        {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      </CardContent>
    </Card>
  );
}

/**
 * Réglage du téléphone : l'image à scanner, puis un premier code.
 *
 * @param props - Propriétés du composant.
 * @param props.reglage - Image et secret donnés par l'API.
 * @param props.premiereFois - Faux pour un simple changement de téléphone.
 * @param props.activer - Reçoit le premier code.
 * @param props.renoncer - Revient en arrière ; rien n'a changé.
 * @returns Les deux étapes.
 */
function Telephone({
  reglage,
  premiereFois,
  activer,
  renoncer,
}: {
  reglage: ReglageDuTelephone;
  premiereFois: boolean;
  activer: (code: string) => Promise<void>;
  renoncer: () => void;
}) {
  return (
    <>
      <p>
        1. Scannez cette image avec une application de codes, comme Aegis, Google Authenticator ou
        Microsoft Authenticator.
      </p>
      <Image
        src={reglage.image}
        alt="Image à scanner avec le téléphone"
        width={220}
        height={220}
        className="self-center rounded-md"
        unoptimized
      />
      <div>
        <p>Si l&apos;image ne se scanne pas, recopiez ce code dans l&apos;application :</p>
        <p className="font-mono wrap-anywhere">{reglage.secret.match(/.{1,4}/g)?.join(" ")}</p>
      </div>
      <p>2. Donnez les six chiffres qu&apos;elle affiche.</p>
      {premiereFois && (
        <p className="text-muted-foreground">
          Vos autres sessions seront fermées, et vos clés d&apos;accès retirées : si vous en aviez,
          créez-les de nouveau ensuite.
        </p>
      )}
      <Formulaire bouton="Activer" envoyer={({ code = "" }) => activer(code)}>
        <Champ
          nom="code"
          libelle="Code du téléphone"
          inputMode="numeric"
          autoComplete="one-time-code"
          required
        />
      </Formulaire>
      <Button variant="outline" onClick={renoncer}>
        Annuler
      </Button>
    </>
  );
}

/**
 * Codes de secours, montrés une seule fois.
 *
 * @param props - Propriétés du composant.
 * @param props.codes - Les dix codes.
 * @param props.finir - Appelée quand la personne dit les avoir gardés.
 * @returns La liste, avec de quoi la copier.
 */
function Codes({ codes, finir }: { codes: string[]; finir: () => void }) {
  const [copie, setCopie] = useState(false);
  return (
    <>
      <Alerte>
        Gardez ces codes hors de votre téléphone : sur papier ou dans un gestionnaire de mots de
        passe. Chacun remplace une fois le code du téléphone. Ils ne seront plus montrés.
      </Alerte>
      <ul aria-label="Codes de secours" className="grid gap-1 font-mono sm:grid-cols-2">
        {codes.map((code) => (
          <li key={code}>{code}</li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        {/* Le navigateur ne permet de copier que sur une page chiffrée. */}
        {window.isSecureContext && (
          <Button
            variant="outline"
            onClick={() => {
              void navigator.clipboard.writeText(codes.join("\n")).then(() => {
                setCopie(true);
              });
            }}
          >
            {copie ? "Copiés" : "Copier"}
          </Button>
        )}
        <Button onClick={finir}>J&apos;ai gardé mes codes</Button>
      </div>
    </>
  );
}
