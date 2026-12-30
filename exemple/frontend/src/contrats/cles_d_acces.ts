// Types issus de contrats/cles_d_acces.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type DefiASigner = {
    defi: string;
    /**
     * Nom du serveur. La clé ne sert qu'à lui.
     */
    domaine: string;
    /**
     * Numéros des clés permises. Vide si l'appareil choisit parmi les siennes.
     */
    cles: Array<string>;
};

export type CleACreer = {
    defi: string;
    domaine: string;
    /**
     * Nom de l'application, que l'appareil montre.
     */
    application: string;
    /**
     * Numéro du compte, que l'appareil range avec la clé.
     */
    personne: string;
    email: string;
    nom: string;
    /**
     * Sortes de signature acceptées, de la préférée à la dernière (numéros COSE).
     */
    algorithmes: Array<number>;
    /**
     * Clés que la personne a déjà. Un appareil qui en tient une n'en crée pas d'autre.
     */
    deja: Array<string>;
};

export type CreationDeCle = {
    /**
     * Nom de la clé, pour la reconnaître dans la liste.
     */
    nom: string;
    /**
     * Ce que le navigateur a signé, dont le défi et l'adresse de la page.
     */
    client: string;
    /**
     * La clé publique et son numéro, écrits par l'appareil.
     */
    attestation: string;
};

export type SignatureDeCle = {
    /**
     * Numéro de la clé employée.
     */
    cle: string;
    /**
     * Ce que le navigateur a signé, dont le défi et l'adresse de la page.
     */
    client: string;
    /**
     * Ce que l'appareil a signé, dont la vérification de la personne.
     */
    appareil: string;
    signature: string;
    /**
     * Numéro du compte rangé avec la clé, si l'appareil le donne.
     */
    personne: string | null;
};

export type CleDAcces = {
    id: string;
    nom: string;
    /**
     * Nom du serveur où elle a été créée.
     */
    domaine: string;
    /**
     * Elle marche à l'adresse où la page est ouverte.
     */
    ici: boolean;
    cree_le: string;
    /**
     * Date de sa dernière utilisation, ou null.
     */
    employee_le: string | null;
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

/**
 * Prochaine étape avant de se servir de l'application : se connecter, donner le code du téléphone, activer la double authentification qu'un rôle exige, ou rien.
 */
export type CeQuiManque = 'connexion' | 'code' | 'protection' | 'rien';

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

export type DemanderUnDefiData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/session/cle';
};

export type DemanderUnDefiErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type DemanderUnDefiError = DemanderUnDefiErrors[keyof DemanderUnDefiErrors];

export type DemanderUnDefiResponses = {
    /**
     * Le défi. « cles » est vide, car l'appareil propose lui-même les siennes.
     */
    200: DefiASigner;
};

export type DemanderUnDefiResponse = DemanderUnDefiResponses[keyof DemanderUnDefiResponses];

export type SeConnecterAvecUneCleData = {
    body: SignatureDeCle;
    path?: never;
    query?: never;
    url: '/api/session/cle';
};

export type SeConnecterAvecUneCleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type SeConnecterAvecUneCleError = SeConnecterAvecUneCleErrors[keyof SeConnecterAvecUneCleErrors];

export type SeConnecterAvecUneCleResponses = {
    /**
     * La personne est connectée ; « manque » dit la suite.
     */
    200: SessionCourante;
};

export type SeConnecterAvecUneCleResponse = SeConnecterAvecUneCleResponses[keyof SeConnecterAvecUneCleResponses];

export type DemanderUnDefiDePreuveData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/session/preuve/cle';
};

export type DemanderUnDefiDePreuveErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type DemanderUnDefiDePreuveError = DemanderUnDefiDePreuveErrors[keyof DemanderUnDefiDePreuveErrors];

export type DemanderUnDefiDePreuveResponses = {
    /**
     * Le défi, et les clés de la personne. Sans clé, elle redonne son mot de passe.
     */
    200: DefiASigner;
};

export type DemanderUnDefiDePreuveResponse = DemanderUnDefiDePreuveResponses[keyof DemanderUnDefiDePreuveResponses];

export type ProuverAvecUneCleData = {
    body: SignatureDeCle;
    path?: never;
    query?: never;
    url: '/api/session/preuve/cle';
};

export type ProuverAvecUneCleErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ProuverAvecUneCleError = ProuverAvecUneCleErrors[keyof ProuverAvecUneCleErrors];

export type ProuverAvecUneCleResponses = {
    /**
     * Les gestes sensibles sont permis pendant 15 minutes.
     */
    204: void;
};

export type ProuverAvecUneCleResponse = ProuverAvecUneCleResponses[keyof ProuverAvecUneCleResponses];

export type ListerLesClesDAccesData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/compte/cles';
};

export type ListerLesClesDAccesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesClesDAccesError = ListerLesClesDAccesErrors[keyof ListerLesClesDAccesErrors];

export type ListerLesClesDAccesResponses = {
    /**
     * Les clés, la plus ancienne d'abord.
     */
    200: Array<CleDAcces>;
};

export type ListerLesClesDAccesResponse = ListerLesClesDAccesResponses[keyof ListerLesClesDAccesResponses];

export type AjouterCleDAccesData = {
    body: CreationDeCle;
    path?: never;
    query?: never;
    url: '/api/compte/cles';
};

export type AjouterCleDAccesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type AjouterCleDAccesError = AjouterCleDAccesErrors[keyof AjouterCleDAccesErrors];

export type AjouterCleDAccesResponses = {
    /**
     * La clé, prête à servir.
     */
    200: CleDAcces;
};

export type AjouterCleDAccesResponse = AjouterCleDAccesResponses[keyof AjouterCleDAccesResponses];

export type PreparerCleDAccesData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/compte/cles/defi';
};

export type PreparerCleDAccesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type PreparerCleDAccesError = PreparerCleDAccesErrors[keyof PreparerCleDAccesErrors];

export type PreparerCleDAccesResponses = {
    /**
     * Ce que l'appareil doit savoir.
     */
    200: CleACreer;
};

export type PreparerCleDAccesResponse = PreparerCleDAccesResponses[keyof PreparerCleDAccesResponses];

export type RetirerCleDAccesData = {
    body?: never;
    path: {
        cle_id: string;
    };
    query?: never;
    url: '/api/compte/cles/{cle_id}';
};

export type RetirerCleDAccesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RetirerCleDAccesError = RetirerCleDAccesErrors[keyof RetirerCleDAccesErrors];

export type RetirerCleDAccesResponses = {
    /**
     * La clé n'ouvre plus rien.
     */
    204: void;
};

export type RetirerCleDAccesResponse = RetirerCleDAccesResponses[keyof RetirerCleDAccesResponses];
