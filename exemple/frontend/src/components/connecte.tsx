"use client";

import Link from "next/link";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";

import { Attente } from "@/components/attente";
import { BandeauDeSecours, RELECTURE } from "@/components/bandeau-de-secours";
import { BandeauDesAlertes } from "@/components/bandeau-des-alertes";
import { useSessionPartagee } from "@/components/session-partagee";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import type { Suivi } from "@/contrats/commun";
import type { MonCompte, SessionCourante, Telephone } from "@/contrats/comptes";
import { VOIR_LES_ALERTES } from "@/lib/alertes";
import { BASE_ARRETEE, DROITS_CHANGES, ErreurApi, lire, lireEnSilence } from "@/lib/api";
import { effacerLesBrouillons } from "@/lib/brouillons";
import { aller, allerALaConnexion, COMPTE } from "@/lib/navigation";
import { comprend, porteeDe } from "@/lib/portees";
import { reglerLeVeilleur } from "@/lib/veilleur";

/** Ce qu'une page sait de la personne connectée. */
interface Personne {
  /** Son compte. */
  compte: MonCompte;
  /**
   * Dit si un de ses rôles donne un droit, comme « factures.lire ». Avec le suivi d'un élément,
   * dit s'il le donne pour cet élément : un rôle peut le limiter aux siens ou à ceux de son
   * équipe. Pour cacher un bouton qui ne servirait à rien : c'est l'API qui protège.
   */
  peut: (droit: string, suivi?: Pick<Suivi, "a_qui">) => boolean;
  /** Vrai s'il lui reste à activer la double authentification. */
  protectionManquante: boolean;
  /**
   * Vrai si la base est arrêtée : rien ne peut être enregistré, et ce qui vient de la base
   * manque. À mettre dans les dépendances d'une lecture, pour la refaire au retour.
   */
  secours: boolean;
  /** Ce que le développeur a réglé pour l'application installée. */
  telephone: Telephone;
  /** Redemande le compte à l'API, après l'avoir modifié. */
  actualiser: () => Promise<void>;
}

/** Réglages d'une application qui ne s'installe pas. */
const ETEINTE: Telephone = { installable: false, menus: [] };

const Contexte = createContext<Personne | undefined>(undefined);

/**
 * Donne la personne connectée, dans tout composant placé sous {@link Connecte}.
 *
 * @returns La personne.
 * @throws Error hors de Connecte : c'est une faute du code.
 * @example
 * ```tsx
 * const { compte } = usePersonne();
 * return <p>Bonjour {compte.nom}</p>;
 * ```
 */
export function usePersonne(): Personne {
  const personne = useContext(Contexte);
  if (!personne) throw new Error("usePersonne s'emploie sous <Connecte>.");
  return personne;
}

/**
 * Réserve une partie de page aux personnes connectées ; les autres sont menées à la
 * page de connexion, puis ramenées ici.
 *
 * Cela rend la page claire, sans la protéger : le fichier de la page est public. Ce
 * sont les routes de l'API qui protègent les données.
 *
 * La session est relue à chaque page. Si la précédente l'avait déjà lue, celle-ci s'affiche
 * tout de suite, et la réponse la corrige ensuite s'il le faut.
 *
 * @param props - Propriétés du composant.
 * @param props.children - Ce que voit une personne connectée.
 * @returns Le contenu, ou une attente tant que l'API n'a pas répondu.
 * @example
 * ```tsx
 * <Connecte>
 *   <Factures />
 * </Connecte>
 * ```
 */
export function Connecte({ children }: { children: ReactNode }) {
  const [session, setSession] = useSessionPartagee();
  // Vrai si la page précédente avait déjà lu la session : celle-ci s'affiche sans attendre.
  const [connue] = useState(Boolean(session?.compte));
  const [panne, setPanne] = useState<string>();
  /** Numéro de la dernière demande partie, et de la plus récente dont la réponse a servi. */
  const demandes = useRef({ partie: 0, servie: 0 });
  /**
   * Relit la session. Une réponse dépassée par une plus récente est ignorée.
   *
   * @param discret - Vrai pour ne rien dire si l'API ne répond pas : la page déjà là reste,
   *   avec ce qui y est saisi.
   * @param seule - Vrai si la page la relit d'elle-même : cela ne prolonge pas la session.
   */
  const relire = useCallback(
    async (discret: boolean, seule = false) => {
      const numero = ++demandes.current.partie;
      try {
        const lue = await (seule ? lireEnSilence : lire)<SessionCourante>("/api/session");
        if (numero < demandes.current.servie) return;
        demandes.current.servie = numero;
        if (lue.compte === null) allerALaConnexion();
        else if (lue.manque === "protection") aller(COMPTE);
        // Une autre personne a pu se connecter dans cet onglet.
        if (lue.compte) effacerLesBrouillons(lue.compte);
        setPanne(undefined);
        setSession(lue);
      } catch (erreur) {
        if (!(erreur instanceof ErreurApi)) throw erreur;
        if (!discret && numero >= demandes.current.servie) setPanne(erreur.message);
      }
    },
    [setSession],
  );
  const actualiser = useCallback(() => relire(false), [relire]);
  const secours = session?.secours ?? false;

  useEffect(() => {
    if (session) void reglerLeVeilleur((session.telephone ?? ETEINTE).installable);
  }, [session]);

  useEffect(() => {
    if (!secours) return;
    const minuterie = setInterval(() => void relire(true, true), RELECTURE);
    return () => {
      clearInterval(minuterie);
    };
  }, [secours, relire]);

  useEffect(() => {
    /**
     * Relit la page que le bouton « Précédent » ressort telle quelle : la personne a
     * pu se déconnecter depuis.
     *
     * @param evenement - Dit si la page sort de la mémoire du navigateur.
     */
    function revenir(evenement: PageTransitionEvent) {
      if (evenement.persisted) location.reload();
    }
    /** Relit les droits, après un refus de l'API. */
    function revoir() {
      void relire(false);
    }
    /** Relit l'état, quand l'API vient de dire que la base est arrêtée. */
    function prevenir() {
      void relire(true);
    }
    const compteur = demandes.current;
    compteur.servie = compteur.partie;
    window.addEventListener("pageshow", revenir);
    window.addEventListener(BASE_ARRETEE, prevenir);
    window.addEventListener(DROITS_CHANGES, revoir);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- après la réponse seulement
    void relire(connue);
    return () => {
      window.removeEventListener("pageshow", revenir);
      window.removeEventListener(BASE_ARRETEE, prevenir);
      window.removeEventListener(DROITS_CHANGES, revoir);
      // La page est quittée : ce qui lui arrive encore n'intéresse plus la suivante.
      compteur.servie = Infinity;
    };
  }, [connue, relire]);

  if (panne !== undefined) {
    return (
      <div className="flex flex-col items-start gap-3">
        <Alerte genre="erreur">{panne}</Alerte>
        <Button variant="outline" size="sm" onClick={() => void actualiser()}>
          Réessayer
        </Button>
      </div>
    );
  }
  const protectionManquante = session?.manque === "protection";
  // Pendant le départ vers une autre page, rien ne doit paraître.
  if (!session?.compte || (protectionManquante && location.pathname !== COMPTE)) {
    return (
      <div className="flex animate-paraitre justify-center">
        <Attente />
      </div>
    );
  }
  const { compte } = session;
  return (
    <Contexte
      // Une autre personne s'est connectée dans un autre onglet : la page repart à neuf, sans ce que la
      // première y avait tapé.
      key={compte.id}
      value={{
        compte,
        peut: (droit, suivi) =>
          compte.droits.includes(droit) &&
          (!suivi || comprend(porteeDe(compte.limites, droit), suivi)),
        protectionManquante,
        secours,
        telephone: session.telephone ?? ETEINTE,
        actualiser,
      }}
    >
      {compte.droits.includes(VOIR_LES_ALERTES) && <BandeauDesAlertes compte={compte} />}
      {secours && <BandeauDeSecours />}
      {children}
    </Contexte>
  );
}

/**
 * Réserve une partie de page à qui a un droit ; les autres lisent pourquoi ils ne la
 * voient pas. À placer sous {@link Connecte}.
 *
 * Comme Connecte, cela rend la page claire sans la protéger : la route de l'API demande
 * le même droit.
 *
 * @param props - Propriétés du composant.
 * @param props.droit - Nom du droit, comme « factures.lire ».
 * @param props.children - Ce que voit qui a ce droit.
 * @returns Le contenu, ou l'explication.
 * @example
 * ```tsx
 * <Reserve droit="factures.lire">
 *   <Factures />
 * </Reserve>
 * ```
 */
export function Reserve({ droit, children }: { droit: string; children: ReactNode }) {
  const { compte, peut } = usePersonne();
  if (peut(droit)) return children;
  return (
    <>
      <Alerte>
        {compte.roles.length > 1 ? "Vos rôles" : "Votre rôle"}, « {compte.roles.join(" », « ")} »,{" "}
        {compte.roles.length > 1 ? "ne donnent" : "ne donne"} pas accès à cette page. Si vous en
        avez besoin, demandez à un administrateur.
      </Alerte>
      <Link href="/" className="text-sm underline underline-offset-4">
        Retour à l&apos;application
      </Link>
    </>
  );
}
