"""Événements entre modules : « quand une facture est ajoutée, préparer sa relance ».

Le module des factures annonce ce qui lui arrive, sans savoir qui écoute. Celui des relances
s'abonne. Tout se fait dans la transaction de la demande : si la relance ne peut pas être
préparée, la facture n'est pas enregistrée non plus.

Un abonné répond donc vite et ne parle pas à Internet : la personne attend devant sa page, et un
courriel parti ne se rattrape pas si la suite échoue.

Example:
    Le module « Relances », dans son __init__.py::

        from app.modules.factures import public as factures

        MODULE = Module(
            "Relances",
            DROITS,
            routeur,
            abonnements=(factures.ANNONCES.abonner(relancer, Geste.AJOUTE),),
        )

    La fonction, dans son fichier abonnes.py::

        async def relancer(session: AsyncSession, evenement: Evenement[Facture]) -> None:
            await depot.preparer(session, evenement.element.id)
"""

from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast

from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.boucles import refus_de_la_boucle
from app.base.periodes import refus_de_la_periode
from app.base.portees import refus_du_champ
from app.base.suites import refus_de_la_suite
from app.base.unicite import DejaPrisError, refus_de_l_unicite
from app.base.verrous import VerrouilleError, refus_du_verrou
from app.saisie import SaisieRefuseeError

ABONNEMENTS = "kora.abonnements"
"""Où la session garde les abonnements de l'application."""

EN_COURS = "kora.annonces"
"""Où la session garde les annonces qui attendent leur tour, tant qu'il y en a une en cours."""

PROFONDEUR_MAX = 10
"""Annonces nées l'une de l'autre au-delà desquelles on ne s'arrêterait plus."""


class Geste(StrEnum):
    """Ce qui peut arriver à un élément.

    Un élément effacé pour de bon, après son temps dans la corbeille, n'est pas annoncé : sa
    suppression l'a été.
    """

    AJOUTE = "ajouté"
    MODIFIE = "modifié"
    SUPPRIME = "supprimé"
    REMIS = "remis"
    # Les suivants, pour un module qui suit un circuit de validation (app/circuits/circuit.py).
    VALIDE = "validé"
    REFUSE = "refusé"
    RENVOYE = "renvoyé"
    ROUVERT = "rouvert"


@dataclass(frozen=True, slots=True)
class Evenement[Element: BaseModel]:
    """Ce qui vient d'arriver à un élément.

    Attributes:
        geste: Ce qu'on lui a fait.
        element: L'élément après ce geste, tel que l'API le rend. Supprimé, il est tel qu'il
            était juste avant.
        avant: L'élément avant une modification, pour comparer. None pour les autres gestes.
    """

    geste: Geste
    element: Element
    avant: Element | None = None


type Abonne[Element: BaseModel] = Callable[[AsyncSession, Evenement[Element]], Awaitable[None]]
"""Fonction d'un module qui écoute. Lever une erreur défait tout, y compris ce qui est annoncé."""


@dataclass(frozen=True, slots=True)
class Abonnement:
    """Une fonction qui écoute un module. « Annonces.abonner » en donne une.

    Attributes:
        annonces: Ce qu'elle écoute.
        abonne: La fonction.
        gestes: Ce qui l'intéresse.
        module: Titre du module qui écoute, donné par « reunir » (app/module.py).
    """

    annonces: Annonces[Any]
    abonne: Abonne[Any]
    gestes: frozenset[Geste]
    module: str = ""


@dataclass(slots=True)
class _Attente:
    """Annonces d'une session qui ne sont pas encore données.

    Attributes:
        suite: Les annonces, dans l'ordre où les gestes ont été faits : ce qui est arrivé, qui
            l'écoute, et combien d'annonces y ont mené.
        profondeur: Combien d'annonces ont mené à celle que les abonnés reçoivent.
    """

    suite: deque[tuple[Evenement[Any], list[Abonnement], int]]
    profondeur: int = 0


class SuiteRefuseeError(Exception):
    """Un abonné n'a pas pu enregistrer ce qu'un geste entraîne chez lui.

    Sans elle, son refus nommerait un champ de sa propre saisie, et la page le montrerait sous un
    champ de l'élément que la personne a sous les yeux. L'API répond 409 (app/erreurs.py).

    Attributes:
        module: Titre du module qui écoute.
        refus: Ce qui lui a été refusé.
    """

    def __init__(
        self,
        module: str,
        refus: SaisieRefuseeError | ValidationError | VerrouilleError | DejaPrisError,
    ) -> None:
        """Prépare le refus.

        Args:
            module: Titre du module qui écoute.
            refus: Ce qui lui a été refusé.
        """
        super().__init__(module)
        self.module = module
        self.refus = refus


class AnnonceSansFinError(RuntimeError):
    """Des abonnés se répondent sans fin : chacun change ce que l'autre écoute."""


class Annonces[Element: BaseModel]:
    """Ce qu'un module annonce aux autres.

    Chaque module en a une, ANNONCES, que son public.py montre.
    """

    def __init__(self, titre: str) -> None:
        """Prépare les annonces d'un module.

        Args:
            titre: Nom du module, pour les messages.
        """
        self._titre = titre

    def abonner(self, abonne: Abonne[Element], *gestes: Geste) -> Abonnement:
        """Prépare un abonnement, à donner à « Module » par celui qui écoute.

        Args:
            abonne: Fonction appelée à chaque geste. Elle agit au nom de la personne, sans que
                ses droits soient demandés.
            *gestes: Ce qui l'intéresse. Sans rien, tout.

        Returns:
            L'abonnement.
        """
        return Abonnement(self, abonne, frozenset(gestes or Geste))

    def ecoutees(self, session: AsyncSession, geste: Geste) -> bool:
        """Dit si quelqu'un écoute, pour ne pas préparer une annonce pour personne.

        Args:
            session: Session de la base.
            geste: Ce qui va arriver.

        Returns:
            Vrai s'il y a au moins un abonné.
        """
        return bool(self._abonnes(session, geste))

    async def annoncer(self, session: AsyncSession, evenement: Evenement[Element]) -> bool:
        """Appelle chaque abonné, l'un après l'autre, dans l'ordre des modules.

        Un abonné peut faire à son tour un geste qui s'annonce. Cette annonce attend que tous
        aient reçu celle-ci : chacun apprend ainsi les gestes dans l'ordre où ils sont faits.

        Args:
            session: Session de la base. Les abonnés y travaillent : tout est validé ensemble.
            evenement: Ce qui est arrivé.

        Returns:
            Vrai si quelqu'un écoute. Il a pu changer l'élément : relisez-le.

        Raises:
            AnnonceSansFinError: Des abonnés se répondent.
            SuiteRefuseeError: Un abonné a voulu enregistrer ce que son métier refuse, remplir un
                champ que la personne n'a pas le droit de remplir, changer un élément validé, ou
                donner une valeur déjà prise à un champ unique.
            SQLAlchemyError: PostgreSQL refuse autre chose.
            Exception: Le refus d'un abonné. À laisser remonter : rien ne sera enregistré.
        """
        abonnes = self._abonnes(session, evenement.geste)
        if not abonnes:
            return False
        attente = cast("_Attente | None", session.info.get(EN_COURS))
        if attente is not None:
            if attente.profondeur >= PROFONDEUR_MAX:
                noms = ", ".join(f"{a.abonne.__module__}.{a.abonne.__qualname__}" for a in abonnes)
                raise AnnonceSansFinError(
                    f"« {self._titre} » s'annonce sans fin : un de ses abonnés change ce qu'il"
                    f" écoute ({noms}). Abonnez-le à moins de gestes, ou qu'il ne change rien au"
                    " second tour."
                )
            attente.suite.append((evenement, abonnes, attente.profondeur + 1))
            return True
        attente = session.info[EN_COURS] = _Attente(deque([(evenement, abonnes, 1)]))
        try:
            while attente.suite:
                arrive, ecoutants, attente.profondeur = attente.suite.popleft()
                for ecoutant in ecoutants:
                    try:
                        await ecoutant.abonne(session, arrive)
                        # Écrit maintenant : un refus de la base porte ainsi le nom du bon module.
                        await session.flush()
                    except (SaisieRefuseeError, ValidationError) as refus:
                        raise SuiteRefuseeError(ecoutant.module, refus) from refus
                    except SQLAlchemyError as erreur:
                        refus = (
                            refus_du_champ(erreur)
                            or refus_du_verrou(erreur)
                            or refus_de_l_unicite(erreur)
                            or refus_de_la_suite(erreur)
                            or refus_de_la_periode(erreur)
                            or refus_de_la_boucle(erreur)
                        )
                        if refus is None:
                            raise
                        raise SuiteRefuseeError(ecoutant.module, refus) from erreur
        finally:
            del session.info[EN_COURS]
        return True

    def _abonnes(self, session: AsyncSession, geste: Geste) -> list[Abonnement]:
        """Cherche qui écoute un geste.

        Args:
            session: Session de la base.
            geste: Le geste.

        Returns:
            Les abonnements, dans l'ordre des modules.

        Raises:
            RuntimeError: La base a été ouverte sans dire qui écoute.
        """
        connus = cast("Sequence[Abonnement] | None", session.info.get(ABONNEMENTS))
        if connus is None:
            # Se taire donnerait une facture sans sa relance, et personne ne le verrait.
            raise RuntimeError(
                f"« {self._titre} » ne sait pas qui l'écoute. Un script qui ouvre lui-même la base"
                " le dit d'abord : base.abonnements = reunir(MODULES), avec « reunir » de"
                " app/module.py et MODULES de app/modules/registre.py."
            )
        return [a for a in connus if a.annonces is self and geste in a.gestes]
