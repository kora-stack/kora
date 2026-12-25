// Types issus de contrats/systeme.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

/**
 * Disponibilité de la base de données. La raison d'une panne est dans le journal, jamais ici : la route est publique.
 */
export type EtatDeLaBase = 'prete' | 'indisponible';

export type Etat = {
    etat: 'pret';
    base: EtatDeLaBase;
    /**
     * Heure du serveur, en temps universel.
     */
    heure: string;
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

export type LireEtatData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/etat';
};

export type LireEtatErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireEtatError = LireEtatErrors[keyof LireEtatErrors];

export type LireEtatResponses = {
    /**
     * L'application est en marche.
     */
    200: Etat;
};

export type LireEtatResponse = LireEtatResponses[keyof LireEtatResponses];
