"use client";

import Link from "next/link";
import { type ReactNode, useEffect, useState } from "react";

import { GriotChargeur } from "@/components/kora/GriotChargeur";
import { useSessionPartagee } from "@/components/session-partagee";
import type { SessionCourante } from "@/contrats/comptes";
import { ErreurApi, lire } from "@/lib/api";
import { CONNEXION } from "@/lib/navigation";

import styles from "./bienvenue.module.css";
import { Logotype } from "./logotype";
import { Rack } from "./rack";

/** Premiers pas, chacun avec sa commande ou son fichier. */
const PAS = [
  {
    titre: "Créer un module",
    texte: "Une table, son API, ses droits, sa page et ses tests.",
    code: "kora module add",
  },
  {
    titre: "Tester",
    texte: "Les tests de l'API, sur une vraie base jetable.",
    code: "kora test",
  },
  {
    titre: "Comprendre",
    texte: "L'architecture du projet et les choix faits à sa création.",
    code: "docs/architecture.md",
  },
  {
    titre: "Livrer",
    texte: "Un seul paquet à installer, sous Windows Server ou Linux.",
    code: "kora build",
  },
];

/**
 * Page de bienvenue d'un projet neuf, pour qui le développe.
 *
 * Elle ne se montre qu'avec « kora dev », et tant que personne n'est connecté. Elle
 * n'entre pas dans l'application livrée : c'est src/app/page.tsx qui s'en assure.
 *
 * @param props - Propriétés du composant.
 * @param props.version - Version de Kora Stack, donnée par « kora dev ».
 * @param props.children - L'accueil de l'application, montré à une personne connectée.
 * @returns La page de bienvenue, ou l'accueil.
 * @example
 * ```tsx
 * <Bienvenue version="1.4.0">
 *   <main>Mon accueil</main>
 * </Bienvenue>
 * ```
 */
export function Bienvenue({ version, children }: { version: string; children: ReactNode }) {
  const [session] = useSessionPartagee();
  // Déjà connue si l'on revient d'une autre page : l'accueil paraît alors sans attendre.
  const [connecte, setConnecte] = useState(session?.compte ? true : undefined);

  useEffect(() => {
    const demande = new AbortController();
    /** Demande si quelqu'un est connecté. Sans réponse, le rack dira ce qui ne va pas. */
    async function chercher() {
      let compte: SessionCourante["compte"] = null;
      try {
        ({ compte } = await lire<SessionCourante>("/api/session", demande.signal));
      } catch (erreur) {
        if (!(erreur instanceof ErreurApi)) throw erreur;
      }
      if (!demande.signal.aborted) setConnecte(compte !== null);
    }
    void chercher();
    return () => {
      demande.abort();
    };
  }, []);

  if (connecte) return children;
  if (connecte === undefined) {
    return (
      <div className="flex min-h-dvh animate-paraitre items-center justify-center">
        <GriotChargeur taille={160} />
      </div>
    );
  }
  return (
    <main className={styles.page}>
      <div className={styles.haut}>
        <p>
          Commencez par modifier <strong>src/app/page.tsx</strong>
        </p>
        <Link href={CONNEXION}>Se connecter</Link>
      </div>
      <div>
        {/* Ici, le griot décore : rien n'est en attente. */}
        <div className={styles.griot} aria-hidden>
          <GriotChargeur taille={190} libelle="" />
        </div>
        <div className={styles.nom}>
          <h1>
            <Logotype />
          </h1>
          <span title="Version de Kora Stack">{version}</span>
        </div>
        <Rack />
      </div>
      <ul className={styles.pas}>
        {PAS.map(({ titre, texte, code }) => (
          <li key={titre}>
            <h2>{titre}</h2>
            <p>{texte}</p>
            <code>{code}</code>
          </li>
        ))}
      </ul>
    </main>
  );
}
