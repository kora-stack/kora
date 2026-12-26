"""Décision : une personne a-t-elle un droit ?

Casbin décide, d'après des règles « client, rôle, droit ». Chaque client a son propre jeu
de règles : Casbin les parcourt toutes à chaque question, et réunir cent clients
prendrait un dixième de seconde. Le nom du client reste dans chaque règle : des règles
rangées chez le mauvais client ne donneraient rien.

Aucun autre fichier n'importe Casbin.
"""

import logging
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast
from uuid import UUID

import casbin  # pyright: ignore[reportMissingTypeStubs]
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.portees import PORTEES, TOUTES, Limites, Portee
from app.droits.catalogue import RESERVE, Catalogue
from app.droits.modeles import (
    ADMINISTRATEUR,
    LECTEUR,
    MEMBRE,
    ROLES,
    DroitDuRole,
    Role,
    VersionDesDroits,
    VersionDuRole,
)

CONNECTE = f"{RESERVE}connecte"
"""Droit de toute personne connectée, quels que soient ses rôles."""

PUBLIQUE = f"{RESERVE}publique"
"""Droit de tout visiteur, même inconnu."""

type Roles = list[str] | tuple[str, ...] | set[str] | frozenset[str]
"""Clés de rôles, comme « Compte.roles ». Une clé seule est refusée par le contrôle des types : ses
lettres seraient prises pour des rôles."""

CLIENTS_GARDES = 200
"""Clients dont les règles restent en mémoire. Au-delà, le moins récemment servi sort."""

# « * » ne sert qu'aux règles communes à tous : ni un client ni un rôle ne s'appelle ainsi.
_MODELE = """
[request_definition]
r = client, role, droit

[policy_definition]
p = client, role, droit

[policy_effect]
e = some(where (p.eft == allow))

[matchers]
m = r.droit == p.droit && (p.role == "*" || r.role == p.role) \
&& (p.client == "*" || r.client == p.client)
"""

# Sinon, Casbin écrirait au journal chaque question et toutes les règles.
logging.getLogger("casbin").setLevel(logging.ERROR)


class _Moteur(Protocol):
    """Ce que l'application emploie de Casbin, qui ne donne pas ses types."""

    def enforce(self, *demande: str) -> bool:
        """Décide.

        Args:
            *demande: Client, rôle et droit.

        Returns:
            Vrai si une règle le permet.
        """
        ...

    def add_policies(self, regles: Sequence[Sequence[str]]) -> bool:
        """Ajoute des règles.

        Args:
            regles: Les règles, toutes différentes.

        Returns:
            Faux si l'une existait déjà : aucune n'est alors ajoutée.
        """
        ...

    def get_policy(self) -> list[list[str]]:
        """Donne les règles.

        Returns:
            Toutes les règles.
        """
        ...


def _moteur(regles: Iterable[tuple[str, str, str]]) -> _Moteur:
    """Prépare Casbin avec des règles.

    Args:
        regles: Client, rôle et droit de chacune.

    Returns:
        Le moteur.
    """
    outil = cast("Any", casbin)
    modele = outil.Model()
    modele.load_model_from_text(_MODELE)
    moteur = cast("_Moteur", outil.Enforcer(modele))
    moteur.add_policies([list(regle) for regle in regles])
    return moteur


_COMMUNES = _moteur([("*", "*", PUBLIQUE)])


def permet_a_tous(droit: str) -> bool:
    """Dit si un visiteur inconnu a un droit. Ne demande ni base, ni client.

    Args:
        droit: Nom du droit.

    Returns:
        Vrai pour PUBLIQUE seulement.
    """
    return _COMMUNES.enforce("", "", droit)


@dataclass(frozen=True, slots=True)
class RoleCree:
    """Un rôle créé par un client, tel que la base le garde.

    Attributes:
        cle: Son identifiant, en texte.
        nom: Son nom.
        droits: Noms de ses droits, y compris ceux que le code ne connaît plus.
        version: Numéro de la version qui a ce nom et ces droits. 0 dans une copie de secours,
            où rien ne se change.
        limites: Portée de ceux de ses droits qui ne valent pas pour tous les éléments.
    """

    cle: str
    nom: str
    droits: frozenset[str]
    version: int = 0
    limites: Limites = field(default_factory=dict[str, Portee])


class Politique:
    """Droits de tous les rôles d'un client, à un moment donné.

    Un rôle y est désigné par sa clé. Une personne en a un ou plus (« Compte.roles ») : leurs
    droits s'ajoutent, et aucun n'en retire.

    Attributes:
        version: Numéro de ces règles, comparé à celui de la base.
        crees: Rôles créés par le client, par ordre alphabétique.
    """

    def __init__(
        self,
        catalogue: Catalogue,
        client: str,
        version: int,
        crees: Sequence[RoleCree],
        moteur: _Moteur,
    ) -> None:
        """Réunit ce que « composer » a préparé.

        Args:
            catalogue: Droits déclarés par les modules.
            client: Identifiant du client, en texte.
            version: Numéro des règles.
            crees: Rôles créés par le client.
            moteur: Casbin, avec les règles du client.
        """
        self.version = version
        self.crees = tuple(crees)
        self._catalogue = catalogue
        self._client = client
        self._moteur = moteur
        self._noms = ROLES | {role.cle: role.nom for role in crees}
        self._limites = {role.cle: role.limites for role in crees}
        self._reserves = {nom for nom, droit in catalogue.items() if droit.champ}
        self._droits: dict[str, set[str]] = {}
        for _, role, droit in moteur.get_policy():
            if droit != CONNECTE:
                self._droits.setdefault(role, set()).add(droit)

    def permet(self, roles: Roles, droit: str) -> bool:
        """Dit si l'un de ces rôles a un droit.

        Args:
            roles: Clés des rôles d'une personne.
            droit: Nom du droit.

        Returns:
            Vrai si une règle le permet à l'un d'eux. Un rôle ou un droit inconnu, ou aucun
            rôle, donne faux.
        """
        return any(self._moteur.enforce(self._client, role, droit) for role in roles)

    def droits(self, roles: Roles) -> frozenset[str]:
        """Donne tous les droits de ces rôles, réunis.

        Args:
            roles: Clés des rôles.

        Returns:
            Leurs noms, sans ceux que Kora emploie lui-même.
        """
        return frozenset[str]().union(*(self._droits.get(role, ()) for role in roles))

    def portees(self, roles: Roles) -> dict[str, Portee]:
        """Donne tous les droits de ces rôles, chacun avec les éléments pour lesquels il vaut.

        Args:
            roles: Clés des rôles.

        Returns:
            La portée de chaque droit, par nom. Quand plusieurs rôles donnent le même droit, la
            plus large l'emporte.
        """
        portees: dict[str, Portee] = {}
        for role in roles:
            limites = self._limites.get(role, {})
            for droit in self._droits.get(role, ()):
                portee = limites.get(droit, TOUTES)
                gardee = portees.get(droit, portee)
                portees[droit] = max((gardee, portee), key=PORTEES.index)
        return portees

    def limites(self, roles: Roles) -> dict[str, Portee]:
        """Donne à la base ce qu'elle doit savoir de ces rôles, pour « dire_les_limites ».

        Args:
            roles: Clés des rôles d'une personne.

        Returns:
            La portée des droits qui ne valent pas pour tous les éléments, par nom, et « toutes »
            pour chaque champ réservé qu'ils ouvrent.
        """
        return {
            droit: portee
            for droit, portee in self.portees(roles).items()
            if portee != TOUTES or droit in self._reserves
        }

    def sensible(self, roles: Roles) -> bool:
        """Dit si ces rôles exigent la double authentification.

        Args:
            roles: Clés des rôles.

        Returns:
            Vrai si l'un d'eux donne au moins un droit sensible.
        """
        return any(self._catalogue[droit].sensible for droit in self.droits(roles))

    def nom(self, role: str) -> str:
        """Donne le nom d'un rôle, pour le montrer.

        Args:
            role: Clé du rôle.

        Returns:
            Son nom. Un rôle créé ou supprimé depuis la lecture des règles n'en a pas : une
            phrase le remplace, et la page suivante dira le bon.
        """
        return self._noms.get(role, "Rôle en cours de changement")

    def noms(self, roles: Roles) -> str:
        """Donne les noms de plusieurs rôles, pour une phrase.

        Args:
            roles: Leurs clés.

        Returns:
            Par exemple « Secrétaire, Caissière ».
        """
        return ", ".join(self.nom(role) for role in roles)

    def phrase(self, droit: str) -> str:
        """Donne la phrase d'un droit, pour un refus.

        Args:
            droit: Nom du droit.

        Returns:
            Sa phrase, ou son nom si Kora l'emploie lui-même.
        """
        connu = self._catalogue.get(droit)
        return f"« {connu.phrase} »" if connu else droit

    def cles(self) -> list[str]:
        """Liste les rôles du client.

        Returns:
            Leurs clés : les rôles fournis, puis ceux du client.
        """
        return list(self._noms)

    def regles(self) -> list[list[str]]:
        """Donne les règles telles que Casbin les a.

        Returns:
            Client, rôle et droit de chacune.
        """
        return self._moteur.get_policy()


def composer(
    catalogue: Catalogue, client: UUID, version: int, crees: Sequence[RoleCree]
) -> Politique:
    """Prépare les règles d'un client.

    Args:
        catalogue: Droits déclarés par les modules.
        client: Le client.
        version: Numéro de ses règles.
        crees: Rôles qu'il a créés.

    Returns:
        Sa politique.
    """
    donnes = {
        ADMINISTRATEUR: set(catalogue),
        MEMBRE: {nom for nom, droit in catalogue.items() if droit.membre},
        LECTEUR: {nom for nom, droit in catalogue.items() if droit.lecture},
    } | {role.cle: {nom for nom in role.droits if nom in catalogue} for role in crees}
    moteur = _moteur(
        (str(client), role, droit)
        for role, droits in donnes.items()
        for droit in (CONNECTE, *sorted(droits))
    )
    return Politique(catalogue, str(client), version, crees, moteur)


class Politiques:
    """Politiques des clients, gardées en mémoire tant qu'elles sont à jour."""

    def __init__(self, catalogue: Catalogue) -> None:
        """Prépare une mémoire vide.

        Args:
            catalogue: Droits déclarés par les modules. Il peut encore se remplir avant
                la première question.
        """
        self._catalogue = catalogue
        self._gardees: OrderedDict[UUID, Politique] = OrderedDict()

    async def du_client(self, session: AsyncSession, client: UUID, version: int) -> Politique:
        """Donne la politique d'un client, relue si elle a changé.

        Args:
            session: Session de la base, ouverte sur ce client.
            client: Le client.
            version: Numéro lu avec la session de la personne.

        Returns:
            Sa politique.
        """
        gardee = self._gardees.get(client)
        if gardee is None or gardee.version != version:
            gardee = self._gardees[client] = await self.lire(session, client)
        self._gardees.move_to_end(client)
        while len(self._gardees) > CLIENTS_GARDES:
            self._gardees.popitem(last=False)
        return gardee

    async def lire(self, session: AsyncSession, client: UUID) -> Politique:
        """Lit les rôles d'un client dans la base et prépare ses règles, sans les garder.

        À employer quand le numéro n'est pas connu, et par qui vient de changer un rôle :
        garder des règles pas encore validées serait une erreur.

        Args:
            session: Session de la base.
            client: Le client.

        Returns:
            Sa politique.
        """
        # Une seule requête : lues à part, d'anciennes règles pourraient porter un
        # nouveau numéro, et seraient gardées à tort. De même pour le numéro de chaque rôle : la
        # page enregistrerait d'anciens droits par-dessus ceux d'un collègue.
        numero = (
            sa.select(sa.func.max(VersionDuRole.numero))
            .where(VersionDuRole.tenant_id == Role.tenant_id, VersionDuRole.role_id == Role.id)
            .scalar_subquery()
        )
        lignes = await session.execute(
            sa.select(
                version_en_cours(),
                Role.id,
                Role.nom,
                DroitDuRole.droit,
                DroitDuRole.portee,
                sa.func.coalesce(numero, 0),
            )
            .select_from(sa.select(sa.literal(1).label("un")).subquery())
            .outerjoin(Role, sa.true())
            .outerjoin(
                DroitDuRole,
                sa.and_(DroitDuRole.tenant_id == Role.tenant_id, DroitDuRole.role_id == Role.id),
            )
            .order_by(sa.func.lower(Role.nom), Role.id)
        )
        version, noms, droits = 0, dict[str, str](), dict[str, set[str]]()
        numeros: dict[str, int] = {}
        limites: dict[str, dict[str, Portee]] = {}
        for version_lue, role, nom, droit, portee, numero_lu in lignes:
            version = version_lue
            # Sans rôle créé, la jointure donne une seule ligne, vide.
            if cast("UUID | None", role) is None:
                continue
            noms[str(role)] = nom
            numeros[str(role)] = numero_lu
            siens = droits.setdefault(str(role), set())
            if cast("str | None", droit) is not None:
                siens.add(droit)
                if portee != TOUTES:
                    limites.setdefault(str(role), {})[droit] = cast("Portee", portee)
        crees = [
            RoleCree(cle, nom, frozenset(droits[cle]), numeros[cle], limites.get(cle, {}))
            for cle, nom in noms.items()
        ]
        return self.composer(client, version, crees)

    def composer(self, client: UUID, version: int, crees: Sequence[RoleCree]) -> Politique:
        """Prépare les règles d'un client sans la base, d'après une copie de secours.

        Args:
            client: Le client.
            version: Numéro de ses règles.
            crees: Rôles qu'il a créés.

        Returns:
            Sa politique, qui n'est pas gardée.
        """
        return composer(self._catalogue, client, version, crees)


def version_en_cours() -> sa.ColumnElement[int]:
    """Écrit la lecture du numéro des droits, à mettre dans une autre requête.

    Returns:
        Le numéro du client de la session, 0 s'il n'a encore rien changé.
    """
    return sa.func.coalesce(sa.select(VersionDesDroits.version).scalar_subquery(), 0)
