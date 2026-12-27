// Types issus de contrats/journal.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

/**
 * Ce qui est arrivé. « fait » est ce qu'un module a noté lui-même.
 */
export type GesteDuJournal = 'ajoute' | 'modifie' | 'supprime' | 'remis' | 'efface' | 'fait';

export type PageDuJournal = {
    elements: Array<LigneDuJournal>;
    /**
     * À rendre dans « apres » pour lire plus loin. Null s'il n'y a plus rien.
     */
    suite: string | null;
};

export type LigneDuJournal = {
    id: string;
    le: string;
    /**
     * Nom de la personne. Null si l'application a agi seule.
     */
    auteur: string | null;
    /**
     * Vrai si l'élément est le compte de cette personne.
     */
    soi: boolean;
    /**
     * Table dont une ligne a changé.
     */
    source: string;
    /**
     * Élément dont cette ligne fait partie.
     */
    element: string | null;
    /**
     * Nom de l'élément ce jour-là. Pour une personne jamais entrée : son adresse.
     */
    nom: string | null;
    /**
     * Pour une ligne de détail, nom de l'élément dont elle fait partie.
     */
    fiche: string | null;
    /**
     * Table de cet élément.
     */
    source_de_la_fiche: string | null;
    geste: GesteDuJournal;
    /**
     * Ce qu'un module a noté. Null pour un changement.
     */
    fait: string | null;
    /**
     * Valeurs d'avant, par colonne. Une valeur vide n'y est pas. Un nombre est un texte, pour rester juste.
     */
    avant: {
        [key: string]: string;
    };
    /**
     * Valeurs d'après, de la même façon. Pour un ajout, toutes celles qui sont remplies.
     */
    apres: {
        [key: string]: string;
    };
    /**
     * Colonnes qui ont changé, et dont la valeur n'est pas gardée.
     */
    caches: Array<string>;
    /**
     * Nom de chaque élément désigné par une valeur, par identifiant.
     */
    noms: {
        [key: string]: string;
    };
};

export type PersonnesDuJournal = {
    /**
     * Nombre de personnes trouvées.
     */
    total: number;
    /**
     * Nombre de pages.
     */
    pages: number;
    elements: Array<PersonneDuJournal>;
};

export type PersonneDuJournal = {
    id: string;
    /**
     * Son nom, ou son adresse si elle n'est jamais entrée.
     */
    nom: string;
    email: string;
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

export type LireLeJournalData = {
    body?: never;
    path?: never;
    query?: {
        /**
         * Compte de la personne qui a agi.
         */
        personne?: string;
        /**
         * Tables à montrer. Aucune : toutes.
         */
        source?: Array<string>;
        /**
         * Geste à montrer.
         */
        geste?: GesteDuJournal;
        /**
         * Premier moment montré.
         */
        depuis?: string;
        /**
         * Moment où s'arrêter. Il n'est pas montré.
         */
        jusqu_a?: string;
        /**
         * Élément dont on veut l'histoire.
         */
        element?: string;
        /**
         * Dernière ligne déjà lue, donnée par « suite ».
         */
        apres?: string;
    };
    url: '/api/journal';
};

export type LireLeJournalErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireLeJournalError = LireLeJournalErrors[keyof LireLeJournalErrors];

export type LireLeJournalResponses = {
    /**
     * Les lignes trouvées.
     */
    200: PageDuJournal;
};

export type LireLeJournalResponse = LireLeJournalResponses[keyof LireLeJournalResponses];

export type ListerLesPersonnesDuJournalData = {
    body?: never;
    path?: never;
    query?: {
        /**
         * Mots du nom ou de l'adresse. Accents et majuscules ne comptent pas.
         */
        recherche?: string;
        /**
         * Numéro de la page, à partir de 1.
         */
        page?: number;
    };
    url: '/api/journal/personnes';
};

export type ListerLesPersonnesDuJournalErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesPersonnesDuJournalError = ListerLesPersonnesDuJournalErrors[keyof ListerLesPersonnesDuJournalErrors];

export type ListerLesPersonnesDuJournalResponses = {
    /**
     * Les personnes trouvées, même celles dont le compte est désactivé.
     */
    200: PersonnesDuJournal;
};

export type ListerLesPersonnesDuJournalResponse = ListerLesPersonnesDuJournalResponses[keyof ListerLesPersonnesDuJournalResponses];
