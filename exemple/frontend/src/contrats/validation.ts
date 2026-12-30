// Types issus de contrats/validation.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

export type Circuits = {
    circuits: Array<CircuitDuModule>;
    /**
     * Les rôles à choisir dans une étape. Vide si la personne ne règle aucun circuit.
     */
    roles: Array<Decideur>;
};

export type CircuitDuModule = {
    /**
     * À donner aux autres adresses de ce contrat.
     */
    module: string;
    /**
     * Nom du module, comme « Dépenses ».
     */
    titre: string;
    /**
     * Nom du champ qui choisit les étapes, comme « Montant ».
     */
    champ: string;
    /**
     * Les valeurs de ce champ. null s'il s'agit d'une somme d'argent.
     */
    choix: Array<Choix> | null;
    /**
     * Nom de la somme d'argent qui compte en plus du choix, comme « Montant ». Chaque choix a alors ses limites. null si un seul champ choisit les étapes.
     */
    somme: string | null;
    /**
     * Champs de fichiers qu'une étape peut exiger, comme « Devis ». Un champ réservé à un droit n'y est pas.
     */
    documents: Array<Choix>;
    /**
     * 0 si personne ne l'a encore réglé. Rien ne peut alors être envoyé.
     */
    version: number;
    tranches: Array<Tranche>;
    /**
     * Nom de chaque rôle et de chaque personne cités dans les étapes.
     */
    noms: Array<Decideur>;
    /**
     * Les étapes que l'application donnerait aujourd'hui, si le client l'acceptait. null si c'est déjà pareil, ou si elle ne propose rien pour ce module.
     */
    propose: CircuitPropose | null;
};

export type CircuitPropose = {
    /**
     * Vide si un rôle manque.
     */
    tranches: Array<Tranche>;
    /**
     * Nom de chaque rôle cité dans ces étapes.
     */
    noms: Array<Decideur>;
    /**
     * Vrai si ce circuit n'a jamais eu ces étapes-là. Faux si le client les a eues, puis changées, ou si un rôle manque.
     */
    nouveau: boolean;
    /**
     * Rôles que ces étapes demandent, et que le client a supprimés.
     */
    absents: Array<string>;
};

export type Choix = {
    valeur: string;
    nom: string;
};

/**
 * Une somme d'argent qui choisit les étapes, en plus d'un choix.
 */
export type Somme = {
    /**
     * Son nom, comme « Montant ».
     */
    champ: string;
    /**
     * null si elle n'est pas remplie.
     */
    valeur: string | null;
};

export type CircuitSaisi = {
    /**
     * Version que la page montrait. 0 pour un premier réglage.
     */
    version: number;
    tranches: Array<Tranche>;
};

/**
 * Les étapes d'une partie des éléments.
 */
export type Tranche = {
    /**
     * Montant jusqu'où elle vaut, compris. null pour la dernière, qui vaut pour tout ce qui dépasse, et pour une liste de choix seule. Avec un choix et une somme, les parties d'un même choix se suivent, et sa dernière est null.
     */
    jusqu_a: string | null;
    /**
     * Pour une liste de choix, celui à qui elle vaut. null pour un montant.
     */
    valeur: string | null;
    etapes: Array<Etape>;
};

/**
 * Un accord à obtenir. Celui d'une seule personne suffit.
 */
export type Etape = {
    /**
     * Ce que la page en dit, comme « Comptabilité ».
     */
    nom: string;
    /**
     * Clés des rôles qui décident.
     */
    roles: Array<string>;
    /**
     * Personnes qui décident, en plus des rôles.
     */
    comptes: Array<string>;
    /**
     * Vrai si un rôle ne décide que pour son équipe.
     */
    meme_equipe: boolean;
    /**
     * Ce que peut faire une personne sur ce qu'elle a saisi elle-même : jamais décider, décider si personne d'autre ne le peut, ou décider jusqu'à « plafond ».
     */
    sa_saisie: 'jamais' | 'seule' | 'plafond';
    plafond: string | null;
    /**
     * Champ de fichiers qui doit en contenir un avant l'envoi. null si l'étape n'en exige pas.
     */
    document: string | null;
};

export type Personnes = {
    total: number;
    pages: number;
    elements: Array<Personne>;
};

export type Personne = {
    id: string;
    /**
     * Vide si la personne ne l'a pas encore donné.
     */
    nom: string;
    email: string;
};

export type Decideur = {
    /**
     * Clé du rôle, ou identifiant du compte.
     */
    id: string;
    nom: string;
};

export type Remplacements = {
    /**
     * Vrai si un circuit, ou une demande en cours, désigne la personne. Se faire remplacer lui sert donc.
     */
    peut_decider: boolean;
    /**
     * Vrai si elle peut faire remplacer n'importe qui.
     */
    tous: boolean;
    elements: Array<Remplacement>;
};

export type Remplacement = {
    id: string;
    /**
     * Personne absente.
     */
    absent: Decideur;
    /**
     * Personne qui décide à sa place.
     */
    remplacant: Decideur;
    moi: PlaceDansUnRemplacement;
    du: string;
    /**
     * Moment où cela s'arrête, exclu.
     */
    jusqu_a: string;
    /**
     * Nom de qui l'a demandé.
     */
    choisi_par: string | null;
    /**
     * Modules où la personne absente décide, et que son remplaçant n'a pas le droit de voir. Il n'y décidera pas.
     */
    ne_voit_pas: Array<string>;
    /**
     * Modules où la personne absente décide, et où son remplaçant ne voit que ce que son équipe a ajouté. Il ne décidera que pour elle.
     */
    voit_son_equipe: Array<string>;
};

/**
 * Ce que la personne connectée est dans ce remplacement.
 */
export type PlaceDansUnRemplacement = 'absent' | 'remplacant' | 'aucun';

export type RemplacementSaisi = {
    /**
     * Personne absente. null pour soi-même.
     */
    absent: string | null;
    remplacant: string;
    /**
     * Premier moment, dans un an au plus.
     */
    du: string;
    /**
     * Moment où cela s'arrête, exclu. Un an après « du », au plus.
     */
    jusqu_a: string;
};

export type EssaiSaisi = {
    /**
     * Le circuit à essayer, enregistré ou non.
     */
    tranches: Array<Tranche>;
    /**
     * Un montant, ou l'un des choix.
     */
    valeur: string;
    /**
     * La somme, si le circuit suit un choix et une somme. null pour un élément qui n'en a pas : refusé si les étapes de ce choix en dépendent.
     */
    montant?: string | null;
    /**
     * Personne qui saisirait et enverrait l'élément. null pour soi-même.
     */
    compte: string | null;
};

export type EtapeEssayee = {
    nom: string;
    /**
     * Celles qui pourraient décider, cinq au plus.
     */
    personnes: Array<string>;
    /**
     * Combien elles sont. 0, la demande resterait bloquée à cette étape.
     */
    nombre: number;
};

export type VersionDuCircuit = {
    numero: number;
    tranches: Array<Tranche>;
    noms: Array<Decideur>;
    suivi: Suivi;
};

export type ElementDansSonCircuit = {
    etat: EtatDeLElement;
    /**
     * Version de l'élément. L'envoi la donne, et part avec ce qui est montré ici.
     */
    version: number;
    /**
     * Nom du champ qui choisit les étapes, comme « Montant ».
     */
    champ: string;
    /**
     * Ce montant, ou le nom de ce choix. null s'il n'est pas rempli.
     */
    valeur: string | null;
    /**
     * Vrai pour un choix, faux pour une somme d'argent.
     */
    choix: boolean;
    /**
     * La somme qui compte en plus du choix. null si un seul champ choisit.
     */
    somme: Somme | null;
    /**
     * Vrai si cette somme est vide alors que les étapes en dépendent : l'envoi serait refusé.
     */
    somme_a_remplir: boolean;
    /**
     * Documents à joindre avant l'envoi. Vide si l'élément n'est pas en préparation.
     */
    manquants: Array<DocumentManquant>;
    /**
     * Vrai si la personne peut l'envoyer maintenant.
     */
    peut_envoyer: boolean;
    /**
     * Ses 20 dernières demandes, la plus récente d'abord.
     */
    demandes: Array<Demande>;
};

export type DocumentManquant = {
    /**
     * Nom du champ à remplir, comme « Devis ».
     */
    nom: string;
    /**
     * Étape qui l'exige.
     */
    etape: string;
};

export type EtatDeLElement = 'en_preparation' | 'a_valider' | 'validee' | 'refusee';

export type DemandesListe = {
    /**
     * Nombre de demandes qui attendent la personne, 1000 au plus.
     */
    total: number;
    pages: number;
    elements: Array<DemandeEnAttente>;
};

export type Blocages = {
    etapes: Array<EtapeBloquee>;
    /**
     * Les plus anciennes demandes bloquées, 20 au plus, parmi celles dont la personne voit l'élément.
     */
    demandes: Array<DemandeEnAttente>;
    /**
     * Combien sont bloquées parmi les 1000 plus anciennes en cours, visibles ou non.
     */
    nombre: number;
};

export type EtapeBloquee = {
    /**
     * Nom du module.
     */
    titre: string;
    etape: string;
    /**
     * Personnes dont la saisie resterait bloquée, cinq au plus. Vide si personne ne peut valider, qui que soit l'auteur.
     */
    auteurs: Array<string>;
    /**
     * Combien elles sont.
     */
    nombre: number;
    /**
     * Personnes que l'étape nomme, et qui ne peuvent pas se connecter.
     */
    partis: Array<string>;
};

export type DemandeEnAttente = {
    id: string;
    /**
     * Nom du module.
     */
    titre: string;
    /**
     * Page du module, comme « /depenses/ ».
     */
    adresse: string;
    element: string;
    /**
     * Nom de l'élément à l'envoi.
     */
    nom: string;
    /**
     * Nom du champ qui a choisi les étapes, comme « Montant ».
     */
    champ: string;
    /**
     * Son montant, ou le nom de son choix.
     */
    valeur: string;
    /**
     * Faux si « valeur » est une somme d'argent.
     */
    choix: boolean;
    /**
     * La somme qui a compté en plus du choix, ou null.
     */
    somme: Somme | null;
    /**
     * Nom de l'étape en cours.
     */
    etape: string;
    envoyee_le: string;
    /**
     * Nom de qui l'a envoyée. null si l'application a agi seule.
     */
    envoyee_par: string | null;
    /**
     * Nom de la personne absente à la place de qui elle déciderait, ou null.
     */
    remplace: string | null;
};

export type Demande = {
    id: string;
    titre: string;
    adresse: string;
    element: string;
    nom: string;
    champ: string;
    valeur: string;
    choix: boolean;
    somme: Somme | null;
    etat: Etat;
    /**
     * Numéro de l'étape en cours, ou de la dernière. À rendre avec sa décision.
     */
    etape: number;
    /**
     * Nom de chaque étape, dans l'ordre.
     */
    etapes: Array<string>;
    /**
     * Personnes qui peuvent décider maintenant, cinq au plus. Un remplaçant y est écrit « Awa (pour Mariam) ». Vide hors de « a_valider ».
     */
    attend: Array<string>;
    /**
     * Combien elles sont. 0 pour une demande « a_valider » veut dire qu'elle est bloquée.
     */
    nombre: number;
    envoyee_le: string;
    envoyee_par: string | null;
    /**
     * Ce qui a été décidé, dans l'ordre.
     */
    decisions: Array<Decision>;
    /**
     * Ce que la personne peut faire maintenant.
     */
    gestes: Array<Geste>;
    /**
     * Pourquoi elle ne peut pas décider, si la demande est à valider.
     */
    refus: string | null;
    /**
     * Nom de la personne absente à la place de qui elle déciderait, ou null.
     */
    remplace: string | null;
};

export type Geste = 'valide' | 'renvoie' | 'refuse' | 'reprend' | 'rouvre';

export type Etat = 'a_valider' | 'validee' | 'refusee' | 'renvoyee' | 'reprise' | 'rouverte';

/**
 * Ce que répond une personne dont l'étape attend la décision.
 */
export type Reponse = 'valide' | 'renvoie' | 'refuse';

export type Decision = {
    etape: number;
    geste: Geste;
    motif: string | null;
    le: string;
    par: string | null;
    /**
     * Nom de la personne absente qu'elle remplaçait, ou null.
     */
    a_la_place_de: string | null;
};

export type DecisionSaisie = {
    geste: Reponse;
    /**
     * Numéro de l'étape que la personne a sous les yeux.
     */
    etape: number;
    /**
     * Pourquoi. Obligatoire pour renvoyer et refuser.
     */
    motif: string | null;
};

export type Reouverture = {
    /**
     * État de la demande que la personne a sous les yeux.
     */
    etat: Etat;
    /**
     * Numéro de l'étape qu'elle a sous les yeux.
     */
    etape: number;
    motif: string;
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

/**
 * Qui a ajouté un élément, qui l'a changé en dernier, qui l'a supprimé, et quand. La base l'écrit elle-même : aucune demande ne peut le donner.
 */
export type Suivi = {
    /**
     * Date de l'ajout. null pour un élément d'avant ce suivi.
     */
    ajoute_le: string | null;
    /**
     * Nom de qui l'a ajouté. null si l'application a agi seule, ou si on ne le sait pas.
     */
    ajoute_par: string | null;
    /**
     * Date du dernier changement. null s'il n'y en a pas eu.
     */
    modifie_le: string | null;
    /**
     * Nom de qui l'a fait. null si l'application a agi seule.
     */
    modifie_par: string | null;
    /**
     * Date de la suppression. null hors de la corbeille.
     */
    supprime_le: string | null;
    /**
     * Nom de qui l'a supprimé. null si l'application a agi seule.
     */
    supprime_par: string | null;
    /**
     * Date à partir de laquelle il ne pourra plus revenir. null hors de la corbeille.
     */
    efface_le: string | null;
    /**
     * Qui l'a ajouté, vu de la personne connectée : elle-même, une personne de ses équipes, ou une autre. Vide pour qui n'a aucun droit limité : la réponse est alors la même pour tous, comme avant les portées. « equipe » n'est dit qu'à qui a un droit limité à son équipe. Il n'est pas obligatoire ici pour que les tests d'un module écrits avant lui restent justes.
     */
    a_qui?: 'moi' | 'equipe' | 'autre' | null;
};

/**
 * Table du module, comme « depenses ».
 */
export type Module = string;

export type Element = string;

export type Demande2 = string;

export type Remplacement2 = string;

export type ListerLesCircuitsData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/validation/circuits';
};

export type ListerLesCircuitsErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesCircuitsError = ListerLesCircuitsErrors[keyof ListerLesCircuitsErrors];

export type ListerLesCircuitsResponses = {
    /**
     * Un circuit par module, dans l'ordre des modules. Aucun si elle n'en règle pas.
     */
    200: Circuits;
};

export type ListerLesCircuitsResponse = ListerLesCircuitsResponses[keyof ListerLesCircuitsResponses];

export type ChercherDecideursData = {
    body?: never;
    path?: never;
    query?: {
        /**
         * Mots du nom ou de l'adresse. Accents et majuscules ne comptent pas.
         */
        recherche?: string;
        page?: number;
        nombre?: number;
    };
    url: '/api/validation/decideurs';
};

export type ChercherDecideursErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChercherDecideursError = ChercherDecideursErrors[keyof ChercherDecideursErrors];

export type ChercherDecideursResponses = {
    /**
     * Une page, par nom. Jamais un compte désactivé.
     */
    200: Personnes;
};

export type ChercherDecideursResponse = ChercherDecideursResponses[keyof ChercherDecideursResponses];

export type ListerLesRemplacementsData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/validation/remplacements';
};

export type ListerLesRemplacementsErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesRemplacementsError = ListerLesRemplacementsErrors[keyof ListerLesRemplacementsErrors];

export type ListerLesRemplacementsResponses = {
    /**
     * Les remplacements, le premier à commencer d'abord.
     */
    200: Remplacements;
};

export type ListerLesRemplacementsResponse = ListerLesRemplacementsResponses[keyof ListerLesRemplacementsResponses];

export type ChoisirUnRemplacantData = {
    body: RemplacementSaisi;
    path?: never;
    query?: never;
    url: '/api/validation/remplacements';
};

export type ChoisirUnRemplacantErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ChoisirUnRemplacantError = ChoisirUnRemplacantErrors[keyof ChoisirUnRemplacantErrors];

export type ChoisirUnRemplacantResponses = {
    /**
     * Le remplacement.
     */
    201: Remplacement;
};

export type ChoisirUnRemplacantResponse = ChoisirUnRemplacantResponses[keyof ChoisirUnRemplacantResponses];

export type RetirerUnRemplacantData = {
    body?: never;
    path: {
        id: string;
    };
    query?: never;
    url: '/api/validation/remplacements/{id}';
};

export type RetirerUnRemplacantErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RetirerUnRemplacantError = RetirerUnRemplacantErrors[keyof RetirerUnRemplacantErrors];

export type RetirerUnRemplacantResponses = {
    /**
     * Il est retiré.
     */
    204: void;
};

export type RetirerUnRemplacantResponse = RetirerUnRemplacantResponses[keyof RetirerUnRemplacantResponses];

export type ReglerCircuitData = {
    body: CircuitSaisi;
    path: {
        /**
         * Table du module, comme « depenses ».
         */
        module: string;
    };
    query?: never;
    url: '/api/validation/circuits/{module}';
};

export type ReglerCircuitErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ReglerCircuitError = ReglerCircuitErrors[keyof ReglerCircuitErrors];

export type ReglerCircuitResponses = {
    /**
     * Le circuit, tel qu'il vaut maintenant.
     */
    200: CircuitDuModule;
};

export type ReglerCircuitResponse = ReglerCircuitResponses[keyof ReglerCircuitResponses];

export type EssayerCircuitData = {
    body: EssaiSaisi;
    path: {
        /**
         * Table du module, comme « depenses ».
         */
        module: string;
    };
    query?: never;
    url: '/api/validation/circuits/{module}/essai';
};

export type EssayerCircuitErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type EssayerCircuitError = EssayerCircuitErrors[keyof EssayerCircuitErrors];

export type EssayerCircuitResponses = {
    /**
     * Les étapes, dans l'ordre.
     */
    200: Array<EtapeEssayee>;
};

export type EssayerCircuitResponse = EssayerCircuitResponses[keyof EssayerCircuitResponses];

export type ListerLesVersionsDuCircuitData = {
    body?: never;
    path: {
        /**
         * Table du module, comme « depenses ».
         */
        module: string;
    };
    query?: never;
    url: '/api/validation/circuits/{module}/versions';
};

export type ListerLesVersionsDuCircuitErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ListerLesVersionsDuCircuitError = ListerLesVersionsDuCircuitErrors[keyof ListerLesVersionsDuCircuitErrors];

export type ListerLesVersionsDuCircuitResponses = {
    /**
     * Les versions.
     */
    200: Array<VersionDuCircuit>;
};

export type ListerLesVersionsDuCircuitResponse = ListerLesVersionsDuCircuitResponses[keyof ListerLesVersionsDuCircuitResponses];

export type LireLeCircuitDeLElementData = {
    body?: never;
    path: {
        /**
         * Table du module, comme « depenses ».
         */
        module: string;
        element: string;
    };
    query?: never;
    url: '/api/validation/elements/{module}/{element}';
};

export type LireLeCircuitDeLElementErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireLeCircuitDeLElementError = LireLeCircuitDeLElementErrors[keyof LireLeCircuitDeLElementErrors];

export type LireLeCircuitDeLElementResponses = {
    /**
     * Son état, et ses demandes.
     */
    200: ElementDansSonCircuit;
};

export type LireLeCircuitDeLElementResponse = LireLeCircuitDeLElementResponses[keyof LireLeCircuitDeLElementResponses];

export type EnvoyerPourValidationData = {
    body?: never;
    path: {
        /**
         * Table du module, comme « depenses ».
         */
        module: string;
        element: string;
    };
    query: {
        /**
         * Version de l'élément que la personne a sous les yeux.
         */
        version: number;
    };
    url: '/api/validation/elements/{module}/{element}';
};

export type EnvoyerPourValidationErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type EnvoyerPourValidationError = EnvoyerPourValidationErrors[keyof EnvoyerPourValidationErrors];

export type EnvoyerPourValidationResponses = {
    /**
     * La demande.
     */
    201: Demande;
};

export type EnvoyerPourValidationResponse = EnvoyerPourValidationResponses[keyof EnvoyerPourValidationResponses];

export type LireCeQuiAttendData = {
    body?: never;
    path?: never;
    query?: {
        page?: number;
        /**
         * Demandes d'une page. 1 suffit pour connaître le total.
         */
        nombre?: number;
    };
    url: '/api/validation/demandes';
};

export type LireCeQuiAttendErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireCeQuiAttendError = LireCeQuiAttendErrors[keyof LireCeQuiAttendErrors];

export type LireCeQuiAttendResponses = {
    /**
     * Une page, la plus ancienne demande d'abord.
     */
    200: DemandesListe;
};

export type LireCeQuiAttendResponse = LireCeQuiAttendResponses[keyof LireCeQuiAttendResponses];

export type LireLesBlocagesData = {
    body?: never;
    path?: never;
    query?: never;
    url: '/api/validation/blocages';
};

export type LireLesBlocagesErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireLesBlocagesError = LireLesBlocagesErrors[keyof LireLesBlocagesErrors];

export type LireLesBlocagesResponses = {
    /**
     * Les étapes et les demandes bloquées.
     */
    200: Blocages;
};

export type LireLesBlocagesResponse = LireLesBlocagesResponses[keyof LireLesBlocagesResponses];

export type LireLaDemandeData = {
    body?: never;
    path: {
        id: string;
    };
    query?: never;
    url: '/api/validation/demandes/{id}';
};

export type LireLaDemandeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type LireLaDemandeError = LireLaDemandeErrors[keyof LireLaDemandeErrors];

export type LireLaDemandeResponses = {
    /**
     * La demande.
     */
    200: Demande;
};

export type LireLaDemandeResponse = LireLaDemandeResponses[keyof LireLaDemandeResponses];

export type DeciderData = {
    body: DecisionSaisie;
    path: {
        id: string;
    };
    query?: never;
    url: '/api/validation/demandes/{id}/decision';
};

export type DeciderErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type DeciderError = DeciderErrors[keyof DeciderErrors];

export type DeciderResponses = {
    /**
     * La demande, après la décision.
     */
    200: Demande;
};

export type DeciderResponse = DeciderResponses[keyof DeciderResponses];

export type ReprendreLaDemandeData = {
    body?: never;
    path: {
        id: string;
    };
    query?: never;
    url: '/api/validation/demandes/{id}/reprise';
};

export type ReprendreLaDemandeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type ReprendreLaDemandeError = ReprendreLaDemandeErrors[keyof ReprendreLaDemandeErrors];

export type ReprendreLaDemandeResponses = {
    /**
     * La demande, reprise.
     */
    200: Demande;
};

export type ReprendreLaDemandeResponse = ReprendreLaDemandeResponses[keyof ReprendreLaDemandeResponses];

export type RouvrirLaDemandeData = {
    body: Reouverture;
    path: {
        id: string;
    };
    query?: never;
    url: '/api/validation/demandes/{id}/reouverture';
};

export type RouvrirLaDemandeErrors = {
    /**
     * Erreur.
     */
    default: Probleme;
};

export type RouvrirLaDemandeError = RouvrirLaDemandeErrors[keyof RouvrirLaDemandeErrors];

export type RouvrirLaDemandeResponses = {
    /**
     * La demande, rouverte.
     */
    200: Demande;
};

export type RouvrirLaDemandeResponse = RouvrirLaDemandeResponses[keyof RouvrirLaDemandeResponses];
