"use client";

import { useCallback, useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { usePersonne } from "@/components/connecte";
import { Liste } from "@/components/liste";
import { Button } from "@/components/ui/button";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { Cases, Champ, Formulaire } from "@/components/ui/formulaire";
import { LienAEnvoyer } from "@/components/utilisateurs/lien-a-envoyer";
import { Blocages } from "@/components/validation/blocages";
import { Utilisateur } from "@/components/utilisateurs/utilisateur";
import type {
  LienAEnvoyer as Lien,
  RoleADonner,
  Utilisateur as Personne,
} from "@/contrats/utilisateurs";
import { envoyer, lire } from "@/lib/api";

/** Fenêtre ouverte au-dessus de la liste. */
type Ouverte =
  | { genre: "invitation" }
  | { genre: "lien"; lien: Lien }
  | { genre: "desactivation" | "depannage"; personne: Personne };

/**
 * Liste des utilisateurs, avec de quoi les chercher, en inviter et gérer leur accès.
 *
 * À placer sous `Connecte` et `Preuve`, pour qui a le droit « comptes.gerer ».
 *
 * @returns La liste et ses fenêtres.
 */
export function Utilisateurs() {
  const { actualiser } = usePersonne();
  const avecPreuve = usePreuve();
  const [roles, setRoles] = useState<RoleADonner[]>([]);
  const [fait, setFait] = useState<string>();
  const [ouverte, setOuverte] = useState<Ouverte>();
  // Changer ce nombre relit la liste.
  const [lectures, setLectures] = useState(0);
  const fermer = () => {
    setOuverte(undefined);
  };

  // Avec chaque page : quelqu'un d'autre a pu créer un rôle entre-temps.
  const lireLesRoles = useCallback(async (abandon: AbortSignal) => {
    setRoles(await lire<RoleADonner[]>("/api/utilisateurs/roles", abandon));
  }, []);

  /**
   * Fait un geste sur une personne, puis relit la liste.
   *
   * Elle se relit même après un refus : il vient souvent de ce qu'elle a changé.
   *
   * @param geste - La demande à l'API.
   * @param personne - Celle que le geste concerne.
   * @returns Ce que l'API a rendu.
   */
  const agir = useCallback(
    async <T,>(geste: () => Promise<T>, personne?: Personne): Promise<T> => {
      setFait(undefined);
      try {
        const rendu = await avecPreuve(geste);
        // Ses propres droits ont pu changer : la page entière en dépend.
        if (personne?.moi) await actualiser();
        return rendu;
      } finally {
        setLectures((nombre) => nombre + 1);
      }
    },
    [avecPreuve, actualiser],
  );

  return (
    <>
      <Blocages apres={lectures} />
      <Liste<Personne>
        adresse="/api/utilisateurs"
        titre="Utilisateurs"
        vide="Aucun utilisateur."
        unite={["personne", "personnes"]}
        recherche="Chercher un nom ou une adresse"
        fait={fait}
        lectures={lectures}
        avec={lireLesRoles}
        actions={
          <Button
            onClick={() => {
              setOuverte({ genre: "invitation" });
            }}
          >
            Inviter une personne
          </Button>
        }
      >
        {(personne) => (
          <Utilisateur
            key={personne.id}
            personne={personne}
            roles={roles}
            changerLesRoles={async (choisis) => {
              await agir(
                () =>
                  envoyer("PUT", `/api/utilisateurs/${personne.id}/roles`, {
                    roles: choisis,
                    avant: personne.roles.map(({ cle }) => cle),
                  }),
                personne,
              );
              setFait("Rôles changés.");
            }}
            refaireLeLien={async () => {
              const lien = await agir(() =>
                envoyer<Lien>("POST", `/api/utilisateurs/${personne.id}/lien`),
              );
              setOuverte({ genre: "lien", lien });
            }}
            depanner={() => {
              setOuverte({ genre: "depannage", personne });
              return Promise.resolve();
            }}
            activer={async () => {
              if (personne.etat !== "desactive") {
                setOuverte({ genre: "desactivation", personne });
                return;
              }
              await agir(() =>
                envoyer("PUT", `/api/utilisateurs/${personne.id}/actif`, { actif: true }),
              );
              setFait("Compte réactivé.");
            }}
          />
        )}
      </Liste>

      {ouverte?.genre === "invitation" && (
        <Fenetre titre="Inviter une personne" fermer={fermer}>
          <Formulaire
            bouton="Créer le lien"
            envoyer={async ({ email }, donnees) => {
              const lien = await agir(() =>
                envoyer<Lien>("POST", "/api/utilisateurs", {
                  email,
                  roles: donnees.getAll("roles"),
                }),
              );
              setOuverte({ genre: "lien", lien });
            }}
          >
            <Champ
              nom="email"
              libelle="Adresse e-mail"
              aide="Son lien s'affichera ensuite, à copier ou à partager. Il part aussi par e-mail si l'application en envoie."
              type="email"
              autoComplete="off"
              maxLength={254}
              required
            />
            {/* Aucune case cochée d'avance : donner un rôle doit être voulu. */}
            <Cases
              nom="roles"
              libelle="Rôles"
              options={roles.map(({ cle, nom }) => ({ valeur: cle, texte: nom }))}
              aide="Un ou plusieurs : leurs droits s'ajoutent."
            />
          </Formulaire>
          <Button variant="outline" onClick={fermer}>
            Annuler
          </Button>
        </Fenetre>
      )}
      {ouverte?.genre === "lien" && <LienAEnvoyer lien={ouverte.lien} fermer={fermer} />}
      {ouverte?.genre === "desactivation" && (
        <Confirmation
          titre={`Désactiver ${ouverte.personne.nom || ouverte.personne.email} ?`}
          bouton="Désactiver"
          confirmer={async () => {
            const adresse = `/api/utilisateurs/${ouverte.personne.id}/actif`;
            await agir(() => envoyer("PUT", adresse, { actif: false }));
            setFait("Compte désactivé.");
            fermer();
          }}
          fermer={fermer}
        >
          Cette personne sera déconnectée partout et ne pourra plus entrer. Ses données restent, et
          vous pourrez réactiver son compte.
        </Confirmation>
      )}
      {ouverte?.genre === "depannage" && (
        <Confirmation
          titre={`Téléphone perdu : dépanner ${ouverte.personne.nom || ouverte.personne.email} ?`}
          bouton="Dépanner"
          confirmer={async () => {
            const adresse = `/api/utilisateurs/${ouverte.personne.id}/depannage`;
            setOuverte({ genre: "lien", lien: await agir(() => envoyer<Lien>("POST", adresse)) });
          }}
          fermer={fermer}
        >
          Assurez-vous que la demande vient bien de cette personne. Son mot de passe, sa double
          authentification et ses clés d&apos;accès seront retirés, elle sera déconnectée partout,
          et vous recevrez un lien à lui envoyer pour tout refaire.
        </Confirmation>
      )}
    </>
  );
}
