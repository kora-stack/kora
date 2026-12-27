"use client";

import Link from "next/link";
import { type ReactNode, useEffect } from "react";

import { usePersonne } from "@/components/connecte";
import { type AideDuModule, ancreDe } from "@/lib/aide";
import { aideDeLaValidation, MON_COMPTE, PAGES_DE_KORA, PARTOUT } from "@/lib/aide-de-kora";
import { COMPTE } from "@/lib/navigation";
import { type Portee, porteeDe } from "@/lib/portees";
import { MODULES } from "@/modules/registre";
import { AIDES } from "@/modules/registre-aide";

/** Ce qui suit un geste que la personne ne peut faire que sur certaines fiches. */
const LIMITES: Record<Portee, string> = {
  siennes: " : seulement ce que vous avez ajouté",
  equipe: " : seulement ce que votre équipe a ajouté",
  toutes: "",
};

/**
 * Aide de l'application : ce qui vaut partout, puis chaque page que la personne peut ouvrir.
 *
 * À placer sous `Connecte`. Un module dit la sienne dans son fichier aide.ts. Un geste ou un champ
 * que la personne n'a pas n'est pas montré : elle le chercherait en vain.
 *
 * @returns L'aide.
 * @example
 * ```tsx
 * <Connecte>
 *   <Aide />
 * </Connecte>
 * ```
 */
export function Aide() {
  const { peut, secours } = usePersonne();
  const pages = [...AIDES, ...aideDeLaValidation(MODULES, peut), ...PAGES_DE_KORA].filter(
    ({ droit }) => peut(droit),
  );
  // Un module peut n'avoir pas d'aide : il se cherche quand même.
  const cherche = [...MODULES, ...PAGES_DE_KORA].some(({ droit }) => peut(droit));

  useEffect(() => {
    // Le navigateur a cherché cette partie avant que la session soit lue : elle n'y était pas.
    document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }, []);

  return (
    <div className="flex flex-col gap-8">
      {pages.length > 1 && (
        // Sans ce titre, les mêmes noms se liraient deux fois de suite, dans le menu puis ici.
        <nav aria-labelledby="kora_sommaire" className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
          <h2 id="kora_sommaire" className="w-full font-medium">
            Dans cette page
          </h2>
          {pages.map(({ adresse, titre }) => (
            // Un lien ordinaire ferait perdre à Next la page où « Précédent » doit ramener.
            <Link
              key={adresse}
              href={`#${ancreDe(adresse)}`}
              className="underline underline-offset-4"
            >
              {titre}
            </Link>
          ))}
        </nav>
      )}
      <Partie ancre="kora_partout" titre="Partout">
        <dl className="flex flex-col gap-3">
          {PARTOUT.filter(({ recherche }) => cherche || !recherche).map(({ titre, dit }) => (
            <Terme key={titre} nom={titre} dit={dit} />
          ))}
        </dl>
      </Partie>
      {pages.map((page) => (
        <AideDUnePage key={page.adresse} page={page} />
      ))}
      <Partie ancre={ancreDe(COMPTE)} titre="Mon compte" adresse={COMPTE}>
        {secours && <p>Quand la base sera revenue, vous pourrez :</p>}
        <Liste elements={MON_COMPTE} />
      </Partie>
    </div>
  );
}

/**
 * Ce que l'aide dit d'une page.
 *
 * @param props - Propriétés de la partie.
 * @param props.page - La page, et ce qu'il faut en savoir.
 * @returns La partie.
 */
function AideDUnePage({ page }: { page: AideDuModule }) {
  const { compte, peut, secours } = usePersonne();
  const { adresse, titre, resume, gestes, champs = [], aSavoir = [] } = page;
  const permis = gestes
    .filter(({ droit }) => peut(droit))
    .map(({ dit, droit }) => dit + LIMITES[porteeDe(compte.limites, droit)]);
  const montres = champs.filter(({ droit }) => !droit || peut(droit));
  return (
    <Partie ancre={ancreDe(adresse)} titre={titre} adresse={adresse}>
      <p>{resume}</p>
      {permis.length > 0 && (
        <>
          <h3 className="font-medium">
            {secours
              ? "Ce que vous pourrez y faire quand la base sera revenue"
              : "Ce que vous pouvez y faire"}
          </h3>
          <Liste elements={permis} />
        </>
      )}
      {montres.length > 0 && (
        <>
          <h3 className="font-medium">Les champs</h3>
          <dl className="flex flex-col gap-2">
            {montres.map(({ nom, dit }) => (
              <Terme key={nom} nom={nom} dit={dit} />
            ))}
          </dl>
        </>
      )}
      {aSavoir.length > 0 && (
        <>
          <h3 className="font-medium">À savoir</h3>
          <Liste elements={aSavoir} />
        </>
      )}
    </Partie>
  );
}

/**
 * Partie de l'aide, que l'adresse peut désigner.
 *
 * @param props - Propriétés de la partie.
 * @param props.ancre - Son nom dans l'adresse. Une partie de Kora qui n'est pas une page a un trait
 *   bas dans le sien : aucun module ne peut porter le même.
 * @param props.titre - Son titre.
 * @param props.adresse - Page dont elle parle, à ouvrir d'un clic.
 * @param props.children - Ce qu'elle dit.
 * @returns La partie.
 */
function Partie({
  ancre,
  titre,
  adresse,
  children,
}: {
  ancre: string;
  titre: string;
  adresse?: string;
  children: ReactNode;
}) {
  return (
    <section
      id={ancre}
      aria-labelledby={`${ancre}_titre`}
      className="flex scroll-mt-4 flex-col gap-3 text-sm wrap-anywhere"
    >
      <h2 id={`${ancre}_titre`} className="text-lg font-semibold">
        {titre}
      </h2>
      {children}
      {adresse && (
        <Link href={adresse} className="self-start underline underline-offset-4">
          Ouvrir « {titre} »
        </Link>
      )}
    </section>
  );
}

/**
 * Phrases, une par ligne.
 *
 * @param props - Propriétés de la liste.
 * @param props.elements - Les phrases.
 * @returns La liste.
 */
function Liste({ elements }: { elements: readonly string[] }) {
  return (
    <ul className="flex list-disc flex-col gap-1 pl-5">
      {elements.map((element) => (
        <li key={element}>{element}</li>
      ))}
    </ul>
  );
}

/**
 * Un nom, et ce qu'il veut dire. À placer dans un « dl ».
 *
 * @param props - Propriétés du terme.
 * @param props.nom - Le nom.
 * @param props.dit - Son explication.
 * @returns Le terme.
 */
function Terme({ nom, dit }: { nom: string; dit: string }) {
  return (
    <div>
      <dt className="font-medium">{nom}</dt>
      <dd className="text-muted-foreground">{dit}</dd>
    </div>
  );
}
