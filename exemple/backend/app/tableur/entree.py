"""Recevoir un fichier Excel, le contrôler, puis ajouter ce qu'il contient.

La page envoie deux fois le même fichier : une première pour savoir ce qui ne va pas, sans rien
enregistrer, puis une seconde pour l'ajouter. Rien n'est donc gardé sur le serveur entre les deux,
et le second envoi est contrôlé comme le premier.
"""

import asyncio
import hashlib
from collections import Counter
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from typing import Annotated, cast
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, Header, Request
from fastapi.responses import Response
from starlette.requests import ClientDisconnect

from app.base.client import SessionDuClient
from app.base.evenements import SuiteRefuseeError
from app.comptes.acces import Moi, Peut
from app.comptes.envois import EnvoiUnique
from app.comptes.trace import tracer
from app.contrats.commun import ControleDImport, ImportFait
from app.erreurs import ProblemeError, lire_les_raisons
from app.forme import Forme
from app.saisie import SaisieRefuseeError
from app.securite import LIMITE, Limite
from app.tableur.export import GENRE
from app.tableur.importation import Import, Lot
from app.tableur.lecture import TAILLE_MAXIMALE, FichierRefuseError, ouvrir
from app.tableur.modele import ecrire_le_modele

SILENCE = 30
"""Secondes sans rien recevoir après lesquelles un envoi est abandonné."""

A_LA_FOIS = 2
"""Fichiers lus ou ajoutés en même temps, pour toute l'application. Les autres attendent leur tour :
chacun peut prendre des centaines de Mo, et une connexion à la base pendant quinze secondes."""

en_cours: Counter[UUID] = Counter()
"""Fichiers en cours, par compte : de leur réception à leur ajout."""


class ReceptionExcel:
    """Un fichier Excel envoyé par la personne de la demande. Une route prend « EntreeExcel »."""

    def __init__(
        self,
        requete: Request,
        session: SessionDuClient,
        moi: Moi,
        peut: Peut,
        cle: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
    ) -> None:
        """Prépare la réception. Rien n'est encore lu.

        Args:
            requete: La demande, dont le corps est le fichier lui-même.
            session: Session de la base.
            moi: Session de la personne.
            peut: Dit si elle a un droit.
            cle: Numéro donné par la page, pour ne pas ajouter deux fois le même fichier.
        """
        self._requete = requete
        self._session = session
        self._compte = moi.compte
        self._peut = peut
        self._cle = cle
        etat = requete.app.state
        if not hasattr(etat, "imports"):
            etat.imports = asyncio.Semaphore(A_LA_FOIS)
        self._tour = cast("asyncio.Semaphore", etat.imports)

    async def donner_le_modele[Saisie: Forme](self, attendu: Import[Saisie]) -> Response:
        """Rend le fichier vide à remplir.

        Args:
            attendu: Ce que le module attend.

        Returns:
            Le fichier.
        """
        contenu = await asyncio.to_thread(ecrire_le_modele, attendu)
        nom = quote(f"{attendu.classeur.titre} à remplir.xlsx", safe="")
        return Response(
            contenu,
            media_type=GENRE,
            headers={"content-disposition": f"attachment; filename*=UTF-8''{nom}"},
        )

    async def controler[Saisie: Forme](self, attendu: Import[Saisie]) -> ControleDImport:
        """Dit ce que donnerait un fichier, sans rien enregistrer.

        Args:
            attendu: Ce que le module attend.

        Returns:
            Ce qui est prêt, et tout ce qui ne va pas.

        Raises:
            ProblemeError: Ce n'est pas un fichier Excel qui se lit : réponse 415 ou 413.
        """
        with self._une_a_la_fois():
            contenu = await self._recevoir()
            async with self._tour:
                lot = await self._lire(attendu, contenu)
                await lot.chercher(self._session, self._peut)
                # Le contrôle se fait sans la base : une autre demande peut prendre la connexion.
                await self._session.commit()
                await asyncio.to_thread(lot.controler)
                await lot.comparer(self._session)
        return lot.dire()

    async def ajouter[Saisie: Forme](
        self, attendu: Import[Saisie], ajouter: Callable[[Saisie], Awaitable[object]]
    ) -> ImportFait:
        """Ajoute tout ce qu'un fichier contient, ou rien.

        Args:
            attendu: Ce que le module attend.
            ajouter: Ajoute un élément, comme « ajouter » de « depot.py ».

        Returns:
            Le nombre d'éléments ajoutés. Le même envoi, répété après une coupure, rend la même
            réponse et n'ajoute rien.

        Raises:
            ProblemeError: Le fichier ne se lit pas (415 ou 413), un élément est refusé (422), ou le
                premier envoi de la personne n'est pas fini (429).

        Example:
            Dans « routes.py »::

                return await entree.ajouter(
                    IMPORT, lambda saisie: depot.ajouter(session, saisie, peut)
                )
        """
        with self._une_a_la_fois():
            contenu = await self._recevoir()
            empreinte = hashlib.sha256(f"import {self._requete.url.path}\n".encode())
            empreinte.update(contenu)
            envoi = EnvoiUnique(self._session, self._compte.id, self._cle, empreinte.hexdigest())
            async with self._tour:
                # Avant « une_fois », qui prend une connexion et la garde jusqu'au bout.
                lot = await self._lire(attendu, contenu)
                return await envoi.une_fois(
                    ImportFait, lambda: self._ajouter(attendu, lot, ajouter)
                )

    async def _ajouter[Saisie: Forme](
        self,
        attendu: Import[Saisie],
        lot: Lot[Saisie],
        ajouter: Callable[[Saisie], Awaitable[object]],
    ) -> ImportFait:
        """Contrôle à nouveau le fichier, puis ajoute chaque élément.

        Args:
            attendu: Ce que le module attend.
            lot: Le fichier, lu.
            ajouter: Ajoute un élément.

        Returns:
            Le nombre d'éléments ajoutés.

        Raises:
            ProblemeError: Un élément est refusé : réponse 422. Rien n'est alors enregistré.
        """
        await lot.chercher(self._session, self._peut)
        await asyncio.to_thread(lot.controler)
        await lot.comparer(self._session)
        if lot.dire().refus:
            raise ProblemeError(422, _expliquer(lot.dire()))
        prets = lot.prets
        for element in prets:
            try:
                lot.retenir(element, await ajouter(lot.relier(element)))
            except SaisieRefuseeError as refus:
                lot.situer(element, refus.refus)
                raise ProblemeError(422, _expliquer(lot.dire())) from None
            except SuiteRefuseeError as refus:
                raisons = " ".join(lire_les_raisons(refus))
                lot.situer(element, {"": f"« {refus.module} » ne l'accepte pas. {raisons}"})
                raise ProblemeError(422, _expliquer(lot.dire())) from None
        nombre = len(prets)
        pluriel = "s" if nombre > 1 else ""
        fait = f"Import Excel dans « {attendu.classeur.titre} » : {nombre} élément{pluriel}"
        await tracer(self._session, self._compte, fait)
        return ImportFait(ajoutes=nombre)

    async def _lire[Saisie: Forme](self, attendu: Import[Saisie], contenu: bytes) -> Lot[Saisie]:
        """Lit un fichier. Rien n'y est encore contrôlé.

        Args:
            attendu: Ce que le module attend.
            contenu: Le fichier.

        Returns:
            Ses éléments.

        Raises:
            ProblemeError: Il ne se lit pas : réponse 415.
        """
        lot = Lot(attendu)
        try:
            # À côté des autres demandes : un gros fichier demande plusieurs secondes de calcul.
            await asyncio.to_thread(lambda: lot.lire(ouvrir(contenu)))
        except FichierRefuseError as refus:
            raise ProblemeError(415, str(refus)) from None
        return lot

    async def _recevoir(self) -> bytes:
        """Reçoit le fichier.

        Returns:
            Son contenu.

        Raises:
            ProblemeError: Il est trop grand (413), ou l'envoi s'est arrêté (408).
        """
        # Un peu plus que permis : c'est ici que le refus se dit, avec la limite.
        cast("Limite", self._requete.scope[LIMITE]).octets = TAILLE_MAXIMALE + 1_048_576
        # Rend la connexion avant l'attente : sur un réseau lent, l'envoi peut durer des minutes.
        await self._session.commit()
        contenu = bytearray()
        flux = self._requete.stream()
        try:
            while True:
                async with asyncio.timeout(SILENCE):
                    morceau = await anext(flux, None)
                if morceau is None:
                    return bytes(contenu)
                contenu += morceau
                if len(contenu) > TAILLE_MAXIMALE:
                    raise ProblemeError(413, "Ce fichier dépasse 5 Mo. Partagez-le en plusieurs.")
        except TimeoutError, ClientDisconnect:
            raise ProblemeError(408, "L'envoi du fichier s'est arrêté. Recommencez.") from None

    @contextmanager
    def _une_a_la_fois(self) -> Generator[None]:
        """Refuse un second fichier de cette personne tant que le premier n'est pas fini.

        Yields:
            Rien.

        Raises:
            ProblemeError: Elle en a déjà une en cours : réponse 429.
        """
        if en_cours[self._compte.id]:
            raise ProblemeError(
                429,
                "Votre fichier précédent est encore en cours. Attendez une minute, puis "
                "recommencez ici : si c'est le même, il ne sera pas ajouté deux fois.",
            )
        compte = self._compte.id
        en_cours[compte] += 1
        try:
            yield
        finally:
            del en_cours[compte]


EntreeExcel = Annotated[ReceptionExcel, Depends(ReceptionExcel)]
"""À mettre dans les arguments d'une route qui reçoit un fichier Excel."""


def _expliquer(controle: ControleDImport) -> str:
    """Dit pourquoi rien n'a été ajouté.

    Args:
        controle: Le contrôle du fichier, qui a au moins un refus.

    Returns:
        La phrase, avec la place du premier refus.
    """
    refus = controle.refus[0]
    ligne = f", ligne {refus.ligne}" if refus.ligne else ""
    colonne = f", « {refus.colonne} »" if refus.colonne else ""
    return f"Rien n'a été ajouté. Feuille « {refus.feuille} »{ligne}{colonne} : {refus.raison}"
