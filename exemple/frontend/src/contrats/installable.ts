// Types issus de contrats/installable.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type MonIdentite = {
    /**
     * Nom sous l'icône.
     */
    nom: string;
    /**
     * Adresse de l'icône. Elle change avec l'image.
     */
    image: string;
    /**
     * Quand ce client a mis la sienne. Vide, c'est celle du projet.
     */
    change_le: string | null;
};

/**
 * « petite » : 192 points de côté. « grande » : 512. « pleine » : sans coin vide, pour Android qui la découpe en rond. « apple » : pour un iPhone, sur fond blanc.
 */
export type FormeDIcone = 'petite' | 'grande' | 'pleine' | 'apple';

export type Icone = {
    src: string;
    sizes: string;
    type: 'image/png';
    purpose: 'any' | 'maskable';
};

export type Manifeste = {
    id: string;
    name: string;
    short_name: string;
    lang: string;
    start_url: string;
    scope: string;
    /**
     * « standalone » : sa propre fenêtre. « browser » : la fonction est éteinte.
     */
    display: 'standalone' | 'browser';
    background_color: string;
    theme_color: string;
    icons: Array<Icone>;
};

/**
 * Le contenu du fichier, tel quel. Son genre est lu dedans, et non dans « content-type ».
 */
export type Fichier = unknown;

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

export type LireLeManifesteData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/installable/manifeste';
};

export type LireLeManifesteErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireLeManifesteError = LireLeManifesteErrors[keyof LireLeManifesteErrors];

export type LireLeManifesteResponses = {
    /**
     * Le manifeste, au sens de la norme « Web Application Manifest ».
     */
    200: Manifeste;
};

export type LireLeManifesteResponse = LireLeManifesteResponses[keyof LireLeManifesteResponses];

export type LireUneIconeData = {
    body?: never;
    path: {
        /**
         * Usage de l'icône.
         */
        forme: FormeDIcone;
    };
    query?: never;
    url: '/api/installable/icones/{forme}';
};

export type LireUneIconeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireUneIconeError = LireUneIconeErrors[keyof LireUneIconeErrors];

export type LireUneIconeResponses = {
    /**
     * L'icône.
     */
    200: Blob | File;
};

export type LireUneIconeResponse = LireUneIconeResponses[keyof LireUneIconeResponses];

export type LireLeVeilleurData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/installable/veilleur.js';
};

export type LireLeVeilleurErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireLeVeilleurError = LireLeVeilleurErrors[keyof LireLeVeilleurErrors];

export type LireLeVeilleurResponses = {
    /**
     * Le programme.
     */
    200: Blob | File;
};

export type LireLeVeilleurResponse = LireLeVeilleurResponses[keyof LireLeVeilleurResponses];

export type RetirerMonIconeData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/installable/icone';
};

export type RetirerMonIconeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RetirerMonIconeError = RetirerMonIconeErrors[keyof RetirerMonIconeErrors];

export type RetirerMonIconeResponses = {
    /**
     * Ce que reçoivent maintenant les appareils.
     */
    200: MonIdentite;
};

export type RetirerMonIconeResponse = RetirerMonIconeResponses[keyof RetirerMonIconeResponses];

export type LireMonIdentiteData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/installable/icone';
};

export type LireMonIdentiteErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireMonIdentiteError = LireMonIdentiteErrors[keyof LireMonIdentiteErrors];

export type LireMonIdentiteResponses = {
    /**
     * Ce que reçoivent maintenant les appareils.
     */
    200: MonIdentite;
};

export type LireMonIdentiteResponse = LireMonIdentiteResponses[keyof LireMonIdentiteResponses];

export type ChangerMonIconeData = {
    /**
     * Le contenu du fichier, tel quel. Son genre est lu dedans, et non dans « content-type ».
     */
    body: Fichier;
    path?: never;
    query?: never;
    url: '/api/installable/icone';
};

export type ChangerMonIconeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChangerMonIconeError = ChangerMonIconeErrors[keyof ChangerMonIconeErrors];

export type ChangerMonIconeResponses = {
    /**
     * Ce que reçoivent maintenant les appareils.
     */
    200: MonIdentite;
};

export type ChangerMonIconeResponse = ChangerMonIconeResponses[keyof ChangerMonIconeResponses];
