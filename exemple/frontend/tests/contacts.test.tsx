/**
 * Téléphone, adresse e-mail et lien web. « backend/tests/test_contacts.py » essaie les mêmes
 * valeurs : la page et l'API ont la même règle.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { LienEmail, LienTelephone, LienWeb } from "@/components/contact";
import { ErreurApi } from "@/lib/api";
import { lireSaisie } from "@/lib/champs";
import { lireEmail, lireTelephone, lireWeb } from "@/lib/contacts";

describe("la règle, la même que celle de l'API", () => {
  it.each([
    ["0700000000", "0700000000"],
    [" 07 00 00 00 00 ", "07 00 00 00 00"],
    ["+225 07-00-00-00-00", "+225 07-00-00-00-00"],
    ["(+225) 07.00.00.00.00", "(+225) 07.00.00.00.00"],
    // Collé d'un tableur, ou d'un carnet d'adresses de Windows.
    ["07\u00a000\u202f00  00\t00", "07 00 00 00 00"],
    ["\u202d+22507000000\u202c", "+22507000000"],
    ["123456", "123456"],
    ["123456789012345", "123456789012345"],
  ])("garde le téléphone « %s »", (saisi, garde) => {
    expect(lireTelephone(saisi)).toBe(garde);
  });

  it.each([
    "12345",
    "1234567890123456",
    "07 00 OO 00 00",
    "07/00/00/00",
    "00+225 0700",
    "++2250700000",
    "appelez Awa",
    "()",
    "\u001c0700000000",
    "\u0660\u0667\u0660\u0660\u0660\u0660\u0660\u0660",
    `0${" -".repeat(30)}700000`,
  ])("refuse le téléphone « %s »", (faux) => {
    expect(lireTelephone(faux)).toBeNull();
  });

  it.each([
    ["awa@exemple.ci", "awa@exemple.ci"],
    [" Awa.Kone+devis@Exemple.CI ", "Awa.Kone+devis@Exemple.CI"],
    ["awa@serveur", "awa@serveur"],
    ["\u200bawa@exemple.ci", "awa@exemple.ci"],
  ])("garde l'adresse e-mail « %s »", (saisi, garde) => {
    expect(lireEmail(saisi)).toBe(garde);
  });

  it.each([
    "awa",
    "awa@",
    "@exemple.ci",
    "awa@kone@exemple.ci",
    "awa kone@exemple.ci",
    "Awa <awa@exemple.ci>",
    "awa@exemple.ci, ali@exemple.ci",
    `${"a".repeat(250)}@b.ci`,
  ])("refuse l'adresse e-mail « %s »", (faux) => {
    expect(lireEmail(faux)).toBeNull();
  });

  it.each([
    ["https://exemple.ci", "https://exemple.ci"],
    [" exemple.ci ", "https://exemple.ci"],
    ["www.exemple.ci/menu?jour=lundi#midi", "https://www.exemple.ci/menu?jour=lundi#midi"],
    ["exemple.ci:8080/a", "https://exemple.ci:8080/a"],
    ["HTTP://Exemple.ci/Menu", "HTTP://Exemple.ci/Menu"],
    ["http://serveur/dossiers", "http://serveur/dossiers"],
    ["http://192.168.1.20:81/", "http://192.168.1.20:81/"],
    ["https://exemple.ci/été@2026", "https://exemple.ci/été@2026"],
    ["https://hôtel-ivoire.ci", "https://hôtel-ivoire.ci"],
    ["http://mon_serveur/", "http://mon_serveur/"],
    ["exemple.ci.", "https://exemple.ci."],
    ["exemple.ci:65535", "https://exemple.ci:65535"],
  ])("garde le lien « %s »", (saisi, garde) => {
    expect(lireWeb(saisi)).toBe(garde);
  });

  it.each([
    "bonjour",
    "javascript:alert(1)",
    "javascript://exemple.ci/%0aalert(1)",
    "data:text/html,a",
    "ftp://exemple.ci",
    "mailto:awa@exemple.ci",
    "https://",
    "https:///menu",
    "https://exemple..ci",
    "https://-exemple.ci",
    "https://exemple.ci/a b",
    "https://exemple.ci/<b>",
    'https://exemple.ci/"',
    String.raw`https://exemple.ci\@autre.ci`,
    "https://banque.ci@autre.ci",
    "awa@exemple.ci",
    "//exemple.ci",
    "exemple.ci:port",
    "https://exemple.ci:65536",
    "http://_serveur",
    "https://exemple.ci/a\0b",
    `https://exemple.ci/${"a".repeat(500)}`,
  ])("refuse le lien « %s »", (faux) => {
    expect(lireWeb(faux)).toBeNull();
  });
});

describe("lireSaisie", () => {
  it("rend ce que l'API gardera, et null pour un champ vide", () => {
    expect(
      lireSaisie(
        { tel: " 07 00  00 00 00", mel: "awa@exemple.ci ", site: "exemple.ci", autre: " " },
        { tel: "telephone", mel: "email?", site: "web", autre: "telephone?" },
      ),
    ).toEqual({
      tel: "07 00 00 00 00",
      mel: "awa@exemple.ci",
      site: "https://exemple.ci",
      autre: null,
    });
  });

  it.each(["\u200b", "\u00ad", "\u2028", "\u001c"])(
    "prend pour vide un signe que rien ne montre",
    (invisible) => {
      expect(lireSaisie({ tel: invisible }, { tel: "telephone?" })).toEqual({ tel: null });
    },
  );

  it("dit qu'un lien collé est trop long, au lieu de le couper", () => {
    const essayer = () =>
      lireSaisie({ site: `https://exemple.ci/${"a".repeat(600)}` }, { site: "web" });
    expect(essayer).toThrow(ErreurApi);
    try {
      essayer();
    } catch (erreur) {
      expect((erreur as ErreurApi).probleme?.erreurs?.[0]?.message).toBe("500 caractères au plus.");
    }
  });

  it("laisse modifier la fiche d'une personne effacée", () => {
    const lue = { tel: "Effacé", mel: "Effacé 0a1b2c3d4e5f" };
    expect(lireSaisie(lue, { tel: "telephone", mel: "email" })).toEqual(lue);
  });

  it("dit quoi écrire", () => {
    let refus: unknown;
    try {
      lireSaisie(
        { tel: "07", mel: "awa", site: "bonjour", autre: "" },
        { tel: "telephone?", mel: "email", site: "web?", autre: "web" },
      );
    } catch (erreur) {
      refus = erreur;
    }
    expect(refus).toBeInstanceOf(ErreurApi);
    expect((refus as ErreurApi).probleme?.erreurs?.map(({ message }) => message)).toEqual([
      "Écrivez un numéro de téléphone, comme +225 07 00 00 00 00.",
      "Écrivez une adresse e-mail, comme awa@exemple.ci.",
      "Écrivez l'adresse d'une page, comme https://exemple.ci.",
      "Ce champ est obligatoire.",
    ]);
  });
});

describe("à l'écran", () => {
  afterEach(cleanup);

  it.each([
    ["07 00-00.00 00", "tel:0700000000"],
    ["(+225) 07 00 00 00 00", "tel:+2250700000000"],
    ["+44 (0)20 7946 0000", "tel:+442079460000"],
    ["(0)7 00 00 00", "tel:07000000"],
  ])("appelle « %s »", (numero, adresse) => {
    render(<LienTelephone numero={numero} />);
    expect(screen.getByRole("link", { name: numero }).getAttribute("href")).toBe(adresse);
  });

  it("écrit à l'adresse, sans rien y ajouter", () => {
    render(<LienEmail email="awa+devis?cc=ali@exemple.ci" />);
    expect(screen.getByRole("link").getAttribute("href")).toBe(
      "mailto:awa%2Bdevis%3Fcc%3Dali@exemple.ci",
    );
  });

  it("ouvre la page à côté, sans lui dire d'où l'on vient", () => {
    render(<LienWeb lien="https://exemple.ci/menu" />);
    const lien = screen.getByRole("link", { name: "https://exemple.ci/menu" });
    expect(lien.getAttribute("href")).toBe("https://exemple.ci/menu");
    expect(lien.getAttribute("target")).toBe("_blank");
    expect(lien.getAttribute("rel")).toBe("noopener noreferrer");
  });

  it("montre sans lien ce que la saisie n'accepterait pas", () => {
    render(
      <>
        <p>
          <LienWeb lien="javascript:alert(1)" />
        </p>
        <p>
          <LienTelephone numero="Effacé" />
        </p>
        <p>
          <LienEmail email="Effacé 0a1b2c3d4e5f" />
        </p>
      </>,
    );
    expect(screen.queryByRole("link")).toBeNull();
    for (const texte of ["javascript:alert(1)", "Effacé", "Effacé 0a1b2c3d4e5f"]) {
      expect(screen.getByText(texte)).toBeDefined();
    }
  });
});
