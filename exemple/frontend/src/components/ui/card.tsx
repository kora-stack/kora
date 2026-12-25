import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/**
 * Carte : un cadre qui réunit un titre, un contenu et des actions.
 *
 * @param props - Tout ce qu'accepte `<div>`.
 * @param props.className - Classes à ajouter, qui l'emportent sur les autres.
 * @returns Le cadre.
 * @example
 * ```tsx
 * <Card>
 *   <CardHeader>
 *     <CardTitle>Facture</CardTitle>
 *   </CardHeader>
 *   <CardContent>120,00 €</CardContent>
 *   <CardFooter>
 *     <Button>Régler</Button>
 *   </CardFooter>
 * </Card>
 * ```
 */
export function Card({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="card"
      className={cn(
        "flex flex-col gap-4 rounded-xl border bg-card py-5 text-card-foreground",
        className,
      )}
      {...props}
    />
  );
}

/**
 * Haut d'une carte : le titre à gauche, un complément à droite.
 *
 * @param props - Tout ce qu'accepte `<div>`.
 * @param props.className - Classes à ajouter, qui l'emportent sur les autres.
 * @returns Le haut de la carte.
 */
export function CardHeader({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="card-header"
      className={cn("flex items-center justify-between gap-4 px-5", className)}
      {...props}
    />
  );
}

/**
 * Titre d'une carte, à placer dans CardHeader.
 *
 * @param props - Tout ce qu'accepte `<h2>`.
 * @param props.className - Classes à ajouter, qui l'emportent sur les autres.
 * @returns Le titre.
 */
export function CardTitle({ className, ...props }: ComponentProps<"h2">) {
  return (
    <h2 data-slot="card-title" className={cn("leading-none font-semibold", className)} {...props} />
  );
}

/**
 * Contenu d'une carte.
 *
 * @param props - Tout ce qu'accepte `<div>`.
 * @param props.className - Classes à ajouter, qui l'emportent sur les autres.
 * @returns Le contenu.
 */
export function CardContent({ className, ...props }: ComponentProps<"div">) {
  return <div data-slot="card-content" className={cn("px-5 text-sm", className)} {...props} />;
}

/**
 * Bas d'une carte : les actions, à droite.
 *
 * @param props - Tout ce qu'accepte `<div>`.
 * @param props.className - Classes à ajouter, qui l'emportent sur les autres.
 * @returns Le bas de la carte.
 */
export function CardFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div data-slot="card-footer" className={cn("flex justify-end px-5", className)} {...props} />
  );
}
