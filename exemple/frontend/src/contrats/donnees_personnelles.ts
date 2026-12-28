// Types issus de contrats/donnees_personnelles.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type PersonneCherchee = {
    /**
     * Un nom, un téléphone ou un e-mail. Tous les mots doivent être dans la fiche.
     */
    recherche: string;
};

export type FichesTrouvees = {
    /**
     * 50 au plus par module.
     */
    fiches: Array<FichePersonnelle>;
    /**
     * Noms des modules qui ont d'autres fiches. Un mot de plus les ferait paraître.
     */
    suites: Array<string>;
    /**
     * Noms des modules qui n'ont pas pu répondre. Rien ne dit que la personne n'y est pas.
     */
    absents: Array<string>;
    /**
     * Champs personnels que l'on n'a pas le droit de voir. Rien n'y a été cherché.
     */
    reserves: Array<string>;
};

export type FichePersonnelle = {
    /**
     * Table où est la fiche.
     */
    source: string;
    id: string;
    /**
     * Nom du module.
     */
    module: string;
    /**
     * Ce qui nomme la fiche. Null si l'on n'a pas le droit de le voir.
     */
    nom: string | null;
    /**
     * Vrai si elle est dans la corbeille.
     */
    supprimee: boolean;
    /**
     * Ses champs personnels remplis.
     */
    champs: Array<ChampPersonnel>;
    /**
     * Les fichiers joints à ses champs personnels.
     */
    fichiers: Array<FichierPersonnel>;
};

export type ChampPersonnel = {
    libelle: string;
    /**
     * La valeur, écrite comme on la lit.
     */
    valeur: string;
};

export type FichierPersonnel = {
    /**
     * Nom du champ.
     */
    libelle: string;
    /**
     * Nom du fichier.
     */
    nom: string;
};

export type FichesChoisies = {
    fiches: Array<FicheChoisie>;
};

export type FichesEffacees = {
    /**
     * Nombre de fiches vidées.
     */
    fiches: number;
    /**
     * Fichiers joints que le stockage n'a pas encore supprimés. Plus rien n'y mène, et l'application réessaie seule.
     */
    fichiers_restants: number;
};

export type FicheChoisie = {
    source: string;
    id: string;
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

export type ChercherUnePersonneData = {
    body: PersonneCherchee;
    path?: never;
    query?: never;
    url: '/api/donnees-personnelles/recherche';
};

export type ChercherUnePersonneErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChercherUnePersonneError = ChercherUnePersonneErrors[keyof ChercherUnePersonneErrors];

export type ChercherUnePersonneResponses = {
    /**
     * Les fiches trouvées.
     */
    200: FichesTrouvees;
};

export type ChercherUnePersonneResponse = ChercherUnePersonneResponses[keyof ChercherUnePersonneResponses];

export type RemettreLesDonneesData = {
    body: FichesChoisies;
    path?: never;
    query?: never;
    url: '/api/donnees-personnelles/dossier';
};

export type RemettreLesDonneesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RemettreLesDonneesError = RemettreLesDonneesErrors[keyof RemettreLesDonneesErrors];

export type RemettreLesDonneesResponses = {
    /**
     * Une page à lire, les mêmes données pour un autre logiciel, et les fichiers joints.
     */
    200: Blob | File;
};

export type RemettreLesDonneesResponse = RemettreLesDonneesResponses[keyof RemettreLesDonneesResponses];

export type EffacerUnePersonneData = {
    body: FichesChoisies;
    path?: never;
    query?: never;
    url: '/api/donnees-personnelles/effacement';
};

export type EffacerUnePersonneErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type EffacerUnePersonneError = EffacerUnePersonneErrors[keyof EffacerUnePersonneErrors];

export type EffacerUnePersonneResponses = {
    /**
     * Les fiches sont vidées.
     */
    200: FichesEffacees;
};

export type EffacerUnePersonneResponse = EffacerUnePersonneResponses[keyof EffacerUnePersonneResponses];
