"use client";

import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import type { EntreeDeMenu, Rubrique } from "@/lib/menu";

/** Lien du menu. */
export type Lien = Pick<EntreeDeMenu, "adresse" | "titre" | "rubrique">;

const CASE =
  "flex min-h-14 min-w-0 flex-1 items-center justify-center border-t-2 border-transparent px-1 text-center text-xs leading-tight wrap-anywhere hyphens-auto -outline-offset-2";
const MARGE = `@media screen {
  body { padding-bottom: calc(4rem + env(safe-area-inset-bottom)); }
  html { scroll-padding-bottom: calc(4.5rem + env(safe-area-inset-bottom)); }
}`;
const ICI = "border-primary font-semibold";

/**
 * Menus en bas de l'écran d'un téléphone, sous le pouce : quatre pages, puis « Plus » pour les autres.
 *
 * @param props - Propriétés du menu.
 * @param props.bas - Les pages du bas, quatre au plus.
 * @param props.plus - Les autres, rangées par rubrique : sans titre, celles qui n'en ont pas. Vide : pas de bouton « Plus ».
 * @param props.ici - Adresse de la page ouverte.
 * @param props.nombre - Donne le nombre à montrer à côté d'une page, zéro pour rien.
 * @returns La barre, et la fenêtre de « Plus » quand elle est ouverte.
 */
export function MenuDuBas({
  bas,
  plus,
  ici,
  nombre,
}: {
  bas: readonly Lien[];
  plus: readonly Rubrique<Lien>[];
  ici: string;
  nombre: (adresse: string) => number;
}) {
  const [ouvert, setOuvert] = useState(false);
  const autres = plus.flatMap(({ pages }) => pages);
  const dedans = autres.some(({ adresse }) => adresse === ici);
  const attend = autres.reduce((total, { adresse }) => total + nombre(adresse), 0);
  /** Ferme la fenêtre. Le navigateur rend le curseur au bouton. */
  function fermer() {
    setOuvert(false);
  }
  return (
    <>
      {/* La barre laisse elle-même sa place, même dans un projet qui a refait son cadre : rien ne finit dessous, ni la page,
      ni un champ que l'on atteint au clavier. */}
      <style>{MARGE}</style>
      <nav
        aria-label="Pages"
        data-menu-du-bas=""
        className="fixed inset-x-0 bottom-0 z-40 flex border-t bg-background pr-[env(safe-area-inset-right)] pb-[env(safe-area-inset-bottom)] pl-[env(safe-area-inset-left)] print:hidden"
      >
        {bas.map(({ adresse, titre }) => (
          <Link
            key={adresse}
            href={adresse}
            aria-current={ici === adresse ? "page" : undefined}
            className={`${CASE} ${ici === adresse ? ICI : ""}`}
          >
            <Nom titre={titre} nombre={nombre(adresse)} />
          </Link>
        ))}
        {plus.length > 0 && (
          <button
            type="button"
            aria-haspopup="dialog"
            aria-expanded={ouvert}
            className={`${CASE} ${dedans ? ICI : ""}`}
            onClick={() => {
              setOuvert(true);
            }}
          >
            <Nom titre="Plus" nombre={attend} />
          </button>
        )}
      </nav>
      {ouvert && (
        <Fenetre titre="Autres pages" fermer={fermer}>
          <div className="flex max-h-[60dvh] flex-col gap-2 divide-y overflow-y-auto">
            {plus.map(({ titre, pages }) => (
              <div
                key={pages[0]?.adresse}
                className="pb-2"
                {...(titre && { role: "group", "aria-label": titre })}
              >
                {titre && <p className="px-2 pb-1 text-xs text-muted-foreground">{titre}</p>}
                {pages.map(({ adresse, titre: nom }) => (
                  <Link
                    key={adresse}
                    href={adresse}
                    aria-current={ici === adresse ? "page" : undefined}
                    className="flex min-h-11 items-center rounded-sm px-2 wrap-anywhere hover:bg-accent aria-[current=page]:font-semibold"
                    onClick={fermer}
                  >
                    <span>
                      {nom}
                      <Attente nombre={nombre(adresse)} />
                    </span>
                  </Link>
                ))}
              </div>
            ))}
          </div>
          <div className="flex justify-end">
            <Button variant="outline" size="sm" onClick={fermer}>
              Fermer
            </Button>
          </div>
        </Fenetre>
      )}
    </>
  );
}

/**
 * Nom d'une page dans la barre, sur deux lignes au plus : la barre ne grandit pas, et ce que MARGE
 * réserve sous la page suffit, même si la personne agrandit le texte.
 *
 * Un nom trop long finit par « … » à l'écran seulement : un lecteur d'écran le dit en entier.
 *
 * @param props - Propriétés du nom.
 * @param props.titre - Le nom de la page.
 * @param props.nombre - Ce qui y attend la personne, zéro pour rien.
 * @returns Le nom, puis le nombre, qui n'est jamais coupé.
 */
function Nom({ titre, nombre }: { titre: string; nombre: number }) {
  return (
    <span className="min-w-0">
      {/* Avec un nombre, le nom n'a qu'une ligne : le nombre se met à côté s'il y tient, sinon dessous. */}
      <span
        className={nombre > 0 ? "inline-block max-w-full truncate align-bottom" : "line-clamp-2"}
      >
        {titre}
      </span>
      <Attente nombre={nombre} />
    </span>
  );
}

/**
 * Nombre de choses qui attendent la personne dans une page.
 *
 * @param props - Propriétés du nombre.
 * @param props.nombre - Le nombre.
 * @returns Le nombre entre parenthèses, « 99+ » au-delà, ou rien pour zéro.
 */
export function Attente({ nombre }: { nombre: number }) {
  if (nombre <= 0) return null;
  return <strong className="font-semibold"> ({nombre > 99 ? "99+" : nombre})</strong>;
}
