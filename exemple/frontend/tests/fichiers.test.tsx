import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useBrouillon } from "@/components/brouillon";
import { Connecte } from "@/components/connecte";
import { ChampFichiers, montrerFichiers } from "@/components/fichiers";
import { Ligne } from "@/components/liste";
import { Formulaire } from "@/components/ui/formulaire";
import type { FichierJoint, ReglesDeFichier } from "@/contrats/commun";
import { envoyer } from "@/lib/api";
import { lireSaisie } from "@/lib/champs";
import { montrerTaille, PAS_PARTI } from "@/lib/fichiers";
import { nommerFichiers } from "@/lib/liens";

import { choisirFichiers, cliquer, essai, json, plusTard, refus } from "./fausse-api";

const ADRESSE = "/api/factures/fichiers/scan";
const REGLES: ReglesDeFichier = {
  taille: 2_097_152,
  nombre: 3,
  genres: [
    { nom: "PDF", mime: "application/pdf", extensions: [".pdf"] },
    { nom: "image JPEG", mime: "image/jpeg", extensions: [".jpg", ".jpeg"] },
  ],
};

/**
 * Fabrique un fichier choisi par la personne.
 *
 * @param nom - Son nom.
 * @param octets - Sa taille.
 * @param type - Son type.
 * @returns Le fichier.
 */
const fichier = (nom: string, octets = 2048, type = "application/pdf") =>
  new File([new Uint8Array(octets)], nom, { type });

/**
 * Fabrique un fichier tel que l'API le rend.
 *
 * @param id - Son identifiant.
 * @param nom - Son nom.
 * @returns Le fichier.
 */
const joint = (id: string, nom: string): FichierJoint => ({
  id,
  nom,
  genre: "application/pdf",
  taille: 2048,
  montrable: true,
});

/**
 * Formulaire d'une facture, avec ses pages scannées.
 *
 * @param props - Propriétés.
 * @param props.valeur - Pages déjà jointes.
 * @returns Le formulaire.
 */
function Facture({ valeur }: { valeur?: FichierJoint[] }) {
  const { brouillon, effacer } = useBrouillon("facture");
  return (
    <Formulaire
      bouton="Enregistrer"
      brouillon={brouillon}
      envoyer={async (valeurs) => {
        await envoyer("POST", "/api/factures", lireSaisie(valeurs, { scan: "fichiers" }));
        effacer();
      }}
    >
      <ChampFichiers
        nom="scan"
        libelle="Scan"
        aide="Les deux côtés de la facture."
        adresse={ADRESSE}
        valeur={valeur}
      />
    </Formulaire>
  );
}

/**
 * Affiche le formulaire, une fois la personne reconnue.
 *
 * @param valeur - Pages déjà jointes.
 * @returns Ce que rend `render`.
 */
async function ouvrir(valeur?: FichierJoint[]) {
  essai.reponses[`GET ${ADRESSE}`] ??= json(REGLES);
  const page = render(
    <Connecte>
      <Facture {...(valeur && { valeur })} />
    </Connecte>,
  );
  await screen.findByText("Scan");
  return page;
}

/**
 * Donne ce que le formulaire a envoyé en dernier.
 *
 * @returns La saisie.
 */
const enregistree = () =>
  essai.recues.findLast(([demande]) => demande === "POST /api/factures")?.[1];

describe("un champ de fichiers", () => {
  it("envoie chaque fichier dès qu'il est choisi, et enregistre leur ordre", async () => {
    await ouvrir();
    essai.reponses[`POST ${ADRESSE}`] = [
      json(joint("f1", "page 1.pdf")),
      json(joint("f2", "page 2.pdf")),
    ];
    essai.reponses["POST /api/factures"] = json({});
    await choisirFichiers("Scan", fichier("page 1.pdf"), fichier("page 2.pdf"));
    await screen.findByText("« page 2.pdf » est envoyé.");
    expect(screen.queryByRole("progressbar")).toBeNull();
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(enregistree()).toEqual({ scan: ["f1", "f2"] });
    });
  });

  it("dit son aide, puis ce qu'il accepte, à qui voit la page comme à qui l'écoute", async () => {
    essai.reponses[`GET ${ADRESSE}`] = json({
      taille: 5_242_880,
      nombre: 1,
      genres: [
        ...REGLES.genres,
        { nom: "image PNG", mime: "image/png", extensions: [".png"] },
        { nom: "image WebP", mime: "image/webp", extensions: [".webp"] },
      ],
    });
    await ouvrir();
    await screen.findByText("PDF ou photo, 5 Mo au plus.");
    const lus = screen.getByLabelText(/^Scan/).getAttribute("aria-describedby") ?? "";
    expect(lus.split(" ").map((id) => document.getElementById(id)?.textContent)).toEqual([
      "Les deux côtés de la facture.",
      `PDF ou photo, ${montrerTaille(5_242_880)} au plus.`,
    ]);
  });

  it("commence par une majuscule, même pour des photos seules", async () => {
    essai.reponses[`GET ${ADRESSE}`] = json({
      ...REGLES,
      genres: [{ nom: "image JPEG", mime: "image/jpeg", extensions: [".jpg"] }],
    });
    await ouvrir();
    await screen.findByText(/^Image JPEG, 2 Mo au plus par fichier, 3 fichiers au plus\.$/);
  });

  it("dit ce qu'il accepte, et ne propose jamais le HEIC à l'iPhone", async () => {
    await ouvrir();
    await screen.findByText("PDF ou image JPEG, 2 Mo au plus par fichier, 3 fichiers au plus.");
    const champ = screen.getByLabelText(/^Scan/);
    expect(champ.getAttribute("accept")).toBe("application/pdf,.pdf,image/jpeg,.jpg,.jpeg");
    expect(screen.getByLabelText("Prendre une photo").getAttribute("capture")).toBe("environment");
  });

  it("refuse d'enregistrer pendant un envoi", async () => {
    await ouvrir();
    const { reponse, arriver } = plusTard(json(joint("f1", "a.pdf")));
    essai.reponses[`POST ${ADRESSE}`] = reponse;
    essai.reponses["POST /api/factures"] = json({});
    await choisirFichiers("Scan", fichier("a.pdf"));
    const barre = await screen.findByRole<HTMLProgressElement>("progressbar", {
      name: "Envoi de a.pdf",
    });
    await waitFor(() => {
      expect(barre.value).toBe(0.5);
    });
    await cliquer("Enregistrer");
    await screen.findByText("Attendez la fin de l'envoi des fichiers.");
    expect(enregistree()).toBeUndefined();
    await arriver();
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(enregistree()).toEqual({ scan: ["f1"] });
    });
  });

  it.each([
    [fichier("a.pdf", 2_200_000), "Ce fichier fait 2,1 Mo : la limite est de 2 Mo."],
    [fichier("a.pdf", 2_097_153), "Ce fichier est trop grand : la limite est de 2 Mo."],
    [fichier("a.pdf", 0), "Ce fichier est vide."],
    [
      fichier("a.exe", 10, ""),
      "Ce genre de fichier n'est pas accepté ici. Envoyez l'un de ceux-ci : PDF, image JPEG.",
    ],
  ])("refuse sans l'envoyer ce qui ne conviendra pas (%#)", async (choisi, raison) => {
    await ouvrir();
    await choisirFichiers("Scan", choisi);
    await screen.findByText(raison);
    // Réessayer donnerait la même chose.
    expect(screen.queryByRole("button", { name: /^Réessayer/ })).toBeNull();
    await cliquer("Enregistrer");
    await screen.findByText(PAS_PARTI);
    expect(essai.recues.some(([demande]) => demande.startsWith("POST"))).toBe(false);
  });

  it("n'en prend pas plus que le champ n'en admet", async () => {
    await ouvrir([joint("f0", "déjà.pdf")]);
    essai.reponses[`POST ${ADRESSE}`] = [json(joint("f1", "a.pdf")), json(joint("f2", "b.pdf"))];
    await choisirFichiers("Scan", ...["a", "b", "c", "d"].map((nom) => fichier(`${nom}.pdf`)));
    await waitFor(() => {
      expect(essai.recues.filter(([demande]) => demande === `POST ${ADRESSE}`)).toHaveLength(2);
    });
    screen.getByText("3 fichiers au plus.");
    const champ = screen.getByLabelText<HTMLInputElement>(/^Scan/);
    expect(champ.ariaDisabled).toBe("true");
    // Le navigateur n'ouvre pas son choix de fichiers.
    expect(fireEvent.click(champ)).toBe(false);
    // Les envois sont finis, et l'on sait toujours que deux fichiers manquent.
    await screen.findByText("« b.pdf » est envoyé.");
    screen.getByText("3 fichiers au plus : 2 fichiers de trop, pas ajoutés.");
    await cliquer("Retirer a.pdf");
    expect(screen.queryByText(/de trop/)).toBeNull();
    // Le champ est de nouveau libre, et le curseur ne s'est pas perdu avec le bouton.
    expect(document.activeElement).toBe(champ);
    expect(fireEvent.click(champ)).toBe(true);
  });

  it("dit à voix haute pourquoi un fichier n'est pas parti, et ramène au champ, même plein", async () => {
    await ouvrir([joint("f0", "1.pdf"), joint("f1", "2.pdf")]);
    await choisirFichiers("Scan", fichier("a.pdf", 0));
    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toBe(
        "« a.pdf » n'est pas parti : Ce fichier est vide.",
      );
    });
    await cliquer("Enregistrer");
    await screen.findByText(PAS_PARTI);
    // Le formulaire place le curseur après avoir affiché le refus.
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByLabelText(/^Scan/));
    });
  });

  it("continue avec les fichiers suivants après une panne imprévue", async () => {
    const dites = vi.spyOn(console, "error").mockReturnValue();
    await ouvrir();
    // Une réponse coupée, puis une faute de la page.
    const coupee = new Response("{coup", {
      status: 502,
      headers: { "content-type": "application/problem+json" },
    });
    essai.reponses[`POST ${ADRESSE}`] = [
      () => coupee,
      json(null),
      json(joint("f1", "c.pdf")),
      json(joint("f2", "b.pdf")),
    ];
    await choisirFichiers("Scan", fichier("a.pdf"), fichier("b.pdf"), fichier("c.pdf"));
    await screen.findByText("« c.pdf » est envoyé.");
    screen.getByText("Le serveur a répondu avec le code 502.");
    screen.getByText("L'envoi n'a pas pu se faire.");
    expect(dites).toHaveBeenCalledOnce();
    await cliquer("Réessayer b.pdf");
    await screen.findByText("« b.pdf » est envoyé.");
  });

  it("reprend un envoi coupé", async () => {
    await ouvrir();
    essai.reponses[`POST ${ADRESSE}`] = [
      () => Promise.reject(new Error("réseau")),
      refus(415, "Ce fichier contient un virus."),
    ];
    await choisirFichiers("Scan", fichier("a.pdf"));
    await screen.findByText("L'envoi a été coupé.");
    await cliquer("Réessayer a.pdf");
    await screen.findByText("Ce fichier contient un virus.");
    expect(screen.queryByRole("button", { name: "Réessayer a.pdf" })).toBeNull();
    await cliquer("Retirer a.pdf");
    expect(screen.queryByRole("list")).toBeNull();
    // Le curseur ne se perd pas avec le bouton.
    expect(document.activeElement).toBe(screen.getByLabelText(/^Scan/));
  });

  it("arrête l'envoi d'un fichier retiré, et passe au suivant", async () => {
    await ouvrir();
    const { reponse } = plusTard(json(joint("f1", "a.pdf")));
    essai.reponses[`POST ${ADRESSE}`] = [reponse, json(joint("f2", "b.pdf"))];
    essai.reponses["POST /api/factures"] = json({});
    await choisirFichiers("Scan", fichier("a.pdf"), fichier("b.pdf"));
    await screen.findByRole("progressbar", { name: "Envoi de a.pdf" });
    await cliquer("Retirer a.pdf");
    await screen.findByText("« b.pdf » est envoyé.");
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(enregistree()).toEqual({ scan: ["f2"] });
    });
  });

  it("garde les fichiers d'une saisie inachevée, et les oublie si on repart de zéro", async () => {
    const page = await ouvrir([joint("f0", "avant.pdf")]);
    essai.reponses[`POST ${ADRESSE}`] = json(joint("f1", "a.pdf"));
    await choisirFichiers("Scan", fichier("a.pdf"));
    await screen.findByText("« a.pdf » est envoyé.");
    page.unmount();
    await ouvrir([joint("f0", "avant.pdf")]);
    await screen.findByText("Votre saisie a été retrouvée.");
    await screen.findByRole("button", { name: "Retirer a.pdf" });
    await cliquer("Repartir de zéro");
    // Premier champ du formulaire, il reçoit le curseur du bouton disparu.
    expect(document.activeElement).toBe(screen.getByLabelText(/^Scan/));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Retirer a.pdf" })).toBeNull();
    });
    screen.getByRole("button", { name: "Retirer avant.pdf" });
  });

  it("dit, dans une saisie retrouvée, quel fichier n'était pas parti", async () => {
    const page = await ouvrir();
    essai.reponses[`POST ${ADRESSE}`] = [
      json(joint("f1", "a.pdf")),
      plusTard(json(joint("f2", "b.pdf"))).reponse,
    ];
    await choisirFichiers("Scan", fichier("a.pdf"), fichier("b.pdf"));
    await screen.findByText("« a.pdf » est envoyé.");
    page.unmount();
    await ouvrir();
    await screen.findByText("Pas envoyé : retirez-le, puis choisissez-le de nouveau.");
    await cliquer("Enregistrer");
    await screen.findByText(PAS_PARTI);
    await cliquer("Retirer b.pdf");
    essai.reponses["POST /api/factures"] = json({});
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(enregistree()).toEqual({ scan: ["f1"] });
    });
  });

  it("dit qu'il n'est pas encore prêt, au lieu d'ignorer ce qu'on dépose", async () => {
    const { reponse, arriver } = plusTard(json(REGLES));
    essai.reponses[`GET ${ADRESSE}`] = reponse;
    await ouvrir();
    fireEvent.drop(screen.getByText("Scan"), { dataTransfer: { files: [fichier("a.pdf")] } });
    await screen.findByText("Rien n'a été ajouté : ce champ n'est pas encore prêt.");
    await arriver();
  });

  it("n'efface rien si le formulaire l'a oublié", () => {
    expect(() => lireSaisie({}, { scan: "fichiers" })).toThrow('<ChampFichiers nom="scan">');
    expect(lireSaisie({ scan: "" }, { scan: "fichiers" })).toEqual({ scan: [] });
  });

  it("prend ce qu'on dépose, sans quitter la page", async () => {
    await ouvrir();
    await screen.findByText(/au plus par fichier/);
    essai.reponses[`POST ${ADRESSE}`] = json(joint("f1", "a.pdf"));
    const zone = screen.getByText("Scan");
    expect(fireEvent.dragOver(zone, { dataTransfer: { types: ["Files"] } })).toBe(false);
    fireEvent.drop(zone, { dataTransfer: { files: [fichier("a.pdf")] } });
    await screen.findByText("« a.pdf » est envoyé.");
  });

  it("dit pourquoi il ne prend rien, et réessaie", async () => {
    essai.reponses[`GET ${ADRESSE}`] = [refus(503, "La base est arrêtée."), json(REGLES)];
    await ouvrir();
    await screen.findByText(/pour le moment\. La base est arrêtée\./);
    await cliquer("Réessayer");
    await screen.findByText(/au plus par fichier/);
    expect(screen.queryByText(/pour le moment/)).toBeNull();
  });
});

describe("une photo HEIC", () => {
  it("part en JPEG si le navigateur sait la lire", async () => {
    const close = vi.fn();
    vi.stubGlobal("createImageBitmap", () => Promise.resolve({ width: 8000, height: 6000, close }));
    const dessinee: number[] = [];
    const drawImage = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage,
    } as unknown as ReturnType<HTMLCanvasElement["getContext"]>);
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(function (
      this: HTMLCanvasElement,
      rendre,
    ) {
      dessinee.push(this.width, this.height);
      rendre(new Blob(["jpeg"], { type: "image/jpeg" }));
    });
    await ouvrir();
    essai.reponses[`POST ${ADRESSE}`] = json(joint("f1", "IMG_1.jpg"));
    await choisirFichiers("Scan", fichier("IMG_1.HEIC", 2048, "image/heic"));
    await screen.findByText("« IMG_1.jpg » est envoyé.");
    expect(essai.recues.at(-1)).toEqual([`POST ${ADRESSE}`, "IMG_1.jpg"]);
    // L'iPhone ne sait pas dessiner plus de 16 millions de points.
    expect(dessinee).toEqual([4619, 3464]);
    expect(drawImage).toHaveBeenCalledWith(expect.anything(), 0, 0, 4619, 3464);
    expect(close).toHaveBeenCalled();
  });

  it("ne part pas toute noire quand le navigateur manque de mémoire", async () => {
    const image = { width: 8, height: 6, close: vi.fn() };
    vi.stubGlobal("createImageBitmap", () => Promise.resolve(image));
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    await ouvrir();
    await choisirFichiers("Scan", fichier("IMG_1.heic"));
    await screen.findByText(/^Ce navigateur ne sait pas lire une photo HEIC/);
  });

  it("ne fait pas conseiller le JPEG à un champ qui n'en veut pas", async () => {
    essai.reponses[`GET ${ADRESSE}`] = json({ ...REGLES, genres: REGLES.genres.slice(0, 1) });
    await ouvrir();
    await choisirFichiers("Scan", fichier("IMG_1.heic", 2048, "image/heic"));
    await screen.findByText(
      "Ce genre de fichier n'est pas accepté ici. Envoyez l'un de ceux-ci : PDF.",
    );
  });

  it("est refusée sinon, avec la façon de faire", async () => {
    vi.stubGlobal("createImageBitmap", () => Promise.reject(new DOMException("inconnu")));
    await ouvrir();
    await choisirFichiers("Scan", fichier("IMG_1.heic", 2048, ""));
    await screen.findByText(/^Ce navigateur .* enregistrez-la d'abord en JPEG/);
  });
});

describe("les fichiers d'une ligne", () => {
  it("s'ouvrent par leur élément, dans l'ordre", () => {
    const deux = [joint("f1", "page 1.pdf"), joint("f2", "page 2.pdf")];
    render(
      <Ligne
        nom="F-12"
        details={[["Scan", montrerFichiers(deux, "/api/factures/12/fichiers/scan")]]}
      />,
    );
    screen.getByText("2 fichiers");
    const liens = within(screen.getByRole("list")).getAllByRole("link", { hidden: true });
    expect(liens.map((lien) => lien.getAttribute("href"))).toEqual([
      "/api/factures/12/fichiers/scan/f1",
      "/api/factures/12/fichiers/scan/f2",
    ]);
  });

  it("n'ont pas de lien dans la corbeille, et rien ne se montre s'il n'y en a pas", () => {
    render(<Ligne nom="F-12" details={[["Scan", montrerFichiers([joint("f1", "a.pdf")])]]} />);
    screen.getByText("a.pdf");
    expect(screen.queryByRole("link")).toBeNull();
    expect(montrerFichiers([])).toBeNull();
    expect(montrerFichiers(null)).toBeNull();
  });

  it("se nomment dans un conflit", () => {
    expect(nommerFichiers(["f1", "f9"], [joint("f1", "a.pdf")])).toBe("a.pdf, (inconnu)");
    expect(nommerFichiers([])).toBe("(vide)");
    expect(nommerFichiers(null, null)).toBe("(vide)");
  });

  it("disent leur taille", () => {
    expect([10, 348_160, 1_048_576, 2_516_582].map(montrerTaille)).toEqual([
      "1\u00a0Ko",
      "340\u00a0Ko",
      "1\u00a0Mo",
      "2,4\u00a0Mo",
    ]);
  });
});

it("ne laisse pas un envoi continuer une fois la fenêtre fermée", async () => {
  const page = await ouvrir();
  const { reponse, arriver } = plusTard(json(joint("f1", "a.pdf")));
  essai.reponses[`POST ${ADRESSE}`] = [reponse];
  await choisirFichiers("Scan", fichier("a.pdf"), fichier("b.pdf"));
  await screen.findByRole("progressbar", { name: "Envoi de a.pdf" });
  page.unmount();
  await arriver();
  await act(() => Promise.resolve());
  // Le second n'est pas parti.
  expect(essai.recues.filter(([demande]) => demande === `POST ${ADRESSE}`)).toHaveLength(1);
});
