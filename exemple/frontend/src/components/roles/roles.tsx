"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { Cases, Champ, Formulaire } from "@/components/ui/formulaire";
import type { ModuleDeDroits, RoleDuClient, RoleSaisi } from "@/contrats/roles";
import { envoyer, ErreurApi, lire } from "@/lib/api";

/** Longueur d'un nom de rôle, la même que dans l'API. */
const NOM_MAXIMAL = 60;

/** Fenêtre ouverte au-dessus de la liste. */
type Ouverte =
  | { genre: "saisie"; titre: string; nom: string; droits: string[]; cle?: string }
  | { genre: "suppression"; role: RoleDuClient };

/**
 * Dit combien de personnes ont un rôle.
 *
 * @param nombre - Leur nombre.
 * @returns La phrase.
 */
function compter(nombre: number): string {
  if (nombre === 0) return "Personne ne l'a";
  return nombre === 1 ? "1 personne" : `${String(nombre)} personnes`;
}

/**
 * Liste des rôles, avec de quoi en créer, les copier, les modifier et les supprimer.
 *
 * À placer sous `Connecte` et `Preuve`, pour qui a le droit « roles.gerer ».
 *
 * @returns La liste et ses fenêtres.
 */
export function Roles() {
  const { actualiser, secours } = usePersonne();
  const avecPreuve = usePreuve();
  const [roles, setRoles] = useState<RoleDuClient[]>();
  const [modules, setModules] = useState<ModuleDeDroits[]>([]);
  const [panne, setPanne] = useState<string>();
  const [fait, setFait] = useState<string>();
  const [ouverte, setOuverte] = useState<Ouverte>();
  const creer = useRef<HTMLButtonElement>(null);

  const relire = useCallback(async () => {
    try {
      const [lus, catalogue] = await Promise.all([
        lire<RoleDuClient[]>("/api/roles"),
        lire<ModuleDeDroits[]>("/api/droits"),
      ]);
      setPanne(undefined);
      setRoles(lus);
      setModules(catalogue);
    } catch (refus) {
      if (!(refus instanceof ErreurApi)) throw refus;
      setPanne(refus.message);
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- après la réponse seulement
    void relire();
    // « secours » : la liste revient seule avec la base.
  }, [relire, secours]);

  /** Retire la fenêtre. */
  function fermer() {
    setOuverte(undefined);
  }

  /**
   * Fait un geste, retire la fenêtre et relit ce qui est vraiment enregistré : quelqu'un
   * d'autre a pu changer les rôles en même temps.
   *
   * @param geste - La demande à l'API.
   * @param annonce - Ce qui vient d'être fait.
   */
  async function agir(geste: () => Promise<unknown>, annonce: string) {
    setFait(undefined);
    try {
      await avecPreuve(geste);
      fermer();
      setFait(annonce);
      // On a pu changer son propre rôle, donc ce que la page permet.
      await actualiser();
    } finally {
      await relire();
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p role="status" className="min-w-0 text-sm text-muted-foreground">
          {fait ?? (roles || panne ? "Un rôle réunit des droits." : "Chargement…")}
        </p>
        <Button
          ref={creer}
          onClick={() => {
            setOuverte({ genre: "saisie", titre: "Créer un rôle", nom: "", droits: [] });
          }}
        >
          Créer un rôle
        </Button>
      </div>
      {panne && (
        <div className="flex flex-col items-start gap-3">
          <Alerte genre="erreur">{panne}</Alerte>
          <Button variant="outline" size="sm" onClick={() => void relire()}>
            Réessayer
          </Button>
        </div>
      )}
      {roles && (
        <ul aria-label="Rôles" className="flex flex-col divide-y rounded-xl border bg-card">
          {roles.map((role) => (
            <Role
              key={role.cle}
              role={role}
              modules={modules}
              copier={() => {
                const permis = modules.flatMap(({ droits }) => droits.filter((d) => d.permis));
                setOuverte({
                  genre: "saisie",
                  titre: `Copier le rôle ${role.nom}`,
                  nom: `${role.nom.slice(0, NOM_MAXIMAL - 8)} (copie)`,
                  // Un droit que l'on n'a pas ne peut pas suivre.
                  droits: permis.map(({ nom }) => nom).filter((nom) => role.droits.includes(nom)),
                });
              }}
              modifier={() => {
                const { cle, nom, droits } = role;
                setOuverte({ genre: "saisie", titre: `Modifier le rôle ${nom}`, cle, nom, droits });
              }}
              supprimer={() => {
                setOuverte({ genre: "suppression", role });
              }}
            />
          ))}
        </ul>
      )}

      {ouverte?.genre === "saisie" && (
        <Fenetre titre={ouverte.titre} fermer={fermer}>
          <Formulaire
            bouton="Enregistrer"
            envoyer={async ({ nom = "" }, donnees) => {
              const saisi: RoleSaisi = { nom, droits: donnees.getAll("droits") as string[] };
              await (ouverte.cle
                ? agir(
                    () => envoyer("PUT", `/api/roles/${ouverte.cle ?? ""}`, saisi),
                    "Rôle modifié.",
                  )
                : agir(() => envoyer("POST", "/api/roles", saisi), "Rôle créé."));
            }}
          >
            <Champ
              nom="nom"
              libelle="Nom du rôle"
              autoComplete="off"
              defaultValue={ouverte.nom}
              maxLength={NOM_MAXIMAL}
              required
            />
            {modules.map(({ titre, droits }) => (
              <Cases
                key={titre}
                nom="droits"
                libelle={titre}
                cochees={ouverte.droits}
                options={droits.map(({ nom, phrase, sensible, permis }) => ({
                  valeur: nom,
                  texte: phrase,
                  precision:
                    [
                      sensible && "Exige la double authentification.",
                      !permis && "Vous n'avez pas ce droit : vous ne pouvez pas le donner.",
                    ]
                      .filter(Boolean)
                      .join(" ") || undefined,
                  fermee: !permis,
                }))}
              />
            ))}
          </Formulaire>
          <Button variant="outline" onClick={fermer}>
            Annuler
          </Button>
        </Fenetre>
      )}
      {ouverte?.genre === "suppression" && (
        <Confirmation
          titre={`Supprimer le rôle ${ouverte.role.nom} ?`}
          bouton="Supprimer"
          confirmer={async () => {
            await agir(() => envoyer("DELETE", `/api/roles/${ouverte.role.cle}`), "Rôle supprimé.");
            // Le bouton qui a ouvert la fenêtre est parti avec le rôle.
            creer.current?.focus();
          }}
          fermer={fermer}
        >
          Personne ne l&apos;a. Il ne pourra pas être retrouvé.
        </Confirmation>
      )}
    </div>
  );
}

/**
 * Ligne d'un rôle, qui s'ouvre sur ses droits.
 *
 * @param props - Propriétés du composant.
 * @param props.role - Le rôle.
 * @param props.modules - Tous les droits de l'application, par module.
 * @param props.copier - Commence un rôle qui a les mêmes droits.
 * @param props.modifier - Ouvre le rôle pour le changer.
 * @param props.supprimer - Demande à le supprimer.
 * @returns La ligne.
 */
function Role({
  role,
  modules,
  copier,
  modifier,
  supprimer,
}: {
  role: RoleDuClient;
  modules: ModuleDeDroits[];
  copier: () => void;
  modifier: () => void;
  supprimer: () => void;
}) {
  const siens = modules
    .map(({ titre, droits }) => ({
      titre,
      droits: droits.filter(({ nom }) => role.droits.includes(nom)),
    }))
    .filter(({ droits }) => droits.length > 0);
  return (
    <li>
      <details className="group">
        <summary className="flex cursor-pointer items-center gap-3 rounded-xl px-4 py-3 text-sm outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50">
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="font-medium wrap-anywhere">{role.nom}</span>
            <span className="text-muted-foreground">
              {compter(role.comptes)}
              {role.fourni && " · fourni avec l'application"}
            </span>
          </span>
          <span aria-hidden="true" className="transition-transform group-open:rotate-90">
            ›
          </span>
        </summary>
        <div className="flex flex-col gap-4 px-4 pb-4 text-sm">
          {siens.length === 0 && <p>Ce rôle ne donne encore aucun droit.</p>}
          {siens.map(({ titre, droits }) => (
            <div key={titre}>
              <p className="font-medium wrap-anywhere">{titre}</p>
              <ul className="list-disc pl-5">
                {droits.map(({ nom, phrase }) => (
                  <li key={nom} className="wrap-anywhere">
                    {phrase}
                  </li>
                ))}
              </ul>
            </div>
          ))}
          {role.fourni && (
            <p className="text-muted-foreground">
              Il ne se modifie pas. Copiez-le pour partir de ses droits.
            </p>
          )}
          {!role.fourni && !role.modifiable && (
            <p className="text-muted-foreground">
              Il donne des droits que vous n&apos;avez pas : vous ne pouvez pas le modifier.
            </p>
          )}
          {role.modifiable && role.comptes > 0 && (
            <p className="text-muted-foreground">
              Pour le supprimer, donnez d&apos;abord un autre rôle à ceux qui l&apos;ont.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {role.modifiable && (
              <Button variant="outline" size="sm" onClick={modifier}>
                Modifier
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={copier}>
              Copier
            </Button>
            {role.modifiable && role.comptes === 0 && (
              <Button variant="outline" size="sm" onClick={supprimer}>
                Supprimer
              </Button>
            )}
          </div>
        </div>
      </details>
    </li>
  );
}
