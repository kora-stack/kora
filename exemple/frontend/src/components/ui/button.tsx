import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/**
 * Classes communes à tous les boutons, puis celles de chaque aspect et de chaque
 * taille. Un nouvel aspect s'ajoute dans « variant ». À part, elles donnent l'allure d'un bouton à
 * ce qui n'en est pas un, comme le texte qui ouvre le choix d'un fichier.
 */
export const buttonVariants = cva(
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-md text-sm font-medium whitespace-nowrap transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50 aria-disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-primary/90",
        outline: "border bg-background hover:bg-accent hover:text-accent-foreground",
      },
      size: {
        default: "h-9 px-4 py-2",
        sm: "h-8 px-3",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

/**
 * Bouton.
 *
 * @param props - Tout ce qu'accepte `<button>`, et les deux réglages ci-dessous.
 * @param props.className - Classes à ajouter, qui l'emportent sur celles du bouton.
 * @param props.variant - Aspect : « default » pour l'action principale d'une page,
 * « outline » pour les autres.
 * @param props.size - Taille : « default » ou « sm ».
 * @param props.type - « button » par défaut. Donner « submit » pour envoyer un
 * formulaire : sans cette précaution, tout bouton l'enverrait.
 * @returns Le bouton.
 * @example
 * ```tsx
 * <Button variant="outline" size="sm" onClick={actualiser}>
 *   Actualiser
 * </Button>
 * ```
 */
export function Button({
  className,
  variant,
  size,
  type = "button",
  ...props
}: ComponentProps<"button"> & VariantProps<typeof buttonVariants>) {
  return (
    <button
      data-slot="button"
      type={type}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  );
}
