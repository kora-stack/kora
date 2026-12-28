// Types issus de contrats/utilisateurs.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type Utilisateurs = {
    /**
     * Nombre de personnes trouvées, toutes pages comprises.
     */
    total: number;
    /**
     * Nombre de pages. 0 si personne n'est trouvé.
     */
    pages: number;
    elements: Array<Utilisateur>;
};

/**
 * Invité : la personne n'a pas encore de mot de passe. Bloqué : trop d'échecs, il lui faut un nouveau lien.
 */
export type EtatDuCompte = 'invite' | 'actif' | 'bloque' | 'desactive';

export type Utilisateur = {
    id: string;
    email: string;
    /**
     * Vide si la personne ne l'a pas encore donné.
     */
    nom: string;
    /**
     * Ses rôles, dans l'ordre où elle les a reçus. Leurs droits s'ajoutent.
     */
    roles: Array<RoleADonner>;
    etat: EtatDuCompte;
    /**
     * La double authentification est en place.
     */
    double_active: boolean;
    /**
     * C'est la personne qui demande.
     */
    moi: boolean;
    /**
     * Faux si elle a des droits que l'on n'a pas.
     */
    modifiable: boolean;
};

export type RoleADonner = {
    cle: string;
    nom: string;
};

export type Invitation = {
    email: string;
    /**
     * Clés de tous les rôles à donner, au moins un.
     */
    roles: Array<string>;
};

export type ChangementDeRoles = {
    /**
     * Clés de tous les rôles à donner, au moins un. Un autre est retiré.
     */
    roles: Array<string>;
    /**
     * Clés des rôles que la page montrait. S'ils ont changé depuis, rien n'est fait : un rôle donné entre-temps par quelqu'un d'autre serait retiré sans que personne ne le voie. Sans ce champ, rien n'est comparé.
     */
    avant?: Array<string> | null;
};

export type Activation = {
    actif: boolean;
};

/**
 * Lien montré une seule fois.
 */
export type LienAEnvoyer = {
    email: string;
    /**
     * S'ajoute à l'adresse de l'application. Il contient le jeton.
     */
    chemin: string;
    expire_le: string;
    /**
     * Vrai s'il part aussi par e-mail à cette personne. Faux pour un téléphone perdu, ou si l'application n'a pas de boîte d'envoi ou de domaine : il est alors à envoyer autrement.
     */
    envoye: boolean;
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

export type Compte = string;

export type ListerUtilisateursData = {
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
        /**
         * Nombre d'éléments d'une page.
         */
        nombre?: number;
    };
    url: '/api/utilisateurs';
};

export type ListerUtilisateursErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerUtilisateursError = ListerUtilisateursErrors[keyof ListerUtilisateursErrors];

export type ListerUtilisateursResponses = {
    /**
     * La page demandée. Vide si elle vient après la dernière.
     */
    200: Utilisateurs;
};

export type ListerUtilisateursResponse = ListerUtilisateursResponses[keyof ListerUtilisateursResponses];

export type InviterUtilisateurData = {
    body: Invitation;
    path?: never;
    query?: never;
    url: '/api/utilisateurs';
};

export type InviterUtilisateurErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type InviterUtilisateurError = InviterUtilisateurErrors[keyof InviterUtilisateurErrors];

export type InviterUtilisateurResponses = {
    /**
     * Le lien à lui envoyer.
     */
    201: LienAEnvoyer;
};

export type InviterUtilisateurResponse = InviterUtilisateurResponses[keyof InviterUtilisateurResponses];

export type ListerLesRolesADonnerData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/utilisateurs/roles';
};

export type ListerLesRolesADonnerErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesRolesADonnerError = ListerLesRolesADonnerErrors[keyof ListerLesRolesADonnerErrors];

export type ListerLesRolesADonnerResponses = {
    /**
     * Les rôles qui ne donnent aucun droit que l'on n'a pas.
     */
    200: Array<RoleADonner>;
};

export type ListerLesRolesADonnerResponse = ListerLesRolesADonnerResponses[keyof ListerLesRolesADonnerResponses];

export type ChangerRolesData = {
    body: ChangementDeRoles;
    path: {
        compte_id: string;
    };
    query?: never;
    url: '/api/utilisateurs/{compte_id}/roles';
};

export type ChangerRolesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChangerRolesError = ChangerRolesErrors[keyof ChangerRolesErrors];

export type ChangerRolesResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type ChangerRolesResponse = ChangerRolesResponses[keyof ChangerRolesResponses];

export type ActiverUtilisateurData = {
    body: Activation;
    path: {
        compte_id: string;
    };
    query?: never;
    url: '/api/utilisateurs/{compte_id}/actif';
};

export type ActiverUtilisateurErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ActiverUtilisateurError = ActiverUtilisateurErrors[keyof ActiverUtilisateurErrors];

export type ActiverUtilisateurResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type ActiverUtilisateurResponse = ActiverUtilisateurResponses[keyof ActiverUtilisateurResponses];

export type RefaireLienData = {
    body?: never;
    path: {
        compte_id: string;
    };
    query?: never;
    url: '/api/utilisateurs/{compte_id}/lien';
};

export type RefaireLienErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RefaireLienError = RefaireLienErrors[keyof RefaireLienErrors];

export type RefaireLienResponses = {
    /**
     * Le lien à envoyer.
     */
    201: LienAEnvoyer;
};

export type RefaireLienResponse = RefaireLienResponses[keyof RefaireLienResponses];

export type DepannerUtilisateurData = {
    body?: never;
    path: {
        compte_id: string;
    };
    query?: never;
    url: '/api/utilisateurs/{compte_id}/depannage';
};

export type DepannerUtilisateurErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type DepannerUtilisateurError = DepannerUtilisateurErrors[keyof DepannerUtilisateurErrors];

export type DepannerUtilisateurResponses = {
    /**
     * Le lien à envoyer.
     */
    201: LienAEnvoyer;
};

export type DepannerUtilisateurResponse = DepannerUtilisateurResponses[keyof DepannerUtilisateurResponses];
