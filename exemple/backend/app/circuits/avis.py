"""Avis : un e-mail à qui doit décider, quand des éléments arrivent à son étape.

Les arrivées de dix minutes font un seul message par personne. Cent bons de commande envoyés dans la
matinée ne remplissent donc pas une messagerie.

Le message part à ceux que « À valider » montrerait : les règles de l'étape, de l'équipe, de la
propre saisie et des remplaçants s'appliquent par le même code.
"""

from collections import defaultdict
from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
from itertools import groupby
from typing import cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge, projet
from app.base.connexion import REGLAGE
from app.base.verrous import A_VALIDER
from app.circuits import remplacants
from app.circuits.circuit import Circuits
from app.circuits.demandes import examiner_ensemble
from app.circuits.modeles import Demande
from app.circuits.regles import Suppleance
from app.comptes.modeles import Compte
from app.courriel import poste
from app.droits.politique import Politiques
from app.forme import Forme
from app.travaux.travail import Travail

ENSEMBLE = timedelta(minutes=10)
"""Temps dont les arrivées font un seul message."""

CITES = 10
"""Éléments nommés dans un message. Le nombre dit le reste."""

_ORIGINE = datetime(2000, 1, 1, tzinfo=UTC)
_PERSONNEL = sa.func.public.kora_personnel


class Arrivee(Forme):
    """Un élément arrive à une étape.

    Attributes:
        demande: La demande.
        etape: Numéro de l'étape.
    """

    demande: UUID
    etape: int


class Avis:
    """Prévient ceux qui décident.

    Attributes:
        travail: Le travail de fond, à donner aux ouvriers.
    """

    def __init__(self, circuits: Circuits, politiques: Politiques) -> None:
        """Prépare les avis.

        Args:
            circuits: Les circuits de l'application.
            politiques: Droits des clients.
        """
        self._circuits = circuits
        self._politiques = politiques
        self.travail = Travail(
            "circuits.avis", "Prévenir qui doit valider", Arrivee, self._prevenir
        )

    async def arriver(self, session: AsyncSession, demande: Demande) -> None:
        """Retient qu'un élément arrive à une étape. « demandes » l'appelle.

        Args:
            session: Session de la base.
            demande: La demande, à sa nouvelle étape.
        """
        if not poste.est_ouvert(session, bouton=True):
            return
        await self.travail.lancer(
            session, Arrivee(demande=demande.id, etape=demande.etape), le=prochain_depart()
        )

    async def _prevenir(self, session: AsyncSession, donnees: Arrivee) -> None:
        """Écrit un message à chaque personne attendue. C'est le travail de fond.

        Args:
            session: Session de la base, chez le client.
            donnees: Une arrivée. Les autres du même moment sont prises avec elle.
        """
        arrivees = {
            (arrivee.demande, arrivee.etape)
            for arrivee in (donnees, *await self.travail.prendre_les_suivants(session))
        }
        lues = await session.scalars(
            sa.select(Demande)
            .where(Demande.id.in_({demande for demande, _ in arrivees}), Demande.etat == A_VALIDER)
            .order_by(Demande.module, Demande.envoyee_le, Demande.id)
        )
        # Passée à l'étape suivante depuis, elle a une autre arrivée. Le module d'une demande
        # ancienne peut aussi avoir été retiré.
        restent = [
            demande
            for demande in lues
            if (demande.id, demande.etape) in arrivees and demande.module in self._circuits
        ]
        attendues = await self._chercher_qui_decide(session, restent)
        if not attendues:
            return
        personnes = {
            compte.id: compte
            for compte in await session.scalars(
                sa.select(Compte).where(
                    Compte.id.in_({*attendues, *(demande.envoyee_par for demande in restent)})
                )
            )
        }
        lignes = await self._nommer(session, restent, personnes)
        for qui in sorted(attendues):
            await self._ecrire(session, personnes[qui], attendues[qui], lignes)

    async def _chercher_qui_decide(
        self, session: AsyncSession, demandes: Sequence[Demande]
    ) -> dict[UUID, list[Demande]]:
        """Cherche qui peut décider maintenant.

        Args:
            session: Session de la base.
            demandes: Les demandes à valider, rangées par module.

        Returns:
            Les demandes de chaque personne. Absente, elle n'y est pas si quelqu'un la remplace.
        """
        if not demandes:
            return {}
        droits = await self._politiques.lire(session, cast("UUID", session.info[REGLAGE]))
        remplacements = await remplacants.en_cours(session)
        attendues: defaultdict[UUID, list[Demande]] = defaultdict(list)
        for module, siennes in groupby(demandes, key=_module):
            ensemble = [*siennes]
            examens = await examiner_ensemble(session, self._circuits[module], droits, ensemble)
            for demande, examen in zip(ensemble, examens, strict=True):
                for qui in _presents(examen.decideurs(), remplacements):
                    attendues[qui].append(demande)
        return attendues

    async def _nommer(
        self, session: AsyncSession, demandes: Sequence[Demande], personnes: dict[UUID, Compte]
    ) -> dict[UUID, str]:
        """Écrit la ligne de chaque élément.

        Args:
            session: Session de la base.
            demandes: Les demandes.
            personnes: Au moins ceux qui les ont envoyées, par compte.

        Returns:
            Par demande, comme « Dépenses : Climatiseur, de Koffi ». Un nom personnel, comme celui
            d'un patient, n'y est pas : l'e-mail reste chez le fournisseur de la messagerie, et un
            effacement ne l'y retrouverait pas.
        """
        caches = {
            module
            for module in {demande.module for demande in demandes}
            if await session.scalar(sa.select(_PERSONNEL(module)))
        }
        lignes: dict[UUID, str] = {}
        for demande in demandes:
            titre = self._circuits[demande.module].titre
            auteur = personnes.get(demande.envoyee_par) if demande.envoyee_par else None
            nom = "un élément" if demande.module in caches else demande.nom
            de = f", de {auteur.nom or auteur.email}" if auteur else ""
            lignes[demande.id] = f"{titre} : {nom}{de}"
        return lignes

    async def _ecrire(
        self,
        session: AsyncSession,
        compte: Compte,
        demandes: Collection[Demande],
        lignes: dict[UUID, str],
    ) -> None:
        """Écrit à une personne.

        Args:
            session: Session de la base.
            compte: Son compte.
            demandes: Ce qui l'attend.
            lignes: La ligne de chaque élément.
        """
        nombre = len(demandes)
        siennes = [lignes[demande.id] for demande in demandes]
        citees = [f"• {ligne}" for ligne in siennes[:CITES]]
        if nombre > CITES:
            reste = nombre - CITES
            citees.append(f"• et {reste} autre{'s' if reste > 1 else ''}")
        annonce = (
            "Un élément attend votre décision :"
            if nombre == 1
            else f"{nombre} éléments attendent votre décision :"
        )
        await poste.envoyer(
            session,
            a=compte.email,
            sujet=f"À valider : {siennes[0].partition(' : ')[2]}"
            if nombre == 1
            else f"À valider : {nombre} éléments, {projet.NOM}",
            texte="\n\n".join(
                [f"Bonjour{f' {compte.nom}' if compte.nom else ''},", annonce, "\n".join(citees)]
            ),
            bouton=("Voir ce qui m'attend", "/validation/"),
        )


def _presents(decideurs: Sequence[UUID], remplacements: Sequence[Suppleance]) -> Sequence[UUID]:
    """Retire les personnes absentes dont le remplaçant peut décider.

    « Examen.remplaces » ne suffit pas : il ne dit rien d'un remplaçant que l'étape désigne déjà, et
    ne garde qu'une personne pour celui qui en remplace deux.

    Args:
        decideurs: Comptes qui peuvent décider.
        remplacements: Ceux qui sont en cours.

    Returns:
        Ceux qui restent. Tous, si chacun compte sur un autre : la demande attendrait sinon sans que
        personne le sache.
    """
    remplacees = {
        absent
        for absent, remplacant, _ in remplacements
        if absent in decideurs and remplacant in decideurs
    }
    return [qui for qui in decideurs if qui not in remplacees] or decideurs


def prochain_depart() -> datetime:
    """Donne le moment où partent les messages des arrivées de maintenant.

    Returns:
        La prochaine dizaine de minutes : 9 h 10 pour une arrivée à 9 h 04. Toutes celles du même
        moment ont donc la même date, et partent ensemble.
    """
    maintenant = horloge.maintenant()
    return maintenant + ENSEMBLE - (maintenant - _ORIGINE) % ENSEMBLE


def _module(demande: Demande) -> str:
    """Donne le module d'une demande, pour les ranger.

    Args:
        demande: La demande.

    Returns:
        Sa table.
    """
    return demande.module
