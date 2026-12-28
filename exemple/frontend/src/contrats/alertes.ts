// Types issus de contrats/alertes.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type AccesAuDirect = {
    /**
     * À montrer au wrapper en ouvrant la connexion. Vide si personne n'envoie d'alertes, comme sous « kora dev ».
     */
    jeton: string | null;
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

export type SuivreLesAlertesData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/alertes/acces';
};

export type SuivreLesAlertesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type SuivreLesAlertesError = SuivreLesAlertesErrors[keyof SuivreLesAlertesErrors];

export type SuivreLesAlertesResponses = {
    /**
     * L'accès.
     */
    200: AccesAuDirect;
};

export type SuivreLesAlertesResponse = SuivreLesAlertesResponses[keyof SuivreLesAlertesResponses];
