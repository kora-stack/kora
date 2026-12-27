// Types issus de contrats/recherche_rapide.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type Resultats = {
    /**
     * Les modules où quelque chose a été trouvé, dans l'ordre du menu.
     */
    modules: Array<ResultatsDuModule>;
    /**
     * Noms des modules où l'on a cherché, même sans rien y trouver.
     */
    cherches: Array<string>;
    /**
     * Noms des modules qui n'ont pas pu répondre, à cause d'une erreur ou d'une lenteur.
     */
    absents: Array<string>;
};

export type ResultatsDuModule = {
    /**
     * Nom du module.
     */
    titre: string;
    /**
     * Page où un élément s'ouvre, comme « /clients/ ».
     */
    adresse: string;
    /**
     * Trois éléments au plus. Ceux dont le nom contient les mots viennent d'abord.
     */
    elements: Array<ElementTrouve>;
    /**
     * Vrai s'il y en a d'autres, à chercher dans la page du module.
     */
    suite: boolean;
};

export type ElementTrouve = {
    id: string;
    nom: string;
    /**
     * De quoi distinguer deux éléments de même nom, comme une ville.
     */
    detail: string | null;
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

export type ChercherPartoutData = {
    body?: never;
    path?: never;
    query: {
        /**
         * Mots à trouver, dans n'importe quel ordre. Accents et majuscules ne comptent pas.
         */
        recherche: string;
    };
    url: '/api/recherche-rapide';
};

export type ChercherPartoutErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChercherPartoutError = ChercherPartoutErrors[keyof ChercherPartoutErrors];

export type ChercherPartoutResponses = {
    /**
     * Ce qui a été trouvé, par module.
     */
    200: Resultats;
};

export type ChercherPartoutResponse = ChercherPartoutResponses[keyof ChercherPartoutResponses];
