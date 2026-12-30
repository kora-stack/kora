// Types issus de contrats/commun.yaml : modifiez le contrat, pas ce fichier, puis
// lancez « kora gen ».
export type ClientOptions = {
    baseUrl: `${string}://${string}` | (string & {});
};

/**
 * « a4 » : la feuille de bureau. « recu » : le rouleau de 80 mm d'une imprimante de caisse.
 */
export type Papier = 'a4' | 'recu';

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
 * Ce qu'un champ accepte, à demander avant d'envoyer un fichier.
 */
export type ReglesDeFichier = {
    /**
     * Octets acceptés pour chaque fichier.
     */
    taille: number;
    /**
     * Fichiers acceptés dans ce champ.
     */
    nombre: number;
    /**
     * Genres acceptés.
     */
    genres: Array<GenreAccepte>;
};

/**
 * Un genre de fichier.
 */
export type GenreAccepte = {
    /**
     * Son nom pour une personne, comme « image JPEG ».
     */
    nom: string;
    /**
     * Son nom pour un navigateur.
     */
    mime: string;
    /**
     * Fins de nom qui lui vont, comme « .jpg ».
     */
    extensions: Array<string>;
};

/**
 * Un élément dans l'arbre de son module, avec de quoi savoir s'il s'ouvre.
 */
export type Branche = {
    /**
     * Son identifiant.
     */
    id: string;
    /**
     * Ce qui le nomme.
     */
    nom: string;
    /**
     * Combien d'éléments en dépendent directement, parmi ceux que la personne peut voir.
     */
    dependants: number;
};

/**
 * Un étage de l'arbre d'un module, page par page, dans l'ordre des noms ou des numéros.
 */
export type Arbre = {
    /**
     * Nombre d'éléments de cet étage, toutes pages comprises.
     */
    total: number;
    /**
     * Nombre de pages. 0 si l'étage est vide.
     */
    pages: number;
    elements: Array<Branche>;
};

/**
 * Ce que la page veut dans un fichier Excel.
 */
export type DemandeDExport = {
    /**
     * Les mots cherchés dans la liste. Vide, tous les éléments que la personne peut voir.
     */
    recherche: string;
};

/**
 * Ce qui ne va pas dans un fichier Excel, et où.
 */
export type RefusDImport = {
    /**
     * Nom de la feuille.
     */
    feuille: string;
    /**
     * Numéro de la ligne, comme le tableur le montre. Vide si toute la feuille est en cause.
     */
    ligne: number | null;
    /**
     * Titre de la colonne, s'il y en a une en cause.
     */
    colonne: string | null;
    /**
     * Ce qui ne va pas, et quoi y écrire.
     */
    raison: string;
};

/**
 * Ce que donnerait l'import d'un fichier Excel. Rien n'est encore enregistré.
 */
export type ControleDImport = {
    /**
     * Éléments qui peuvent être ajoutés.
     */
    prets: number;
    /**
     * Éléments qui ont au moins un refus.
     */
    a_corriger: number;
    /**
     * Les premiers refus, dans l'ordre du fichier. S'il y en a un seul, rien ne peut être ajouté.
     */
    refus: Array<RefusDImport>;
    /**
     * Nombre de refus, y compris ceux qui ne sont pas donnés.
     */
    refus_en_tout: number;
    /**
     * Ce qu'il vaut mieux savoir avant de dire oui, comme un nom qui existe déjà.
     */
    remarques: Array<string>;
};

/**
 * Un import terminé.
 */
export type ImportFait = {
    /**
     * Nombre d'éléments ajoutés.
     */
    ajoutes: number;
};

/**
 * Un fichier joint à un élément, sans son contenu.
 */
export type FichierJoint = {
    /**
     * Son identifiant, à donner au champ qui le reçoit.
     */
    id: string;
    /**
     * Son nom, dont la fin dit toujours son vrai genre.
     */
    nom: string;
    /**
     * Son type, lu dans son contenu, comme « application/pdf ».
     */
    genre: string;
    /**
     * Sa taille, en octets.
     */
    taille: number;
    /**
     * Vrai si le navigateur sait le montrer ; sinon, il se télécharge.
     */
    montrable: boolean;
};

/**
 * Nom du fichier, codé comme dans une adresse. Un en-tête n'admet pas les accents.
 */
export type NomDuFichier = string;

/**
 * Identifiant du fichier.
 */
export type Fichier = string;

/**
 * Papier du document. Absent, c'est celui que le module a choisi.
 */
export type Papier2 = Papier;

/**
 * Le contenu du fichier, tel quel. Son genre est lu dedans, et non dans « content-type ».
 */
export type Fichier2 = Blob | File;

/**
 * Un fichier Excel « .xlsx », tel quel. 5 Mo au plus.
 */
export type ClasseurExcel = Blob | File;
