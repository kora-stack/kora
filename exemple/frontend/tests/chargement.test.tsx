import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { auBesoin } from "@/components/ui/au-besoin";
import { Photo } from "@/components/ui/photo";

/** Ce que les cadres surveillés attendent : leur approche de l'écran. */
let approches: (() => void)[] = [];

/** À quelle distance de l'écran la surveillance prévient. */
let avance: string | undefined;

/** Remplace la surveillance du navigateur, absente de jsdom : le test dit quand un cadre approche. */
class FausseSurveillance {
  /** Appelé quand un cadre approche. */
  readonly #prevenir: (vus: { isIntersecting: boolean }[]) => void;

  /**
   * Retient qui prévenir.
   *
   * @param prevenir - Appelé quand un cadre approche.
   * @param reglages - Réglages de la surveillance.
   * @param reglages.rootMargin - Distance de l'écran.
   */
  constructor(
    prevenir: (vus: { isIntersecting: boolean }[]) => void,
    reglages: { rootMargin: string },
  ) {
    this.#prevenir = prevenir;
    avance = reglages.rootMargin;
  }

  /** Surveille un cadre. Le navigateur prévient une première fois, même s'il est loin. */
  observe() {
    this.#prevenir([{ isIntersecting: false }]);
    approches.push(() => {
      this.#prevenir([{ isIntersecting: true }]);
    });
  }

  /** Cesse de surveiller. */
  disconnect() {
    approches = [];
  }
}

/** Fait approcher tous les cadres de l'écran. */
async function approcher() {
  await act(async () => {
    for (const approche of approches) approche();
    await Promise.resolve();
  });
}

/**
 * Faux gros morceau.
 *
 * @param props - Propriétés du morceau.
 * @param props.ville - Ce qu'il montre.
 * @returns Le morceau.
 */
function Carte({ ville }: { ville: string }) {
  return <p>Carte de {ville}</p>;
}

beforeEach(() => {
  approches = [];
  vi.stubGlobal("IntersectionObserver", FausseSurveillance);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Photo", () => {
  it("réserve sa place, et laisse le navigateur la demander quand elle approche", () => {
    render(<Photo src="/api/photos/7" texte="Le quai n° 3" largeur={640} hauteur={480} />);
    const photo = screen.getByRole("img", { name: "Le quai n° 3" });
    expect(photo.getAttribute("loading")).toBe("lazy");
    expect([photo.getAttribute("width"), photo.getAttribute("height")]).toEqual(["640", "480"]);
    expect(photo.style.aspectRatio).toBe("640 / 480");
  });

  it("dit ce qu'elle montrait si elle ne vient pas, et réessaie avec une autre adresse", () => {
    const vue = render(<Photo src="/a" texte="Le quai n° 3" largeur={640} hauteur={480} />);
    fireEvent.error(screen.getByRole("img"));
    expect(screen.getByText("Le quai n° 3")).toBeDefined();
    expect(document.querySelector("img")).toBeNull();
    vue.rerender(<Photo src="/b" texte="Le quai n° 3" largeur={640} hauteur={480} />);
    expect(document.querySelector("img")?.getAttribute("src")).toBe("/b");
  });
});

describe("Photo déjà reçue ou déjà en panne quand la page s'anime", () => {
  it.each([
    ["reste", 640, true],
    ["laisse son texte", 0, false],
  ])("%s", (_, largeur, image) => {
    vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
    vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(largeur);
    render(<Photo src="/a" texte="Le quai n° 3" largeur={640} hauteur={480} />);
    expect(document.querySelector("img") !== null).toBe(image);
    expect(screen.queryByTitle("Le quai n° 3") !== null).toBe(!image);
  });
});

describe("auBesoin", () => {
  const reglages = { nom: "La carte", hauteur: 320 };

  it("ne demande le code qu'à l'approche de l'écran, et réserve sa place", async () => {
    const charger = vi.fn(() => Promise.resolve(Carte));
    const CarteAuBesoin = auBesoin(charger, reglages);
    const { container } = render(<CarteAuBesoin ville="Bouaké" />);
    expect((container.firstElementChild as HTMLElement).style.minHeight).toBe("320px");
    expect(screen.getByText("La carte : chargement…")).toBeDefined();
    expect(charger).not.toHaveBeenCalled();
    expect(avance).toBe("200px");
    await approcher();
    expect(screen.getByText("Carte de Bouaké")).toBeDefined();
    expect((container.firstElementChild as HTMLElement).style.minHeight).toBe("320px");
  });

  it("se montre aussitôt la fois suivante", async () => {
    const charger = vi.fn(() => Promise.resolve(Carte));
    const CarteAuBesoin = auBesoin(charger, reglages);
    const vue = render(<CarteAuBesoin ville="Bouaké" />);
    await approcher();
    vue.unmount();
    render(<CarteAuBesoin ville="Korhogo" />);
    expect(screen.getByText("Carte de Korhogo")).toBeDefined();
    expect(charger).toHaveBeenCalledTimes(1);
  });

  it("vient tout de suite dans un test, qui n'a pas d'écran à surveiller", async () => {
    vi.stubGlobal("IntersectionObserver", undefined);
    const CarteAuBesoin = auBesoin(() => Promise.resolve(Carte), reglages);
    render(<CarteAuBesoin ville="Bouaké" />);
    expect(await screen.findByText("Carte de Bouaké")).toBeDefined();
  });

  it("garde ce qui est saisi dans le morceau quand la page change", async () => {
    /**
     * Morceau qui compte les clics.
     *
     * @param props - Propriétés du morceau.
     * @param props.ville - Nom à montrer.
     * @returns Un bouton.
     */
    function Compteur({ ville }: { ville: string }) {
      const [clics, setClics] = useState(0);
      return (
        <button
          onClick={() => {
            setClics(clics + 1);
          }}
        >
          {ville} {clics}
        </button>
      );
    }
    const Besoin = auBesoin(() => Promise.resolve(Compteur), reglages);
    const vue = render(<Besoin ville="Bouaké" />);
    await approcher();
    fireEvent.click(screen.getByRole("button"));
    vue.rerender(<Besoin ville="Korhogo" />);
    expect(screen.getByRole("button").textContent).toBe("Korhogo 1");
  });

  it("propose de réessayer après une coupure, puis de recharger la page", async () => {
    const console_ = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const charger = vi
      .fn<() => Promise<typeof Carte>>()
      .mockRejectedValueOnce(new Error("coupure"))
      .mockRejectedValueOnce(new Error("coupure"))
      .mockResolvedValue(Carte);
    const CarteAuBesoin = auBesoin(charger, reglages);
    render(<CarteAuBesoin ville="Bouaké" />);
    await approcher();
    expect(screen.getByRole("alert").textContent).toBe(
      "La carte : chargement impossible. Vérifiez la connexion.",
    );
    // La cause se lit dans la console : ce peut être une faute dans le code du morceau.
    expect(console_).toHaveBeenCalledWith(
      "La carte : chargement impossible.",
      new Error("coupure"),
    );
    const reessayer = async () => {
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
        await Promise.resolve();
      });
    };
    await reessayer();
    // L'application a pu être mise à jour : ce morceau n'existe alors plus sous ce nom.
    expect(screen.getByRole("alert").textContent).toBe(
      "La carte : chargement impossible. Rechargez la page.",
    );
    await reessayer();
    expect(screen.getByText("Carte de Bouaké")).toBeDefined();
  });

  it("ne perd pas le curseur de qui réessaie au clavier", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const charger = vi
      .fn<() => Promise<typeof Carte>>()
      .mockRejectedValueOnce(new Error("coupure"))
      .mockResolvedValue(Carte);
    const CarteAuBesoin = auBesoin(charger, reglages);
    const { container } = render(<CarteAuBesoin ville="Bouaké" />);
    await approcher();
    const bouton = screen.getByRole("button", { name: "Réessayer" });
    bouton.focus();
    await act(async () => {
      fireEvent.click(bouton);
      await Promise.resolve();
    });
    expect(document.activeElement).toBe(container.firstElementChild);
    expect(screen.getByRole("group", { name: "La carte" })).toBe(document.activeElement);
  });
});
