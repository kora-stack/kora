"""Effacement d'une personne, et ce qui le fait tenir après une restauration.

Les champs personnels sont vidés, jamais la fiche : une facture payée reste payée. PostgreSQL ne
laisse passer que cela à travers ses verrous (« kora_effacement », app/base/audit.py).
"""

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid7

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.connexion import ClientFermeError, OuvrirSession, est_une_perte
from app.base.corbeille import ouvrir_la_corbeille
from app.base.periodes import CHEVAUCHE
from app.base.portees import sans_limite
from app.base.tables import EFFACE, EFFACEMENT, citer
from app.fichiers import menage
from app.fichiers.modeles import LigneFichier
from app.fichiers.rangement import Rangement
from app.fichiers.tables import PREFIXE
from app.personnes.effaces import Effacement, Registre
from app.personnes.recherche import Fouille, ou_chercher

DUREE = 20
"""Secondes laissées aux fichiers. « Restes » prend les autres (app/personnes/restes.py)."""

journal = logging.getLogger("app")

_PERSONNE = UUID(int=0)
"""Client qui n'existe pas : lire la liste des effacements n'en demande aucun."""

_COLONNES = sa.text("""
    select a.attname::text, a.attnotnull, exists (
        select from pg_index i where i.indrelid = a.attrelid and i.indisunique
            and a.attnum = any(i.indkey)
    )
    from pg_attribute a
    where a.attrelid = to_regclass(:table) and a.attnum > 0 and not a.attisdropped
        and a.attgenerated = ''
""")

_NOTER = sa.text("select public.kora_noter_l_effacement(:id, :table, :element, :le)")

_ENVOIS = sa.text("""
    delete from envois where exists (
        select from regexp_matches(
            reponse, '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', 'g'
        ) lu where lu[1]::uuid = any(cast(:ids as uuid[]))
    )
""")

_DOUBLON = "23505"
"""Code de PostgreSQL pour une valeur déjà prise."""

_ARRETS = ("08", "40", "53", "55", "57", "58", "XX")
"""Débuts des codes qui parlent de PostgreSQL, et non de ce qui était demandé : connexion, attente,
place, arrêt."""

_LISTE = sa.text("select id, client, source, element, le from public.kora_effacements()")


class RefuseError(Exception):
    """Un module n'accepte pas un champ vide ou « Effacé ».

    Attributes:
        fouille: Sa table.
    """

    def __init__(self, fouille: Fouille) -> None:
        """Prépare le refus.

        Args:
            fouille: La table du module.
        """
        super().__init__(f"la table « {fouille.table} » refuse un champ vide ou « {EFFACE} »")
        self.fouille = fouille


class RepriseError(Exception):
    """Un effacement n'a pas pu être refait : l'application montrerait de nouveau la personne."""


@dataclass(frozen=True, slots=True)
class Efface:
    """Ce qu'un effacement a fait dans la base.

    Attributes:
        effacements: Un par fiche, à ajouter au registre une fois la transaction validée.
        fichiers: Fichiers que plus rien ne désigne, à supprimer ensuite.
    """

    effacements: Sequence[Effacement]
    fichiers: Sequence[UUID]


async def effacer(
    session: AsyncSession,
    client: UUID,
    fouilles: Sequence[Fouille],
    voulues: Collection[tuple[str, UUID]],
) -> Efface | None:
    """Vide les champs personnels de fiches, corbeille et éléments validés compris.

    Args:
        session: Session de la base.
        client: Client de la session.
        fouilles: Toutes les tables où des champs parlent de personnes, avec tous leurs champs :
            « ou_chercher(session, ()) ».
        voulues: Table et identifiant de chaque fiche.

    Returns:
        Ce qui a été fait. None si une fiche n'existe pas, ou n'est pas dans ces tables : la
        transaction est alors à abandonner.

    Raises:
        RefuseError: Un module n'accepte pas ce changement. Même chose.
    """
    fichiers = await _tout_vider(session, fouilles, voulues)
    if fichiers is None:
        return None
    maintenant = horloge.maintenant()
    effacements = [
        Effacement(uuid7(), client, table, id, maintenant) for table, id in sorted(set(voulues))
    ]
    await _noter(session, effacements)
    return Efface(effacements, fichiers)


async def _tout_vider(
    session: AsyncSession, fouilles: Sequence[Fouille], voulues: Collection[tuple[str, UUID]]
) -> list[UUID] | None:
    """Fait le travail d'« effacer », sans l'ajouter à la liste.

    Args:
        session: Session de la base.
        fouilles: Les tables.
        voulues: Table et identifiant de chaque fiche.

    Returns:
        Les fichiers que plus rien ne désigne, ou None si une fiche n'existe pas.

    Raises:
        RefuseError: Un module n'accepte pas ce changement.
    """
    par_table: dict[str, list[UUID]] = defaultdict(list)
    for table, id in set(voulues):
        par_table[table].append(id)
    connues = {fouille.table: fouille for fouille in fouilles}
    if not par_table.keys() <= connues.keys():
        return None
    fichiers: list[UUID] = []
    async with ouvrir_la_corbeille(session):
        await _dire(session, "oui")
        elements = [
            id
            for table, ids in sorted(par_table.items())
            for id in await _avancer_les_elements(session, connues[table], ids)
        ]
        # Ce que la page a reçu en ajoutant la fiche, gardé pour un envoi répété, a encore le nom.
        await session.execute(_ENVOIS, {"ids": [*(id for _, id in voulues), *elements]})
        # Toujours dans le même ordre : deux personnes qui effacent les mêmes fiches s'attendraient.
        for table, ids in sorted(par_table.items()):
            fouille = connues[table]
            if not await _essayer(session, fouille, ids):
                return None
            async with sans_limite(session):
                fichiers += await _detacher(session, fouille, ids)
                await _oublier_les_noms(session, table, ids)
        await _dire(session, "")
    return fichiers


async def _avancer_les_elements(
    session: AsyncSession, fouille: Fouille, ids: Sequence[UUID]
) -> list[UUID]:
    """Fait avancer la version des éléments dont des lignes vont être vidées.

    Une réservation ouverte ailleurs remettrait sinon le nom d'un passager : une ligne n'a pas de
    version à elle. L'élément est pris avant ses lignes, dans l'ordre de « enregistrer »
    (app/base/lignes.py) : l'un des deux gestes attendrait l'autre pour toujours.

    Args:
        session: Session de la base.
        fouille: La table des fiches.
        ids: Les fiches.

    Returns:
        Les éléments. Aucun si la table n'est pas une table de lignes.

    Raises:
        RefuseError: Une règle de leur table l'interdit.
        DBAPIError: PostgreSQL n'a pas pu travailler.
    """
    if fouille.element is None:
        return []
    colonne, table = fouille.element
    try:
        async with sans_limite(session):
            colonnes = await session.execute(_COLONNES, {"table": citer(table)})
            versionnee = "version" in {c for c, *_ in colonnes}
            change = "version = version + 1" if versionnee else "id = id"
            # « order by … for update » : deux effacements qui ont des éléments en commun les
            # prennent dans le même ordre. Un « update » seul n'en promet aucun.
            avances = await session.scalars(
                sa.text(
                    f"with pris as materialized (select id from {citer(table)} where id in"  # noqa: S608
                    f" (select {citer(colonne)} from {citer(fouille.table)}"
                    " where id = any(cast(:ids as uuid[]))) order by id for update)"
                    f" update {citer(table)} set {change} where id in (select id from pris)"
                    " returning id"
                ),
                {"ids": [*ids]},
            )
            return [*avances]
    except DBAPIError as erreur:
        if _est_un_arret(erreur):
            raise
        raise RefuseError(fouille) from erreur


async def _dire(session: AsyncSession, valeur: str) -> None:
    """Dit à PostgreSQL qu'un effacement commence, ou qu'il est fini.

    Args:
        session: Session de la base.
        valeur: « oui », ou vide.
    """
    await session.execute(
        sa.text("select set_config(:reglage, :valeur, true)"),
        {"reglage": EFFACEMENT, "valeur": valeur},
    )


def _code(erreur: DBAPIError) -> str:
    """Lit le code que PostgreSQL donne à son erreur.

    Args:
        erreur: L'erreur.

    Returns:
        Le code, comme « 23505 ». « XX », celui d'une panne interne, s'il n'y en a pas.
    """
    return str(getattr(erreur.orig, "sqlstate", None) or "XX")


def _est_un_arret(erreur: DBAPIError) -> bool:
    """Distingue une panne de PostgreSQL du refus d'un module.

    Args:
        erreur: L'erreur reçue en changeant une fiche.

    Returns:
        Vrai si PostgreSQL n'a pas pu travailler : recommencer plus tard peut réussir.
    """
    return est_une_perte(erreur) or _code(erreur).startswith(_ARRETS)


async def _essayer(session: AsyncSession, fouille: Fouille, ids: Sequence[UUID]) -> bool:
    """Vide des fiches, et reconnaît le refus d'un module.

    Args:
        session: Session de la base.
        fouille: La table.
        ids: Les fiches.

    Returns:
        Faux si l'une n'existe pas.

    Raises:
        RefuseError: Une règle de cette table l'interdit, y compris un déclencheur de l'équipe.
        DBAPIError: PostgreSQL n'a pas pu travailler.
    """
    for distinguer in (False, True):
        try:
            # Aussi un point de reprise. Un autre, ouvert dedans, remettrait les limites de la
            # personne (« attacher », app/base/connexion.py).
            async with sans_limite(session):
                return await _vider(session, fouille, ids, distinguer=distinguer)
        except DBAPIError as erreur:
            # « _COLONNES » ne voit pas un index unique sur un calcul, comme lower(nom).
            # Deux périodes ne se gênent pas non plus tant que chaque « Effacé » reste différent.
            if _code(erreur) in (_DOUBLON, CHEVAUCHE) and not distinguer:
                continue
            if _est_un_arret(erreur):
                raise
            raise RefuseError(fouille) from erreur
    return False


async def _vider(
    session: AsyncSession, fouille: Fouille, ids: Sequence[UUID], *, distinguer: bool
) -> bool:
    """Vide les champs personnels de fiches d'une table.

    Args:
        session: Session de la base.
        fouille: La table.
        ids: Les fiches.
        distinguer: Vrai pour que tous les champs obligatoires diffèrent d'une fiche à l'autre, et
            pas seulement ceux que l'on sait uniques.

    Returns:
        Faux si l'une n'existe pas.
    """
    table = citer(fouille.table)
    presentes = await session.scalars(
        sa.text(
            f"select id from {table} where id = any(cast(:ids as uuid[])) order by id for update"  # noqa: S608
        ),
        {"ids": [*ids]},
    )
    if len(presentes.all()) != len(ids):
        return False
    changes: list[str] = []
    versionnee = False
    for colonne, obligatoire, unique in await session.execute(_COLONNES, {"table": table}):
        versionnee = versionnee or colonne == "version"
        if colonne not in fouille.colonnes:
            continue
        valeur = "null"
        if obligatoire:
            valeur = f"'{EFFACE}'"
            if unique or distinguer:
                # La fin de l'identifiant : le début est une date, la même pour deux fiches ajoutées
                # au même instant.
                valeur = f"'{EFFACE} ' || right(id::text, 12)"
        changes.append(f"{citer(colonne)} = {valeur}")
    # Une fiche ouverte ailleurs ne remettra pas l'ancien nom : sa version n'est plus la bonne.
    if versionnee and "version" not in fouille.colonnes:
        changes.append("version = version + 1")
    if changes:
        await session.execute(
            sa.text(
                f"update {table} set {', '.join(changes)} where id = any(cast(:ids as uuid[]))"  # noqa: S608
            ),
            {"ids": [*ids]},
        )
    return True


async def _detacher(session: AsyncSession, fouille: Fouille, ids: Sequence[UUID]) -> list[UUID]:
    """Retire de fiches les fichiers de leurs champs personnels.

    Args:
        session: Session de la base.
        fouille: La table des fiches.
        ids: Les fiches.

    Returns:
        Les fichiers, que plus rien ne désigne.
    """
    if not fouille.fichiers:
        return []
    retires = await session.scalars(
        sa.text(
            f"delete from {citer(PREFIXE + fouille.table)}"  # noqa: S608
            " where element_id = any(cast(:ids as uuid[])) and champ = any(cast(:champs as text[]))"
            " returning fichier_id"
        ),
        {"ids": [*ids], "champs": [*fouille.fichiers]},
    )
    fichiers = [*retires]
    # Si le stockage ne répond pas, « Restes » les reconnaît à cette date.
    await session.execute(
        sa.update(LigneFichier)
        .where(LigneFichier.id.in_(fichiers))
        .values(envoye_le=menage.SANS_DELAI)
    )
    return fichiers


async def _oublier_les_noms(session: AsyncSession, table: str, ids: Sequence[UUID]) -> None:
    """Retire le nom de fiches de leurs demandes de validation, s'il est personnel.

    Une décision en a aussi recopié un, si elle date d'avant que le champ ne soit coché.

    Args:
        session: Session de la base.
        table: Table des fiches.
        ids: Les fiches.
    """
    for ordre in (
        "update decisions_de_validation d set nom = :efface from demandes_de_validation a"
        " where a.tenant_id = d.tenant_id and a.id = d.demande_id and a.module = :table"
        " and a.element_id = any(cast(:ids as uuid[])) and d.nom not in (:efface, a.id::text)"
        " and (select public.kora_personnel(:table))",
        "update demandes_de_validation set nom = :efface where module = :table"
        " and element_id = any(cast(:ids as uuid[])) and nom <> :efface"
        " and (select public.kora_personnel(:table))",
    ):
        await session.execute(sa.text(ordre), {"efface": EFFACE, "table": table, "ids": [*ids]})


async def _noter(session: AsyncSession, effacements: Sequence[Effacement]) -> None:
    """Ajoute des effacements à la liste de la base.

    Args:
        session: Session de la base, chez leur client.
        effacements: Les effacements.
    """
    if effacements:
        await session.execute(
            _NOTER,
            [{"id": e.id, "table": e.table, "element": e.element, "le": e.le} for e in effacements],
        )


async def supprimer_les_fichiers(
    session: AsyncSession, rangement: Rangement | None, client: UUID, fichiers: Sequence[UUID]
) -> int:
    """Supprime des fichiers que plus rien ne désigne, une fois l'effacement validé.

    Args:
        session: Session de la base.
        rangement: Où ils sont. None : l'application n'en garde pas.
        client: Leur client.
        fichiers: Les fichiers.

    Returns:
        Combien restent, si le stockage ne répond pas ou si une remise vient de fermer ce client.
        « Restes » les prendra.
    """
    if rangement is None or not fichiers:
        return 0
    try:
        async with sans_limite(session), ouvrir_la_corbeille(session):
            return len(fichiers) - await menage.effacer(
                session, rangement, client, fichiers, fin=time.monotonic() + DUREE
            )
    except ClientFermeError:
        # La personne est effacée : la réponse ne doit pas dire le contraire.
        await session.rollback()
        return len(fichiers)


def inscrire(registre: Registre | None, effacements: Sequence[Effacement]) -> None:
    """Ajoute des effacements au registre. Une panne du disque se dit, et n'annule rien.

    Args:
        registre: Le registre. None : l'application n'a pas de dossier de données.
        effacements: Les effacements, déjà validés dans la base.
    """
    if registre is None:
        return
    try:
        registre.ajouter(effacements)
    except OSError as erreur:
        # Au prochain démarrage, l'application l'y ajoutera depuis la base.
        journal.error(
            "✗ Données personnelles : %s ne s'écrit pas (%s). Une base restaurée avant le prochain "
            "démarrage montrerait de nouveau %d fiche(s) effacée(s)",
            registre.chemin,
            erreur.strerror,
            len(effacements),
        )


async def reprendre(ouvrir: OuvrirSession, registre: Registre) -> set[UUID]:
    """Refait les effacements qu'une restauration a défaits, avant que quiconque ne lise la base.

    À appeler chaque fois que la base devient prête. Sans restauration, il n'y a rien à refaire.
    Les fichiers restent à supprimer ensuite, par « Restes » : un stockage lent retarderait le
    démarrage, et la restauration serait annulée.

    Args:
        ouvrir: Ouvre une session de la base chez un client.
        registre: Le registre.

    Returns:
        Les clients chez qui il reste à faire, car leurs données sont en train d'être remises.

    Raises:
        RepriseError: Un effacement ne se refait pas. La base ne doit pas s'ouvrir.
    """
    try:
        gardes = await asyncio.to_thread(registre.lire)
    except OSError as erreur:
        raise RepriseError(f"{registre.chemin} ne se lit pas ({erreur.strerror})") from erreur
    async with ouvrir(_PERSONNE) as session:
        connus = {ligne[0]: Effacement(*ligne) for ligne in await session.execute(_LISTE)}
    await asyncio.to_thread(inscrire, registre, [e for id, e in connus.items() if id not in gardes])
    a_refaire: dict[UUID, list[Effacement]] = defaultdict(list)
    for id, garde in gardes.items():
        if id not in connus:
            a_refaire[garde.client].append(garde)
    refaits = 0
    fermes: set[UUID] = set()
    for client, manquants in a_refaire.items():
        try:
            refaits += await refaire(ouvrir, registre.prevenir, client, manquants)
        except ClientFermeError:
            fermes.add(client)
        except RefuseError as refus:
            raise RepriseError(
                f"une fiche effacée est revenue avec la base restaurée, et {refus}. Corrigez cette "
                f"table : {registre.chemin} dit quelles fiches sont à effacer"
            ) from refus
    if refaits:
        journal.warning(
            "✓ Données personnelles : %d fiche(s) revenue(s) avec la base restaurée, effacée(s) de "
            "nouveau",
            refaits,
        )
    return fermes


async def refaire(
    ouvrir: OuvrirSession,
    prevenir: Callable[..., None],
    client: UUID,
    manquants: Sequence[Effacement],
) -> int:
    """Refait les effacements d'un client que la base ne connaît plus.

    Args:
        ouvrir: Ouvre une session de la base.
        prevenir: Écrit un avertissement, comme « Registre.prevenir ».
        client: Le client.
        manquants: Ses effacements.

    Returns:
        Combien de fiches ont été effacées de nouveau.

    Raises:
        RefuseError: Un module n'accepte plus qu'une fiche soit effacée.
    """
    async with ouvrir(client) as session:
        fouilles = {fouille.table: fouille for fouille in await ou_chercher(session, ())}
        # Une table que la base n'a pas, ou plus : elle reviendra peut-être avec son module.
        prets = [manquant for manquant in manquants if manquant.table in fouilles]
        if absentes := {manquant.table for manquant in manquants} - fouilles.keys():
            prevenir(
                "✗ Données personnelles : rien à effacer de nouveau dans %s, qui n'a pas de champ "
                "personnel dans cette base",
                ", ".join(sorted(absentes)),
            )
        try:
            async with session.begin_nested():
                await _noter(session, prets)
        except IntegrityError:
            # Le fichier vient d'une autre base, comme celle d'un essai.
            prevenir(
                "✗ Données personnelles : le client %s, dans la liste des effacements, n'existe "
                "pas dans cette base",
                client,
            )
            return 0
        presentes: set[tuple[str, UUID]] = set()
        async with ouvrir_la_corbeille(session), sans_limite(session):
            for table in {manquant.table for manquant in prets}:
                ids = [manquant.element for manquant in prets if manquant.table == table]
                presentes |= {
                    (table, id)
                    for id in await session.scalars(
                        sa.text(
                            f"select id from {citer(table)} where id = any(cast(:ids as uuid[]))"  # noqa: S608
                        ),
                        {"ids": ids},
                    )
                }
        await _tout_vider(session, [*fouilles.values()], presentes)
        await session.commit()
    return len(presentes)
