// Pages des modules, par ordre alphabétique. Écrit par « kora gen » d'après les dossiers
// de src/modules/ : ne le modifiez pas.
import type { TableDuJournal } from "@/lib/journal";
import type { EntreeDeMenu } from "@/lib/menu";
import type { TuileDuModule } from "@/lib/tuile";

/** Ce que les modules ajoutent à la barre de menu. */
export const MODULES: EntreeDeMenu[] = [];

/** Ce que les modules disent de leurs champs à la page « Journal ». */
export const JOURNAUX: TableDuJournal[] = [];

/** Ce que les modules montrent d'eux sur la page d'accueil. */
export const TUILES: TuileDuModule<never>[] = [];
