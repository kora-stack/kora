import { useEffect, useState } from "react";

import { usePersonne } from "@/components/connecte";
import type { DemandesListe } from "@/contrats/validation";
import { ErreurApi, lire } from "@/lib/api";
import { DEMANDES_CHANGEES } from "@/lib/validation";

/**
 * Dernier nombre lu, et le compte à qui il est. Gardé d'une page à l'autre : le menu ne change pas
 * sous les yeux.
 */
let connu = { compte: "", nombre: 0 };

/**
 * Compte ce qui attend la décision de la personne, et le recompte après chaque décision.
 *
 * Une panne ne se dit pas : le menu reste sans nombre, et la page « À valider » l'expliquera.
 *
 * @param actif - Faux si aucun module que la personne peut ouvrir ne suit un circuit : rien n'est
 * demandé à l'API.
 * @returns Le nombre, ou 0.
 */
export function useNombreAValider(actif: boolean): number {
  const { compte, secours } = usePersonne();
  const { id } = compte;
  const [nombre, setNombre] = useState(connu.compte === id ? connu.nombre : 0);
  useEffect(() => {
    if (!actif) return;
    const controle = new AbortController();
    /** Demande le nombre à l'API. */
    async function compter() {
      try {
        const adresse = "/api/validation/demandes?nombre=1";
        const { total } = await lire<DemandesListe>(adresse, controle.signal);
        if (controle.signal.aborted) return;
        connu = { compte: id, nombre: total };
        setNombre(total);
      } catch (refus) {
        if (!(refus instanceof ErreurApi) && !controle.signal.aborted) throw refus;
      }
    }
    const recompter = () => void compter();
    window.addEventListener(DEMANDES_CHANGEES, recompter);
    void compter();
    return () => {
      window.removeEventListener(DEMANDES_CHANGEES, recompter);
      controle.abort();
    };
    // « secours » : le nombre revient seul avec la base.
  }, [actif, secours, id]);
  return actif ? nombre : 0;
}
