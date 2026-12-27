import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Fenetre } from "@/components/ui/fenetre";

import "./fausse-api";

/**
 * Bouton qui ouvre une fenêtre.
 *
 * @returns Le bouton, et la fenêtre si elle est ouverte.
 */
function Essai() {
  const [ouverte, setOuverte] = useState(false);
  return (
    <>
      <button
        type="button"
        onClick={() => {
          setOuverte(true);
        }}
      >
        Ouvrir
      </button>
      {ouverte && (
        <Fenetre
          titre="Essai"
          fermer={() => {
            setOuverte(false);
          }}
        >
          <p>Contenu</p>
          <input type="file" aria-label="Scan" />
        </Fenetre>
      )}
    </>
  );
}

describe("Fenetre", () => {
  it("se retire dès la touche Échap, sans attendre que le navigateur la ferme", () => {
    render(<Essai />);
    fireEvent.click(screen.getByText("Ouvrir"));
    const premiere = screen.getByRole("dialog");
    // Le navigateur l'envoie avec la touche, puis « close » un instant plus tard : une
    // fenêtre rouverte entre les deux serait refermée.
    const continuer = fireEvent(premiere, new Event("cancel", { cancelable: true }));
    expect(continuer).toBe(false);
    expect(screen.queryByText("Contenu")).toBeNull();

    fireEvent.click(screen.getByText("Ouvrir"));
    fireEvent(premiere, new Event("close"));
    expect(screen.getByText("Contenu")).toBeDefined();
  });

  it("reste ouverte si le navigateur la ferme et que la page la garde", () => {
    const fermer = vi.fn();
    render(
      <Fenetre titre="Réglage" fermer={fermer}>
        <p>Une saisie.</p>
      </Fenetre>,
    );
    const fenetre = screen.getByRole<HTMLDialogElement>("dialog");
    // Échap deux fois de suite : le navigateur ne demande plus.
    fenetre.close();
    expect(fermer).toHaveBeenCalledOnce();
    expect(fenetre.open).toBe(true);
  });

  it("reste ouverte quand on ferme le choix d'un fichier sans rien prendre", () => {
    render(<Essai />);
    fireEvent.click(screen.getByText("Ouvrir"));
    // Le navigateur envoie « cancel » au champ, et il remonte jusqu'à la fenêtre.
    fireEvent(screen.getByLabelText("Scan"), new Event("cancel", { bubbles: true }));
    expect(screen.queryByText("Contenu")).not.toBeNull();
  });
});
