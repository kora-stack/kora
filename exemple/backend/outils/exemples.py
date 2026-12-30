"""Valeurs de démonstration, choisies d'après le nom et le type de chaque champ.

« Montant » reçoit une somme, « Téléphone » un numéro, « Échéance » une date proche. Tout est
inventé : aucun numéro n'est attribué, et les adresses finissent par « .test », que personne ne
peut acheter. La même demande donne toujours les mêmes valeurs, pour que deux captures d'écran se
ressemblent. Seules les dates suivent le jour où la commande est lancée.
"""

import datetime
import random
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from app.contacts import PAYS, CodePays, lire_un_telephone
from app.formes import numeroter_une_forme

LIGNES_AU_PLUS = 3
"""Lignes qu'un élément inventé reçoit, au plus : comme les billets d'une réservation."""

PRENOMS = (
    "Awa", "Koffi", "Aminata", "Yao", "Mariam", "Issa", "Adjoua", "Moussa", "Fatou", "Kouassi",
    "Thérèse", "Ibrahim", "Akissi", "Seydou", "Rokia", "Jean-Marc", "Nafissatou", "Didier",
)  # fmt: skip
NOMS = (
    "Koné", "Yao", "Traoré", "Kouamé", "Diallo", "N'Guessan", "Coulibaly", "Bamba", "Ouattara",
    "Touré", "Aka", "Cissé", "Konan", "Sangaré", "Gnagne", "Diabaté",
)  # fmt: skip
STRUCTURES = (
    "Clinique Sainte-Thérèse", "Pharmacie du Marché", "Garage Koffi et fils", "École Les Palmiers",
    "Boulangerie de la Gare", "Quincaillerie du Pont", "Hôtel des Lagunes", "Transports Bandama",
    "Coopérative de Daloa", "Imprimerie du Plateau", "Menuiserie Yao", "Librairie de l'Avenir",
    "Restaurant Chez Adjoua", "Laboratoire Espérance", "Pressing Deux Vallons", "Ferme du Comoé",
)  # fmt: skip
VILLES = (
    "Abidjan", "Bouaké", "Yamoussoukro", "Korhogo", "Daloa", "San-Pédro", "Man", "Gagnoa",
)  # fmt: skip
QUARTIERS = ("quartier Commerce", "rue du Marché", "avenue des Palmiers", "près de la gare")
OBJETS = (
    "Fournitures de bureau", "Entretien annuel", "Réparation de la climatisation",
    "Livraison du matériel", "Consultation de suivi", "Formation du personnel",
    "Location de la salle", "Remplacement des ampoules", "Contrôle technique",
)  # fmt: skip
PHRASES = (
    "Vu avec la personne au téléphone.", "À rappeler en début de semaine.",
    "Tout est en ordre, rien à signaler.", "Le document signé est dans le dossier.",
    "Préfère être jointe l'après-midi.", "Deuxième passage prévu le mois prochain.",
)  # fmt: skip

LIBELLES: Sequence[tuple[str, str]] = (
    (r"\be-?mails?\b|\bmails?\b|\bcourriels?\b", "courriel"),
    (r"\btelephones?\b|\btel\b|\bmobile\b|\bportable\b|\bwhatsapp\b", "telephone"),
    (r"\bprenoms?\b", "prenom"),
    (r"\bcode postal\b|\bboite postale\b|\bbp\b", "boite"),
    (
        r"\bnumero\b|\bn°|\bno\b|\breference\b|\bref\b|\bcode\b|\bmatricule\b"
        r"|\bimmatriculation\b",
        "numero",
    ),
    (r"\badresse\b|\bdomicile\b", "adresse"),
    (r"\bville\b|\bcommune\b|\blieu\b|\blocalite\b", "ville"),
    (
        r"\bobjet\b|\btitre\b|\bsujet\b|\bmotif\b|\bdesignation\b|\bintitule\b|\blibelle\b"
        r"|\bdescription\b",
        "objet",
    ),
    (r"\bnombre\b|\bquantite\b", "nombre"),
    (
        r"\bnoms?\b|\bclient|\bpatient|\bfournisseur|\bresponsable\b|\bcontact\b|\bmedecin\b"
        r"|\beleve\b|\bagent\b",
        "nom",
    ),
)
"""Ce que dit un libellé sans accents ni majuscules, et ce qu'il reçoit. Le premier trouvé compte :
« Numéro du client » est un numéro."""

CHOSES = re.compile(
    r"produit|article|piece|materiel|equipement|salle|chambre|service|categorie|stock|medicament"
    r"|vehicule|machine|formation|projet"
)
"""Éléments dont le « Nom » n'est pas celui d'une personne."""

PARTS = re.compile(r"marge|remise|reduction|rabais|taxe|\btva\b|avance|acompte|frais|penalite")
"""Sommes qui sont une petite part de la première. Une autre lui ressemble, comme un prix de vente
à côté d'un prix d'achat."""


@dataclass(frozen=True)
class Champ:
    """Un champ d'un module, tel que son module.json le décrit.

    Attributes:
        nom: Son nom dans le contrat.
        libelle: Son nom à l'écran.
        type: « texte », « argent », « date »… comme pour « kora module add ».
        facultatif: Vrai s'il peut rester vide.
        codes: Pour un choix, les valeurs que le contrat admet.
        cible: Pour un lien, l'identifiant du module désigné. Pour une personne, « A_CHOISIR »
            (outils/demo.py).
        element: Pour des lignes, le nom d'une seule, comme « un billet ». Leur type est « lignes ».
        champs: Pour des lignes, les champs de chacune.
        une_fois: Pour des lignes, le lien qui ne se choisit pas deux fois dans un élément.
        unite: Pour un nombre, ce qui se lit à côté, comme « kg ». Vide sans elle.
        unique: Vrai si deux éléments n'ont jamais la même valeur.
        minimum: Pour un nombre, le plus petit admis, comme « 36.5 ». Vide sans lui.
        maximum: Pour un nombre, le plus grand admis. Vide sans lui.
        pays: Pour un téléphone, le pays dont il suit la règle, comme « CI ».
        forme: Pour un texte, celle qu'il suit, comme « AA-000-AA ». Vide sans elle.
        suivie: Pour une date, le nom de celle qu'elle suit, comme « arrivee ». Vide sans elle.
        meme_jour: Vrai si ces deux dates peuvent être égales.
        finit: Vrai si elle finit une période : une séance dure deux heures, pas une semaine. Rien
            d'autre ne prend alors la même salle, et une longue période en priverait les suivantes.
    """

    nom: str
    libelle: str
    type: str
    facultatif: bool = False
    codes: Sequence[str] = ()
    cible: str = ""
    element: str = ""
    champs: Sequence[Champ] = ()
    une_fois: str = ""
    unite: str = ""
    unique: bool = False
    minimum: str = ""
    maximum: str = ""
    pays: CodePays | None = None
    forme: str = ""
    suivie: str = ""
    meme_jour: bool = False
    finit: bool = False


@dataclass
class Tirage:
    """Donne les valeurs d'un module, l'une après l'autre.

    Attributes:
        module: Identifiant du module. Il choisit la suite : ajouter un module ne change pas les
            valeurs des autres.
        element: Nom d'un élément, comme « une facture ».
        jour: Le jour autour duquel sont les dates.
        nombre: Combien d'éléments vont suivre. Leurs dates avancent sur trois mois, jusqu'à ce
            jour : le dernier ajouté est aussi le plus récent.
        deja: Combien d'exemples le module a déjà. Reprise en chemin, la commande tire ainsi une
            autre suite : la même redonnerait des couples déjà pris, comme un salarié et sa salle.
    """

    module: str
    element: str
    jour: datetime.date
    nombre: int = 40
    deja: int = 0
    _hasard: random.Random = field(init=False, repr=False)
    _somme: int = field(init=False, repr=False, default=0)
    _personnes: list[str] = field(init=False, repr=False, default_factory=list[str])

    def __post_init__(self) -> None:
        """Prépare la suite des valeurs."""
        # Rien de secret ici : la suite doit au contraire être la même chaque fois.
        suite = f"{self.module}.{self.deja}" if self.deja else self.module
        self._hasard = random.Random(suite)  # noqa: S311

    def element_numero(
        self,
        rang: int,
        champs: Sequence[Champ],
        liens: Mapping[str, Sequence[str]],
        essai: int = 0,
    ) -> dict[str, object]:
        """Remplit un élément.

        Args:
            rang: Son numéro, à partir de 1.
            champs: Champs du module.
            liens: Pour chaque module désigné, les identifiants de ses éléments. Un module vide ou
                absent laisse le champ vide.
            essai: Combien de fois cet élément a déjà été refusé. Il reçoit alors un autre numéro et
                un autre nom, peut-être déjà pris, et une date plus proche du jour.

        Returns:
            La saisie, telle que l'API la reçoit.
        """
        # La première personne d'un élément donne aussi son prénom et son courriel.
        personne = self._personne()
        self._personnes = []
        jours = 90 * (self.nombre - rang) // self.nombre
        debut = self.jour - datetime.timedelta(days=jours // (3**essai))
        rang += essai * self.nombre
        self._somme = 0
        valeurs = {
            champ.nom: self._valeur(champ, rang, personne, debut, liens)
            for champ in champs
            # PostgreSQL le donne : l'API refuserait qu'on le choisisse.
            if champ.type != "numero"
        }
        for champ in champs:
            self._apres(champ, rang, {c.nom: c for c in champs}, valeurs)
        return valeurs

    def _apres(
        self, champ: Champ, rang: int, champs: Mapping[str, Champ], valeurs: dict[str, object]
    ) -> None:
        """Retarde une date qui vient trop tôt après celle qu'elle suit : on ne part pas avant.

        Celle qui finit une période vient toujours peu après son début.

        Args:
            champ: Le champ. S'il ne suit rien, elle ne fait rien.
            rang: Numéro de l'élément.
            champs: Tous les champs, par nom.
            valeurs: Leurs valeurs. Celle du champ y est remplacée si elle vient trop tôt.
        """
        if not champ.suivie:
            return
        suivie = champs[champ.suivie]
        self._apres(suivie, rang, champs, valeurs)
        date, autre = valeurs[champ.nom], valeurs[champ.suivie]
        if not isinstance(date, str) or not isinstance(autre, str):
            return
        if not champ.finit and (date > autre or (champ.meme_jour and date == autre)):
            return
        moment = datetime.datetime.fromisoformat(autre)
        if champ.unique and not suivie.unique:
            # Loin après toutes les autres : le numéro de l'élément rend la date différente.
            jour = self.jour + datetime.timedelta(days=100 + rang)
            # Un jour de plus au moins : la date suivie est peut-être déjà plus loin.
            lendemain = moment + datetime.timedelta(days=1)
            moment = max(lendemain, datetime.datetime.combine(jour, moment.time()))
        elif champ.unique:
            moment += datetime.timedelta(days=1)
        elif champ.type == "date-heure":
            moment += datetime.timedelta(hours=self._hasard.randint(1, 3))
        else:
            moment += datetime.timedelta(days=self._hasard.randint(1, 5))
        valeurs[champ.nom] = moment.isoformat(timespec="minutes")[: len(autre)]

    def _personne(self) -> str:
        """Invente une personne.

        Returns:
            Son nom complet.
        """
        return f"{self._hasard.choice(PRENOMS)} {self._hasard.choice(NOMS)}"

    def _autre_personne(self, premiere: str) -> str:
        """Donne une personne à un champ : jamais deux fois la même dans un élément.

        Args:
            premiere: Celle de l'élément, pour le premier champ qui en demande une.

        Returns:
            Son nom complet. Un patient n'est pas son propre médecin.
        """
        nom = premiere
        while nom in self._personnes:
            nom = self._personne()
        self._personnes.append(nom)
        return nom

    def _valeur(
        self,
        champ: Champ,
        rang: int,
        personne: str,
        debut: datetime.date,
        liens: Mapping[str, Sequence[str]],
    ) -> object:
        """Choisit la valeur d'un champ.

        Args:
            champ: Le champ.
            rang: Numéro de l'élément.
            personne: Nom complet de la personne de cet élément.
            debut: Date de l'élément. Une échéance vient après.
            liens: Identifiants que les liens peuvent désigner.

        Returns:
            La valeur, en JSON. « null » pour un champ facultatif laissé vide, une liste vide pour
            un champ de fichiers.
        """
        if champ.type == "lignes":
            return self._lignes(champ, rang, debut, liens)
        if champ.type == "fichier":
            # Un exemple n'en joint aucun : inventé, un scan ne ressemblerait à rien.
            return list[str]()
        # Tiré même s'il ne sert pas : un champ devenu obligatoire ne décale pas la suite.
        vide = self._hasard.random() < 0.2
        cles = list(liens.get(champ.cible, ()))
        if champ.facultatif and (vide or (champ.cible and not cles)):
            return None
        hasard, dit = self._hasard, simplifier(champ.libelle)
        if champ.unique and champ.cible:
            return self._lien_unique(champ, rang, cles)
        if champ.minimum or champ.maximum:
            return self._entre_les_bornes(champ, dit, rang)
        if champ.unique:
            return self._unique(champ, dit, rang, personne, debut)
        match champ.type:
            case "entier":
                return self._entier(dit, champ.unite)
            case "nombre":
                return self._nombre(dit, champ.unite)
            case "argent":
                return f"{self._argent(dit)}.00"
            case "date":
                return self._date(dit, debut).isoformat()
            case "heure":
                return self._heure()
            case "date-heure":
                return f"{self._date(dit, debut).isoformat()}T{self._heure()}"
            case "oui-non":
                return hasard.random() < 0.6
            case "choix":
                return hasard.choice(list(champ.codes))
            case "choix-multiple":
                combien = hasard.randint(1, min(3, len(champ.codes)))
                coches = hasard.sample(list(champ.codes), combien)
                return [code for code in champ.codes if code in coches]
            case "lien" | "personne":
                return hasard.choice(cles) if cles else None
            case "texte-long":
                return "\n".join(hasard.sample(PHRASES, 2))
            case _:
                return self._texte(champ, dit, rang, personne, debut.year)

    def _lien_unique(self, champ: Champ, rang: int, cles: Sequence[str]) -> str | None:
        """Choisit ce que nul autre élément ne désigne : un salarié n'a qu'une fiche.

        Args:
            champ: Le lien, marqué « unique ».
            rang: Numéro de l'élément.
            cles: Ce qu'il peut désigner.

        Returns:
            Un identifiant, le suivant à chaque élément. Quand tous ont servi, None si le champ est
            facultatif ; sinon l'un d'eux, que l'API refuse.
        """
        if not cles or (champ.facultatif and rang > len(cles)):
            return None
        return cles[(rang - 1) % len(cles)]

    def _unique(
        self, champ: Champ, dit: str, rang: int, personne: str, debut: datetime.date
    ) -> object:
        """Choisit une valeur que nul autre élément n'a : elle suit le numéro de l'élément.

        Args:
            champ: Le champ, marqué « unique ».
            dit: Son libellé simplifié.
            rang: Numéro de l'élément.
            personne: Nom complet de la personne de cet élément.
            debut: Date de l'élément.

        Returns:
            La valeur, en JSON.
        """
        jour = (self.jour - datetime.timedelta(days=rang)).isoformat()
        match champ.type:
            case "entier":
                return rang
            case "nombre":
                return f"{rang // 10}.{rang % 10}"
            case "argent":
                return f"{rang * 500}.00"
            case "date":
                return jour
            case "date-heure":
                return f"{jour}T{self._heure()}"
            case _:
                texte = self._texte(champ, dit, rang, personne, debut.year)
                # Un numéro ou un courriel le porte déjà ; une ville ou un nom, non.
                propre = (
                    champ.pays
                    or champ.forme
                    or re.search(rf"(?<!\d)0*{rang}(?!\d)", texte.replace(" ", ""))
                )
                return texte if propre else f"{texte[:190]} {rang}"

    def _entre_les_bornes(self, champ: Champ, dit: str, rang: int) -> object:
        """Choisit un nombre que le minimum et le maximum de son champ admettent.

        Args:
            champ: Le champ, qui a l'un des deux ou les deux.
            dit: Son libellé simplifié.
            rang: Numéro de l'élément. Un champ unique le suit.

        Returns:
            Le nombre, en JSON : celui que le libellé suggère s'il est admis, sinon un autre.
        """
        bornes = [Decimal(borne) for borne in (champ.minimum, champ.maximum) if borne]
        # Autant de décimales que les bornes : 0,25 ne se compte pas en dixièmes.
        decimales = max(
            champ.type == "nombre", *(max(0, -int(b.as_tuple().exponent)) for b in bornes)
        )
        bas = int(bornes[0].scaleb(decimales)) if champ.minimum else None
        haut = int(bornes[-1].scaleb(decimales)) if champ.maximum else None
        # Large de cent, ou de cent mille pour une somme : de quoi tirer au sort sans l'autre borne.
        large = (100_000 if champ.type == "argent" else 100) * 10**decimales
        if champ.unique and bas is not None:
            # Avec un maximum, la suite reprend au début plutôt que de le dépasser.
            pas = bas + (rang - 1 if haut is None else (rang - 1) % (haut - bas + 1))
        elif champ.unique and haut is not None:
            pas = haut - rang + 1
        else:
            suggere = {
                "entier": lambda: str(self._entier(dit, champ.unite)),
                "nombre": lambda: self._nombre(dit, champ.unite),
            }.get(champ.type, lambda: str(self._argent(dit)))
            pas = int(Decimal(suggere()).scaleb(decimales))
            if (bas is not None and pas < bas) or (haut is not None and pas > haut):
                debut = bas if bas is not None else (haut or 0) - large
                pas = self._hasard.randint(debut, haut if haut is not None else debut + large)
        if champ.type == "entier":
            return pas
        nombre = Decimal(pas).scaleb(-decimales)
        return f"{nombre:.2f}" if champ.type == "argent" else f"{nombre:f}"

    def _lignes(
        self, champ: Champ, rang: int, debut: datetime.date, liens: Mapping[str, Sequence[str]]
    ) -> list[dict[str, object]]:
        """Remplit les lignes d'un élément, comme les billets d'une réservation.

        Args:
            champ: Ce qui les décrit.
            rang: Numéro de l'élément.
            debut: Date de l'élément, et de ses lignes.
            liens: Identifiants que leurs liens peuvent désigner.

        Returns:
            Les lignes, neuves. Aucune si un lien obligatoire n'a rien à désigner.
        """
        if any(c.cible and not c.facultatif and not liens.get(c.cible) for c in champ.champs):
            return []
        # Une suite à part : ajouter des lignes à un module ne change pas le reste de ses exemples.
        suite = f"{self.module}.{champ.nom}"
        nombre = random.Random(f"{suite}.{rang}").randint(1, LIGNES_AU_PLUS)  # noqa: S311
        premier = (rang - 1) * LIGNES_AU_PLUS + 1
        lignes = [
            {"id": None}
            | Tirage(f"{suite}.{n}", champ.element, debut, n).element_numero(n, champ.champs, liens)
            for n in range(premier, premier + nombre)
        ]
        if not champ.une_fois:
            return lignes
        # L'application refuserait un doublon : la première ligne de chacun suffit.
        return list({ligne[champ.une_fois]: ligne for ligne in reversed(lignes)}.values())[::-1]

    def _argent(self, dit: str) -> int:
        """Choisit une somme ronde.

        Args:
            dit: Libellé simplifié.

        Returns:
            La première d'un élément est son montant. Les suivantes en dépendent : une remise en est
            une petite part, un autre prix est un peu plus haut.
        """
        if self._somme:
            part = (5, 30) if PARTS.search(dit) else (110, 160)
            return max(500, self._somme * self._hasard.randint(*part) // 100 // 500 * 500)
        self._somme = self._hasard.randint(10, 400) * 500
        return self._somme

    def _nombre(self, dit: str, unite: str) -> str:
        """Choisit un nombre à virgule, avec une décimale.

        Args:
            dit: Libellé simplifié.
            unite: Son unité, ou un texte vide.

        Returns:
            Une température du corps, un petit pourcentage, une taille en mètres, sinon une mesure
            ordinaire, comme « 12.5 ».
        """
        moindre, plus_grand = 1, 90
        if unite.startswith("°") or "temperature" in dit:
            moindre, plus_grand = 36, 39
        elif unite == "%":
            moindre, plus_grand = 1, 30
        elif unite == "m":
            moindre, plus_grand = 1, 3
        dixiemes = self._hasard.randint(moindre * 10, plus_grand * 10)
        return f"{dixiemes // 10}.{dixiemes % 10}"

    def _entier(self, dit: str, unite: str = "") -> int:
        """Choisit un nombre entier.

        Args:
            dit: Libellé simplifié.
            unite: Son unité, ou un texte vide.

        Returns:
            Une année pour « Année », un âge pour « Âge », une durée ronde en minutes, sinon une
            petite quantité.
        """
        if unite in {"min", "minutes"}:
            return self._hasard.choice((15, 30, 45, 60))
        if re.search(r"\bannee\b", dit):
            return self.jour.year - self._hasard.randint(0, 5)
        if re.search(r"\bage\b", dit):
            return self._hasard.randint(18, 80)
        return self._hasard.randint(1, 40)

    def _date(self, dit: str, debut: datetime.date) -> datetime.date:
        """Choisit une date.

        Args:
            dit: Libellé simplifié.
            debut: Date de l'élément.

        Returns:
            Une naissance d'il y a longtemps, une échéance après le début, ou le début lui-même.
        """
        if re.search(r"naissance|\bnee?\b", dit):
            return self.jour - datetime.timedelta(days=self._hasard.randint(18 * 366, 80 * 365))
        if re.search(r"echeance|limite|\bfin\b|expir|livraison|retour|prochain", dit):
            return debut + datetime.timedelta(days=self._hasard.choice((15, 30, 45, 60)))
        return debut

    def _heure(self) -> str:
        """Choisit une heure, celle d'un lieu ouvert.

        Returns:
            Un quart d'heure rond, entre 8 h et 18 h 45, comme « 14:30 ».
        """
        return f"{self._hasard.randint(8, 18):02}:{self._hasard.choice((0, 15, 30, 45)):02}"

    def _texte(self, champ: Champ, dit: str, rang: int, personne: str, annee: int) -> str:
        """Choisit un texte d'une ligne.

        Args:
            champ: Le champ.
            dit: Son libellé simplifié.
            rang: Numéro de l'élément.
            personne: Nom complet de la personne de cet élément.
            annee: Celle de sa date.

        Returns:
            Le texte. Un libellé inconnu y est repris, avec le numéro de l'élément.
        """
        hasard = self._hasard
        if champ.forme:
            # Des sauts, pour que deux plaques ne se suivent pas. Ils sont d'un nombre premier : la
            # suite passe par toutes les valeurs avant d'en redonner une.
            return numeroter_une_forme(champ.forme, rang * 982_451_653)
        # Le type d'abord : un champ « Contact » de type « telephone » reçoit un numéro.
        genre = {"telephone": "telephone", "email": "courriel", "web": "web"}.get(
            champ.type
        ) or next((genre for motif, genre in LIBELLES if re.search(motif, dit)), "")
        match genre:
            case "courriel":
                nom = re.sub(r"[^a-z]+", ".", simplifier(personne)).strip(".")
                return f"{nom}{rang}@exemple.test"
            case "web":
                return f"https://exemple.test/{_initiales(self.element).lower()}/{rang}"
            case "telephone" if champ.pays:
                return _numero_de(champ.pays, rang)
            case "telephone":
                # « 00 » : aucun opérateur ne donne ces numéros.
                return f"00 00 00 {rang // 100:02d} {rang % 100:02d}"
            case "prenom":
                return personne.split(" ")[0]
            case "numero":
                return f"{_initiales(self.element)}-{annee}-{rang:03d}"
            case "adresse":
                return (
                    f"{hasard.randint(1, 80)}, {hasard.choice(QUARTIERS)}, {hasard.choice(VILLES)}"
                )
            case "boite":
                return f"BP {rang:03d}"
            case "ville":
                return hasard.choice(VILLES)
            case "nombre":
                return str(hasard.randint(1, 40))
            case "objet":
                return hasard.choice(OBJETS)
            case "nom":
                if dit == "nom" and CHOSES.search(simplifier(self.element)):
                    chose = self.element.split(" ", 1)[-1]
                    return f"{chose[:1].upper()}{chose[1:]} {rang}"[:200]
                # Un client ou un fournisseur est souvent une structure ; un patient, jamais.
                # Il y en a peu : un élément refusé, peut-être parce que le nom est déjà pris,
                # reçoit une personne.
                structure = re.search(r"client|fournisseur|societe|entreprise", self.module + dit)
                if structure and rang % 2 and rang <= self.nombre:
                    return hasard.choice(STRUCTURES)
                return self._autre_personne(personne)
            case _:
                return f"{champ.libelle} {rang}"[:200]


def simplifier(texte: str) -> str:
    """Retire d'un texte ses accents et ses majuscules.

    Args:
        texte: Le texte, comme « Échéance ».

    Returns:
        « echeance ».
    """
    separe = unicodedata.normalize("NFD", texte)
    return "".join(c for c in separe if not unicodedata.combining(c)).lower()


def _numero_de(pays: CodePays, rang: int) -> str:
    """Invente un numéro de téléphone d'un pays, que personne n'a.

    Args:
        pays: Le pays.
        rang: Numéro de l'élément, à la fin du téléphone.

    Returns:
        Le numéro, écrit comme l'API le garde. Il commence par des zéros, ce qu'aucun opérateur ne
        donne. Là où un 0 se retire après l'indicatif, il suit l'exemple du pays.
    """
    regle = PAYS[pays]
    chiffres = "0" * sum(regle.groupes[0])
    if regle.zero:
        chiffres = regle.exemple.replace(" ", "")[1:]
    return lire_un_telephone(f"+{regle.indicatif}{chiffres[:-4]}{rang % 10_000:04}", pays) or ""


def _initiales(element: str) -> str:
    """Donne le début des numéros d'un module.

    Args:
        element: Nom d'un élément, avec son article.

    Returns:
        « F » pour « une facture », « BDC » pour « un bon de commande ».
    """
    mots = re.findall(r"[a-z]+", simplifier(element))[1:]
    return "".join(mot[0] for mot in mots).upper()[:4] or "N"
