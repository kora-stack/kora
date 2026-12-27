// Types issus de contrats/equipes.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type Equipes = {
    /**
     * Nombre d'équipes trouvées, toutes pages comprises.
     */
    total: number;
    /**
     * Nombre de pages. 0 si aucune n'est trouvée.
     */
    pages: number;
    elements: Array<Equipe>;
};

export type Equipe = {
    id: string;
    nom: string;
    /**
     * Combien de personnes en font partie, comptes désactivés compris.
     */
    membres: number;
};

export type EquipeSaisie = {
    nom: string;
};

export type Membres = {
    /**
     * Nombre de personnes, toutes pages comprises.
     */
    total: number;
    /**
     * Nombre de pages. 0 si l'équipe est vide.
     */
    pages: number;
    elements: Array<Membre>;
};

export type Membre = {
    id: string;
    /**
     * Vide si la personne ne l'a pas encore donné.
     */
    nom: string;
    email: string;
    /**
     * Faux pour un compte désactivé. L'équipe voit encore ce qu'il a ajouté.
     */
    actif: boolean;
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

export type Equipe2 = string;

export type Compte = string;

/**
 * Mots du nom, ou de l'adresse pour une personne. Accents et majuscules ne comptent pas.
 */
export type Recherche = string;

/**
 * Numéro de la page, à partir de 1.
 */
export type Page = number;

/**
 * Nombre d'éléments d'une page.
 */
export type Nombre = number;

export type ListerEquipesData = {
    body?: never;
    path?: never;
    query?: {
        /**
         * Mots du nom, ou de l'adresse pour une personne. Accents et majuscules ne comptent pas.
         */
        recherche?: string;
        /**
         * Numéro de la page, à partir de 1.
         */
        page?: number;
        /**
         * Nombre d'éléments d'une page.
         */
        nombre?: number;
    };
    url: '/api/equipes';
};

export type ListerEquipesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerEquipesError = ListerEquipesErrors[keyof ListerEquipesErrors];

export type ListerEquipesResponses = {
    /**
     * La page demandée. Vide si elle vient après la dernière.
     */
    200: Equipes;
};

export type ListerEquipesResponse = ListerEquipesResponses[keyof ListerEquipesResponses];

export type CreerEquipeData = {
    body: EquipeSaisie;
    path?: never;
    query?: never;
    url: '/api/equipes';
};

export type CreerEquipeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type CreerEquipeError = CreerEquipeErrors[keyof CreerEquipeErrors];

export type CreerEquipeResponses = {
    /**
     * L'équipe créée.
     */
    201: Equipe;
};

export type CreerEquipeResponse = CreerEquipeResponses[keyof CreerEquipeResponses];

export type SupprimerEquipeData = {
    body?: never;
    path: {
        equipe_id: string;
    };
    query?: never;
    url: '/api/equipes/{equipe_id}';
};

export type SupprimerEquipeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type SupprimerEquipeError = SupprimerEquipeErrors[keyof SupprimerEquipeErrors];

export type SupprimerEquipeResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type SupprimerEquipeResponse = SupprimerEquipeResponses[keyof SupprimerEquipeResponses];

export type RenommerEquipeData = {
    body: EquipeSaisie;
    path: {
        equipe_id: string;
    };
    query?: never;
    url: '/api/equipes/{equipe_id}';
};

export type RenommerEquipeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RenommerEquipeError = RenommerEquipeErrors[keyof RenommerEquipeErrors];

export type RenommerEquipeResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type RenommerEquipeResponse = RenommerEquipeResponses[keyof RenommerEquipeResponses];

export type ListerLesMembresData = {
    body?: never;
    path: {
        equipe_id: string;
    };
    query?: {
        /**
         * Numéro de la page, à partir de 1.
         */
        page?: number;
        /**
         * Nombre d'éléments d'une page.
         */
        nombre?: number;
    };
    url: '/api/equipes/{equipe_id}/membres';
};

export type ListerLesMembresErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesMembresError = ListerLesMembresErrors[keyof ListerLesMembresErrors];

export type ListerLesMembresResponses = {
    /**
     * La page demandée. Vide si elle vient après la dernière.
     */
    200: Membres;
};

export type ListerLesMembresResponse = ListerLesMembresResponses[keyof ListerLesMembresResponses];

export type RetirerMembreData = {
    body?: never;
    path: {
        equipe_id: string;
        compte_id: string;
    };
    query?: never;
    url: '/api/equipes/{equipe_id}/membres/{compte_id}';
};

export type RetirerMembreErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RetirerMembreError = RetirerMembreErrors[keyof RetirerMembreErrors];

export type RetirerMembreResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type RetirerMembreResponse = RetirerMembreResponses[keyof RetirerMembreResponses];

export type AjouterMembreData = {
    body?: never;
    path: {
        equipe_id: string;
        compte_id: string;
    };
    query?: never;
    url: '/api/equipes/{equipe_id}/membres/{compte_id}';
};

export type AjouterMembreErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type AjouterMembreError = AjouterMembreErrors[keyof AjouterMembreErrors];

export type AjouterMembreResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type AjouterMembreResponse = AjouterMembreResponses[keyof AjouterMembreResponses];

export type ChercherCandidatsData = {
    body?: never;
    path: {
        equipe_id: string;
    };
    query?: {
        /**
         * Mots du nom, ou de l'adresse pour une personne. Accents et majuscules ne comptent pas.
         */
        recherche?: string;
        /**
         * Numéro de la page, à partir de 1.
         */
        page?: number;
        /**
         * Nombre d'éléments d'une page.
         */
        nombre?: number;
    };
    url: '/api/equipes/{equipe_id}/candidats';
};

export type ChercherCandidatsErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChercherCandidatsError = ChercherCandidatsErrors[keyof ChercherCandidatsErrors];

export type ChercherCandidatsResponses = {
    /**
     * Celles qui n'y sont pas encore, par nom. Jamais un compte désactivé.
     */
    200: Membres;
};

export type ChercherCandidatsResponse = ChercherCandidatsResponses[keyof ChercherCandidatsResponses];
