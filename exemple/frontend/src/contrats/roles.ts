// Types issus de contrats/roles.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type ModuleDeDroits = {
    titre: string;
    droits: Array<DroitDuCatalogue>;
};

export type DroitDuCatalogue = {
    /**
     * Nom du droit, comme « factures.lire ».
     */
    nom: string;
    /**
     * Ce qu'il permet, à montrer.
     */
    phrase: string;
    /**
     * L'avoir exige la double authentification.
     */
    sensible: boolean;
    /**
     * On l'a soi-même, donc on peut le donner.
     */
    permis: boolean;
};

export type RoleDuClient = {
    cle: string;
    nom: string;
    /**
     * Il vient avec l'application, et ne se modifie pas.
     */
    fourni: boolean;
    droits: Array<string>;
    /**
     * Personnes qui l'ont, même désactivées.
     */
    comptes: number;
    /**
     * Faux s'il est fourni, ou s'il a un droit que l'on n'a pas.
     */
    modifiable: boolean;
};

export type RoleSaisi = {
    nom: string;
    /**
     * Tous les droits du rôle. Ceux qui n'y sont pas lui sont retirés.
     */
    droits: Array<string>;
};

export type RoleCree = {
    cle: string;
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

export type Role = string;

export type ListerDroitsData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/droits';
};

export type ListerDroitsErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerDroitsError = ListerDroitsErrors[keyof ListerDroitsErrors];

export type ListerDroitsResponses = {
    /**
     * Les modules, dans l'ordre où l'application les branche.
     */
    200: Array<ModuleDeDroits>;
};

export type ListerDroitsResponse = ListerDroitsResponses[keyof ListerDroitsResponses];

export type ListerRolesData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/roles';
};

export type ListerRolesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerRolesError = ListerRolesErrors[keyof ListerRolesErrors];

export type ListerRolesResponses = {
    /**
     * Les rôles.
     */
    200: Array<RoleDuClient>;
};

export type ListerRolesResponse = ListerRolesResponses[keyof ListerRolesResponses];

export type CreerRoleData = {
    body: RoleSaisi;
    path?: never;
    query?: never;
    url: '/api/roles';
};

export type CreerRoleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type CreerRoleError = CreerRoleErrors[keyof CreerRoleErrors];

export type CreerRoleResponses = {
    /**
     * Le rôle créé.
     */
    201: RoleCree;
};

export type CreerRoleResponse = CreerRoleResponses[keyof CreerRoleResponses];

export type SupprimerRoleData = {
    body?: never;
    path: {
        cle: string;
    };
    query?: never;
    url: '/api/roles/{cle}';
};

export type SupprimerRoleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type SupprimerRoleError = SupprimerRoleErrors[keyof SupprimerRoleErrors];

export type SupprimerRoleResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type SupprimerRoleResponse = SupprimerRoleResponses[keyof SupprimerRoleResponses];

export type ModifierRoleData = {
    body: RoleSaisi;
    path: {
        cle: string;
    };
    query?: never;
    url: '/api/roles/{cle}';
};

export type ModifierRoleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ModifierRoleError = ModifierRoleErrors[keyof ModifierRoleErrors];

export type ModifierRoleResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type ModifierRoleResponse = ModifierRoleResponses[keyof ModifierRoleResponses];
