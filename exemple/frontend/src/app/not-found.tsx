import Link from "next/link";

/**
 * Page affichée pour une adresse inconnue.
 *
 * La compilation en fait 404.html, que FastAPI rend avec le code 404.
 *
 * @returns Le contenu de la page.
 */
export default function PageIntrouvable() {
  return (
    <main className="mx-auto flex max-w-xl flex-col gap-4 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Page introuvable</h1>
      <p className="text-sm">Cette adresse ne mène à aucune page.</p>
      <Link href="/" className="text-sm underline underline-offset-4">
        Retour à l&apos;accueil
      </Link>
    </main>
  );
}
