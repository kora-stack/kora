import { comparer } from "@/components/roles/versions";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { useGeste } from "@/components/ui/geste";
import type { ModuleDeDroits, RoleDuClient, RolePropose } from "@/contrats/roles";

/**
 * Fenêtre qui dit ce que l'application changerait à un rôle, pour laisser la personne choisir.
 *
 * @param props - Propriétés du composant.
 * @param props.role - Le rôle, tel que la page l'a lu.
 * @param props.propose - Ce que l'application propose.
 * @param props.modules - Tous les droits de l'application, par module.
 * @param props.reprendre - Donne au rôle les droits proposés. Un refus s'affiche sous le bouton.
 * @param props.fermer - Retire la fenêtre.
 * @returns La fenêtre.
 */
export function ComparaisonDuRole({
  role,
  propose,
  modules,
  reprendre,
  fermer,
}: {
  role: RoleDuClient;
  propose: RolePropose;
  modules: ModuleDeDroits[];
  reprendre: () => Promise<void>;
  fermer: () => void;
}) {
  const { faire, erreur, occupe } = useGeste();
  const phrases = new Map(modules.flatMap(({ droits }) => droits.map((d) => [d.nom, d.phrase])));
  const changements = comparer(
    { ...propose, nom: role.nom },
    role,
    (droit) => phrases.get(droit) ?? droit,
  );
  return (
    <Fenetre titre={`Comparer le rôle ${role.nom}`} fermer={fermer}>
      <p className="text-sm">
        Avec les droits que l&apos;application propose, ce rôle changerait :
      </p>
      <ul className="list-disc pl-5 text-sm">
        {changements.map((changement) => (
          <li key={changement} className="wrap-anywhere">
            {changement}
          </li>
        ))}
      </ul>
      <p className="text-sm text-muted-foreground">
        Le reste ne change pas, et son nom non plus. Si quelqu&apos;un y perd un droit, vous le
        verrez avant d&apos;enregistrer.
      </p>
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      {/* Le curseur va au premier bouton : une touche Entrée de trop ne donne aucun droit. */}
      <Button variant="outline" onClick={fermer}>
        Ne rien changer
      </Button>
      <Button
        aria-disabled={occupe}
        onClick={() => {
          faire(reprendre);
        }}
      >
        Prendre ces droits
      </Button>
    </Fenetre>
  );
}
