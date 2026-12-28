"""Déclarer un travail de fond, et le lancer.

Example:
    Le rappel d'une consultation, dans app/modules/consultations/travaux.py::

        class Rappel(Forme):
            consultation: UUID

        async def rappeler(session: AsyncSession, donnees: Rappel) -> None:
            consultation = await depot.lire(session, donnees.consultation)
            if consultation is None:
                return  # Annulée depuis : plus rien à rappeler.
            ...

        RAPPEL = Travail("consultations.rappel", "Rappeler une consultation", Rappel, rappeler)

    Dans son __init__.py, pour que l'application le connaisse::

        MODULE = Module("Consultations", DROITS, routeur, travaux=(RAPPEL,))

    Dans une route ou un abonné, la veille à la même heure::

        await RAPPEL.lancer(
            session, Rappel(consultation=lue.id), le=lue.debut - timedelta(days=1)
        )
"""

import contextlib
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel, ValidationError
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import horloge
from app.base.connexion import COMPTE, REVEIL
from app.travaux.rythme import Rythme
from app.travaux.tables import Etat, LigneDeTravail

ENSEMBLE_AU_PLUS = 1000
"""Travaux que « prendre_les_suivants » prend à la fois, au plus."""

_NOM = re.compile(r"[a-z][a-z0-9_-]*\.[a-z][a-z0-9_-]*")
_ECOUTEE = "kora.reveil_au_depart"


class TravailMalDeclareError(Exception):
    """Un travail est mal déclaré : l'application refuse de démarrer."""


class TravailRefuseError(Exception):
    """À lever quand un travail ne peut pas se faire, avec une phrase à montrer.

    La phrase paraît dans la page « Travaux ». Elle ne nomme donc personne. Le travail recommence
    plus tard, comme après toute autre erreur.

    Attributes:
        definitif: Vrai si recommencer ne changerait rien : le travail s'arrête, et une personne
            décide.

    Example:
        ::

            raise TravailRefuseError("La boîte d'envoi ne répond pas.")
            raise TravailRefuseError("Cette adresse n'existe pas.", definitif=True)
    """

    def __init__(self, raison: str, *, definitif: bool = False) -> None:
        """Prépare le refus.

        Args:
            raison: La phrase à montrer.
            definitif: Vrai pour ne pas recommencer.
        """
        super().__init__(raison)
        self.definitif = definitif


@dataclass(frozen=True, slots=True)
class Travail[Donnees: BaseModel]:
    """Un travail que l'application sait faire en arrière-plan.

    La fonction reçoit une session chez le client qui l'a lancé. Ce qu'elle y écrit et la fin du
    travail sont une seule transaction : une coupure défait tout, et il recommence. Elle ne valide
    donc jamais elle-même (« commit »). Ce qui sort de la base, comme un appel à un autre service,
    peut se produire deux fois dans ce cas.

    Attributes:
        nom: Nom dans la file : le module, un point, le travail. Ne plus le changer ensuite :
            ceux qui attendent porteraient l'ancien.
        titre: Ce que la page « Travaux » en dit.
        forme: Ce qu'il lui faut. Des identifiants plutôt que des valeurs : elles auraient changé
            quand le travail se fait, et un effacement ne les retrouverait pas.
        faire: Fonction qui le fait.
        chaque: Quand il revient de lui-même, chez chaque client. None : seulement quand le code le
            lance. Un travail régulier se fait sans données : tous les champs de « forme » ont
            alors une valeur de départ.
        essais: Nombre d'essais avant d'abandonner.
        duree: Temps donné à un essai.
        perime: Retard au-delà duquel une personne décide s'il faut encore le faire : après trois
            jours d'arrêt, un rappel ne part plus seul. Un travail régulier n'a pas de retard : il
            se fait une fois, puis attend la suivante.
    """

    nom: str
    titre: str
    forme: type[Donnees]
    faire: Callable[[AsyncSession, Donnees], Awaitable[None]]
    chaque: Rythme | None = None
    essais: int = 6
    duree: timedelta = timedelta(minutes=10)
    perime: timedelta = timedelta(days=1)

    def __post_init__(self) -> None:
        """Refuse une déclaration qui ne marcherait pas.

        Raises:
            TravailMalDeclareError: Le nom n'a pas la forme attendue, aucun essai n'est permis, ou
                un travail régulier demande des données.
        """
        if not _NOM.fullmatch(self.nom):
            raise TravailMalDeclareError(
                f"« {self.nom} » : écrivez le module, un point, puis le travail, en minuscules et"
                " sans accent, comme « consultations.rappel »"
            )
        if self.essais < 1:
            raise TravailMalDeclareError(f"« {self.nom} » : il faut au moins un essai")
        demandes = [nom for nom, champ in self.forme.model_fields.items() if champ.is_required()]
        if self.chaque is not None and demandes:
            raise TravailMalDeclareError(
                f"« {self.nom} » revient de lui-même : personne ne remplit « {demandes[0]} »."
                " Donnez-lui une valeur de départ"
            )

    async def lancer(
        self, session: AsyncSession, donnees: Donnees, *, le: datetime | None = None
    ) -> UUID:
        """Met le travail dans la file, avec ce que la session enregistre.

        Si la demande échoue, le travail n'existe pas non plus.

        Args:
            session: Session de la base, celle de la demande.
            donnees: Ce qu'il lui faut.
            le: Date à partir de laquelle le faire, avec son fuseau. None, ou une date déjà passée :
                dès l'enregistrement.

        Returns:
            Son identifiant dans la file.

        Raises:
            ValueError: La date n'a pas de fuseau : elle voudrait dire une autre heure sur un autre
                serveur.
        """
        if le is not None and le.tzinfo is None:
            raise ValueError("la date du travail n'a pas de fuseau")
        maintenant = horloge.maintenant()
        compte = session.info.get(COMPTE)
        ligne = LigneDeTravail(
            genre=self.nom,
            donnees=donnees.model_dump(mode="json"),
            # Un rappel « trois jours avant » pour demain n'est pas en retard : il part maintenant.
            a_faire_le=max(le or maintenant, maintenant),
            lance_le=maintenant,
            lance_par=UUID(compte) if compte else None,
        )
        session.add(ligne)
        await session.flush()
        _reveiller_au_depart(session)
        return ligne.id

    async def prendre_les_suivants(self, session: AsyncSession) -> list[Donnees]:
        """Prend, depuis la fonction qui fait ce travail, les autres du même nom déjà à faire.

        Pour faire en une fois ce qui n'a pas de sens un par un : cinquante demandes dans la matinée
        font un seul e-mail, et non cinquante. Ils quittent la file. Si la fonction échoue, ils y
        reviennent.

        Args:
            session: Session que la fonction a reçue.

        Returns:
            Ce qu'il leur fallait, le plus ancien d'abord, « ENSEMBLE_AU_PLUS » au plus. Un travail
            qu'un autre ouvrier a déjà pris n'y est pas : il se fait à part.

        Example:
            Un résumé des ventes, demandé à chaque vente pour la même heure::

                async def resumer(session: AsyncSession, donnees: Vente) -> None:
                    ventes = [donnees, *await RESUME.prendre_les_suivants(session)]
        """
        lignes = await session.scalars(
            sa.select(LigneDeTravail)
            .where(
                LigneDeTravail.genre == self.nom,
                LigneDeTravail.etat == Etat.ATTENTE,
                LigneDeTravail.commence_le.is_(None),
                LigneDeTravail.a_faire_le <= horloge.maintenant(),
            )
            .order_by(LigneDeTravail.a_faire_le, LigneDeTravail.id)
            .limit(ENSEMBLE_AU_PLUS)
            # Deux ouvriers qui prennent chacun le travail de l'autre s'attendraient sans fin.
            .with_for_update(skip_locked=True)
        )
        pris: list[Donnees] = []
        for ligne in lignes:
            # Écrit autrement par une version d'avant, il échoue seul, sans arrêter ceux-ci.
            with contextlib.suppress(ValidationError):
                pris.append(self.forme.model_validate(ligne.donnees))
                await session.delete(ligne)
        await session.flush()
        return pris


def _reveiller_au_depart(session: AsyncSession) -> None:
    """Réveille les ouvriers quand la session aura enregistré.

    Args:
        session: Session de la base.
    """
    reveil = cast("Callable[[], None] | None", session.info.get(REVEIL))
    if reveil is None or session.info.get(_ECOUTEE):
        return
    session.info[_ECOUTEE] = True

    def prevenir(_: Session) -> None:
        """Réveille les ouvriers. Un point de reprise le fait aussi : ils ne trouvent rien encore.

        Args:
            _: La session, inutile ici.
        """
        reveil()

    event.listen(session.sync_session, "after_commit", prevenir)
