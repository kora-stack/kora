"use client";

import { useCallback, useEffect, useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { Champ, Choix, Formulaire } from "@/components/ui/formulaire";
import { LienAEnvoyer } from "@/components/utilisateurs/lien-a-envoyer";
import { Utilisateur } from "@/components/utilisateurs/utilisateur";
import type {
  LienAEnvoyer as Lien,
  RoleADonner,
  Utilisateur as Personne,
  Utilisateurs as Liste,
} from "@/contrats/utilisateurs";
import { envoyer, ErreurApi, lire } from "@/lib/api";

/** Temps laissé pour finir de taper avant de chercher, en millisecondes. */
const ATTENTE = 250;

/** Fenêtre ouverte au-dessus de la liste. */
type Ouverte =
  | { genre: "invitation" }
  | { genre: "lien"; lien: Lien }
  | { genre: "desactivation" | "depannage"; personne: Personne };

/**
 * Annonce combien de personnes la recherche a trouvées.
 *
 * @param liste - Réponse de l'API.
 * @returns La phrase.
 */
function compter({ total, utilisateurs }: Liste): string {
  if (total === 0) return "Personne ne correspond à cette recherche.";
  if (total === 1) return "1 personne";
  if (total === utilisateurs.length) return `${String(total)} personnes`;
  return (
    `${String(total)} personnes, dont les ${String(utilisateurs.length)} premières ` +
    "ci-dessous. Cherchez un nom pour trouver les autres."
  );
}

/**
 * Liste des utilisateurs, avec de quoi les chercher, en inviter et gérer leur accès.
 *
 * À placer sous `Connecte` et `Preuve`, pour qui a le droit « comptes.gerer ».
 *
 * @returns La liste et ses fenêtres.
 */
export function Utilisateurs() {
  const { actualiser, secours } = usePersonne();
  const avecPreuve = usePreuve();
  const [recherche, setRecherche] = useState("");
  const [liste, setListe] = useState<Liste>();
  const [roles, setRoles] = useState<RoleADonner[]>([]);
  const [panne, setPanne] = useState<string>();
  const [fait, setFait] = useState<string>();
  const [ouverte, setOuverte] = useState<Ouverte>();
  // Changer ce nombre relit la liste.
  const [lectures, setLectures] = useState(0);
  const fermer = () => {
    setOuverte(undefined);
  };

  useEffect(() => {
    const abandon = new AbortController();
    /** Demande la liste et les rôles, que quelqu'un d'autre a pu changer entre-temps. */
    async function chercher() {
      try {
        const [trouves, donnables] = await Promise.all([
          lire<Liste>(
            `/api/utilisateurs?${new URLSearchParams({ recherche }).toString()}`,
            abandon.signal,
          ),
          lire<RoleADonner[]>("/api/utilisateurs/roles", abandon.signal),
        ]);
        if (abandon.signal.aborted) return;
        setPanne(undefined);
        setListe(trouves);
        setRoles(donnables);
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        // Une autre recherche a pris la place de celle-ci.
        if (!abandon.signal.aborted) setPanne(refus.message);
      }
    }
    const attente = setTimeout(() => void chercher(), recherche ? ATTENTE : 0);
    return () => {
      clearTimeout(attente);
      abandon.abort();
    };
    // « secours » : la liste revient seule avec la base.
  }, [recherche, lectures, secours]);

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

  const choix = roles.map(({ cle, nom }) => [cle, nom] as const);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1 basis-56">
          <Champ
            nom="recherche"
            libelle="Chercher un nom ou une adresse"
            type="search"
            autoComplete="off"
            maxLength={200}
            value={recherche}
            onChange={(evenement) => {
              setRecherche(evenement.target.value);
            }}
          />
        </div>
        <Button
          onClick={() => {
            setOuverte({ genre: "invitation" });
          }}
        >
          Inviter une personne
        </Button>
      </div>
      <p role="status" className="text-sm text-muted-foreground">
        {fait && `${fait} `}
        {liste && compter(liste)}
        {!liste && !panne && "Chargement…"}
      </p>
      {panne && (
        <div className="flex flex-col items-start gap-3">
          <Alerte genre="erreur">{panne}</Alerte>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setLectures(lectures + 1);
            }}
          >
            Réessayer
          </Button>
        </div>
      )}
      {liste && liste.utilisateurs.length > 0 && (
        <ul aria-label="Utilisateurs" className="flex flex-col divide-y rounded-xl border bg-card">
          {liste.utilisateurs.map((personne) => (
            <Utilisateur
              key={personne.id}
              personne={personne}
              roles={choix}
              changerLeRole={async (role) => {
                await agir(
                  () => envoyer("PUT", `/api/utilisateurs/${personne.id}/role`, { role }),
                  personne,
                );
                setFait("Rôle changé.");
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
          ))}
        </ul>
      )}

      {ouverte?.genre === "invitation" && (
        <Fenetre titre="Inviter une personne" fermer={fermer}>
          <Formulaire
            bouton="Créer le lien"
            envoyer={async ({ email, role }) => {
              const lien = await agir(() =>
                envoyer<Lien>("POST", "/api/utilisateurs", { email, role }),
              );
              setOuverte({ genre: "lien", lien });
            }}
          >
            <Champ
              nom="email"
              libelle="Adresse e-mail"
              aide="Vous lui enverrez vous-même le lien : l'application n'envoie pas d'e-mail."
              type="email"
              autoComplete="off"
              maxLength={254}
              required
            />
            <Choix nom="role" libelle="Rôle" invite="Choisissez un rôle" options={choix} required />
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
          Assurez-vous que la demande vient bien de cette personne. Son mot de passe et sa double
          authentification seront retirés, elle sera déconnectée partout, et vous recevrez un lien à
          lui envoyer pour tout refaire.
        </Confirmation>
      )}
    </div>
  );
}
