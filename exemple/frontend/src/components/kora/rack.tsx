"use client";

import { type ReactNode, useEffect, useState } from "react";

import type { LireEtatResponse } from "@/contrats/systeme";
import { ErreurApi, lire } from "@/lib/api";
import { NOM_PROJET } from "@/projet";

import { BaseDeDonnees, Fenetre, Processeur } from "./icones";
import styles from "./rack.module.css";

/** Temps entre deux lectures de l'état, en millisecondes. */
export const RELEVE = 5_000;

/** Couleur d'un voyant : vert, rouge, ou éteint tant qu'on ne sait pas. */
type Voyant = "marche" | "panne" | "inconnu";

/** Ce qu'un serveur du rack montre. Le texte dit la même chose que le voyant. */
interface Mesure {
  voyant: Voyant;
  texte: string;
}

/** État de chaque serveur, dans l'ordre où une demande les traverse. */
interface Releve {
  front: Mesure;
  api: Mesure;
  base: Mesure;
}

const INCONNU: Mesure = { voyant: "inconnu", texte: "…" };
const DEPART: Releve = { front: INCONNU, api: INCONNU, base: INCONNU };
const EN_PANNE: Mesure = { voyant: "panne", texte: "ne répond pas" };

/**
 * Donne la mesure d'un serveur qui vient de répondre.
 *
 * @param depart - Instant de la demande, selon `performance.now()`.
 * @returns La mesure, avec le temps écoulé.
 */
function enMarche(depart: number): Mesure {
  const duree = Math.max(1, Math.round(performance.now() - depart));
  return { voyant: "marche", texte: `répond en ${duree.toString()} ms` };
}

/**
 * Demande un petit fichier au serveur des pages, qui n'a pas d'adresse pour son état.
 *
 * @param signal - Permet d'abandonner la demande.
 * @returns Sa mesure.
 */
async function releverLeFront(signal: AbortSignal): Promise<Mesure> {
  const depart = performance.now();
  try {
    const { status } = await fetch("/apple-icon.png", {
      method: "HEAD",
      cache: "no-store",
      signal,
    });
    // Même si ce fichier a été retiré du projet, le serveur a répondu.
    return status < 500 ? enMarche(depart) : EN_PANNE;
  } catch {
    return EN_PANNE;
  }
}

/**
 * Lit l'état de l'API et de sa base.
 *
 * @param signal - Permet d'abandonner la demande.
 * @returns Leurs mesures. Une panne en est une, pas une exception.
 * @throws Error pour toute autre erreur : c'est une faute du code, qui doit se voir.
 */
async function releverLApi(signal: AbortSignal): Promise<Omit<Releve, "front">> {
  const depart = performance.now();
  try {
    const { base } = await lire<LireEtatResponse>("/api/etat", signal);
    return {
      api: enMarche(depart),
      base: base === "prete" ? { voyant: "marche", texte: "prête" } : EN_PANNE,
    };
  } catch (erreur) {
    if (!(erreur instanceof ErreurApi)) throw erreur;
    // Sans l'API, rien ne dit comment va la base.
    return { api: EN_PANNE, base: INCONNU };
  }
}

/**
 * Deux vis, qui tiennent un bord de serveur au montant.
 *
 * @returns Les vis.
 */
function Vis() {
  return (
    <span className={styles.vis} aria-hidden>
      <i />
      <i />
    </span>
  );
}

/**
 * Montant du rack, avec ses trous et les numéros des emplacements.
 *
 * @returns Le montant.
 */
function Montant() {
  return (
    <span className={styles.montant} aria-hidden>
      <b>4</b>
      <b>3</b>
      <b>2</b>
      <b>1</b>
    </span>
  );
}

/**
 * Un serveur du rack.
 *
 * @param props - Propriétés du composant.
 * @param props.icone - Son icône.
 * @param props.nom - Son nom.
 * @param props.mesure - Son état.
 * @returns Le serveur.
 */
function Serveur({ icone, nom, mesure }: { icone: ReactNode; nom: string; mesure: Mesure }) {
  return (
    <li className={styles.serveur} data-voyant={mesure.voyant}>
      <Vis />
      {icone}
      <span>{nom}</span>
      <span className={styles.grille} aria-hidden />
      <span className={styles.texte}>{mesure.texte}</span>
      <span className={styles.voyant} aria-hidden />
      <Vis />
    </li>
  );
}

/**
 * Rack où le front-end, l'API et la base de données sont trois serveurs, avec leur état
 * réel, relu toutes les cinq secondes.
 *
 * @returns Le rack.
 * @example
 * ```tsx
 * <Rack />
 * ```
 */
export function Rack() {
  const [{ front, api, base }, setReleve] = useState(DEPART);
  const [adresse, setAdresse] = useState("");

  useEffect(() => {
    const demande = new AbortController();
    /** Lit l'état, et le montre si le rack est encore à l'écran. */
    async function actualiser() {
      const [pages, reste] = await Promise.all([
        releverLeFront(demande.signal),
        releverLApi(demande.signal),
      ]);
      if (demande.signal.aborted) return;
      setAdresse(location.host);
      setReleve({ front: pages, ...reste });
    }
    void actualiser();
    const minuterie = setInterval(() => void actualiser(), RELEVE);
    return () => {
      demande.abort();
      clearInterval(minuterie);
    };
  }, []);

  return (
    <section className={styles.rack} aria-label="État de l'application">
      <div className={styles.toit}>
        <strong>{NOM_PROJET}</strong>
        <span>{adresse}</span>
      </div>
      <div className={styles.corps}>
        <Montant />
        <ul>
          <Serveur icone={<Fenetre />} nom="Front-end" mesure={front} />
          <Serveur icone={<Processeur />} nom="API" mesure={api} />
          <Serveur icone={<BaseDeDonnees />} nom="Base de données" mesure={base} />
          {/* Emplacement libre, fermé par une plaque. */}
          <li className={styles.plaque} aria-hidden>
            <Vis />
            <span />
            <Vis />
          </li>
        </ul>
        <Montant />
      </div>
      <div className={styles.socle} aria-hidden />
    </section>
  );
}
