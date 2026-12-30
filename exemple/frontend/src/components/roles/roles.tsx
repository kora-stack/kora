"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { usePersonne } from "@/components/connecte";
import { Pertes } from "@/components/roles/pertes";
import { ComparaisonDuRole } from "@/components/roles/proposition";
import { Versions } from "@/components/roles/versions";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { Cases, Champ, Formulaire } from "@/components/ui/formulaire";
import { Blocages } from "@/components/validation/blocages";
import type { Limite } from "@/contrats/commun";
import type {
  DroitPerdu,
  ModuleDeDroits,
  RoleDuClient,
  RolePropose,
  RoleSaisi,
} from "@/contrats/roles";
import { envoyer, ErreurApi, lire } from "@/lib/api";
import { choixDePortees, nommerLaPortee, plusPetite, type Portee, porteeDe } from "@/lib/portees";

/** Longueur d'un nom de rôle, la même que dans l'API. */
const NOM_MAXIMAL = 60;

/** Un rôle tel que la page l'envoie : elle dit toujours les limites. */
type Saisi = Omit<RoleSaisi, "limites"> & { limites: Limite[] };

/** Début du nom des listes qui disent pour quels éléments vaut un droit. */
const PORTEE = "portee:";

/** Fenêtre ouverte au-dessus de la liste. */
type Ouverte =
  | { genre: "saisie"; titre: string; saisi: Saisi; modifie?: RoleDuClient }
  | { genre: "apercu"; role: RoleDuClient; voulu: Saisi; version: number; pertes: DroitPerdu[] }
  | { genre: "versions"; role: RoleDuClient }
  | { genre: "comparaison"; role: RoleDuClient; propose: RolePropose }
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
 * Un changement qui enlève un droit à quelqu'un le dit avant d'être enregistré.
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
  /** La même fenêtre, pour savoir après une attente si c'est toujours elle qui est là. */
  const courante = useRef<Ouverte>(undefined);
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

  /**
   * Remplace la fenêtre.
   *
   * @param suivante - La fenêtre à montrer. Absente : aucune.
   */
  function montrer(suivante?: Ouverte) {
    courante.current = suivante;
    setOuverte(suivante);
  }

  /** Retire la fenêtre. */
  function fermer() {
    montrer();
  }

  /**
   * Fait un geste, relit ce qui est vraiment enregistré, puis retire la fenêtre : quelqu'un
   * d'autre a pu changer les rôles en même temps.
   *
   * @param geste - La demande à l'API. Refusée, la liste est relue et la fenêtre reste.
   * @param annonce - Ce qui vient d'être fait.
   */
  async function agir(geste: () => Promise<unknown>, annonce: string) {
    const depuis = courante.current;
    setFait(undefined);
    try {
      await avecPreuve(geste);
    } finally {
      // Avant de retirer la fenêtre : un rôle rouvert aussitôt montrerait ses anciens droits.
      await relire();
    }
    // Fermée pendant l'attente, une autre a pu s'ouvrir : elle reste, avec sa saisie.
    if (courante.current === depuis) fermer();
    setFait(annonce);
    // On a pu changer son propre rôle, donc ce que la page permet.
    await actualiser();
  }

  /**
   * Ouvre un rôle pour le changer.
   *
   * @param role - Le rôle, tel que la page l'a lu.
   * @param saisi - Nom et droits proposés.
   */
  function saisir(role: RoleDuClient, saisi: Saisi) {
    montrer({ genre: "saisie", titre: `Modifier le rôle ${role.nom}`, modifie: role, saisi });
  }

  /**
   * Change un rôle, ou demande d'abord si quelqu'un y perd.
   *
   * Fermer la fenêtre pendant l'attente renonce au changement.
   *
   * @param role - Le rôle, tel que la page l'a lu.
   * @param voulu - Ce qu'il doit devenir.
   * @param version - La version que la personne a sous les yeux.
   */
  async function proposer(role: RoleDuClient, voulu: Saisi, version = role.version) {
    const depuis = courante.current;
    let pertes: DroitPerdu[];
    try {
      pertes = await envoyer<DroitPerdu[]>("POST", `/api/roles/${role.cle}/apercu`, voulu);
    } catch (refus) {
      // Un collègue a pu supprimer le rôle, ou le changer.
      await relire();
      throw refus;
    }
    if (courante.current !== depuis) return;
    if (pertes.length > 0) montrer({ genre: "apercu", role, voulu, version, pertes });
    else await modifier(role, voulu, version);
  }

  /**
   * Enregistre un rôle changé.
   *
   * @param role - Le rôle.
   * @param voulu - Ce qu'il doit devenir.
   * @param version - La version que la page montrait.
   */
  async function modifier({ cle }: RoleDuClient, voulu: Saisi, version: number) {
    await agir(() => envoyer("PUT", `/api/roles/${cle}`, { ...voulu, version }), "Rôle modifié.");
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
            montrer({
              genre: "saisie",
              titre: "Créer un rôle",
              saisi: { nom: "", droits: [], limites: [] },
            });
          }}
        >
          Créer un rôle
        </Button>
      </div>
      {roles && <Blocages apres={roles} />}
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
                montrer({
                  genre: "saisie",
                  titre: `Copier le rôle ${role.nom}`,
                  saisi: copierLesDroits(role, modules),
                });
              }}
              modifier={() => {
                saisir(role, role);
              }}
              versions={() => {
                montrer({ genre: "versions", role });
              }}
              comparer={(propose) => {
                montrer({ genre: "comparaison", role, propose });
              }}
              supprimer={() => {
                montrer({ genre: "suppression", role });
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
              const droits = donnees.getAll("droits") as string[];
              const voulu: Saisi = { nom, droits, limites: lireLesLimites(droits, donnees) };
              await (ouverte.modifie
                ? proposer(ouverte.modifie, voulu)
                : agir(() => envoyer("POST", "/api/roles", voulu), "Rôle créé."));
            }}
          >
            <Champ
              nom="nom"
              libelle="Nom du rôle"
              autoComplete="off"
              defaultValue={ouverte.saisi.nom}
              maxLength={NOM_MAXIMAL}
              required
            />
            {modules.map(({ titre, droits }) => (
              <Cases
                key={titre}
                nom="droits"
                libelle={titre}
                cochees={ouverte.saisi.droits}
                options={droits.map(({ nom, phrase, sensible, permis, portee }) => ({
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
                  suite: permis && portee !== "fixe" && (
                    <ChoixDeLaPortee
                      nom={nom}
                      phrase={phrase}
                      permise={portee}
                      choisie={porteeDe(ouverte.saisi.limites, nom)}
                    />
                  ),
                }))}
              />
            ))}
          </Formulaire>
          <Button variant="outline" onClick={fermer}>
            Annuler
          </Button>
        </Fenetre>
      )}
      {ouverte?.genre === "apercu" && (
        <Confirmation
          titre={`Changer le rôle ${ouverte.role.nom} ?`}
          bouton="Changer le rôle"
          confirmer={() => modifier(ouverte.role, ouverte.voulu, ouverte.version)}
          fermer={() => {
            // Rien de saisi n'est perdu.
            saisir(ouverte.role, ouverte.voulu);
          }}
        >
          <Pertes pertes={ouverte.pertes} />
        </Confirmation>
      )}
      {ouverte?.genre === "versions" && (
        <Versions
          role={ouverte.role}
          modules={modules}
          revenir={(voulu, version) => proposer(ouverte.role, voulu, version)}
          fermer={fermer}
        />
      )}
      {ouverte?.genre === "comparaison" && (
        <ComparaisonDuRole
          role={ouverte.role}
          propose={ouverte.propose}
          modules={modules}
          reprendre={() => {
            const { droits, limites } = ouverte.propose;
            return proposer(ouverte.role, { nom: ouverte.role.nom, droits, limites });
          }}
          fermer={fermer}
        />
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
 * Prépare la copie d'un rôle.
 *
 * @param role - Le rôle à copier.
 * @param modules - Tous les droits de l'application, par module.
 * @returns Le rôle proposé. Un droit que l'on n'a pas ne suit pas, et un droit que l'on a pour
 *   moins d'éléments suit avec cette limite.
 */
function copierLesDroits(role: RoleDuClient, modules: ModuleDeDroits[]): Saisi {
  const permis = modules
    .flatMap(({ droits }) => droits)
    .filter(({ nom, permis }) => permis && role.droits.includes(nom));
  return {
    nom: `${role.nom.slice(0, NOM_MAXIMAL - 8)} (copie)`,
    droits: permis.map(({ nom }) => nom),
    limites: permis.flatMap(({ nom, portee }) =>
      portee === "fixe" ? [] : limiter(nom, plusPetite(portee, porteeDe(role.limites, nom))),
    ),
  };
}

/**
 * Écrit une portée comme l'API l'attend.
 *
 * @param droit - Nom du droit.
 * @param portee - Sa portée.
 * @returns La limite, ou rien si le droit vaut pour tous les éléments.
 */
function limiter(droit: string, portee: Portee): Limite[] {
  return portee === "toutes" ? [] : [{ droit, portee }];
}

/**
 * Lit les portées choisies dans la fenêtre de saisie.
 *
 * @param droits - Les droits cochés. La liste d'un droit décoché est cachée, et ne compte pas.
 * @param donnees - Ce que le formulaire contient.
 * @returns Les limites.
 */
function lireLesLimites(droits: string[], donnees: FormData): Limite[] {
  return droits.flatMap((droit) =>
    limiter(droit, (donnees.get(PORTEE + droit) ?? "toutes") as Portee),
  );
}

/**
 * Liste qui dit pour quels éléments vaut un droit, sous sa case.
 *
 * @param props - Propriétés du composant.
 * @param props.nom - Nom du droit.
 * @param props.phrase - Ce qu'il permet, pour un lecteur d'écran.
 * @param props.permise - La plus grande portée que l'on peut donner.
 * @param props.choisie - La portée au départ.
 * @returns La liste.
 */
function ChoixDeLaPortee({
  nom,
  phrase,
  permise,
  choisie,
}: {
  nom: string;
  phrase: string;
  permise: Portee;
  choisie: Portee;
}) {
  return (
    <select
      name={PORTEE + nom}
      aria-label={`Pour quels éléments : ${phrase}`}
      defaultValue={plusPetite(permise, choisie)}
      className="h-8 max-w-full rounded-md border bg-background px-2 text-sm outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
    >
      {choixDePortees(permise).map(([valeur, texte]) => (
        <option key={valeur} value={valeur}>
          {texte}
        </option>
      ))}
    </select>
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
 * @param props.versions - Montre ses versions.
 * @param props.comparer - Montre ce que l'application propose pour lui.
 * @param props.supprimer - Demande à le supprimer.
 * @returns La ligne.
 */
function Role({
  role,
  modules,
  copier,
  modifier,
  versions,
  comparer,
  supprimer,
}: {
  role: RoleDuClient;
  modules: ModuleDeDroits[];
  copier: () => void;
  modifier: () => void;
  versions: () => void;
  comparer: (propose: RolePropose) => void;
  supprimer: () => void;
}) {
  const { propose } = role;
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
              {propose?.nouveau && " · l'application propose d'autres droits"}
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
                    {role.limites.some((limite) => limite.droit === nom) && (
                      <span className="text-muted-foreground">
                        {" "}
                        · {nommerLaPortee(porteeDe(role.limites, nom)).toLowerCase()}
                      </span>
                    )}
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
              Pour le supprimer, retirez-le d&apos;abord à ceux qui l&apos;ont.
            </p>
          )}
          {propose && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className={propose.nouveau ? "font-medium" : "text-muted-foreground"}>
                {propose.nouveau
                  ? "Une nouvelle version de l'application propose d'autres droits."
                  : "L'application propose d'autres droits que les vôtres."}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  comparer(propose);
                }}
              >
                Comparer
              </Button>
            </div>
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
            {role.modifiable && (
              <Button variant="outline" size="sm" onClick={versions}>
                Versions
              </Button>
            )}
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
