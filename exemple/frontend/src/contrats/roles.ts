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
    /**
     * Portée la plus large que l'on peut donner : la sienne. « fixe » si ce droit ne se limite pas.
     */
    portee: 'fixe' | 'siennes' | 'equipe' | 'toutes';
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
     * Ceux de ces droits qui ne valent pas pour tous les éléments.
     */
    limites: Array<Limite>;
    /**
     * Personnes qui l'ont, même désactivées.
     */
    comptes: number;
    /**
     * Faux s'il est fourni, ou s'il a un droit que l'on n'a pas.
     */
    modifiable: boolean;
    /**
     * Numéro de sa dernière version. 0 pour un rôle fourni.
     */
    version: number;
    /**
     * Ce que l'application lui donnerait aujourd'hui, si le client l'acceptait. null si c'est déjà pareil, si elle ne propose rien pour lui, ou si vous ne pouvez pas le modifier.
     */
    propose: RolePropose | null;
};

export type RolePropose = {
    /**
     * Tous les droits proposés.
     */
    droits: Array<string>;
    /**
     * Ceux de ces droits qui ne vaudraient pas pour tous les éléments.
     */
    limites: Array<Limite>;
    /**
     * Vrai si ce rôle n'a jamais eu ces droits-là. Faux si le client les a eus, puis changés.
     */
    nouveau: boolean;
};

export type RoleSaisi = {
    nom: string;
    /**
     * Tous les droits du rôle. Ceux qui n'y sont pas lui sont retirés.
     */
    droits: Array<string>;
    /**
     * Portée des droits qui ne valent pas pour tous les éléments. Sans ce champ, les limites déjà posées restent.
     */
    limites?: Array<Limite> | null;
};

export type RoleModifie = {
    nom: string;
    /**
     * Tous les droits du rôle. Ceux qui n'y sont pas lui sont retirés.
     */
    droits: Array<string>;
    /**
     * Portée des droits qui ne valent pas pour tous les éléments. Sans ce champ, les limites déjà posées restent.
     */
    limites?: Array<Limite> | null;
    /**
     * Version que la page montrait. Si quelqu'un a changé le rôle depuis, rien n'est fait. Sans ce champ, rien n'est comparé.
     */
    version?: number | null;
};

export type DroitPerdu = {
    /**
     * Ce que le droit permet, à montrer.
     */
    phrase: string;
    /**
     * Éléments pour lesquels ces personnes auraient encore ce droit. « rien » : elles le perdraient.
     */
    reste: 'rien' | 'siennes' | 'equipe';
    /**
     * Cinq au plus de ceux qui le perdraient, par ordre alphabétique.
     */
    noms: Array<string>;
    /**
     * Combien le perdraient. Un compte désactivé n'est pas compté.
     */
    nombre: number;
    /**
     * La personne connectée en fait partie.
     */
    moi: boolean;
    /**
     * Après, seuls les administrateurs l'auraient encore.
     */
    administrateurs_seuls: boolean;
};

export type VersionDuRole = {
    numero: number;
    nom: string;
    /**
     * Noms de ses droits. L'un d'eux a pu disparaître de l'application depuis.
     */
    droits: Array<string>;
    /**
     * Ceux de ces droits qui ne valaient pas pour tous les éléments.
     */
    limites: Array<Limite>;
    /**
     * Vide pour un rôle créé avant que ses versions soient gardées.
     */
    le: string | null;
    /**
     * Nom de qui l'a enregistrée. Vide si l'application a agi seule.
     */
    auteur: string | null;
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
 * Un droit qui ne vaut pas pour tous les éléments.
 */
export type Limite = {
    /**
     * Nom du droit, comme « factures.lire ».
     */
    droit: string;
    /**
     * « siennes » : les éléments que la personne a ajoutés. « equipe » : aussi ceux des personnes qui partagent une équipe avec elle.
     */
    portee: 'siennes' | 'equipe';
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
    body: RoleModifie;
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

export type PrevoirRoleData = {
    body: RoleSaisi;
    path: {
        cle: string;
    };
    query?: never;
    url: '/api/roles/{cle}/apercu';
};

export type PrevoirRoleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type PrevoirRoleError = PrevoirRoleErrors[keyof PrevoirRoleErrors];

export type PrevoirRoleResponses = {
    /**
     * Les droits que quelqu'un perdrait. Aucun si le changement n'enlève rien.
     */
    200: Array<DroitPerdu>;
};

export type PrevoirRoleResponse = PrevoirRoleResponses[keyof PrevoirRoleResponses];

export type ListerLesVersionsData = {
    body?: never;
    path: {
        cle: string;
    };
    query?: never;
    url: '/api/roles/{cle}/versions';
};

export type ListerLesVersionsErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesVersionsError = ListerLesVersionsErrors[keyof ListerLesVersionsErrors];

export type ListerLesVersionsResponses = {
    /**
     * Les versions.
     */
    200: Array<VersionDuRole>;
};

export type ListerLesVersionsResponse = ListerLesVersionsResponses[keyof ListerLesVersionsResponses];
