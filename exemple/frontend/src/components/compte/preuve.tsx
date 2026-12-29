"use client";

import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import type { DefiASigner } from "@/contrats/cles_d_acces";
import { envoyer, ErreurApi, lire } from "@/lib/api";
import { signerLeDefi, useObstacleAuxCles } from "@/lib/cles";

/** Fait un geste, en redemandant le mot de passe si l'API l'exige. */
type AvecPreuve = <T>(geste: () => Promise<T>) => Promise<T>;

const Contexte = createContext<AvecPreuve | undefined>(undefined);

/**
 * Donne de quoi faire un geste sensible, dans un composant placé sous {@link Preuve}.
 *
 * L'API refuse ces gestes si le mot de passe a été donné il y a plus de 15 minutes. Une
 * fenêtre le redemande alors, et le geste est refait.
 *
 * @returns Une fonction qui reçoit le geste et rend son résultat. Si la personne
 * renonce, elle échoue avec une `ErreurApi` à afficher.
 * @throws Error hors de Preuve : c'est une faute du code.
 * @example
 * ```tsx
 * const avecPreuve = usePreuve();
 * await avecPreuve(() => envoyer("DELETE", "/api/compte/double-authentification"));
 * ```
 */
export function usePreuve(): AvecPreuve {
  const avecPreuve = useContext(Contexte);
  if (!avecPreuve) throw new Error("usePreuve s'emploie sous <Preuve>.");
  return avecPreuve;
}

/**
 * Fenêtre qui redemande le mot de passe, ou une clé d'accès, partagée par les composants qu'elle entoure.
 *
 * @param props - Propriétés du composant.
 * @param props.children - Les composants qui font des gestes sensibles.
 * @returns Les composants, et la fenêtre quand elle est ouverte.
 */
export function Preuve({ children }: { children: ReactNode }) {
  const { compte } = usePersonne();
  const repondre = useRef<(donnee: boolean) => void>(undefined);
  const [ouverte, setOuverte] = useState(false);

  const avecPreuve = useCallback<AvecPreuve>(async (geste) => {
    try {
      return await geste();
    } catch (erreur) {
      if (!(erreur instanceof ErreurApi)) throw erreur;
      if (erreur.probleme?.type !== "kora:preuve-necessaire") throw erreur;
    }
    const donnee = await new Promise<boolean>((resoudre) => {
      repondre.current = resoudre;
      setOuverte(true);
    });
    if (!donnee) throw new ErreurApi("Rien n'a changé : le mot de passe n'a pas été redonné.");
    return geste();
  }, []);

  /**
   * Ferme la fenêtre, puis refait le geste ou y renonce.
   *
   * @param donnee - Vrai si l'API a accepté le mot de passe.
   */
  function fermer(donnee: boolean) {
    setOuverte(false);
    repondre.current?.(donnee);
  }

  return (
    <Contexte value={avecPreuve}>
      {children}
      {/* Retirée à la fermeture : le mot de passe ne reste pas dans la page. */}
      {ouverte && (
        <Fenetre
          titre="Redonnez votre mot de passe"
          fermer={() => {
            fermer(false);
          }}
        >
          <Formulaire
            bouton="Continuer"
            envoyer={async ({ mot_de_passe }) => {
              await envoyer("POST", "/api/session/preuve", { mot_de_passe });
              fermer(true);
            }}
          >
            <input
              type="email"
              autoComplete="username"
              defaultValue={compte.email}
              readOnly
              hidden
            />
            <Champ
              nom="mot_de_passe"
              libelle="Mot de passe"
              type="password"
              autoComplete="current-password"
              required
            />
          </Formulaire>
          <PreuveParCle
            finir={() => {
              fermer(true);
            }}
          />
          <Button
            variant="outline"
            onClick={() => {
              fermer(false);
            }}
          >
            Annuler
          </Button>
        </Fenetre>
      )}
    </Contexte>
  );
}

const DEFI = "/api/session/preuve/cle";

/**
 * Bouton qui remplace le mot de passe par une clé d'accès : qui entre sans mot de passe l'oublie.
 *
 * @param props - Propriétés du composant.
 * @param props.finir - Appelée quand l'API a accepté la clé.
 * @returns Le bouton, ou rien si la personne n'a pas de clé pour cette adresse.
 */
function PreuveParCle({ finir }: { finir: () => void }) {
  const obstacle = useObstacleAuxCles();
  const [possible, setPossible] = useState(false);
  const { faire, erreur, occupe } = useGeste();

  useEffect(() => {
    if (obstacle !== null) return;
    void lire<DefiASigner>(DEFI).then(
      ({ cles }) => {
        setPossible(cles.length > 0);
      },
      // Sans réponse, le mot de passe reste.
      () => undefined,
    );
  }, [obstacle]);

  if (!possible) return null;
  return (
    <>
      <Button
        variant="outline"
        aria-disabled={occupe}
        onClick={() => {
          faire(async () => {
            const reponse = await signerLeDefi(await lire<DefiASigner>(DEFI));
            await envoyer("POST", DEFI, reponse);
            finir();
          });
        }}
      >
        Employer une clé d&apos;accès
      </Button>
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
    </>
  );
}
