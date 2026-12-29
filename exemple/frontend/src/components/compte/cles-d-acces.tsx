"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import type { CleACreer, CleDAcces } from "@/contrats/cles_d_acces";
import { envoyer, ErreurApi, lire } from "@/lib/api";
import { creerLaCle, useObstacleAuxCles } from "@/lib/cles";
import { nommerNavigateur } from "@/lib/session";

const ROUTE = "/api/compte/cles";

const enDate = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long" });

/**
 * Carte des clés d'accès : en créer une, voir les siennes, en retirer.
 *
 * @returns La carte.
 */
export function ClesDAcces() {
  const avecPreuve = usePreuve();
  const obstacle = useObstacleAuxCles();
  const [liste, setListe] = useState<CleDAcces[]>();
  const [ajout, setAjout] = useState(false);
  // Le bouton pressé disparaît avec le formulaire, ou avec la clé : le curseur revient sur celui-ci.
  const [revenir, setRevenir] = useState(false);
  const ajouter = useRef<HTMLButtonElement>(null);
  const [fait, setFait] = useState("");
  const { faire, erreur, occupe } = useGeste();
  const actualiser = useCallback(async () => {
    setListe(await lire<CleDAcces[]>(ROUTE));
  }, []);

  useEffect(() => {
    faire(actualiser);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- une fois, à l'affichage
  }, []);

  /**
   * Fait créer une clé à l'appareil, puis l'enregistre.
   *
   * @param nom - Nom donné par la personne.
   * @throws {@link ErreurApi} si le nom est fait d'espaces, si la personne renonce, ou si l'API
   * refuse.
   */
  async function creer(nom: string) {
    // Contrôlé avant l'appareil : refusée ensuite par l'API, la clé y resterait pour rien.
    if (!nom.trim()) throw new ErreurApi("Donnez un nom à cette clé.");
    const aCreer = await avecPreuve(() => envoyer<CleACreer>("POST", `${ROUTE}/defi`));
    const cle = await creerLaCle(aCreer, nom);
    await avecPreuve(() => envoyer<CleDAcces>("POST", ROUTE, cle));
    fermer();
    setFait(
      "Clé créée. La prochaine fois, choisissez « Entrer avec une clé d'accès », sans rien taper.",
    );
    await actualiser();
  }

  /** Ferme le formulaire d'ajout, et rend le curseur au bouton qui l'avait ouvert. */
  function fermer() {
    setAjout(false);
    setRevenir(true);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Clés d&apos;accès</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <p>
          Entrez avec votre empreinte, votre visage ou le code de votre appareil, sans mot de passe.
        </p>
        {liste && liste.length > 0 && (
          <ul className="flex flex-col divide-y">
            {liste.map((cle) => (
              <li key={cle.id} className="flex items-center justify-between gap-3 py-2">
                <div className="min-w-0">
                  <p className="wrap-anywhere">{cle.nom}</p>
                  <p className="wrap-anywhere text-muted-foreground">
                    {cle.ici ? (
                      <>
                        Créée le <Jour date={cle.cree_le} />
                        {cle.employee_le ? (
                          <>
                            , employée le <Jour date={cle.employee_le} />
                          </>
                        ) : (
                          ", jamais employée"
                        )}
                      </>
                    ) : (
                      `Créée pour ${cle.domaine} : elle ne marche pas à cette adresse.`
                    )}
                  </p>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  aria-disabled={occupe}
                  aria-label={`Retirer la clé ${cle.nom}`}
                  onClick={() => {
                    faire(async () => {
                      await avecPreuve(() => envoyer("DELETE", `${ROUTE}/${cle.id}`));
                      setFait(
                        "Clé retirée : elle n'ouvre plus rien. Vous pouvez aussi l'effacer de votre appareil.",
                      );
                      await actualiser();
                      ajouter.current?.focus();
                    });
                  }}
                >
                  Retirer
                </Button>
              </li>
            ))}
          </ul>
        )}
        {obstacle && <p>{obstacle}</p>}
        {obstacle === null &&
          (ajout ? (
            <>
              <Formulaire bouton="Créer la clé" envoyer={({ nom = "" }) => creer(nom)}>
                <Champ
                  nom="nom"
                  libelle="Nom de la clé"
                  aide="Pour la reconnaître dans la liste, comme « Téléphone » ou « Ordinateur de l'accueil »."
                  defaultValue={nommerNavigateur(navigator.userAgent)}
                  maxLength={60}
                  autoFocus
                  required
                />
              </Formulaire>
              <Button variant="outline" onClick={fermer}>
                Annuler
              </Button>
            </>
          ) : (
            <div>
              <Button
                ref={ajouter}
                autoFocus={revenir}
                variant="outline"
                onClick={() => {
                  setFait("");
                  setAjout(true);
                }}
              >
                Ajouter une clé d&apos;accès
              </Button>
            </div>
          ))}
        <p role="status" className="empty:hidden">
          {fait}
        </p>
        {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      </CardContent>
    </Card>
  );
}

/**
 * Montre un jour.
 *
 * @param props - Propriétés du composant.
 * @param props.date - La date, telle que l'API la donne.
 * @returns Le jour, comme « 28 décembre 2026 ».
 */
function Jour({ date }: { date: string }) {
  return <time dateTime={date}>{enDate.format(new Date(date))}</time>;
}
