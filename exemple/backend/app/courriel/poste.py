"""Poste : met les messages dans la file des travaux de fond, puis les fait partir.

Un message dans la file est chiffré. Il porte une adresse, souvent un nom, parfois un lien qui ouvre
un compte : une sauvegarde volée n'en apprend rien.

Example:
    La veille d'un rendez-vous, dans app/modules/consultations/travaux.py::

        from app.courriel import poste

        async def rappeler(session: AsyncSession, donnees: Rappel) -> None:
            consultation = await depot.lire(session, donnees.consultation)
            await poste.envoyer(
                session,
                a=consultation.email,
                sujet="Votre rendez-vous de demain",
                texte=f"{consultation.patient}, nous vous attendons à 9 heures.",
                bouton=("Voir le rendez-vous", f"/consultations/?voir={consultation.id}"),
                jusqu_a=consultation.debut,
            )
"""

import asyncio
import base64
from datetime import datetime, timedelta
from typing import cast
from urllib.parse import urlsplit
from uuid import UUID, uuid7

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.connexion import REGLAGE
from app.courriel.boite import est_un_email
from app.courriel.expedition import (
    EntreeRefuseeError,
    demander_un_jeton,
    expedier,
    montrer,
)
from app.courriel.message import Bouton, Message, rediger
from app.reglages import Reglages
from app.secret import SecretIllisibleError, chiffrer, cle, dechiffrer
from app.travaux.travail import Travail, TravailRefuseError

POSTE = "kora.poste"
"""Où une session garde le poste de l'application."""

ENVOI = "courriel.envoi"
"""Nom du travail de fond qui fait partir un message."""

PAUSE = timedelta(minutes=5)
"""Temps sans rien demander à une boîte qui vient de refuser son compte. Deux cents messages en
attente feraient sinon deux cents essais, et le compte serait bloqué."""

SANS_BOITE = (
    "Aucune boîte d'envoi n'est réglée. Sur le serveur : « kora-wrapper courriel regler », puis"
    " relancez."
)
ILLISIBLE = "Ce message ne se lit plus : le secret de l'application a changé."
SANS_ADRESSE = (
    "L'application ne connaît pas son adresse, et ce message a un bouton. Sur le serveur :"
    " « kora-wrapper config set domaine », puis relancez."
)
ADRESSE_FAUSSE = (
    "Ce qui est écrit à la place de l'adresse de la personne n'est pas une adresse e-mail. Corrigez"
    " sa fiche."
)
PERIME = "Ce message n'a plus de sens : sa date est passée."

_NOM = sa.text("select public.kora_nom_du_client()")


class Pli(BaseModel):
    """Un message, tel que la file le garde.

    Attributes:
        scelle: Le message chiffré, en base64.
    """

    scelle: str


class Poste:
    """Fait partir les messages d'une application.

    Attributes:
        travail: Le travail de fond, à donner aux ouvriers.
        ouvert: Vrai si un message peut partir, ou se lire sous « kora dev ».
        ouvert_aux_boutons: La même chose pour un message qui a un bouton : l'application doit aussi
            connaître son adresse.
    """

    def __init__(self, reglages: Reglages) -> None:
        """Prépare le poste. Rien n'est encore joint.

        Args:
            reglages: Réglages de l'application.
        """
        self._boite = reglages.boite
        self._adresse = reglages.adresse
        self._par_sous_domaine = reglages.resolution == "sous-domaine"
        self._client_par_defaut = reglages.client_par_defaut
        self._developpement = reglages.developpement
        self._cle = cle(reglages.secret, "courriel")
        self._jeton: tuple[str, datetime] | None = None
        self._refus: tuple[str, datetime] | None = None
        self.ouvert = self._developpement or self._boite is not None
        self.ouvert_aux_boutons = self.ouvert and self._adresse is not None
        # Plus que toutes les attentes d'un envoi : arrêté avant, il pourrait partir quand même.
        self.travail = Travail(
            ENVOI, "Envoyer un e-mail", Pli, self._faire, duree=timedelta(minutes=30)
        )

    def sceller(self, message: Message, client: UUID) -> Pli:
        """Chiffre un message pour la file.

        Args:
            message: Le message.
            client: Son client. Copié chez un autre, il ne se lit plus.

        Returns:
            Le pli.
        """
        clair = message.model_dump_json().encode()
        return Pli(scelle=base64.b64encode(chiffrer(self._cle, clair, lie_a=client.bytes)).decode())

    def desceller(self, pli: Pli, client: UUID) -> Message:
        """Lit un message de la file.

        Args:
            pli: Le pli.
            client: Son client.

        Returns:
            Le message.

        Raises:
            SecretIllisibleError: Le secret de l'application a changé depuis, ou le pli vient d'un
                autre client.
        """
        chiffre = base64.b64decode(pli.scelle)
        return Message.model_validate_json(dechiffrer(self._cle, chiffre, lie_a=client.bytes))

    async def adresse(self, session: AsyncSession, chemin: str) -> str:
        """Donne l'adresse entière d'une page de l'application, chez le client de la session.

        Args:
            session: Session de la base.
            chemin: Fin de l'adresse, comme « /consultations/?voir=… ».

        Returns:
            L'adresse, à mettre dans un message.

        Raises:
            TravailRefuseError: Le serveur n'a pas de domaine : l'application ne sait pas où elle
                est servie. L'adresse que le visiteur a tapée ne la remplace pas : il pourrait y
                mettre la sienne, et recevoir le lien d'un autre.
        """
        if self._adresse is None:
            raise TravailRefuseError(SANS_ADRESSE)
        if not self._par_sous_domaine:
            return self._adresse + chemin
        lue = urlsplit(self._adresse)
        nom = str(await session.scalar(_NOM))
        if self._developpement and nom == self._client_par_defaut:
            return self._adresse + chemin
        # Sur le poste du développeur, un sous-domaine de « 127.0.0.1 » n'existe pas.
        hote = "localhost" if self._developpement else lue.hostname
        port = f":{lue.port}" if lue.port else ""
        return f"{lue.scheme}://{nom}.{hote}{port}{chemin}"

    async def _faire(self, session: AsyncSession, pli: Pli) -> None:
        """Fait partir un message.

        Args:
            session: Session de la base, chez son client.
            pli: Le message.

        Raises:
            EntreeRefuseeError: La boîte d'envoi refuse son compte.
            TravailRefuseError: Il n'est pas parti. La phrase dit pourquoi.
        """
        try:
            message = self.desceller(pli, cast("UUID", session.info[REGLAGE]))
        except SecretIllisibleError as erreur:
            raise TravailRefuseError(ILLISIBLE, definitif=True) from erreur
        if message.jusqu_a is not None and message.jusqu_a <= horloge.maintenant():
            raise TravailRefuseError(PERIME, definitif=True)
        if not est_un_email(message.a):
            raise TravailRefuseError(ADRESSE_FAUSSE, definitif=True)
        # Rien ne part du poste du développeur : le message se lit dans la page « Travaux ».
        if self._developpement and (self._boite is None or not self._boite.locale):
            return
        if self._boite is None:
            raise TravailRefuseError(SANS_BOITE)
        page = await self.adresse(session, message.bouton.chemin) if message.bouton else ""
        courriel = rediger(message, self._boite.expediteur, horloge.maintenant(), page)
        if self._developpement:
            await asyncio.to_thread(montrer, self._boite, courriel)
            return
        if self._refus is not None and self._refus[1] > horloge.maintenant():
            raise TravailRefuseError(self._refus[0])
        try:
            jeton = await self._entrer_chez_microsoft()
            await asyncio.to_thread(expedier, self._boite, courriel, jeton=jeton)
        except EntreeRefuseeError as refus:
            self._jeton, self._refus = None, (str(refus), horloge.maintenant() + PAUSE)
            raise

    async def _entrer_chez_microsoft(self) -> str | None:
        """Donne le jeton de Microsoft, en gardant le même tant qu'il sert.

        Returns:
            Le jeton, ou None si la boîte n'en demande pas.
        """
        if self._boite is None or self._boite.microsoft is None:
            return None
        maintenant = horloge.maintenant()
        if self._jeton is None or self._jeton[1] <= maintenant:
            recu = await asyncio.to_thread(demander_un_jeton, self._boite.microsoft)
            # Cinq minutes de marge : il ne finit pas au milieu d'un envoi.
            self._jeton = (recu.texte, maintenant + timedelta(seconds=recu.duree - 300))
        return self._jeton[0]


def est_ouvert(session: AsyncSession, *, bouton: bool = False) -> bool:
    """Dit si un message partirait, pour proposer autre chose sinon.

    Args:
        session: Session de la base.
        bouton: Vrai si le message a un bouton. Il lui faut alors aussi l'adresse de l'application,
            donc un domaine.

    Returns:
        Vrai si une boîte d'envoi est réglée, ou sous « kora dev ». Faux pour une session que
        l'application n'a pas ouverte, comme celle d'une commande.
    """
    poste = cast("Poste | None", session.info.get(POSTE))
    if poste is None:
        return False
    return poste.ouvert_aux_boutons if bouton else poste.ouvert


async def envoyer(
    session: AsyncSession,
    *,
    a: str,
    sujet: str,
    texte: str,
    bouton: tuple[str, str] | None = None,
    le: datetime | None = None,
    jusqu_a: datetime | None = None,
) -> UUID:
    """Met un e-mail dans la file, avec ce que la session enregistre.

    La page n'attend pas. Si la demande échoue, le message ne part pas. Si la boîte d'envoi ne
    répond pas, il est réessayé, puis attend une décision dans la page « Travaux ».

    Dans un cas rare, la personne le reçoit deux fois : une coupure juste après l'envoi, ou un
    serveur d'e-mails si lent que l'application s'arrête avant sa réponse.

    Args:
        session: Session de la base, celle de la demande ou du travail.
        a: Adresse de la personne. Pour en prévenir plusieurs, appeler une fois par personne. Une
            adresse mal écrite n'arrête rien ici : la page « Travaux » montre ce message refusé.
        sujet: Objet du message.
        texte: Son contenu, sans mise en forme. Une ligne vide sépare deux paragraphes.
        bouton: Ce qu'il dit, et la page qu'il ouvre, comme ("Voir le reçu", "/recus/?voir=…").
        le: Date à partir de laquelle l'envoyer, avec son fuseau. None : tout de suite.
        jusqu_a: Date après laquelle il ne doit plus partir, avec son fuseau. Un rappel n'a plus de
            sens après le rendez-vous.

    Returns:
        Identifiant du travail de fond.

    Raises:
        ValidationError: L'objet ou le texte est vide, la page du bouton ne commence pas par « / »,
            ou une date n'a pas de fuseau.
    """
    poste = cast("Poste", session.info[POSTE])
    message = Message(
        numero=uuid7(),
        a=a,
        sujet=sujet,
        texte=texte,
        bouton=Bouton(texte=bouton[0], chemin=bouton[1]) if bouton else None,
        jusqu_a=jusqu_a,
    )
    pli = poste.sceller(message, cast("UUID", session.info[REGLAGE]))
    return await poste.travail.lancer(session, pli, le=le)
