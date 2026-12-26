// Ce composant remplace la photo qui ne vient pas : il s'exécute dans le navigateur.
"use client";

import { useState } from "react";

import { cn } from "@/lib/utils";

/**
 * Photo, demandée seulement quand elle approche de l'écran.
 *
 * Une page de 50 photos ne fait donc télécharger que celles que la personne regarde. La place
 * est réservée : le texte ne saute pas quand la photo arrive. Si elle ne vient pas, son texte
 * la remplace.
 *
 * Elle est montrée entière : si sa forme n'est pas celle du cadre, un fond gris remplit le reste.
 * `className="object-cover"` remplit le cadre, mais coupe les bords : pour un visage, pas pour un
 * reçu.
 *
 * @param props - Propriétés de la photo.
 * @param props.src - Son adresse, le plus souvent celle d'une route de l'API.
 * @param props.texte - Ce qu'elle montre, pour qui ne la voit pas. « » pour un simple décor.
 * @param props.largeur - Sa largeur, en pixels. Elle rétrécit seule sur un petit écran.
 * @param props.hauteur - Sa hauteur, en pixels.
 * @param props.className - Classes à ajouter. La taille, elle, vient de `largeur` et `hauteur`.
 * @returns La photo.
 * @example
 * ```tsx
 * <Photo src={`/api/quais/${quai.id}/photo`} texte={`Quai ${quai.nom}`} largeur={320} hauteur={240} />
 * ```
 */
export function Photo({
  src,
  texte,
  largeur,
  hauteur,
  className,
}: {
  src: string;
  texte: string;
  largeur: number;
  hauteur: number;
  className?: string;
}) {
  // L'adresse en panne, et non « en panne » : une autre adresse mérite son essai.
  const [enPanne, setEnPanne] = useState<string>();
  const place = {
    style: { width: largeur, aspectRatio: `${String(largeur)} / ${String(hauteur)}` },
    className: cn("block h-auto max-w-full rounded-md bg-accent object-contain", className),
  };

  if (enPanne === src) {
    return (
      <span
        {...place}
        // Dans une petite photo, le texte est coupé : la souris le montre entier.
        title={texte}
        className={cn(place.className, "overflow-hidden p-1 text-xs text-muted-foreground")}
      >
        {texte}
      </span>
    );
  }
  return (
    // Les photos viennent de l'API : Next.js, livré en fichiers statiques, ne les réduirait pas.
    // eslint-disable-next-line @next/next/no-img-element
    <img
      {...place}
      // La page est affichée avant que React ne l'anime : une photo peut échouer entre les deux,
      // et « onError » ne le saurait pas.
      ref={(image) => {
        if (image?.complete && image.naturalWidth === 0) setEnPanne(src);
      }}
      src={src}
      alt={texte}
      width={largeur}
      height={hauteur}
      loading="lazy"
      decoding="async"
      onError={() => {
        setEnPanne(src);
      }}
    />
  );
}
