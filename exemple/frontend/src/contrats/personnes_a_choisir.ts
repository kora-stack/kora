// Types issus de contrats/personnes_a_choisir.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type PersonnesAChoisir = {
    /**
     * Nombre de personnes trouvées, toutes pages comprises.
     */
    total: number;
    /**
     * Nombre de pages. 0 si personne n'est trouvé.
     */
    pages: number;
    elements: Array<PersonneAChoisir>;
};

export type PersonneAChoisir = {
    id: string;
    nom: string;
    /**
     * Son adresse, seulement si une autre personne porte le même nom. Sinon, null.
     */
    precision: string | null;
};

/**
 * Un champ refusé, et la raison du refus.
 */
export type ErreurDeChamp = {
    /**
     * Emplacement du champ, par exemple « body.montant ».
     */
    champ: string;
    /**
     * Raison du refus.
     */
    message: string;
};

/**
 * Erreur rendue par l'API, au format RFC 9457.
 */
export type Probleme = {
    /**
     * Adresse qui désigne ce genre d'erreur, ou « about:blank ».
     */
    type: string;
    /**
     * Nom court de l'erreur, toujours le même pour un même genre.
     */
    title: string;
    /**
     * Code HTTP de la réponse.
     */
    status: number;
    /**
     * Ce qui s'est passé cette fois, en clair.
     */
    detail: string;
    /**
     * Référence à donner au support. Elle figure aussi dans le journal.
     */
    reference?: string;
    /**
     * Champs refusés, un par élément.
     */
    erreurs?: Array<ErreurDeChamp>;
};

export type ChercherLesPersonnesAChoisirData = {
    body?: never;
    path?: never;
    query?: {
        /**
         * Mots du nom. Accents et majuscules ne comptent pas.
         */
        recherche?: string;
        /**
         * Numéro de la page, à partir de 1.
         */
        page?: number;
        /**
         * Nombre de personnes d'une page.
         */
        nombre?: number;
    };
    url: '/api/personnes-a-choisir';
};

export type ChercherLesPersonnesAChoisirErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChercherLesPersonnesAChoisirError = ChercherLesPersonnesAChoisirErrors[keyof ChercherLesPersonnesAChoisirErrors];

export type ChercherLesPersonnesAChoisirResponses = {
    /**
     * Une page, par nom. Jamais un compte désactivé, ni une personne invitée qui n'est pas encore venue.
     */
    200: PersonnesAChoisir;
};

export type ChercherLesPersonnesAChoisirResponse = ChercherLesPersonnesAChoisirResponses[keyof ChercherLesPersonnesAChoisirResponses];
