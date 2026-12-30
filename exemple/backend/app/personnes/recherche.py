"""Recherche d'une personne dans les champs personnels de tous les modules.

La liste de ces champs est dans la base, là où le journal d'audit la lit aussi : un champ qu'il ne
montre pas est donc un champ où l'on cherche. Aucun module n'a rien à écrire pour y être.
"""

import logging
import re
import time
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.audit import tables_suivies
from app.base.connexion import est_une_perte
from app.base.corbeille import ouvrir_la_corbeille
from app.base.portees import sans_limite
from app.base.tables import citer
from app.fichiers.tables import PREFIXE
from app.personnes.mots import Mots, mots_de

PAR_TABLE = 50
"""Fiches montrées par table. Au-delà, un mot de plus vaut mieux qu'une longue liste."""

DUREE = 30
"""Secondes laissées à chaque table. Aucun index ne sert ici : cette recherche est rare."""

DUREE_ENTIERE = 60
"""Secondes laissées à toute la recherche : elle retient une connexion à la base."""

_CHIFFRES = 6
"""Chiffres à partir desquels un nombre est un numéro, à trouver sans ses espaces."""

_FIN_DE_NUMERO = 8
"""Chiffres comparés quand l'indicatif du pays est tapé : la fiche ne l'a pas toujours. En France,
le « 0 » du début disparaît aussi derrière « +33 »."""

journal = logging.getLogger("app")

_SIGNES = " ./_#-"
"""Ce qui sépare les groupes d'une plaque ou d'une référence. Une personne l'oublie souvent."""

_NUMERO = re.compile(r"(?<!\S)[+(]*\d[\d\s.()/-]*(?!\S)", re.ASCII)

_COLONNES = sa.text("""
    select c.relname::text, a.attname::text, t.typname::text
    from pg_attribute a join pg_class c on c.oid = a.attrelid join pg_type t on t.oid = a.atttypid
    where c.relnamespace = 'public'::regnamespace and c.relname = any(cast(:tables as text[]))
        and a.attnum > 0 and not a.attisdropped
""")


@dataclass(frozen=True, slots=True)
class Fouille:
    """Une table où des champs parlent de personnes.

    Attributes:
        table: Son nom.
        mots: Les mots de son module.
        nom: Colonne qui nomme une fiche, ou None si la personne ne peut pas la voir.
        nommee_par_l_element: Vrai si « nom » est une colonne de l'élément. La première colonne de
            la distribution d'un film est un acteur, donc un identifiant : le titre du film dit
            mieux de quelle ligne il s'agit.
        colonnes: Colonnes personnelles qu'elle peut voir, avec leur type.
        fichiers: Champs de fichiers personnels qu'elle peut voir.
        reserves: Libellés de ceux qu'elle ne peut pas voir.
        corbeille: Table qui dit si la fiche est supprimée : la sienne ou, pour une ligne, celle de
            son élément. None s'il n'y a pas de corbeille.
        element: Pour une table de lignes, comme les billets d'une réservation, la colonne qui
            désigne l'élément et la table de celui-ci. None pour les autres.
    """

    table: str
    mots: Mots
    nom: str | None
    nommee_par_l_element: bool
    colonnes: Mapping[str, str]
    fichiers: Sequence[str]
    reserves: Sequence[str]
    corbeille: str | None
    element: tuple[str, str] | None


@dataclass(frozen=True, slots=True)
class Fichier:
    """Un fichier joint à un champ personnel.

    Attributes:
        id: Son identifiant.
        champ: Son champ.
        nom: Son nom.
        taille: Sa taille, en octets.
    """

    id: UUID
    champ: str
    nom: str
    taille: int


@dataclass(frozen=True, slots=True)
class Fiche:
    """Une fiche, avec ses seuls champs personnels.

    Attributes:
        fouille: La table où elle est.
        id: Son identifiant.
        nom: Ce qui la nomme.
        supprimee: Vrai si elle est dans la corbeille.
        valeurs: Ses champs remplis, par colonne, tels que la base les donne.
        fichiers: Ses fichiers, dans l'ordre.
    """

    fouille: Fouille
    id: UUID
    nom: str | None
    supprimee: bool
    valeurs: Mapping[str, Any]
    fichiers: Sequence[Fichier]


@dataclass(frozen=True, slots=True)
class Trouvees:
    """Ce qu'une recherche a donné.

    Attributes:
        fiches: Les fiches, par table.
        suites: Modules qui en ont d'autres.
        absents: Modules qui n'ont pas pu répondre.
    """

    fiches: Sequence[Fiche]
    suites: Sequence[str]
    absents: Sequence[str]


async def ou_chercher(session: AsyncSession, reserves: Collection[str]) -> list[Fouille]:
    """Trouve les tables où des champs parlent de personnes.

    Args:
        session: Session de la base.
        reserves: Champs que la personne n'a pas le droit de voir, comme « patients.diagnostic ».

    Returns:
        Les tables, dans l'ordre des titres de leurs modules.
    """
    toutes = await tables_suivies(session)
    suivies = {
        table: suivie for table, suivie in toutes.items() if suivie.personnels or suivie.fichiers
    }
    elements = {
        table: (suivie.element, suivie.liens[suivie.element])
        for table, suivie in suivies.items()
        if suivie.element in suivie.liens
    }
    voisines = {de for _, de in elements.values()}
    types: dict[str, dict[str, str]] = {table: {} for table in suivies.keys() | voisines}
    for table, colonne, genre in await session.execute(_COLONNES, {"tables": [*types]}):
        types[table][colonne] = genre
    fouilles: list[Fouille] = []
    for table, suivie in suivies.items():
        mots = mots_de(table)
        element = elements.get(table)
        tenue = element[1] if element else table
        un_lien = types[table].get(suivie.nom) == "uuid"
        par_l_element = un_lien and tenue != table and tenue in toutes
        source, nom = (tenue, toutes[tenue].nom) if par_l_element else (table, suivie.nom)
        caches = [
            champ
            for champ in (*suivie.personnels, *suivie.fichiers)
            if f"{table}.{champ}" in reserves
        ]
        fouilles.append(
            Fouille(
                table=table,
                mots=mots,
                nom=None if f"{source}.{nom}" in reserves else nom,
                nommee_par_l_element=par_l_element,
                # Une colonne renommée depuis n'est plus dans la table : le test du projet le dit.
                colonnes={
                    c: types[table][c]
                    for c in suivie.personnels
                    if c not in caches and c in types[table]
                },
                fichiers=[c for c in suivie.fichiers if c not in caches],
                reserves=[f"{mots.titre} : {mots.libelle(c)}" for c in caches],
                corbeille=tenue if "supprime_le" in types[tenue] else None,
                element=element,
            )
        )
    return sorted(fouilles, key=lambda fouille: (fouille.mots.titre.casefold(), fouille.table))


async def chercher(session: AsyncSession, fouilles: Sequence[Fouille], recherche: str) -> Trouvees:
    """Cherche une personne dans des tables, corbeille comprise, sans la portée des rôles.

    Args:
        session: Session de la base.
        fouilles: Les tables, telles que « ou_chercher » les donne.
        recherche: Mots à trouver. Tous doivent être dans les champs personnels d'une même fiche,
            sans compter les accents. Un numéro se trouve aussi sans ses espaces ni son indicatif,
            et une plaque sans ses signes.

    Returns:
        Ce qui a été trouvé. Une table en panne ne prive pas des autres.

    Raises:
        SQLAlchemyError: La base est perdue : les autres tables ne répondraient pas non plus.
    """
    condition, valeurs = _comprendre(recherche)
    if not valeurs:
        return Trouvees([], [], [])
    fiches: list[Fiche] = []
    suites: list[str] = []
    absents: list[str] = []
    fin = time.monotonic() + DUREE_ENTIERE
    for fouille in fouilles:
        if not (fouille.colonnes or fouille.fichiers):
            continue
        reste = min(DUREE, int(fin - time.monotonic()))
        if reste < 1:
            absents.append(fouille.mots.titre)
            continue
        await session.execute(sa.text(f"set local statement_timeout = '{reste}s'"))
        try:
            trouvees = await _lire(session, fouille, condition, valeurs, PAR_TABLE + 1)
        except SQLAlchemyError as erreur:
            if est_une_perte(erreur):
                raise
            absents.append(_signaler(fouille, erreur))
            continue
        # Python ne sait pas lire toutes les dates de PostgreSQL, comme une année après 9999.
        except (ValueError, OverflowError) as erreur:
            absents.append(_signaler(fouille, erreur))
            continue
        fiches += trouvees[:PAR_TABLE]
        if len(trouvees) > PAR_TABLE:
            suites.append(fouille.mots.titre)
    return Trouvees(fiches, suites, absents)


def _signaler(fouille: Fouille, erreur: Exception) -> str:
    """Écrit au journal technique pourquoi une table n'a pas répondu.

    Args:
        fouille: La table.
        erreur: Ce qui s'est passé.

    Returns:
        Le nom du module, à dire à la personne.
    """
    journal.error(
        "✗ Données personnelles : la table « %s » n'a pas pu répondre",
        fouille.table,
        exc_info=erreur,
    )
    return fouille.mots.titre


def _comprendre(recherche: str) -> tuple[str, dict[str, object]]:
    """Traduit ce que la personne a tapé.

    Args:
        recherche: Comme « Fatou 07 08 09 10 11 ».

    Returns:
        La condition de « _lire », et ses paramètres. Aucun paramètre : il n'y a rien à chercher.
    """
    valeurs: dict[str, object] = {}

    def contient(ou: str, quoi: str) -> str:
        """Écrit qu'un texte est dans une fiche.

        Args:
            ou: « t.texte », « s.serre » ou « n.chiffres ».
            quoi: Le texte.

        Returns:
            La condition.
        """
        nom = f"mot{len(valeurs)}"
        valeurs[nom] = quoi
        cherche = f":{nom}" if ou == "n.chiffres" else f"(select public.kora_sans_accent(:{nom}))"
        return f"strpos({ou}, {cherche}) > 0"

    def mot_par_mot(texte: str) -> list[str]:
        """Écrit que chaque mot est dans une fiche.

        Args:
            texte: Les mots.

        Returns:
            Une condition par mot.
        """
        return [
            f"({contient('t.texte', mot)} or {contient('n.chiffres', chiffres)})"
            if (chiffres := _chiffres(mot))
            # « ci-1234 » aussi : sans ses signes, il est encore dans la fiche sans les siens. Une
            # seule comparaison, car lire deux fois chaque fiche doublerait l'attente.
            else contient("s.serre", serre)
            if (serre := _serrer(mot))
            else contient("t.texte", mot)
            for mot in dict.fromkeys(texte.split())
            # Un accent seul ne laisse rien à chercher : il trouverait tout le monde.
            if any(not unicodedata.combining(lettre) for lettre in mot)
        ]

    conditions = mot_par_mot(_NUMERO.sub(" ", recherche))
    for numero in _NUMERO.findall(recherche):
        morceaux = " and ".join(mot_par_mot(numero))
        # « 07 08 09 10 11 » est un seul numéro, mais « 2026 0708091011 » en est deux.
        entier = _chiffres(numero)
        conditions.append(
            f"({contient('n.chiffres', entier)} or {morceaux})" if entier else morceaux
        )
    return " and ".join(conditions), valeurs


def _serrer(mot: str) -> str:
    """Donne une plaque ou une référence sans ses signes.

    Args:
        mot: Comme « ab-123-cd ».

    Returns:
        « ab123cd ». Vide s'il n'y a pas à la fois une lettre et un chiffre : « Ella Ba » se
        trouverait sinon en tapant « laba ».
    """
    serre = mot.translate(dict.fromkeys(map(ord, _SIGNES)))
    lettre, chiffre = (any(genre(s) for s in serre) for genre in (str.isalpha, str.isdigit))
    return serre if lettre and chiffre else ""


def _chiffres(texte: str) -> str:
    """Donne les chiffres d'un numéro.

    Args:
        texte: Comme « +225 07 08 09 10 11 ».

    Returns:
        Ses chiffres, ou les derniers s'il commence par un indicatif. Vide si ce n'est pas un
        numéro.
    """
    propre = texte.strip().lstrip("(")
    chiffres = re.sub(r"\D", "", propre)
    if len(chiffres) < _CHIFFRES or not _NUMERO.fullmatch(texte.strip()):
        return ""
    return chiffres[-_FIN_DE_NUMERO:] if propre.startswith(("+", "00")) else chiffres


async def relire(
    session: AsyncSession, fouilles: Sequence[Fouille], voulues: Collection[tuple[str, UUID]]
) -> list[Fiche] | None:
    """Relit des fiches choisies, telles qu'elles sont maintenant.

    Args:
        session: Session de la base.
        fouilles: Les tables, telles que « ou_chercher » les donne.
        voulues: Table et identifiant de chacune.

    Returns:
        Les fiches, ou None si l'une d'elles n'existe pas, ou n'est pas dans ces tables.
    """
    fiches: list[Fiche] = []
    for fouille in fouilles:
        ids = [id for table, id in voulues if table == fouille.table]
        if ids:
            fiches += await _lire(
                session, fouille, "e.id = any(cast(:ids as uuid[]))", {"ids": ids}, len(ids)
            )
    return fiches if len(fiches) == len(set(voulues)) else None


async def _lire(
    session: AsyncSession,
    fouille: Fouille,
    condition: str,
    valeurs: Mapping[str, object],
    nombre: int,
) -> list[Fiche]:
    """Lit des fiches d'une table, avec leurs fichiers.

    Args:
        session: Session de la base.
        fouille: La table.
        condition: Condition SQL, où « e » est la fiche, « t.texte » ses champs sans accents,
            « s.serre » les mêmes sans leurs signes, et « n.chiffres » leurs chiffres.
        valeurs: Paramètres de la condition.
        nombre: Combien de fiches, au plus.

    Returns:
        Les fiches, par nom.
    """
    noms = [citer(colonne) for colonne in fouille.colonnes]
    # Une date se cherche comme on la lit. Un retour à la ligne entre deux champs : un mot ne peut
    # pas être à cheval sur les deux.
    textes = [
        f"to_char(e.{citer(c)}, 'DD/MM/YYYY HH24:MI')"
        if genre in {"date", "timestamp", "timestamptz"}
        else f"e.{citer(c)}::text"
        for c, genre in fouille.colonnes.items()
    ]
    chiffres = [f"regexp_replace({texte}, '[^0-9]', '', 'g')" for texte in textes]
    jointe = citer(PREFIXE + fouille.table)
    if fouille.fichiers:
        textes.append(
            f"(select string_agg(f.nom, E'\\n') from {jointe} f"  # noqa: S608
            " where f.element_id = e.id and f.champ = any(cast(:champs as text[])))"
        )
    nom = "null" if fouille.nom is None else f"e.{citer(fouille.nom)}::text"
    if fouille.nom and fouille.element and fouille.nommee_par_l_element:
        colonne, table = fouille.element
        nom = (
            f"(select p.{citer(fouille.nom)}::text from {citer(table)} p"  # noqa: S608
            f" where p.id = e.{citer(colonne)})"
        )
    supprimee = "e.supprime_le is not null" if fouille.corbeille else "false"
    if fouille.corbeille and fouille.element:
        supprimee = (
            f"exists (select from {citer(fouille.corbeille)} p"
            f" where p.id = e.{citer(fouille.element[0])} and p.supprime_le is not null)"
        )
    requete = sa.text(
        f"select e.id, {nom}, {supprimee}{''.join(f', e.{n}' for n in noms)}"  # noqa: S608
        f" from {citer(fouille.table)} e cross join lateral (select public.kora_sans_accent("
        f"concat_ws(E'\\n', {', '.join(textes) or 'null'})) as texte) t"
        # Un retour à la ligne reste entre deux champs : un mot n'est jamais à cheval sur les deux.
        f" cross join lateral (select translate(t.texte, '{_SIGNES}', '') as serre) s"
        f" cross join lateral (select concat_ws(' ', {', '.join(chiffres) or 'null'})"
        " as chiffres) n"
        f" where {condition} order by 2, 1 limit :nombre"
    )
    champs = {"champs": [*fouille.fichiers]} if fouille.fichiers else {}
    async with ouvrir_la_corbeille(session), sans_limite(session):
        lues = (await session.execute(requete, {**valeurs, **champs, "nombre": nombre})).all()
        joints: dict[UUID, list[Fichier]] = {ligne[0]: [] for ligne in lues}
        if lues and fouille.fichiers:
            rendus = await session.execute(
                sa.text(
                    f"select f.element_id, f.fichier_id, f.champ, f.nom, j.taille from {jointe} f"  # noqa: S608
                    " join fichiers_joints j on j.tenant_id = f.tenant_id and j.id = f.fichier_id"
                    " where f.element_id = any(cast(:ids as uuid[]))"
                    " and f.champ = any(cast(:champs as text[])) order by f.champ, f.rang"
                ),
                {"ids": [*joints], **champs},
            )
            for element, *reste in rendus:
                joints[element].append(Fichier(*reste))
    return [
        Fiche(
            fouille=fouille,
            id=id,
            nom=nomme,
            supprimee=jetee,
            valeurs={
                colonne: valeur
                for colonne, valeur in zip(fouille.colonnes, reste, strict=True)
                if valeur not in (None, "")
            },
            fichiers=joints[id],
        )
        for id, nomme, jetee, *reste in lues
    ]
