"use client";

import { useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { ChampLien } from "@/components/lien";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { useLecture } from "@/components/validation/lecture";
import type {
  Personne,
  Remplacement,
  RemplacementSaisi,
  Remplacements,
} from "@/contrats/validation";
import { envoyer } from "@/lib/api";
import { debutDuJour, lireSaisie } from "@/lib/champs";
import { DEMANDES_CHANGEES, raconterLesJours } from "@/lib/validation";

const ADRESSE = "/api/validation/remplacements";

/**
 * Dit qui remplace qui, et quand.
 *
 * @param remplacement - Le remplacement.
 * @returns « Fatou remplace Mariam, du 03/01/2026 au 10/01/2026 », où « vous » est la personne
 * connectée.
 */
function raconter(remplacement: Remplacement): string {
  const { moi, absent, remplacant } = remplacement;
  const jours = raconterLesJours(remplacement);
  if (moi === "absent") return `${remplacant.nom} vous remplace, ${jours}`;
  if (moi === "remplacant") return `Vous remplacez ${absent.nom}, ${jours}`;
  return `${remplacant.nom} remplace ${absent.nom}, ${jours}`;
}

/**
 * Qui valide à la place d'une personne absente, en cours et à venir.
 *
 * Ne montre rien à qui n'en a pas l'usage. À placer sous `Connecte` et `Preuve`.
 *
 * @param props - Propriétés du composant.
 * @param props.autres - Vrai dans la page « Circuits » : qui règle tous les circuits y fait remplacer
 * n'importe qui. Faux dans « Mon compte » : chacun y choisit pour soi.
 * @returns La carte, et sa fenêtre.
 */
export function Remplacants({ autres = false }: { autres?: boolean }) {
  const { lue, panne, relire } = useLecture<Remplacements>(ADRESSE);
  const [fait, setFait] = useState<string>();
  const [ouverte, setOuverte] = useState(false);
  const [aRetirer, setARetirer] = useState<Remplacement>();

  if (panne) return <Alerte genre="erreur">{panne}</Alerte>;
  if (!lue) return null;
  const montres = autres ? lue.elements : lue.elements.filter(({ moi }) => moi !== "aucun");
  const permis = autres ? lue.tous : lue.peut_decider;
  if (!permis && (autres || montres.length === 0)) return null;

  /**
   * Annonce un changement, et relit la liste.
   *
   * @param annonce - Ce qui vient d'être fait.
   */
  async function changer(annonce: string) {
    setFait(annonce);
    // Retirer celui que l'on remplaçait, ou en ajouter un, change le nombre du menu.
    window.dispatchEvent(new Event(DEMANDES_CHANGEES));
    await relire();
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Remplaçants</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col items-start gap-3 text-sm">
        <p>
          Pendant une absence, une autre personne valide à {autres ? "sa" : "votre"} place. Elle ne
          reçoit aucun autre droit. Elle ne valide ni ce que {autres ? "l'absent a" : "vous avez"}{" "}
          saisi, ni deux étapes d&apos;une même demande.
        </p>
        <p role="status" className="text-muted-foreground empty:hidden">
          {fait}
        </p>
        {montres.length > 0 && (
          <ul aria-label="Remplacements" className="flex w-full flex-col divide-y">
            {montres.map((remplacement) => (
              <li
                key={remplacement.id}
                className="flex flex-wrap items-center justify-between gap-3 py-2"
              >
                <div className="flex min-w-0 flex-1 basis-56 flex-col gap-1 wrap-anywhere">
                  <span>{raconter(remplacement)}</span>
                  {remplacement.ne_voit_pas.length > 0 && (
                    <span className="text-destructive">
                      {remplacement.remplacant.nom} n&apos;y décidera pas, faute de pouvoir voir :{" "}
                      {remplacement.ne_voit_pas.join(", ")}.
                    </span>
                  )}
                  {remplacement.voit_son_equipe.length > 0 && (
                    <span className="text-muted-foreground">
                      {remplacement.remplacant.nom} n&apos;y décidera que pour sa propre équipe :{" "}
                      {remplacement.voit_son_equipe.join(", ")}.
                    </span>
                  )}
                </div>
                {(lue.tous || remplacement.moi === "absent") && (
                  <Button
                    variant="outline"
                    size="sm"
                    aria-label={`Arrêter : ${raconter(remplacement)}`}
                    onClick={() => {
                      setARetirer(remplacement);
                    }}
                  >
                    Arrêter
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
        {permis && (
          <Button
            variant="outline"
            onClick={() => {
              setFait(undefined);
              setOuverte(true);
            }}
          >
            Choisir un remplaçant
          </Button>
        )}
      </CardContent>
      {ouverte && (
        <FenetreDuRemplacement
          autres={autres}
          fermer={(choisi) => {
            setOuverte(false);
            if (choisi) void changer(`Enregistré : ${raconter(choisi)}.`);
          }}
        />
      )}
      {aRetirer && (
        <Confirmation
          titre="Arrêter ce remplacement ?"
          bouton="Arrêter"
          confirmer={async () => {
            await envoyer("DELETE", `${ADRESSE}/${aRetirer.id}`);
            setARetirer(undefined);
            await changer("Remplacement arrêté.");
          }}
          fermer={() => {
            setARetirer(undefined);
          }}
        >
          {raconter(aRetirer)}. Ce qui a déjà été décidé reste décidé.
        </Confirmation>
      )}
    </Card>
  );
}

/**
 * Fenêtre où l'on dit qui remplace, et quand.
 *
 * @param props - Propriétés du composant.
 * @param props.autres - Vrai pour choisir aussi la personne absente.
 * @param props.fermer - Retire la fenêtre. Reçoit le remplacement, s'il est enregistré.
 * @returns La fenêtre.
 */
function FenetreDuRemplacement({
  autres,
  fermer,
}: {
  autres: boolean;
  fermer: (choisi?: Remplacement) => void;
}) {
  const avecPreuve = usePreuve();
  /**
   * Champ qui désigne une personne.
   *
   * @param nom - Nom de la valeur.
   * @param libelle - Texte au-dessus.
   * @returns Le champ.
   */
  const personne = (nom: string, libelle: string) => (
    <ChampLien<Personne>
      nom={nom}
      libelle={libelle}
      adresse="/api/validation/decideurs"
      titre="Utilisateurs"
      nommer={(trouvee) => trouvee.nom || trouvee.email}
      preciser={(trouvee) => trouvee.nom && trouvee.email}
      required
    />
  );
  return (
    <Fenetre
      titre="Choisir un remplaçant"
      fermer={() => {
        fermer();
      }}
    >
      <Formulaire
        bouton="Enregistrer"
        envoyer={async (valeurs) => {
          const { remplacant, du, jusqu_a } = lireSaisie(valeurs, {
            remplacant: "lien",
            du: "date",
            jusqu_a: "date",
          });
          const saisi: RemplacementSaisi = {
            absent: autres ? lireSaisie(valeurs, { absent: "lien" }).absent : null,
            remplacant,
            du: debutDuJour(du),
            // Le dernier jour est compris.
            jusqu_a: debutDuJour(jusqu_a, 1),
          };
          fermer(await avecPreuve(() => envoyer<Remplacement>("POST", ADRESSE, saisi)));
        }}
      >
        {autres && personne("absent", "Personne absente")}
        {personne("remplacant", `Qui valide à ${autres ? "sa" : "votre"} place`)}
        <Champ nom="du" libelle="Premier jour" type="date" required />
        <Champ nom="jusqu_a" libelle="Dernier jour" type="date" required />
      </Formulaire>
      <Button
        variant="outline"
        onClick={() => {
          fermer();
        }}
      >
        Annuler
      </Button>
    </Fenetre>
  );
}
