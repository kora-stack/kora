"use client";

import { usePreuve } from "@/components/compte/preuve";
import { FenetreDeLEquipe, NomDeLEquipe } from "@/components/equipes/equipe";
import { Ligne, Liste, useFenetres } from "@/components/liste";
import { Button } from "@/components/ui/button";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { Formulaire } from "@/components/ui/formulaire";
import { Blocages } from "@/components/validation/blocages";
import type { Equipe } from "@/contrats/equipes";
import { envoyer } from "@/lib/api";

/**
 * Dit combien de personnes sont dans une équipe.
 *
 * @param nombre - Leur nombre.
 * @returns La phrase.
 */
function compter(nombre: number): string {
  if (nombre === 0) return "Personne pour l'instant";
  return nombre === 1 ? "1 personne" : `${String(nombre)} personnes`;
}

/**
 * Liste des équipes, avec de quoi en créer, les composer, les renommer et les supprimer.
 *
 * À placer sous `Connecte` et `Preuve`, pour qui a le droit « equipes.gerer ».
 *
 * @returns La liste et ses fenêtres.
 */
export function Equipes() {
  const avecPreuve = usePreuve();
  const { ouverte, ouvrir, fermer, retirer, liste } = useFenetres<Equipe>();

  return (
    <>
      <p className="text-sm text-muted-foreground">
        Un rôle peut limiter un droit aux éléments de l&apos;équipe. Les personnes d&apos;une même
        équipe voient alors ce que chacune a ajouté.
      </p>
      <Blocages apres={liste.lectures} />
      <Liste<Equipe>
        adresse="/api/equipes"
        titre="Équipes"
        vide="Aucune équipe."
        unite={["équipe", "équipes"]}
        recherche="Chercher une équipe"
        {...liste}
        actions={
          <Button
            onClick={() => {
              ouvrir({ genre: "saisie" });
            }}
          >
            Créer une équipe
          </Button>
        }
      >
        {(equipe) => (
          <Ligne
            key={equipe.id}
            nom={equipe.nom}
            details={[["Personnes", compter(equipe.membres)]]}
            modifier={() => {
              ouvrir({ genre: "saisie", element: equipe });
              return Promise.resolve();
            }}
            supprimer={() => {
              ouvrir({ genre: "suppression", element: equipe });
            }}
          />
        )}
      </Liste>

      {ouverte?.genre === "saisie" && ouverte.element && (
        <FenetreDeLEquipe
          equipe={ouverte.element}
          fermer={() => {
            fermer();
          }}
        />
      )}
      {ouverte?.genre === "saisie" && !ouverte.element && (
        <Fenetre
          titre="Créer une équipe"
          fermer={() => {
            fermer();
          }}
        >
          <Formulaire
            bouton="Créer l'équipe"
            envoyer={async ({ nom }) => {
              const creee = await avecPreuve(() =>
                envoyer<Equipe>("POST", "/api/equipes", { nom }),
              );
              fermer();
              // Vide, elle ne sert à rien : on y met aussitôt des personnes.
              ouvrir({ genre: "saisie", element: creee });
            }}
          >
            <NomDeLEquipe />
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
      )}
      {ouverte?.genre === "suppression" && (
        <Confirmation
          titre={`Supprimer l'équipe ${ouverte.element.nom} ?`}
          bouton="Supprimer"
          confirmer={async () => {
            await avecPreuve(() => envoyer("DELETE", `/api/equipes/${ouverte.element.id}`));
            retirer("Équipe supprimée.");
          }}
          fermer={() => {
            fermer();
          }}
        >
          Ses membres gardent leur compte et ce qu&apos;ils ont ajouté. Ceux dont un rôle se limite
          à leur équipe ne verront plus les éléments les uns des autres.
        </Confirmation>
      )}
    </>
  );
}
