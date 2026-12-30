"""Règles d'un circuit de validation : quelles étapes, qui décide, et sur sa propre saisie.

Rien ici ne lit la base : « demandes.py » donne ce qu'il y a lu.

Example:
    Jusqu'à 100 000 F, la caisse. Au-delà, la comptabilité, puis Mariam::

        regles = (
            Tranche((Etape("Caisse", roles=("caisse",)),), jusqu_a=Decimal(100_000)),
            Tranche((
                Etape("Comptabilité", roles=("comptabilite",)),
                Etape("Direction", comptes=(mariam.id,)),
            )),
        )
        choisir(regles, Decimal(800_000))  # Comptabilité, puis Direction

    Selon un choix et un montant, les limites d'un même choix se suivent::

        regles = (
            Tranche((caisse,), jusqu_a=Decimal(500_000), valeur="Materiel"),
            Tranche((caisse, direction), valeur="Materiel"),
            Tranche((direction,), valeur="Voyage"),
        )
        choisir(regles, "Materiel", Decimal(800_000))  # Caisse, puis Direction
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import islice
from typing import Any, Literal, NamedTuple
from uuid import UUID

from pydantic import TypeAdapter

from app.base.portees import EQUIPE, TOUTES, Portee
from app.saisie import Controle

ETAPES_MAX = 10
"""Étapes d'une tranche, au plus. Au-delà, personne ne sait plus où en est sa demande."""

_QUELQU_UN = UUID(int=0)
"""Le compte de personne : une personne quelconque, dont seules comptent les équipes."""

type SaSaisie = Literal["jamais", "seule", "plafond"]
"""Ce qu'une étape permet à qui a saisi l'élément."""

JAMAIS: SaSaisie = "jamais"
"""L'auteur ne décide jamais sur sa propre saisie."""

SEULE: SaSaisie = "seule"
"""Il décide si personne d'autre ne le peut."""

PLAFOND: SaSaisie = "plafond"
"""Il décide jusqu'à un montant."""

type Valeur = Decimal | str
"""Ce que contient le champ qui choisit les étapes : un montant, ou un choix d'une liste."""


@dataclass(frozen=True, slots=True)
class Etape:
    """Un accord à obtenir. Celui d'une seule personne suffit.

    Attributes:
        nom: Ce que la page en dit, comme « Comptabilité ».
        roles: Clés des rôles qui décident.
        comptes: Personnes qui décident, en plus des rôles.
        meme_equipe: Vrai si un rôle ne décide que pour son équipe : le chef de chaque service,
            pour le sien. Une personne nommée n'est pas limitée.
        sa_saisie: Ce qu'elle permet à l'auteur : JAMAIS, SEULE ou PLAFOND.
        plafond: Pour PLAFOND seulement, le montant jusqu'où l'auteur décide.
        document: Champ de fichiers qui doit en contenir un, comme « devis ». None si l'étape n'en
            exige pas. Il est demandé à l'envoi : l'élément ne change plus ensuite.
    """

    nom: str
    roles: tuple[str, ...] = ()
    comptes: tuple[UUID, ...] = ()
    meme_equipe: bool = False
    sa_saisie: SaSaisie = JAMAIS
    plafond: Decimal | None = None
    document: str | None = None


@dataclass(frozen=True, slots=True)
class Tranche:
    """Les étapes d'une partie des éléments.

    Attributes:
        etapes: Les étapes, l'une après l'autre.
        jusqu_a: Montant jusqu'où cette tranche vaut, compris. None pour tout ce qui dépasse.
        valeur: Pour une liste de choix, celui à qui elle vaut. Avec « jusqu_a » aussi, elle vaut
            pour ce choix, jusqu'à ce montant.
    """

    etapes: tuple[Etape, ...]
    jusqu_a: Decimal | None = None
    valeur: str | None = None


type Regles = tuple[Tranche, ...]
"""Un circuit entier. Les montants y vont du plus petit au plus grand, pour chaque choix."""


@dataclass(frozen=True, slots=True)
class Personne:
    """Ce qu'il faut savoir d'une personne pour dire si elle décide.

    Attributes:
        compte: Son compte.
        roles: Clés de ses rôles.
        equipes: Ses équipes.
        voit: Éléments du module qu'elle peut voir, ou None si elle n'en voit aucun.
    """

    compte: UUID
    roles: frozenset[str]
    equipes: frozenset[UUID]
    voit: Portee | None


class Suppleance(NamedTuple):
    """Un remplacement en cours.

    Attributes:
        absent: Compte de la personne absente.
        remplacant: Compte de celle qui décide à sa place.
        choisi_par: Compte de qui l'a choisie. None si c'est l'application.
    """

    absent: UUID
    remplacant: UUID
    choisi_par: UUID | None


_REGLES = TypeAdapter[Regles](Regles)
_ETAPES = TypeAdapter[tuple[Etape, ...]](tuple[Etape, ...])


def ecrire(regles: Regles) -> list[dict[str, Any]]:
    """Met un circuit en JSON, pour la base. Les montants y sont des textes : rien n'est arrondi.

    Args:
        regles: Le circuit.

    Returns:
        Ses tranches.
    """
    return _REGLES.dump_python(regles, mode="json")


def lire(ecrites: object) -> Regles:
    """Relit un circuit écrit par « ecrire ».

    Args:
        ecrites: Ce que la base a gardé.

    Returns:
        Le circuit.
    """
    return _REGLES.validate_python(ecrites)


def ecrire_les_etapes(etapes: tuple[Etape, ...]) -> list[dict[str, Any]]:
    """Met des étapes en JSON, pour la demande qui les garde.

    Args:
        etapes: Les étapes.

    Returns:
        Les mêmes, dans le même ordre.
    """
    return _ETAPES.dump_python(etapes, mode="json")


def lire_les_etapes(ecrites: object) -> tuple[Etape, ...]:
    """Relit des étapes écrites par « ecrire_les_etapes ».

    Args:
        ecrites: Ce que la base a gardé.

    Returns:
        Les étapes.
    """
    return _ETAPES.validate_python(ecrites)


def choisir(
    regles: Regles, valeur: Valeur, montant: Decimal | None = None
) -> tuple[Etape, ...] | None:
    """Dit par quelles étapes passe un élément.

    Args:
        regles: Le circuit.
        valeur: Son montant ou son choix. Un montant négatif compte comme le même, positif : un
            remboursement de 800 000 F n'est pas une petite somme.
        montant: Si le circuit suit un choix et un montant, ce montant. « valeur » est le choix.

    Returns:
        Les étapes, ou None si le circuit ne dit rien de cette valeur.
    """
    choix = valeur if isinstance(valeur, str) else None
    somme = montant if isinstance(valeur, str) else valeur
    for tranche in regles:
        # Une tranche qui nomme un choix ne dit rien d'un montant seul, ni l'inverse : le module a
        # changé de champ. S'il suit les deux depuis peu, une tranche sans choix vaut pour tous.
        if tranche.valeur != choix and (tranche.valeur is not None or somme is None):
            continue
        # Sans montant à comparer, seule la dernière convient : la plus exigeante.
        if tranche.jusqu_a is None or (somme is not None and abs(somme) <= tranche.jusqu_a):
            return tranche.etapes
    return None


def exiger_la_somme(regles: Regles, choix: str) -> bool:
    """Dit si un élément doit avoir une somme pour que l'on sache qui le valide.

    À l'école, un achat a des limites, et une sortie n'a pas de prix : sans cette question, la
    personne écrirait un faux zéro pour pouvoir envoyer la sortie.

    Args:
        regles: Un circuit qui suit un choix et une somme.
        choix: Le choix de l'élément.

    Returns:
        Vrai si ce choix a une limite, ou si l'une de ses étapes laisse l'auteur décider jusqu'à un
        montant. Vrai aussi pour des règles d'avant le choix, qui ne suivent que la somme.
    """
    return any(
        tranche.valeur is None
        or tranche.jusqu_a is not None
        or any(etape.sa_saisie == PLAFOND for etape in tranche.etapes)
        for tranche in regles
        if tranche.valeur in (None, choix)
    )


def exiger(etapes: Iterable[Etape]) -> dict[str, str]:
    """Réunit les documents que des étapes exigent.

    Args:
        etapes: Les étapes, dans l'ordre.

    Returns:
        Pour chaque champ de fichiers exigé, le nom de la première étape qui le demande.
    """
    exiges: dict[str, str] = {}
    for etape in etapes:
        if etape.document is not None:
            exiges.setdefault(etape.document, etape.nom)
    return exiges


def controler(
    regles: Regles,
    *,
    choix: Collection[str] | None,
    somme: bool = False,
    documents: Collection[str] = (),
) -> None:
    """Refuse un circuit qui bloquerait, ou qui ne dirait pas ce que l'on croit.

    Ne contrôle pas que les rôles et les personnes existent : la base seule le sait.

    Args:
        regles: Le circuit.
        choix: Valeurs du champ qui choisit les étapes. None s'il s'agit d'un montant.
        somme: Vrai si un montant compte aussi, en plus du choix.
        documents: Champs de fichiers qu'une étape peut exiger.

    Raises:
        SaisieRefuseeError: Il ne convient pas. Chaque refus porte sa place, comme
            « tranches.0.etapes.1.nom ».
    """
    controle = Controle()
    montant = choix is None or somme
    if not regles:
        controle.refuser("tranches", "Dites qui valide.")
    vues: set[str] = set()
    precedent = Decimal(0)
    for rang, tranche in enumerate(regles):
        ici = f"tranches.{rang}"
        # Avec un choix et un montant, les limites d'un même choix se suivent.
        continue_la_precedente = rang > 0 and (
            choix is None or (somme and tranche.valeur == regles[rang - 1].valeur)
        )
        if choix is None:
            if tranche.valeur is not None:
                controle.refuser(f"{ici}.valeur", "Ce circuit suit un montant.")
        elif not tranche.valeur:
            controle.refuser(f"{ici}.valeur", "Ce champ est obligatoire.")
        elif tranche.valeur not in choix:
            controle.refuser(f"{ici}.valeur", "Ce choix n'existe pas, ou plus.")
        elif tranche.valeur in vues and not continue_la_precedente:
            controle.refuser(f"{ici}.valeur", "Ce choix est déjà réglé plus haut.")
        else:
            vues.add(tranche.valeur)
        if montant:
            if not continue_la_precedente:
                precedent = Decimal(0)
            derniere = rang == len(regles) - 1 or (
                choix is not None and regles[rang + 1].valeur != tranche.valeur
            )
            if derniere and tranche.jusqu_a is not None:
                controle.refuser(
                    f"{ici}.jusqu_a", "La dernière ligne vaut pour tout ce qui dépasse."
                )
            elif not derniere and (tranche.jusqu_a is None or tranche.jusqu_a <= precedent):
                controle.refuser(f"{ici}.jusqu_a", "Un montant plus grand que le précédent.")
            controle.argent(f"{ici}.jusqu_a", tranche.jusqu_a)
            precedent = tranche.jusqu_a or precedent
        elif tranche.jusqu_a is not None:
            controle.refuser(f"{ici}.jusqu_a", "Ce circuit suit une liste de choix.")
        if not 0 < len(tranche.etapes) <= ETAPES_MAX:
            controle.refuser(f"{ici}.etapes", f"De 1 à {ETAPES_MAX} étapes.")
        for numero, etape in enumerate(tranche.etapes):
            place = f"{ici}.etapes.{numero}"
            _controler_l_etape(controle, place, etape, montant=montant)
            if etape.document is not None and etape.document not in documents:
                controle.refuser(f"{place}.document", "Ce document n'existe pas, ou plus.")
    controle.finir()


def _controler_l_etape(controle: Controle, ici: str, etape: Etape, *, montant: bool) -> None:
    """Contrôle une étape.

    Args:
        controle: Reçoit les refus.
        ici: Place de l'étape dans la saisie.
        etape: L'étape.
        montant: Vrai si le circuit suit un montant.
    """
    controle.texte(f"{ici}.nom", etape.nom)
    if not etape.roles and not etape.comptes:
        controle.refuser(f"{ici}.roles", "Choisissez au moins un rôle ou une personne.")
    if etape.meme_equipe and not etape.roles:
        controle.refuser(f"{ici}.meme_equipe", "Ce réglage limite un rôle : choisissez-en un.")
    if etape.sa_saisie != PLAFOND:
        if etape.plafond is not None:
            controle.refuser(f"{ici}.plafond", "Ce montant ne sert pas avec cette règle.")
    elif not montant:
        controle.refuser(f"{ici}.sa_saisie", "Ce circuit ne suit pas un montant.")
    elif etape.plafond is None or etape.plafond <= 0:
        controle.refuser(f"{ici}.plafond", "Un montant plus grand que zéro.")
    else:
        controle.argent(f"{ici}.plafond", etape.plafond)


def candidats(
    etape: Etape,
    personnes: Iterable[Personne],
    *,
    ajoute_par: Personne | None,
    envoye_par: Personne | None,
) -> frozenset[UUID]:
    """Cherche qui l'étape désigne, sans regarder encore qui a saisi l'élément.

    Args:
        etape: L'étape.
        personnes: Celles qui peuvent se connecter.
        ajoute_par: Qui a ajouté l'élément. None si c'est l'application.
        envoye_par: Qui l'a envoyé. Son équipe sert quand personne n'a ajouté l'élément.

    Returns:
        Leurs comptes. Aucun : la demande est bloquée.
    """
    return frozenset(
        personne.compte
        for personne in personnes
        if _designe(etape, personne, ajoute_par=ajoute_par, envoye_par=envoye_par)
    )


def _designe(
    etape: Etape, personne: Personne, *, ajoute_par: Personne | None, envoye_par: Personne | None
) -> bool:
    """Dit si l'étape désigne une personne, qui voit aussi l'élément.

    Args:
        etape: L'étape.
        personne: La personne.
        ajoute_par: Qui a ajouté l'élément. None si c'est l'application.
        envoye_par: Qui l'a envoyé.

    Returns:
        Vrai si elle est nommée, ou si l'un de ses rôles l'est pour son équipe.
    """
    return (
        personne.compte in etape.comptes
        or (
            not personne.roles.isdisjoint(etape.roles)
            and (not etape.meme_equipe or _ensemble(personne, ajoute_par or envoye_par))
        )
    ) and _voit(personne, ajoute_par)


def suppleants(
    designes: Collection[UUID],
    remplacements: Iterable[Suppleance],
    personnes: Mapping[UUID | None, Personne],
    *,
    ajoute_par: Personne | None,
    auteurs: Collection[UUID],
) -> dict[UUID, UUID]:
    """Cherche qui décide à la place d'une personne absente.

    Args:
        designes: Comptes que « candidats » a trouvés.
        remplacements: Ceux qui sont en cours.
        personnes: Au moins celles qui remplacent, par compte.
        ajoute_par: Qui a ajouté l'élément. None si c'est l'application.
        auteurs: Comptes de ceux qui ont ajouté, modifié ou envoyé l'élément.

    Returns:
        Pour chaque remplaçant, la personne qu'il remplace. Celui que l'étape désigne déjà décide
        en son propre nom, et n'y est pas. Celui qui ne remplace qu'un auteur, ou qu'un auteur a
        choisi, non plus : cet auteur choisirait qui valide sa propre saisie.
    """
    trouves: dict[UUID, UUID] = {}
    for absent, remplacant, choisi_par in remplacements:
        if (
            absent in designes
            and absent not in auteurs
            and choisi_par not in auteurs
            and remplacant not in designes
            and _voit(personnes[remplacant], ajoute_par)
        ):
            trouves.setdefault(remplacant, absent)
    return trouves


def trouver_les_bloques(
    etape: Etape, valeur: Valeur, personnes: Iterable[Personne], auteurs: Iterable[Personne]
) -> frozenset[UUID] | None:
    """Cherche les auteurs dont la demande resterait bloquée à une étape.

    Args:
        etape: L'étape.
        valeur: Montant ou choix de l'élément.
        personnes: Celles qui peuvent se connecter.
        auteurs: Celles qui saisissent des éléments.

    Returns:
        Leurs comptes, un ensemble vide si personne ne peut valider qui que soit l'auteur, ou None
        si rien ne bloque.
    """
    decideurs = {
        personne.compte: personne
        for personne in personnes
        if personne.voit is not None
        and (personne.compte in etape.comptes or not personne.roles.isdisjoint(etape.roles))
    }
    if not decideurs:
        return frozenset()
    bloques: set[UUID] = set()
    # Qui d'autre décide pour une personne ne dépend que de ses équipes. Deux noms suffisent, car
    # l'un peut être le sien : comparer chacun à tous figerait l'application chez un gros client.
    par_equipes: dict[frozenset[UUID], frozenset[UUID]] = {}
    for auteur in auteurs:
        if auteur.equipes not in par_equipes:
            autre = replace(auteur, compte=_QUELQU_UN)
            trouves = (
                compte
                for compte, decideur in decideurs.items()
                if _designe(etape, decideur, ajoute_par=autre, envoye_par=autre)
            )
            par_equipes[auteur.equipes] = frozenset(islice(trouves, 2))
        peuvent = par_equipes[auteur.equipes] - {auteur.compte}
        lui = decideurs.get(auteur.compte)
        if lui and _designe(etape, lui, ajoute_par=auteur, envoye_par=auteur):
            peuvent |= {auteur.compte}
        if all(refus(etape, qui, peuvent, {auteur.compte}, valeur) for qui in peuvent):
            bloques.add(auteur.compte)
    return frozenset(bloques) or None


def _ensemble(personne: Personne, autre: Personne | None) -> bool:
    """Dit si deux personnes partagent une équipe.

    Args:
        personne: L'une.
        autre: L'autre, ou None si elle n'est pas connue.

    Returns:
        Vrai si elles en ont une en commun, ou si c'est la même personne.
    """
    return autre is not None and (
        personne.compte == autre.compte or not personne.equipes.isdisjoint(autre.equipes)
    )


def _voit(personne: Personne, ajoute_par: Personne | None) -> bool:
    """Dit si une personne voit l'élément, comme PostgreSQL le ferait (app/base/tables.py).

    Args:
        personne: La personne.
        ajoute_par: Qui l'a ajouté.

    Returns:
        Vrai si elle le voit : on ne valide pas ce que l'on ne peut pas lire.
    """
    if personne.voit == TOUTES:
        return True
    if personne.voit == EQUIPE:
        return _ensemble(personne, ajoute_par)
    return (
        personne.voit is not None
        and ajoute_par is not None
        and personne.compte == ajoute_par.compte
    )


def refus(
    etape: Etape,
    compte: UUID,
    peuvent: Collection[UUID],
    auteurs: Collection[UUID],
    valeur: Valeur | None,
    *,
    remplace: bool = False,
) -> str | None:
    """Dit pourquoi une personne ne peut pas décider à une étape.

    Args:
        etape: L'étape en cours.
        compte: Le compte de la personne.
        peuvent: Comptes que « candidats » et « suppleants » ont trouvés.
        auteurs: Comptes de ceux qui ont ajouté, modifié ou envoyé l'élément.
        valeur: Montant ou choix de l'élément.
        remplace: Vrai si elle décide à la place d'une autre. Le plafond de l'étape est accordé à
            ceux qu'elle désigne : il ne sert pas à qui les remplace.

    Returns:
        La raison, prête à montrer, ou None si elle peut décider.
    """
    if compte not in peuvent:
        return f"L'étape « {etape.nom} » attend la décision d'une autre personne."
    if compte not in auteurs:
        return None
    if etape.sa_saisie == SEULE:
        # Les autres auteurs ne comptent pas : ils s'attendraient les uns les autres.
        if all(autre in auteurs for autre in peuvent):
            return None
        return "Vous avez saisi cet élément, et une autre personne peut décider."
    if remplace:
        return "Vous avez saisi cet élément : une autre personne doit décider."
    if (
        etape.sa_saisie == PLAFOND
        and isinstance(valeur, Decimal)
        and etape.plafond is not None
        and abs(valeur) <= etape.plafond
    ):
        return None
    if etape.sa_saisie == PLAFOND:
        return "Vous avez saisi cet élément, et il dépasse ce que vous pouvez valider seul."
    return "Vous avez saisi cet élément : une autre personne doit décider."
