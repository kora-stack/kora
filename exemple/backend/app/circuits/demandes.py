"""Vie d'une demande : l'envoyer, décider, la reprendre, la rouvrir.

Chaque fonction dit d'abord à la personne ce qui ne va pas. PostgreSQL refuse ensuite ce qu'elles
auraient laissé passer (« tables.py »).

Elles agissent pour la personne de la session (« agir_pour »). Les droits d'une route, comme
« Rouvrir », se demandent avant d'appeler.
"""

import contextlib
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Literal, cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.evenements import Evenement, Geste
from app.base.modeles import Jetable
from app.base.tables import COMPTE
from app.base.verrous import A_VALIDER, EN_PLACE, REFUSEE, RENVOYEE, ROUVERTE, VALIDEE
from app.circuits import remplacants
from app.circuits.circuit import Circuit
from app.circuits.modeles import Decision, Demande, VersionDuCircuit
from app.circuits.regles import (
    Etape,
    Personne,
    Regles,
    Suppleance,
    candidats,
    choisir,
    controler,
    ecrire,
    ecrire_les_etapes,
    exiger,
    exiger_la_somme,
    lire,
    lire_les_etapes,
    refus,
    suppleants,
)
from app.comptes.modeles import Compte, RoleDuCompte
from app.droits.modeles import ROLES, MembreDeLEquipe, Role
from app.droits.politique import Politique
from app.erreurs import ModifieEntreTempsError, ProblemeError
from app.saisie import Controle, SaisieRefuseeError

ABSENT = "Cet élément n'existe pas, ou plus."
"""La même réponse pour celui d'un autre client, ou hors de portée : le dire serait déjà trop."""

ABSENTE = "Cette demande n'existe pas."
"""De même pour une demande."""

EN_PREPARATION = "en_preparation"
"""État d'un élément qu'aucune demande ne tient."""

SANS_CIRCUIT = "kora:sans-circuit"
"""Genre du refus d'un envoi que personne n'a dit comment valider. La page montre où le régler."""

type Accord = tuple[UUID | None, UUID | None]
"""Qui a validé une étape, puis la personne absente qu'il remplaçait, s'il y en avait une."""

type Reponse = Literal["valide", "renvoie", "refuse"]
"""Ce que répond une personne à qui l'étape demande sa décision."""

_GESTES = {
    VALIDEE: Geste.VALIDE,
    REFUSEE: Geste.REFUSE,
    RENVOYEE: Geste.RENVOYE,
    ROUVERTE: Geste.ROUVERT,
}
"""Ce que le module annonce quand une demande arrive à cet état. Passer à l'étape suivante, ou
reprendre sa demande, ne change rien pour les autres modules."""

_DEJA = {
    "valide": "a déjà validé",
    "renvoie": "a déjà renvoyé cette demande pour correction",
    "refuse": "a déjà refusé cette demande",
    "reprend": "a repris cette demande",
    "rouvre": "a rouvert cet élément",
}
"""Fin de la phrase « Mariam a déjà validé »."""


AVIS = "kora.avis"
"""Où une session garde de quoi prévenir ceux qui décident. « creer_api » l'y met, et une commande
n'en a pas."""

type Prevenir = Callable[[AsyncSession, Demande], Awaitable[None]]
"""Ce qui prévient ceux qui décident : « Avis.arriver », de app/circuits/avis.py."""


@dataclass(frozen=True, slots=True)
class Examen:
    """Où en est une étape.

    Attributes:
        etape: L'étape en cours.
        candidats: Comptes que l'étape désigne, et ceux qui les remplacent. Aucun : la demande est
            bloquée.
        valeur: Montant de l'élément, ou son choix s'il n'a pas de montant.
        auteurs: Comptes de ceux qui ont saisi l'élément.
        remplaces: Pour chaque remplaçant, la personne absente à la place de qui il décide.
        ecartes: Comptes que l'étape désigne, mais qu'un remplacement ferait décider deux fois sur
            cette demande. Ils ne sont pas parmi les candidats.
    """

    etape: Etape
    candidats: frozenset[UUID]
    valeur: Decimal | str
    auteurs: frozenset[UUID]
    remplaces: Mapping[UUID, UUID]
    ecartes: frozenset[UUID] = frozenset()

    def refus(self, compte: UUID) -> str | None:
        """Dit pourquoi une personne ne peut pas décider maintenant.

        Args:
            compte: Son compte.

        Returns:
            La raison, prête à montrer, ou None si elle peut décider.
        """
        if compte in self.ecartes:
            return (
                "Vous avez déjà validé une étape de cette demande. Avec un remplacement, une autre"
                " personne doit décider ici."
            )
        return refus(
            self.etape,
            compte,
            self.candidats,
            self.auteurs,
            self.valeur,
            remplace=compte in self.remplaces,
        )

    def decideurs(self) -> list[UUID]:
        """Donne qui peut décider maintenant, règle sur sa propre saisie comprise.

        Returns:
            Leurs comptes. Aucun : la demande est bloquée.
        """
        return sorted(compte for compte in self.candidats if self.refus(compte) is None)


async def en_vigueur(session: AsyncSession, table: str) -> VersionDuCircuit | None:
    """Lit le circuit d'un module.

    Args:
        session: Session de la base.
        table: Table du module.

    Returns:
        Sa dernière version, ou None si personne ne l'a réglé.
    """
    return await session.scalar(
        sa.select(VersionDuCircuit)
        .where(VersionDuCircuit.module == table)
        .order_by(VersionDuCircuit.numero.desc())
        .limit(1)
    )


async def regler(session: AsyncSession, circuit: Circuit, regles: Regles, *, depuis: int) -> int:
    """Règle le circuit d'un module. Les demandes en cours gardent leurs étapes.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        regles: Ses nouvelles règles.
        depuis: Numéro de la version que la personne avait sous les yeux, 0 s'il n'y en avait pas.

    Returns:
        Le numéro de la nouvelle version.

    Raises:
        SaisieRefuseeError: Les règles ne conviennent pas, ou nomment un rôle ou une personne que ce
            client n'a pas.
        ModifieEntreTempsError: Un autre l'a réglé entre-temps.
    """
    await controler_le_circuit(session, circuit, regles)
    en_place = await en_vigueur(session, circuit.table)
    if (en_place.numero if en_place else 0) != depuis:
        raise ModifieEntreTempsError
    # Deux administrateurs au même instant liraient le même numéro : la base n'en garde qu'un.
    numero = await session.scalar(
        insert(VersionDuCircuit)
        .values(module=circuit.table, numero=depuis + 1, regles=ecrire(regles))
        .on_conflict_do_nothing()
        .returning(VersionDuCircuit.numero)
    )
    if numero is None:
        raise ModifieEntreTempsError
    return numero


async def controler_le_circuit(session: AsyncSession, circuit: Circuit, regles: Regles) -> None:
    """Refuse des règles qui bloqueraient, ou qui ne diraient pas ce que l'on croit.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        regles: Les règles.

    Raises:
        SaisieRefuseeError: Elles ne conviennent pas, ou nomment un rôle ou une personne que ce
            client n'a pas : l'étape attendrait pour toujours.
    """
    controler(
        regles,
        choix=None if circuit.montant else circuit.choix,
        somme=bool(circuit.somme),
        documents=circuit.documents,
    )
    roles = {*ROLES, *(str(role) for role in await session.scalars(sa.select(Role.id)))}
    nommes = {c for tranche in regles for etape in tranche.etapes for c in etape.comptes}
    comptes = {*await session.scalars(sa.select(Compte.id).where(Compte.id.in_(nommes)))}
    controle = Controle()
    for rang, tranche in enumerate(regles):
        for numero, etape in enumerate(tranche.etapes):
            ici = f"tranches.{rang}.etapes.{numero}"
            if not roles.issuperset(etape.roles):
                controle.refuser(f"{ici}.roles", "Ce rôle n'existe plus.")
            if not comptes.issuperset(etape.comptes):
                controle.refuser(f"{ici}.comptes", "Cette personne n'existe pas.")
    controle.finir()


async def en_place(session: AsyncSession, table: str, element: UUID) -> Demande | None:
    """Lit la demande qui verrouille un élément.

    Args:
        session: Session de la base.
        table: Table du module.
        element: L'élément.

    Returns:
        La demande, ou None si l'élément est en préparation.
    """
    return await session.scalar(
        sa.select(Demande).where(
            Demande.module == table, Demande.element_id == element, Demande.etat.in_(EN_PLACE)
        )
    )


def nommer_les_etats(*, feminin: bool = False) -> dict[str, str]:
    """Donne le nom à lire de chaque état d'un élément, comme la page l'écrit.

    Args:
        feminin: Vrai pour « une dépense » : « Validée ».

    Returns:
        Les noms, par état.
    """
    accord = "e" if feminin else ""
    return {
        EN_PREPARATION: "En préparation",
        "a_valider": "À valider",
        "validee": f"Validé{accord}",
        "refusee": f"Refusé{accord}",
    }


async def lire_les_etats(
    session: AsyncSession, table: str, elements: Collection[UUID]
) -> dict[UUID, str]:
    """Dit où en est chaque élément d'une liste, en une seule requête.

    Pour la liste d'un module qui suit un circuit : elle montre l'état de chaque ligne, et ne
    propose pas de modifier celles qui sont verrouillées.

    Args:
        session: Session de la base.
        table: Table du module.
        elements: Les éléments, que la personne voit déjà.

    Returns:
        L'état de chacun : « en_preparation », « a_valider », « validee » ou « refusee ».

    Example:
        Dans depot.py::

            etats = await lire_les_etats(session, "depenses", [ligne.id for ligne in lignes])
    """
    lus = await session.execute(
        sa.select(Demande.element_id, Demande.etat).where(
            Demande.module == table,
            Demande.element_id.in_(elements),
            Demande.etat.in_(EN_PLACE),
        )
    )
    return dict.fromkeys(elements, EN_PREPARATION) | dict(lus.all())


def ecrire_le_nom(valeur: object) -> str:
    """Écrit le nom d'un élément comme le font les pages, pour la liste et le journal.

    Args:
        valeur: Ce qui le nomme : un texte, une date, une heure, une somme ou un nombre.

    Returns:
        Le texte à montrer.

    Example:
        Un relevé que son jour nomme::

            ecrire_le_nom(date(2026, 1, 31))  # « 31/01/2026 »
    """
    match valeur:
        case datetime():
            return f"{ecrire_le_nom(valeur.date())} à {horloge.ecrire_l_heure(valeur)}"
        case time():
            return horloge.ecrire_l_heure(valeur)
        case date():
            return "/".join(reversed(valeur.isoformat().split("-")))
        case int() | Decimal():
            entier, _, centimes = f"{valeur:,}".partition(".")
            # Comme « montrerArgent » : une espace insécable entre les milliers, et pas de « ,00 ».
            virgule = f",{centimes:0<2}" if centimes.strip("0") else ""
            return entier.replace(",", "\u202f") + virgule
        case _:
            return str(valeur)


async def envoyer(
    session: AsyncSession, circuit: Circuit, ligne: Jetable, *, version: int | None = None
) -> Demande:
    """Envoie un élément pour validation. Il ne change plus tant que le circuit le tient.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        ligne: L'élément, lu dans cette session.
        version: Version que la personne avait sous les yeux : elle n'envoie pas un montant changé
            entre-temps par une autre. None si c'est le code qui envoie.

    Returns:
        La demande, à sa première étape.

    Raises:
        SaisieRefuseeError: Un champ dont dépendent les étapes est vide, ou un document qu'une étape
            exige n'est pas joint.
        ProblemeError: Il n'existe plus (404), il est déjà envoyé, ou le circuit ne dit pas qui le
            valide, ou exige un document que le module ne reçoit plus (409).
        ModifieEntreTempsError: Il a changé depuis cette version.
    """
    # Relu et réservé : c'est le montant que la base garde qui choisit les étapes, et non celui
    # d'une page ouverte il y a une heure.
    modele = type(ligne)
    relue = await session.scalar(
        sa.select(modele)
        .where(modele.id == ligne.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if relue is None:
        raise ProblemeError(404, ABSENT)
    if deja := await en_place(session, circuit.table, ligne.id):
        phrase = {
            A_VALIDER: "Cet élément est déjà envoyé pour validation.",
        }.get(deja.etat, "Cet élément est déjà passé par son circuit de validation.")
        raise ProblemeError(409, phrase)
    if version is not None and relue.version != version:
        raise ModifieEntreTempsError
    regle = await en_vigueur(session, circuit.table)
    if regle is None:
        raise ProblemeError(
            409, "Personne n'a encore dit qui valide ces éléments.", genre=SANS_CIRCUIT
        )
    valeur = cast("Decimal | str | None", getattr(ligne, circuit.champ))
    if valeur is None:
        raise SaisieRefuseeError({circuit.champ: "Remplissez-le : il dit qui valide."})
    montant = _lire_la_somme(circuit, ligne)
    regles = lire(regle.regles)
    if _somme_oubliee(circuit, regles, valeur, montant):
        choix = circuit.choix.get(str(valeur), valeur)
        raise SaisieRefuseeError(
            {circuit.somme: f"Remplissez-le : pour « {choix} », il dit qui valide."}
        )
    etapes = choisir(regles, valeur, montant)
    if etapes is None:
        raise ProblemeError(
            409,
            f"Le circuit ne dit pas qui valide « {circuit.choix.get(str(valeur), valeur)} ».",
            genre=SANS_CIRCUIT,
        )
    for document, etape in exiger(etapes).items():
        if document not in circuit.documents:
            raise ProblemeError(
                409,
                f"L'étape « {etape} » exige un document que ce module ne reçoit plus.",
                genre=SANS_CIRCUIT,
            )
    if manquants := await _chercher_les_manquants(session, circuit, ligne.id, etapes):
        raise SaisieRefuseeError(
            {
                document: f"Joignez ce document avant l'envoi : l'étape « {etape} » l'exige."
                for document, etape in manquants.items()
            }
        )
    demande = Demande(
        module=circuit.table,
        element_id=ligne.id,
        nom=ecrire_le_nom(getattr(ligne, circuit.nom)),
        circuit_id=regle.id,
        etapes=ecrire_les_etapes(etapes),
        valeur=str(valeur),
        montant=montant,
    )
    session.add(demande)
    await session.flush()
    await session.refresh(demande)
    await _prevenir(session, demande)
    return demande


async def dire_ce_qui_manque(
    session: AsyncSession, circuit: Circuit, ligne: Jetable
) -> dict[str, str]:
    """Cherche les documents à joindre avant d'envoyer un élément, pour le dire avant l'essai.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        ligne: L'élément, en préparation.

    Returns:
        Pour chaque champ de fichiers à remplir, le nom de l'étape qui l'exige. Vide aussi quand
        rien ne dit encore par quelles étapes il passe.
    """
    regle = await en_vigueur(session, circuit.table)
    valeur = cast("Decimal | str | None", getattr(ligne, circuit.champ))
    if regle is None or valeur is None:
        return {}
    regles, montant = lire(regle.regles), _lire_la_somme(circuit, ligne)
    if _somme_oubliee(circuit, regles, valeur, montant):
        return {}
    etapes = choisir(regles, valeur, montant) or ()
    manquants = await _chercher_les_manquants(session, circuit, ligne.id, etapes)
    return {
        document: etape for document, etape in manquants.items() if document in circuit.documents
    }


async def attend_la_somme(session: AsyncSession, circuit: Circuit, ligne: Jetable) -> bool:
    """Dit si la somme d'un élément est vide, et qu'il faut la remplir avant l'envoi.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        ligne: L'élément, en préparation.

    Returns:
        Vrai si l'envoi serait refusé pour cela.
    """
    regle = await en_vigueur(session, circuit.table)
    valeur = cast("Decimal | str | None", getattr(ligne, circuit.champ))
    if regle is None or valeur is None:
        return False
    return _somme_oubliee(circuit, lire(regle.regles), valeur, _lire_la_somme(circuit, ligne))


def _lire_la_somme(circuit: Circuit, ligne: Jetable) -> Decimal | None:
    """Lit la somme qui compte en plus du choix.

    Args:
        circuit: Le circuit du module.
        ligne: L'élément.

    Returns:
        La somme, ou None si elle est vide ou si le circuit n'en suit pas.
    """
    return cast("Decimal | None", getattr(ligne, circuit.somme)) if circuit.somme else None


def _somme_oubliee(
    circuit: Circuit, regles: Regles, valeur: Decimal | str, montant: Decimal | None
) -> bool:
    """Dit si les étapes dépendent d'une somme qui n'est pas remplie.

    Args:
        circuit: Le circuit du module.
        regles: Ses règles en vigueur.
        valeur: Le choix de l'élément.
        montant: Sa somme.

    Returns:
        Vrai s'il faut la remplir.
    """
    return bool(circuit.somme) and montant is None and exiger_la_somme(regles, str(valeur))


async def _chercher_les_manquants(
    session: AsyncSession, circuit: Circuit, element: UUID, etapes: Iterable[Etape]
) -> dict[str, str]:
    """Compare ce que des étapes exigent à ce qui est joint.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        element: L'élément.
        etapes: Les étapes par lesquelles il passe.

    Returns:
        Pour chaque champ de fichiers exigé et vide, le nom de l'étape qui l'exige.
    """
    exiges = exiger(etapes)
    if not exiges or circuit.fichiers is None:
        return exiges
    fichiers = circuit.fichiers
    joints = await session.scalars(
        sa.select(fichiers.champ).where(fichiers.element_id == element).distinct()
    )
    remplis = {*joints}
    return {document: etape for document, etape in exiges.items() if document not in remplis}


async def examiner(
    session: AsyncSession, circuit: Circuit, droits: Politique, demande: Demande
) -> Examen:
    """Cherche qui peut décider à l'étape en cours, avec les comptes et les rôles d'aujourd'hui.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        demande: La demande, à valider.

    Returns:
        L'étape, et qui elle désigne.
    """
    return (await examiner_ensemble(session, circuit, droits, [demande]))[0]


async def examiner_ensemble(
    session: AsyncSession, circuit: Circuit, droits: Politique, demandes: Sequence[Demande]
) -> list[Examen]:
    """Fait le travail d'« examiner » pour plusieurs demandes, sans une requête pour chacune.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        demandes: Les demandes de ce module, à valider.

    Returns:
        Un examen par demande, dans le même ordre.
    """
    etapes = [lire_les_etapes(demande.etapes)[demande.etape - 1] for demande in demandes]
    presents = await session.scalars(
        sa.select(Compte.id).where(
            # Une personne invitée qui n'est jamais venue ne peut pas décider.
            Compte.actif,
            Compte.mot_de_passe.is_not(None),
            sa.or_(
                Compte.id.in_({compte for etape in etapes for compte in etape.comptes}),
                Compte.id.in_(
                    sa.select(RoleDuCompte.compte_id).where(
                        RoleDuCompte.cle.in_({role for etape in etapes for role in etape.roles})
                    )
                ),
            ),
        )
    )
    trouves = {*presents}
    saisies = {qui for demande in demandes for qui in (demande.ajoute_par, demande.envoyee_par)}
    couples = await remplacants.en_cours(session, absents=trouves)
    remplacent = {couple.remplacant for couple in couples}
    accords = await lire_les_accords(session, demandes)
    personnes = await connaitre(session, circuit, droits, trouves | remplacent | (saisies - {None}))
    return [
        regarder(
            circuit,
            demande,
            etape,
            [personnes[compte] for compte in trouves],
            personnes,
            couples,
            accords.get(demande.id, ()),
        )
        for demande, etape in zip(demandes, etapes, strict=True)
    ]


async def lire_les_accords(
    session: AsyncSession, demandes: Iterable[Demande]
) -> dict[UUID, list[Accord]]:
    """Lit qui a déjà validé une étape de chaque demande.

    Args:
        session: Session de la base.
        demandes: Les demandes. À leur première étape, elles n'ont aucun accord : si toutes y sont,
            rien n'est demandé à la base.

    Returns:
        Les accords, par demande. Une demande sans accord n'y est pas.
    """
    avancees = [demande.id for demande in demandes if demande.etape > 1]
    accords: dict[UUID, list[Accord]] = {}
    if avancees:
        for demande, par, absent in await session.execute(
            sa.select(Decision.demande_id, Decision.par, Decision.a_la_place_de).where(
                Decision.demande_id.in_(avancees), Decision.geste == "valide"
            )
        ):
            accords.setdefault(demande, []).append((par, absent))
    return accords


def regarder(
    circuit: Circuit,
    demande: Demande,
    etape: Etape,
    presentes: Iterable[Personne],
    connues: Mapping[UUID | None, Personne],
    remplacements: Iterable[Suppleance],
    accords: Collection[Accord],
) -> Examen:
    """Cherche qui une étape désigne, avec ce qui est déjà lu dans la base.

    Args:
        circuit: Le circuit du module.
        demande: La demande.
        etape: Son étape en cours.
        presentes: Personnes parmi lesquelles chercher.
        connues: Au moins qui a ajouté et envoyé l'élément, et qui remplace, par compte.
        remplacements: Ceux qui sont en cours, parmi ces personnes.
        accords: Ceux que la demande a déjà reçus.

    Returns:
        L'étape, et qui elle désigne parmi ces personnes.
    """
    ajoute_par = connues.get(demande.ajoute_par)
    designes = candidats(
        etape, presentes, ajoute_par=ajoute_par, envoye_par=connues.get(demande.envoyee_par)
    )
    remplaces = suppleants(
        designes, remplacements, connues, ajoute_par=ajoute_par, auteurs=demande.auteurs
    )
    # Deux étapes veulent deux regards. Une absence ne doit pas en laisser un seul.
    ont_valide = {par for par, _ in accords}
    ont_remplace = {par for par, absent in accords if absent is not None}
    ecartes = (remplaces.keys() & ont_valide) | (designes & ont_remplace)
    return Examen(
        etape,
        (designes | remplaces.keys()) - ecartes,
        # Un choix ne dit rien d'un plafond : seule la somme compte alors.
        relire_la_valeur(circuit, demande.valeur) if demande.montant is None else demande.montant,
        frozenset(demande.auteurs),
        remplaces,
        frozenset(ecartes),
    )


def relire_la_valeur(circuit: Circuit, valeur: str) -> Decimal | str:
    """Relit ce qui a choisi les étapes d'une demande.

    Args:
        circuit: Le circuit du module.
        valeur: Le texte gardé.

    Returns:
        Le montant, ou le choix. Une demande partie avant que le circuit change garde ce qui a
        choisi ses étapes : un choix si le module suit maintenant un montant, un montant s'il suit
        maintenant une liste et une somme. Elle se décide encore.
    """
    if circuit.montant or (circuit.somme and valeur not in circuit.choix):
        with contextlib.suppress(InvalidOperation):
            return Decimal(valeur)
    return valeur


async def connaitre(
    session: AsyncSession, circuit: Circuit, droits: Politique, comptes: Collection[UUID | None]
) -> dict[UUID | None, Personne]:
    """Lit ce qu'il faut savoir de plusieurs personnes pour dire si elles décident.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        comptes: Leurs comptes. None est ignoré.

    Returns:
        Les personnes, par compte.
    """
    demandes = [compte for compte in comptes if compte is not None]
    roles: dict[UUID, set[str]] = {compte: set() for compte in demandes}
    for compte, cle in await session.execute(
        sa.select(RoleDuCompte.compte_id, RoleDuCompte.cle).where(
            RoleDuCompte.compte_id.in_(demandes)
        )
    ):
        roles[compte].add(cle)
    equipes: dict[UUID, set[UUID]] = {compte: set() for compte in demandes}
    for compte, equipe in await session.execute(
        sa.select(MembreDeLEquipe.compte_id, MembreDeLEquipe.equipe_id).where(
            MembreDeLEquipe.compte_id.in_(demandes)
        )
    ):
        equipes[compte].add(equipe)
    return {
        compte: Personne(
            compte,
            frozenset(roles[compte]),
            frozenset(equipes[compte]),
            droits.portees(roles[compte]).get(circuit.lire),
        )
        for compte in demandes
    }


async def decider(
    session: AsyncSession,
    circuit: Circuit,
    droits: Politique,
    demande_id: UUID,
    geste: Reponse,
    *,
    etape: int,
    motif: str | None = None,
) -> Demande:
    """Donne la décision de la personne à l'étape en cours.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        demande_id: La demande.
        geste: Sa décision.
        etape: Numéro de l'étape qu'elle avait sous les yeux. Si une autre personne a décidé
            depuis, elle ne valide pas la suivante sans l'avoir vue.
        motif: Pourquoi. Obligatoire pour renvoyer et refuser.

    Returns:
        La demande, après la décision.

    Raises:
        SaisieRefuseeError: Le motif manque.
        ProblemeError: La demande n'existe pas (404), n'est pas à cette personne (403), ou une autre
            a déjà décidé (409).
    """
    motif = _controler_le_motif(motif, obligatoire=geste != "valide")
    demande = await _reserver(session, circuit, demande_id)
    if demande.etat != A_VALIDER or demande.etape != etape:
        raise await _deja_decidee(session, demande)
    moi = _moi(session)
    examen = await examiner(session, circuit, droits, demande)
    if raison := examen.refus(moi):
        raise ProblemeError(403, raison)
    return await _ecrire(
        session,
        circuit,
        demande,
        geste,
        motif,
        # Seulement pour sa propre saisie : ailleurs, qui d'autre le pouvait n'apprend rien.
        sorted(examen.candidats) if moi in demande.auteurs else None,
        examen.remplaces.get(moi),
    )


async def reprendre(session: AsyncSession, circuit: Circuit, demande_id: UUID) -> Demande:
    """Reprend sa propre demande, tant que personne n'a décidé. L'élément se modifie de nouveau.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        demande_id: La demande.

    Returns:
        La demande, reprise.

    Raises:
        ProblemeError: Elle n'existe pas (404), une autre personne l'a envoyée (403), ou une
            décision est déjà prise (409).
    """
    demande = await _reserver(session, circuit, demande_id)
    if demande.envoyee_par != _moi(session):
        raise ProblemeError(403, "Seule la personne qui a envoyé cette demande peut la reprendre.")
    if demande.etat != A_VALIDER or demande.etape != 1:
        raise await _deja_decidee(session, demande)
    return await _ecrire(session, circuit, demande, "reprend")


async def rouvrir(
    session: AsyncSession,
    circuit: Circuit,
    demande_id: UUID,
    *,
    etat: str,
    etape: int,
    motif: str,
) -> Demande:
    """Remet en préparation un élément validé ou refusé par erreur, ou bloqué à une étape.

    La route demande d'abord le droit de rouvrir : cette fonction ne le connaît pas.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        demande_id: La demande.
        etat: État que la personne a sous les yeux. Validée depuis, la demande ne se rouvre pas.
        etape: Numéro de l'étape en cours, au même moment.
        motif: Pourquoi.

    Returns:
        La demande, rouverte.

    Raises:
        SaisieRefuseeError: Le motif manque.
        ProblemeError: Elle n'existe pas (404), a avancé entre-temps, ou l'élément est déjà en
            préparation (409).
    """
    propre = _controler_le_motif(motif, obligatoire=True)
    demande = await _reserver(session, circuit, demande_id)
    if demande.etat not in EN_PLACE or (demande.etat, demande.etape) != (etat, etape):
        raise await _deja_decidee(session, demande)
    return await _ecrire(session, circuit, demande, "rouvre", propre)


def _moi(session: AsyncSession) -> UUID:
    """Donne la personne pour qui la session agit.

    Args:
        session: Session de la base.

    Returns:
        Son compte.

    Raises:
        RuntimeError: L'application agit seule : elle ne décide de rien à la place d'une personne.
    """
    compte = cast("str | None", session.info.get(COMPTE))
    if compte is None:
        raise RuntimeError("Une décision est celle d'une personne : appelez d'abord « agir_pour ».")
    return UUID(compte)


def _controler_le_motif(motif: str | None, *, obligatoire: bool) -> str | None:
    """Nettoie un motif.

    Args:
        motif: Ce qui a été saisi.
        obligatoire: Vrai s'il ne peut pas manquer.

    Returns:
        Le motif, ou None s'il n'y en a pas.
    """
    controle = Controle()
    propre = (
        controle.texte_long("motif", motif or "")
        if obligatoire
        else controle.texte_long_facultatif("motif", motif)
    )
    controle.finir()
    return propre


async def _reserver(session: AsyncSession, circuit: Circuit, demande_id: UUID) -> Demande:
    """Lit une demande, et la réserve : deux décisions au même instant passent l'une après l'autre.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        demande_id: La demande.

    Returns:
        La demande, telle qu'elle est maintenant.

    Raises:
        ProblemeError: Elle n'existe pas dans ce module.
    """
    demande = await session.scalar(
        sa.select(Demande)
        .where(Demande.id == demande_id, Demande.module == circuit.table)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if demande is None:
        raise ProblemeError(404, ABSENTE)
    return demande


async def _deja_decidee(session: AsyncSession, demande: Demande) -> ProblemeError:
    """Dit qui est passé avant.

    Args:
        session: Session de la base.
        demande: La demande.

    Returns:
        Le refus à lever, comme « Mariam a déjà validé. »
    """
    derniere = (
        await session.execute(
            sa.select(Decision.geste, Compte.appellation)
            .outerjoin(Compte, Compte.id == Decision.par)
            .where(Decision.demande_id == demande.id)
            .order_by(Decision.le.desc())
            .limit(1)
        )
    ).one_or_none()
    if derniere is None:
        return ProblemeError(409, "Cette demande n'en est pas là.")
    geste, nom = derniere
    return ProblemeError(409, f"{nom or 'Une autre personne'} {_DEJA[geste]}.")


async def _ecrire(
    session: AsyncSession,
    circuit: Circuit,
    demande: Demande,
    geste: str,
    motif: str | None = None,
    peuvent: list[UUID] | None = None,
    remplace: UUID | None = None,
) -> Demande:
    """Ajoute une décision. PostgreSQL fait avancer la demande, et le module l'annonce.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        demande: La demande, réservée.
        geste: Ce que la personne fait.
        motif: Pourquoi.
        peuvent: Qui pouvait décider, si c'est à garder.
        remplace: Personne absente à la place de qui elle décide.

    Returns:
        La demande, relue.
    """
    session.add(
        Decision(
            demande_id=demande.id,
            etape=demande.etape,
            geste=geste,
            motif=motif,
            candidats=peuvent,
            a_la_place_de=remplace,
        )
    )
    await session.flush()
    await session.refresh(demande)
    if annonce := _GESTES.get(demande.etat):
        await _annoncer(session, circuit, annonce, demande.element_id)
        # Un abonné a pu agir sur l'élément.
        await session.refresh(demande)
    elif demande.etat == A_VALIDER:
        await _prevenir(session, demande)
    return demande


async def _prevenir(session: AsyncSession, demande: Demande) -> None:
    """Prévient par e-mail ceux que l'étape en cours désigne, si l'application le peut.

    Args:
        session: Session de la base.
        demande: La demande, qui vient d'arriver à cette étape.
    """
    prevenir = cast("Prevenir | None", session.info.get(AVIS))
    if prevenir is not None:
        await prevenir(session, demande)


async def _annoncer(session: AsyncSession, circuit: Circuit, geste: Geste, element: UUID) -> None:
    """Dit aux autres modules ce qui a été décidé. S'ils ne peuvent pas suivre, rien n'est décidé.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        geste: Ce qui est arrivé.
        element: L'élément.

    Raises:
        ProblemeError: La personne ne voit pas cet élément.
    """
    if not circuit.annonces.ecoutees(session, geste):
        return
    decrit = await circuit.decrire(session, element)
    if decrit is None:
        raise ProblemeError(404, ABSENT)
    await circuit.annonces.annoncer(session, Evenement(geste, decrit))
