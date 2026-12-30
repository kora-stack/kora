import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { useBrouillon } from "@/components/brouillon";
import { Connecte } from "@/components/connecte";
import { ChampLien } from "@/components/lien";
import { Formulaire } from "@/components/ui/formulaire";
import { envoyer } from "@/lib/api";
import { lireSaisie } from "@/lib/champs";
import { nommerLien } from "@/lib/liens";

import {
  choisirLien,
  cliquer,
  COMPTE,
  essai,
  json,
  plusTard,
  proposer,
  refus,
  remplir,
} from "./fausse-api";

/** Un client, tel que l'autre module le rend. */
interface Client {
  id: string;
  nom: string;
  ville: string | null;
}

const KOUASSI: Client = { id: "k1", nom: "Kouassi", ville: "Bouaké" };
const HOMONYME: Client = { id: "k2", nom: "Kouassi", ville: null };
const KONE: Client = { id: "k3", nom: "Koné", ville: null };

/**
 * Formulaire d'une facture, qui désigne son client.
 *
 * @param props - Propriétés.
 * @param props.valeur - Client de départ.
 * @param props.facultatif - Vrai si le client peut manquer.
 * @param props.sauf - Élément à ne pas proposer.
 * @returns Le formulaire.
 */
function Facture({
  valeur,
  facultatif = false,
  sauf,
}: {
  valeur?: readonly [string, string];
  facultatif?: boolean;
  sauf?: string;
}) {
  const { brouillon, effacer } = useBrouillon("facture");
  return (
    <Formulaire
      bouton="Enregistrer"
      brouillon={brouillon}
      envoyer={async (valeurs) => {
        await envoyer(
          "POST",
          "/api/factures",
          lireSaisie(valeurs, { client: facultatif ? "lien?" : "lien" }),
        );
        effacer();
      }}
    >
      <ChampLien<Client>
        nom="client"
        libelle="Client"
        adresse="/api/clients"
        droit="clients.lire"
        titre="Clients"
        nommer={(client) => client.nom}
        preciser={(client) => client.ville}
        valeur={valeur}
        sauf={sauf}
      />
    </Formulaire>
  );
}

/**
 * Affiche le formulaire à une personne.
 *
 * @param props - Celles du formulaire.
 * @param droits - Ce qu'elle a le droit de faire.
 * @returns Son champ, et de quoi quitter la page.
 */
async function ouvrir(props: Parameters<typeof Facture>[0] = {}, droits = ["clients.lire"]) {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    compte: { ...COMPTE, droits },
    secours: false,
  });
  const { unmount } = render(
    <Connecte>
      <Facture {...props} />
    </Connecte>,
  );
  const champ = await screen.findByLabelText<HTMLInputElement>("Client");
  return { champ, unmount };
}

/**
 * Donne ce qui a été enregistré.
 *
 * @returns Le corps de chaque envoi.
 */
const envois = () =>
  essai.recues.filter(([demande]) => demande === "POST /api/factures").map(([, corps]) => corps);

beforeEach(() => {
  essai.reponses["POST /api/factures"] = json({});
  essai.reponses["GET /api/clients?page=1"] = json({ total: 3, elements: [KONE, KOUASSI] });
  proposer("/api/clients", "Kou", [KOUASSI, HOMONYME]);
  proposer("/api/clients", "Kouassi", [KOUASSI, HOMONYME]);
  proposer("/api/clients", "Koné", [KONE]);
  proposer("/api/clients", "zzz", []);
});

describe("champ qui désigne un élément d'un autre module", () => {
  it("envoie l'identifiant de l'élément choisi, et se souvient de son nom", async () => {
    const { champ } = await ouvrir();
    await choisirLien("Client", "Koné");
    expect(champ.value).toBe("Koné");
    expect(screen.queryByRole("listbox")).toBeNull();
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k3" }]);
    });
    expect(nommerLien("k3")).toBe("Koné");
    expect(nommerLien("jamais vu")).toBe("(inconnu)");
  });

  it("se choisit au clavier, sans envoyer ni fermer la fenêtre", async () => {
    const { champ } = await ouvrir();
    remplir("Client", "Kou");
    const [premier, second] = await screen.findAllByRole("option");
    expect(premier?.getAttribute("aria-selected")).toBe("true");
    // Deux clients de même nom : la ville les distingue.
    expect(premier?.textContent).toBe("KouassiBouaké");
    // Une touche dont le champ s'est servi n'arrive pas au reste de la page.
    expect(fireEvent.keyDown(champ, { key: "ArrowDown" })).toBe(false);
    expect(second?.getAttribute("aria-selected")).toBe("true");
    expect(champ.getAttribute("aria-activedescendant")).toBe(second?.id);
    fireEvent.keyDown(champ, { key: "ArrowDown" });
    expect(premier?.getAttribute("aria-selected")).toBe("true");
    expect(fireEvent.keyDown(champ, { key: "Escape" })).toBe(false);
    expect(screen.queryByRole("listbox")).toBeNull();
    // Liste fermée, Échap et Entrée retrouvent leur rôle.
    expect(fireEvent.keyDown(champ, { key: "Escape" })).toBe(true);
    expect(fireEvent.keyDown(champ, { key: "Enter" })).toBe(true);
    fireEvent.keyDown(champ, { key: "ArrowDown" });
    await screen.findByRole("listbox");
    fireEvent.keyDown(champ, { key: "ArrowUp" });
    expect(fireEvent.keyDown(champ, { key: "Enter" })).toBe(false);
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k2" }]);
    });
  });

  it("refuse quelques lettres sans choix, et accepte un nom entier que rien d'autre ne porte", async () => {
    const { champ } = await ouvrir({ facultatif: true });
    remplir("Client", "Kouassi");
    await screen.findByRole("listbox");
    fireEvent.blur(champ);
    await cliquer("Enregistrer");
    expect(await screen.findByText("Choisissez dans la liste.")).toBeDefined();
    remplir("Client", "Koné");
    await screen.findByText("1 trouvé.");
    fireEvent.blur(champ);
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k3" }]);
    });
  });

  it("ne prend jamais un élément d'une recherche dépassée", async () => {
    const { champ } = await ouvrir();
    fireEvent.click(champ);
    await screen.findByText(/^3 trouvés/);
    // Tapé et validé avant la réponse : la liste montre encore « Koné » en premier.
    remplir("Client", "Kouassi");
    expect(fireEvent.keyDown(champ, { key: "Enter" })).toBe(false);
    expect(champ.value).toBe("Kouassi");
    await screen.findByText("2 trouvés.");
    fireEvent.keyDown(champ, { key: "Enter" });
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k1" }]);
    });
  });

  it("retient un nom entier quitté avant la réponse, même en minuscules", async () => {
    const { champ } = await ouvrir();
    const lente = plusTard(json({ total: 1, elements: [KONE] }));
    essai.reponses["GET /api/clients?page=1&recherche=kon%C3%A9"] = lente.reponse;
    remplir("Client", "koné");
    fireEvent.blur(champ);
    expect(champ.value).toBe("koné");
    await waitFor(() => {
      expect(essai.recues.at(-1)?.[0]).toContain("recherche=");
    });
    await lente.arriver();
    expect(champ.value).toBe("Koné");
    expect(screen.queryByRole("listbox")).toBeNull();
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k3" }]);
    });
  });

  it("ne choisit pas seul un nom que d'autres portent peut-être plus loin", async () => {
    const { champ } = await ouvrir();
    essai.reponses["GET /api/clients?page=1&recherche=Kouassi"] = json({
      total: 60,
      elements: [KOUASSI],
    });
    remplir("Client", "Kouassi");
    await screen.findByText(/^60 trouvés/);
    fireEvent.blur(champ);
    await cliquer("Enregistrer");
    expect(await screen.findByText("Choisissez dans la liste.")).toBeDefined();
    expect(envois()).toEqual([]);
  });

  it("garde le choix quand une lettre est ajoutée puis retirée", async () => {
    const { champ } = await ouvrir({ valeur: ["k9", "Yao (supprimé)"] });
    fireEvent.focus(champ);
    remplir("Client", "Yao (supprimé)x");
    remplir("Client", "Yao (supprimé)");
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k9" }]);
    });
  });

  it("ne bouge pas la page sous le bouton que l'on presse", async () => {
    const { champ } = await ouvrir();
    fireEvent.click(champ);
    await screen.findByRole("listbox");
    const bouton = screen.getByRole("button", { name: "Enregistrer" });
    fireEvent.mouseDown(bouton);
    fireEvent.blur(champ);
    expect(screen.getByRole("listbox")).toBeDefined();
    fireEvent.mouseUp(bouton);
    fireEvent.click(bouton);
    await waitFor(() => {
      expect(screen.queryByRole("listbox")).toBeNull();
    });
  });

  it("ne bouge pas la page, même si l'on presse à l'instant où la liste paraît", async () => {
    const { champ } = await ouvrir();
    const presse = new Promise<void>((suite) => {
      new MutationObserver((_, guetteur) => {
        if (!screen.queryByRole("listbox")) return;
        guetteur.disconnect();
        fireEvent.mouseDown(screen.getByRole("button", { name: "Enregistrer" }));
        fireEvent.blur(champ);
        suite();
      }).observe(document.body, { childList: true, subtree: true });
    });
    fireEvent.click(champ);
    await presse;
    expect(screen.getByRole("listbox")).toBeDefined();
  });

  it("garde le curseur dans le champ quand on touche au bord de la liste", async () => {
    const { champ } = await ouvrir();
    fireEvent.click(champ);
    const liste = await screen.findByRole("listbox");
    expect(fireEvent.mouseDown(liste)).toBe(false);
    // Une zone qui défile prend le curseur au passage de Tab, sauf si on l'interdit.
    expect(liste.tabIndex).toBe(-1);
    expect(liste.hasAttribute("tabindex")).toBe(true);
  });

  it("change ou vide un choix déjà fait", async () => {
    const { champ } = await ouvrir({ valeur: ["k1", "Kouassi"], facultatif: true });
    expect(champ.value).toBe("Kouassi");
    // Tout est proposé, et pas seulement ce qui ressemble au choix en place.
    fireEvent.click(champ);
    expect(await screen.findByText(/^3 trouvés\. Tapez d'autres lettres/)).toBeDefined();
    fireEvent.blur(champ);
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k1" }]);
    });
    remplir("Client", "");
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k1" }, { client: null }]);
    });
  });

  it("retrouve le choix après une fermeture", async () => {
    const { unmount } = await ouvrir();
    await choisirLien("Client", "Koné");
    unmount();
    const { champ } = await ouvrir();
    expect(champ.value).toBe("Koné");
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k3" }]);
    });
  });

  it("ne propose pas l'élément à écarter, et ne le compte pas", async () => {
    const { champ } = await ouvrir({ sauf: "k1", facultatif: true });
    remplir("Client", "Kouassi");
    const restants = await screen.findAllByRole("option");
    expect(restants).toHaveLength(1);
    expect(screen.getByText("1 trouvé.")).toBeDefined();
    // Il est le seul de ce nom à pouvoir être désigné : le quitter le choisit.
    fireEvent.blur(champ);
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k2" }]);
    });
  });

  it("dit une recherche vide, une panne, et un champ oublié", async () => {
    await ouvrir();
    await cliquer("Enregistrer");
    expect(await screen.findByText("Ce champ est obligatoire.")).toBeDefined();
    remplir("Client", "zzz");
    expect(await screen.findByText("Rien ne correspond.")).toBeDefined();
    essai.reponses["GET /api/clients?page=1&recherche=panne"] = refus(500, "Panne.");
    remplir("Client", "panne");
    expect(await screen.findByText("Panne.")).toBeDefined();
  });

  it("se lit sans se changer, pour qui ne voit pas l'autre module", async () => {
    const { champ } = await ouvrir({ valeur: ["k1", "Kouassi"] }, []);
    expect(champ.readOnly).toBe(true);
    expect(screen.getByText("Vous n'avez pas le droit de voir « Clients ».")).toBeDefined();
    fireEvent.click(champ);
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envois()).toEqual([{ client: "k1" }]);
    });
    expect(essai.recues.filter(([demande]) => demande.includes("/api/clients"))).toEqual([]);
  });
});
