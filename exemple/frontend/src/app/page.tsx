import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte } from "@/components/connecte";
import { EtatApi } from "@/components/etat-api";
import { Tuiles } from "@/components/tuiles";
import { NOM_PROJET } from "@/projet";

/**
 * Page d'accueil, à l'adresse « / ».
 *
 * Chaque dossier de src/app qui contient un page.tsx donne une page :
 * src/app/clients/page.tsx répond à /clients/.
 *
 * @returns Le contenu de la page.
 */
export default async function Accueil() {
  const accueil = (
    <main className="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight wrap-break-word">{NOM_PROJET}</h1>
      {/* Une page réservée aux personnes connectées s'entoure de <Connecte>. */}
      <Connecte>
        <BarreDuCompte />
        {/* Une tuile par module. Pour en choisir : <Tuiles seulement={["factures"]} />. */}
        <Tuiles />
      </Connecte>
      <EtatApi />
      {process.env.NODE_ENV === "development" && (
        <p className="text-sm text-muted-foreground">
          Pour modifier cette page : <code className="font-mono">frontend/src/app/page.tsx</code>
        </p>
      )}
    </main>
  );
  if (process.env.NODE_ENV !== "development") return accueil;

  // Page de bienvenue de « kora dev ». Rendez « accueil » à la place pour ne plus la voir.
  // Elle est chargée ici, et non en haut du fichier, pour rester hors de l'application livrée.
  const { Bienvenue } = await import("@/components/kora/bienvenue");
  return <Bienvenue version={process.env["KORA_VERSION"] ?? "canary"}>{accueil}</Bienvenue>;
}
