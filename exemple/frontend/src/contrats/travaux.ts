// Types issus de contrats/travaux.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

/**
 * « a_decider » réunit les retards et les échecs, « a_venir » ce qui attend ou se fait, « termines » ce qui est fini ou abandonné.
 */
export type Vue = 'a_decider' | 'a_venir' | 'termines';

export type EtatDuTravail = 'attente' | 'en_cours' | 'retard' | 'echec' | 'fini' | 'abandonne';

export type TravauxListe = {
    total: number;
    pages: number;
    elements: Array<TravailSuivi>;
};

/**
 * Un travail. Ses données peuvent nommer une personne, elles ne sont pas données.
 */
export type TravailSuivi = {
    id: string;
    /**
     * Ce qu'il fait, dit par le module. Son nom dans la file s'il est inconnu.
     */
    titre: string;
    etat: EtatDuTravail;
    /**
     * Vrai s'il revient de lui-même.
     */
    regulier: boolean;
    /**
     * Date à partir de laquelle il se fait, ou se refait.
     */
    a_faire_le: string;
    /**
     * Nombre d'essais commencés.
     */
    essais: number;
    /**
     * Nombre d'essais avant d'arrêter. null si l'application ne le connaît plus.
     */
    essais_permis: number | null;
    /**
     * Pourquoi le dernier essai a échoué.
     */
    erreur: string | null;
    lance_le: string;
    /**
     * Nom de qui l'a demandé. null si l'application a agi seule.
     */
    lance_par: string | null;
    fini_le: string | null;
    /**
     * Nom de qui l'a relancé ou abandonné en dernier.
     */
    decide_par: string | null;
    /**
     * Vrai si c'est un e-mail qui se lit ici. Seulement sous « kora dev ».
     */
    a_lire: boolean;
};

/**
 * Un e-mail, tel que la personne le recevrait.
 */
export type MessageLu = {
    a: string;
    sujet: string;
    texte: string;
    /**
     * Ce que dit son bouton. null s'il n'en a pas.
     */
    bouton: string | null;
    /**
     * Adresse que son bouton ouvre.
     */
    page: string | null;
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

export type Travail = string;

export type ListerLesTravauxData = {
    body?: never;
    path?: never;
    query?: {
        /**
         * Ceux à montrer. D'abord ceux qui attendent une décision.
         */
        voir?: Vue;
        /**
         * Numéro de la page, à partir de 1.
         */
        page?: number;
        /**
         * Nombre de travaux d'une page.
         */
        nombre?: number;
    };
    url: '/api/travaux';
};

export type ListerLesTravauxErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesTravauxError = ListerLesTravauxErrors[keyof ListerLesTravauxErrors];

export type ListerLesTravauxResponses = {
    /**
     * La page.
     */
    200: TravauxListe;
};

export type ListerLesTravauxResponse = ListerLesTravauxResponses[keyof ListerLesTravauxResponses];

export type RelancerUnTravailData = {
    body?: never;
    path: {
        travail: string;
    };
    query?: never;
    url: '/api/travaux/{travail}/relance';
};

export type RelancerUnTravailErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RelancerUnTravailError = RelancerUnTravailErrors[keyof RelancerUnTravailErrors];

export type RelancerUnTravailResponses = {
    /**
     * Il est de nouveau dans la file.
     */
    200: TravailSuivi;
};

export type RelancerUnTravailResponse = RelancerUnTravailResponses[keyof RelancerUnTravailResponses];

export type AbandonnerUnTravailData = {
    body?: never;
    path: {
        travail: string;
    };
    query?: never;
    url: '/api/travaux/{travail}/abandon';
};

export type AbandonnerUnTravailErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type AbandonnerUnTravailError = AbandonnerUnTravailErrors[keyof AbandonnerUnTravailErrors];

export type AbandonnerUnTravailResponses = {
    /**
     * Il ne se fera pas.
     */
    200: TravailSuivi;
};

export type AbandonnerUnTravailResponse = AbandonnerUnTravailResponses[keyof AbandonnerUnTravailResponses];

export type LireUnMessageData = {
    body?: never;
    path: {
        travail: string;
    };
    query?: never;
    url: '/api/travaux/{travail}/message';
};

export type LireUnMessageErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireUnMessageError = LireUnMessageErrors[keyof LireUnMessageErrors];

export type LireUnMessageResponses = {
    /**
     * Le message.
     */
    200: MessageLu;
};

export type LireUnMessageResponse = LireUnMessageResponses[keyof LireUnMessageResponses];
