import type { Page } from "@playwright/test";

/**
 * Ouvre une page par le menu, comme le ferait la personne : sur un téléphone, celles qui ne
 * tiennent pas en bas de l'écran sont derrière « Plus ».
 *
 * @param page - La page d'une personne connectée, à la largeur d'un ordinateur ou d'un téléphone.
 * @param nom - Le nom de la page dans le menu, en entier.
 * @example
 * await ouvrirParLeMenu(page, "Utilisateurs");
 */
export async function ouvrirParLeMenu(page: Page, nom: string) {
  const menu = page.getByRole("navigation", { name: "Pages" });
  // Lu d'un coup, une fois le menu là : un lien absent est alors bien derrière « Plus ».
  const visible = await menu.evaluate(
    (barre, voulu) =>
      Array.from(barre.querySelectorAll("a")).some((lien) => lien.textContent.trim() === voulu),
    nom,
  );
  let liens = menu;
  if (!visible) {
    await menu.getByRole("button", { name: /^Plus/ }).click();
    liens = page.getByRole("dialog", { name: "Autres pages" });
  }
  await liens.getByRole("link", { name: nom, exact: true }).click();
}
