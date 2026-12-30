import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useBrouillon } from "@/components/brouillon";
import { Connecte } from "@/components/connecte";
import { ChampLignes } from "@/components/lignes";
import { Champ, Coche, Formulaire } from "@/components/ui/formulaire";
import { envoyer } from "@/lib/api";
import { lignes, lireSaisie } from "@/lib/champs";
import { resumerLignes } from "@/lib/lignes";

import { cliquer, COMPTE, essai, json, refus } from "./fausse-api";

/** Un billet enregistré. */
interface Billet {
  id: string;
  place: string;
  prix: string;
  paye: boolean;
}

const A12: Billet = { id: "0198-a12", place: "A12", prix: "1500.00", paye: true };
const A13: Billet = { id: "0198-a13", place: "A13", prix: "2000.00", paye: false };

/**
 * Formulaire d'une réservation, avec ses billets.
 *
 * @param props - Propriétés.
 * @param props.billets - Ceux qui sont enregistrés.
 * @returns Le formulaire.
 */
function Reservation({ billets }: { billets: Billet[] }) {
  const { brouillon } = useBrouillon("reservation");
  return (
    <Formulaire
      bouton="Enregistrer"
      brouillon={brouillon}
      envoyer={async (valeurs) => {
        const saisie = lireSaisie(valeurs, {
          prix: "argent",
          billets: lignes({ place: "texte", prix: "argent", paye: "oui-non" }),
        });
        await envoyer("POST", "/api/reservations", saisie);
      }}
    >
      <Champ nom="prix" libelle="Total" defaultValue="3500" />
      <ChampLignes<Billet> nom="billets" libelle="Billets" une="un billet" valeur={billets}>
        {(place, billet) => (
          <>
            <Champ nom={`${place}.place`} libelle="Place" defaultValue={billet?.place} />
            <Champ nom={`${place}.prix`} libelle="Prix" defaultValue={billet?.prix} />
            <Coche nom={`${place}.paye`} libelle="Payé" cochee={billet?.paye} />
          </>
        )}
      </ChampLignes>
    </Formulaire>
  );
}

/**
 * Affiche le formulaire à une personne connectée.
 *
 * @param billets - Les billets enregistrés.
 * @returns De quoi le fermer.
 */
async function afficher(...billets: Billet[]) {
  essai.reponses["GET /api/session"] = json({ manque: "rien", compte: COMPTE, secours: false });
  const { unmount } = render(
    <Connecte>
      <Reservation billets={billets} />
    </Connecte>,
  );
  await screen.findByRole("button", { name: "Enregistrer" });
  return unmount;
}

/**
 * Donne les champs d'un même libellé, une ligne après l'autre.
 *
 * @param libelle - Le libellé.
 * @returns Les champs.
 */
const champs = (libelle: string) => screen.queryAllByLabelText<HTMLInputElement>(libelle);

/**
 * Remplit un champ de la dernière ligne.
 *
 * @param libelle - Son libellé.
 * @param value - Ce que la personne tape.
 */
function ecrire(libelle: string, value: string) {
  for (const champ of champs(libelle).slice(-1)) fireEvent.change(champ, { target: { value } });
}

/**
 * Donne ce que l'API a reçu en dernier.
 *
 * @returns La saisie.
 */
const recue = () => essai.recues.findLast(([demande]) => demande.startsWith("POST"))?.[1];

describe("Les lignes d'un élément", () => {
  it("s'ajoutent, se changent et se retirent, puis partent ensemble", async () => {
    essai.reponses["POST /api/reservations"] = json({});
    await afficher(A12, A13);
    expect(champs("Place").map(({ value }) => value)).toEqual(["A12", "A13"]);
    await cliquer("Retirer billet 1");
    expect(screen.getByRole("status").textContent).toBe("Billet 1 : retiré de la liste.");
    // Le bouton cliqué a disparu : le curseur reste dans le formulaire.
    expect(document.activeElement?.textContent).toBe("Ajouter un billet");
    await cliquer("Ajouter un billet");
    const [garde, neuve] = champs("Place");
    expect(garde?.value).toBe("A13");
    expect(document.activeElement).toBe(neuve);
    ecrire("Place", "B1");
    ecrire("Prix", "2 500,50");
    for (const champ of champs("Payé").slice(1)) fireEvent.click(champ);
    await cliquer("Enregistrer");
    await screen.findByRole("button", { name: "Enregistrer" });
    expect(recue()).toEqual({
      prix: "3500",
      billets: [
        { id: A13.id, place: "A13", prix: "2000.00", paye: false },
        { id: null, place: "B1", prix: "2500.50", paye: true },
      ],
    });
  });

  it("montrent un refus sous le bon champ, et l'oublient si la ligne part", async () => {
    essai.reponses["POST /api/reservations"] = refus(422, "Un champ ne convient pas.", {
      erreurs: [{ champ: "body.billets.0.prix", message: "Trop cher." }],
    });
    await afficher(A12, A13);
    await cliquer("Enregistrer");
    expect(await screen.findByText("Trop cher.")).toBeDefined();
    // « prix » est aussi un champ de la réservation : lui convient.
    expect(screen.getByLabelText("Total").getAttribute("aria-invalid")).toBe("false");
    expect(champs("Prix").map((champ) => champ.getAttribute("aria-invalid"))).toEqual([
      "true",
      "false",
    ]);
    await cliquer("Retirer billet 1");
    expect(screen.queryByText("Trop cher.")).toBeNull();
  });

  it("disent toutes leurs erreurs avant l'envoi, avec leur place", async () => {
    await afficher(A12);
    await cliquer("Ajouter un billet");
    await cliquer("Enregistrer");
    expect(await screen.findAllByText("Ce champ est obligatoire.")).toHaveLength(2);
    expect(recue()).toBeUndefined();
  });

  it("reviennent avec un brouillon, puis « Repartir de zéro » rend celles d'avant", async () => {
    const fermer = await afficher(A12, A13);
    await cliquer("Retirer billet 1");
    await cliquer("Ajouter un billet");
    ecrire("Place", "B1");
    fermer();
    await afficher(A12, A13);
    expect(screen.getByText("Votre saisie a été retrouvée.")).toBeDefined();
    expect(champs("Place").map(({ value }) => value)).toEqual(["A13", "B1"]);
    await cliquer("Repartir de zéro");
    await expect.poll(() => champs("Place").map(({ value }) => value)).toEqual(["A12", "A13"]);
    expect(champs("Payé").map(({ checked }) => checked)).toEqual([true, false]);
  });

  it("reviennent aussi quand on clique à l'instant où le bouton paraît", async () => {
    const fermer = await afficher(A12, A13);
    await cliquer("Retirer billet 1");
    fermer();
    // Sur un poste chargé, la page finit de se préparer un peu après s'être montrée.
    const guetteur = new MutationObserver(() => {
      const bouton = screen.queryByRole("button", { name: "Repartir de zéro" });
      if (!bouton) return;
      guetteur.disconnect();
      bouton.click();
    });
    guetteur.observe(document.body, { childList: true, subtree: true });
    await afficher(A12, A13);
    await expect.poll(() => champs("Place").map(({ value }) => value)).toEqual(["A12", "A13"]);
  });

  it("s'arrêtent à cent", async () => {
    await afficher(...Array.from({ length: 99 }, (_, n) => ({ ...A12, id: `0198-${String(n)}` })));
    await cliquer("Ajouter un billet");
    expect(screen.getByText("100 au plus.")).toBeDefined();
    await cliquer("Ajouter un billet");
    expect(champs("Place")).toHaveLength(100);
  });

  it("ne se lisent pas sans leur champ : une liste vide les effacerait", () => {
    expect(() => lireSaisie({}, { billets: lignes({ place: "texte" }) })).toThrow("ChampLignes");
  });

  it("se montrent sans cadre quand elles n'ont qu'un champ, et se nomment toujours", async () => {
    essai.reponses["GET /api/session"] = json({ manque: "rien", compte: COMPTE, secours: false });
    render(
      <Connecte>
        <Formulaire bouton="Enregistrer" envoyer={() => Promise.resolve()}>
          <ChampLignes<Billet> compact nom="billets" libelle="Billets" une="un billet">
            {(place) => <Champ nom={`${place}.place`} libelle="Place" />}
          </ChampLignes>
        </Formulaire>
      </Connecte>,
    );
    await cliquer("Ajouter un billet");
    await cliquer("Ajouter un billet");
    const second = screen.getByRole("group", { name: "Billet 2" });
    expect(second.className).not.toContain("border");
    expect(within(second).getByLabelText("Place")).toBe(document.activeElement);
    await cliquer("Retirer billet 1");
    expect(screen.queryByRole("group", { name: "Billet 2" })).toBeNull();
  });

  it("se résument dans une liste", () => {
    expect(resumerLignes([])).toBeNull();
    expect(resumerLignes(["A12", "A13"])).toBe("A12, A13");
    expect(resumerLignes(["1", "2", "3", "4", "5", "6", "7"])).toBe("1, 2, 3, 4, 5 et 2 de plus");
  });
});
