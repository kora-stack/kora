import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { EtapesRacontees } from "@/components/validation/resume";
import type { CircuitDuModule, CircuitPropose } from "@/contrats/validation";

/**
 * Dit que l'application propose d'autres étapes que celles du client, sans rien changer.
 *
 * @param props - Propriétés du composant.
 * @param props.titre - Le nom du circuit, pour un lecteur d'écran.
 * @param props.propose - Ce que l'application propose.
 * @param props.comparer - Montre les deux.
 * @returns La phrase, avec de quoi comparer si les étapes conviennent ici.
 */
export function EtapesProposees({
  titre,
  propose,
  comparer,
}: {
  titre: string;
  propose: CircuitPropose;
  comparer: () => void;
}) {
  if (propose.absents.length > 0) {
    const plusieurs = propose.absents.length > 1;
    return (
      <p className="text-muted-foreground">
        L&apos;application propose d&apos;autres étapes, avec {plusieurs ? "les rôles" : "le rôle"}{" "}
        {propose.absents.map((nom) => `« ${nom} »`).join(", ")}, que vous n&apos;avez pas.
      </p>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span className={propose.nouveau ? "font-medium" : "text-muted-foreground"}>
        {propose.nouveau
          ? "Une nouvelle version de l'application propose d'autres étapes."
          : "L'application propose d'autres étapes que les vôtres."}
      </span>
      <Button variant="outline" size="sm" aria-label={`Comparer ${titre}`} onClick={comparer}>
        Comparer
      </Button>
    </div>
  );
}

/**
 * Fenêtre qui met côte à côte les étapes du client et celles que l'application propose.
 *
 * Rien n'est remplacé d'un clic : les étapes proposées s'ouvrent dans le réglage, à relire et à enregistrer.
 *
 * @param props - Propriétés du composant.
 * @param props.circuit - Le circuit, tel que la page l'a lu.
 * @param props.propose - Ce que l'application propose.
 * @param props.reprendre - Ouvre le réglage avec les étapes proposées.
 * @param props.fermer - Retire la fenêtre.
 * @returns La fenêtre.
 */
export function ComparaisonDuCircuit({
  circuit,
  propose,
  reprendre,
  fermer,
}: {
  circuit: CircuitDuModule;
  propose: CircuitPropose;
  reprendre: () => void;
  fermer: () => void;
}) {
  const nommees = new Set(
    circuit.tranches.flatMap(({ etapes }) => etapes.flatMap(({ comptes }) => comptes)),
  );
  // L'application ne connaît pas les personnes d'un client : elle n'en propose jamais.
  const retirees = circuit.noms.filter(({ id }) => nommees.has(id)).map(({ nom }) => nom);
  return (
    <Fenetre large titre={`Comparer : ${circuit.titre}`} fermer={fermer}>
      <div className="grid gap-4 text-sm wrap-anywhere sm:grid-cols-2">
        <section aria-label="Chez vous aujourd'hui" className="flex flex-col gap-2">
          <h3 className="font-semibold">Chez vous aujourd&apos;hui</h3>
          {circuit.tranches.length > 0 ? (
            <EtapesRacontees circuit={circuit} tranches={circuit.tranches} noms={circuit.noms} />
          ) : (
            <p>Pas encore réglé.</p>
          )}
        </section>
        <section aria-label="Proposé par l'application" className="flex flex-col gap-2">
          <h3 className="font-semibold">Proposé par l&apos;application</h3>
          <EtapesRacontees circuit={circuit} tranches={propose.tranches} noms={propose.noms} />
        </section>
      </div>
      {retirees.length > 0 && (
        <p className="text-sm">
          Vous avez choisi des personnes vous-même : {retirees.join(", ")}. Les étapes proposées ne
          les ont pas.
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        Rien ne change tant que vous n&apos;enregistrez pas. Ce qui est déjà envoyé finit avec les
        étapes d&apos;aujourd&apos;hui.
      </p>
      <Button variant="outline" onClick={fermer}>
        Ne rien changer
      </Button>
      <Button onClick={reprendre}>Relire et reprendre ces étapes</Button>
    </Fenetre>
  );
}
