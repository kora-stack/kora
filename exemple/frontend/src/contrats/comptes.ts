// Types issus de contrats/comptes.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

/**
 * Prochaine étape avant de se servir de l'application : se connecter, donner le code du téléphone, activer la double authentification qu'un rôle exige, ou rien.
 */
export type CeQuiManque = 'connexion' | 'code' | 'protection' | 'rien';

export type SessionCourante = {
    manque: CeQuiManque;
    /**
     * Le compte, ou null tant que la connexion n'est pas complète.
     */
    compte: MonCompte | null;
    /**
     * La base de données est arrêtée : la personne garde ses droits, mais rien ne peut être enregistré.
     */
    secours: boolean;
    telephone?: Telephone | null;
};

/**
 * Ce que le développeur a réglé pour l'application installée, dans app/projet.py. Absent, elle est éteinte.
 */
export type Telephone = {
    /**
     * L'application peut s'installer, et ses menus sont en bas d'un téléphone.
     */
    installable: boolean;
    /**
     * Adresses des menus à mettre en bas, dans l'ordre. Vide, les premiers du menu.
     */
    menus: Array<string>;
};

/**
 * Le compte connecté.
 */
export type MonCompte = {
    /**
     * Son compte. Il ne change jamais, au contraire de l'adresse : c'est sous lui que la page range ce qu'elle garde dans le navigateur.
     */
    id: string;
    email: string;
    nom: string;
    /**
     * Noms de ses rôles, à montrer.
     */
    roles: Array<string>;
    /**
     * Droits que ses rôles donnent. La page s'en sert pour ne montrer que ce qui est permis ; l'API contrôle toujours.
     */
    droits: Array<string>;
    /**
     * Ceux de ces droits qui ne valent pas pour tous les éléments.
     */
    limites: Array<Limite>;
    /**
     * La double authentification est en place.
     */
    double_active: boolean;
    /**
     * Un de ses rôles l'exige, elle ne se retire pas.
     */
    double_obligatoire: boolean;
    /**
     * Codes de secours qui n'ont pas servi, ou null si la base est arrêtée.
     */
    codes_restants: number | null;
};

export type Identifiants = {
    email: string;
    mot_de_passe: string;
};

export type CodeSaisi = {
    /**
     * Six chiffres, ou un code de secours. Espaces et tirets sont ignorés.
     */
    code: string;
};

export type Preuve = {
    mot_de_passe: string;
};

export type NouveauMotDePasse = {
    /**
     * 12 caractères au moins. Un refus dit pourquoi.
     */
    mot_de_passe: string;
};

export type LienRecu = {
    jeton: string;
};

export type LienLu = {
    email: string;
    /**
     * Vide si la personne ne l'a pas encore donné.
     */
    nom: string;
};

export type Oubli = {
    /**
     * Vrai si l'application envoie le lien par e-mail.
     */
    par_courriel: boolean;
};

export type AdresseOubliee = {
    email: string;
};

export type EmploiDuLien = {
    jeton: string;
    nom: string;
    mot_de_passe: string;
};

/**
 * Un navigateur où l'on est connecté.
 */
export type Navigateur = {
    id: string;
    adresse: string;
    navigateur: string;
    cree_le: string;
    vue_le: string;
    /**
     * C'est celui d'où vient la demande.
     */
    courant: boolean;
};

export type ReglageDuTelephone = {
    /**
     * Image à scanner, écrite dans l'adresse elle-même. Elle contient le secret.
     */
    image: string;
    /**
     * Le même secret, à recopier si l'image ne se scanne pas.
     */
    secret: string;
};

export type CodesDeSecours = {
    codes: Array<string>;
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

export type SeDeconnecterData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/session';
};

export type SeDeconnecterErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type SeDeconnecterError = SeDeconnecterErrors[keyof SeDeconnecterErrors];

export type SeDeconnecterResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type SeDeconnecterResponse = SeDeconnecterResponses[keyof SeDeconnecterResponses];

export type LireSessionData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/session';
};

export type LireSessionErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireSessionError = LireSessionErrors[keyof LireSessionErrors];

export type LireSessionResponses = {
    /**
     * L'état de la connexion.
     */
    200: SessionCourante;
};

export type LireSessionResponse = LireSessionResponses[keyof LireSessionResponses];

export type SeConnecterData = {
    body: Identifiants;
    path?: never;
    query?: never;
    url: '/api/session';
};

export type SeConnecterErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type SeConnecterError = SeConnecterErrors[keyof SeConnecterErrors];

export type SeConnecterResponses = {
    /**
     * Le mot de passe est bon ; « manque » dit la suite.
     */
    200: SessionCourante;
};

export type SeConnecterResponse = SeConnecterResponses[keyof SeConnecterResponses];

export type DonnerCodeData = {
    body: CodeSaisi;
    path?: never;
    query?: never;
    url: '/api/session/code';
};

export type DonnerCodeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type DonnerCodeError = DonnerCodeErrors[keyof DonnerCodeErrors];

export type DonnerCodeResponses = {
    /**
     * La personne est connectée.
     */
    200: SessionCourante;
};

export type DonnerCodeResponse = DonnerCodeResponses[keyof DonnerCodeResponses];

export type ProuverIdentiteData = {
    body: Preuve;
    path?: never;
    query?: never;
    url: '/api/session/preuve';
};

export type ProuverIdentiteErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ProuverIdentiteError = ProuverIdentiteErrors[keyof ProuverIdentiteErrors];

export type ProuverIdentiteResponses = {
    /**
     * Les gestes sensibles sont permis pendant 15 minutes.
     */
    204: void;
};

export type ProuverIdentiteResponse = ProuverIdentiteResponses[keyof ProuverIdentiteResponses];

export type LireLienData = {
    body: LienRecu;
    path?: never;
    query?: never;
    url: '/api/liens/lecture';
};

export type LireLienErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireLienError = LireLienErrors[keyof LireLienErrors];

export type LireLienResponses = {
    /**
     * Le lien est valable.
     */
    200: LienLu;
};

export type LireLienResponse = LireLienResponses[keyof LireLienResponses];

export type EmployerLienData = {
    body: EmploiDuLien;
    path?: never;
    query?: never;
    url: '/api/liens/emploi';
};

export type EmployerLienErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type EmployerLienError = EmployerLienErrors[keyof EmployerLienErrors];

export type EmployerLienResponses = {
    /**
     * Le mot de passe est choisi ; « manque » dit la suite.
     */
    200: SessionCourante;
};

export type EmployerLienResponse = EmployerLienResponses[keyof EmployerLienResponses];

export type LireOubliData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/liens/oubli';
};

export type LireOubliErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireOubliError = LireOubliErrors[keyof LireOubliErrors];

export type LireOubliResponses = {
    /**
     * Ce que la page peut proposer.
     */
    200: Oubli;
};

export type LireOubliResponse = LireOubliResponses[keyof LireOubliResponses];

export type DemanderUnLienData = {
    body: AdresseOubliee;
    path?: never;
    query?: never;
    url: '/api/liens/oubli';
};

export type DemanderUnLienErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type DemanderUnLienError = DemanderUnLienErrors[keyof DemanderUnLienErrors];

export type DemanderUnLienResponses = {
    /**
     * La demande est prise. Si cette adresse a un compte, un e-mail part.
     */
    204: void;
};

export type DemanderUnLienResponse = DemanderUnLienResponses[keyof DemanderUnLienResponses];

export type ListerSessionsData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/compte/sessions';
};

export type ListerSessionsErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerSessionsError = ListerSessionsErrors[keyof ListerSessionsErrors];

export type ListerSessionsResponses = {
    /**
     * Les sessions ouvertes.
     */
    200: Array<Navigateur>;
};

export type ListerSessionsResponse = ListerSessionsResponses[keyof ListerSessionsResponses];

export type FermerSessionData = {
    body?: never;
    path: {
        session_id: string;
    };
    query?: never;
    url: '/api/compte/sessions/{session_id}';
};

export type FermerSessionErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type FermerSessionError = FermerSessionErrors[keyof FermerSessionErrors];

export type FermerSessionResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type FermerSessionResponse = FermerSessionResponses[keyof FermerSessionResponses];

export type ChangerMotDePasseData = {
    body: NouveauMotDePasse;
    path?: never;
    query?: never;
    url: '/api/compte/mot-de-passe';
};

export type ChangerMotDePasseErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChangerMotDePasseError = ChangerMotDePasseErrors[keyof ChangerMotDePasseErrors];

export type ChangerMotDePasseResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type ChangerMotDePasseResponse = ChangerMotDePasseResponses[keyof ChangerMotDePasseResponses];

export type RetirerDoubleData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/compte/double-authentification';
};

export type RetirerDoubleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RetirerDoubleError = RetirerDoubleErrors[keyof RetirerDoubleErrors];

export type RetirerDoubleResponses = {
    /**
     * C'est fait.
     */
    204: void;
};

export type RetirerDoubleResponse = RetirerDoubleResponses[keyof RetirerDoubleResponses];

export type PreparerDoubleData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/compte/double-authentification';
};

export type PreparerDoubleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type PreparerDoubleError = PreparerDoubleErrors[keyof PreparerDoubleErrors];

export type PreparerDoubleResponses = {
    /**
     * De quoi régler l'application du téléphone.
     */
    200: ReglageDuTelephone;
};

export type PreparerDoubleResponse = PreparerDoubleResponses[keyof PreparerDoubleResponses];

export type ActiverDoubleData = {
    body: CodeSaisi;
    path?: never;
    query?: never;
    url: '/api/compte/double-authentification/activation';
};

export type ActiverDoubleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ActiverDoubleError = ActiverDoubleErrors[keyof ActiverDoubleErrors];

export type ActiverDoubleResponses = {
    /**
     * Elle est active. Les codes de secours ne sont montrés qu'ici.
     */
    200: CodesDeSecours;
};

export type ActiverDoubleResponse = ActiverDoubleResponses[keyof ActiverDoubleResponses];

export type RefaireCodesData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/compte/double-authentification/codes';
};

export type RefaireCodesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RefaireCodesError = RefaireCodesErrors[keyof RefaireCodesErrors];

export type RefaireCodesResponses = {
    /**
     * Les nouveaux codes, montrés une seule fois.
     */
    200: CodesDeSecours;
};

export type RefaireCodesResponse = RefaireCodesResponses[keyof RefaireCodesResponses];
