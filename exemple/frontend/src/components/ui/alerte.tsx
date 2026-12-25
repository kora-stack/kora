import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/**
 * Message important, dans un cadre.
 *
 * @param props - Tout ce qu'accepte `<div>`.
 * @param props.className - Classes à ajouter, qui l'emportent sur les autres.
 * @param props.genre - « erreur » : un lecteur d'écran la lit dès qu'elle paraît.
 * « info », sans précision : elle se lit à sa place dans la page.
 * @returns Le message.
 * @example
 * ```tsx
 * {erreur && <Alerte genre="erreur">{erreur.message}</Alerte>}
 * ```
 */
export function Alerte({
  className,
  genre = "info",
  ...props
}: ComponentProps<"div"> & { genre?: "info" | "erreur" }) {
  return (
    <div
      data-slot="alerte"
      role={genre === "erreur" ? "alert" : "note"}
      className={cn(
        "rounded-md border px-3 py-2 text-sm",
        genre === "erreur" && "border-destructive text-destructive",
        className,
      )}
      {...props}
    />
  );
}
