"""Événements entre modules : qui les reçoit, dans quel ordre, et ce qui les arrête.

Ces tests n'ouvrent aucune base. Ceux de chaque module vérifient le reste : un refus défait tout.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import replace

import pytest
from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.evenements import (
    ABONNEMENTS,
    EN_COURS,
    Abonnement,
    Annonces,
    AnnonceSansFinError,
    Evenement,
    Geste,
    SuiteRefuseeError,
)
from app.module import Module, reunir
from app.saisie import SaisieRefuseeError


class Fiche(BaseModel):
    """Élément d'essai.

    Attributes:
        nom: Son nom.
    """

    nom: str


FICHE = Fiche(nom="Kouassi")


def ouvrir(abonnements: Sequence[Abonnement] | None) -> AsyncSession:
    """Prépare une session, comme la base le fait pour une demande.

    Args:
        abonnements: Ceux de l'application, ou None s'ils n'ont pas été donnés.

    Returns:
        La session, sans base derrière.
    """
    session = AsyncSession()
    session.info[ABONNEMENTS] = abonnements
    return session


def test_un_abonne_recoit_les_gestes_qu_il_a_demandes() -> None:
    fiches, autres = Annonces[Fiche]("Fiches"), Annonces[Fiche]("Autres")
    recus: list[tuple[str, Geste, Fiche | None]] = []

    async def tout(_: AsyncSession, evenement: Evenement[Fiche]) -> None:
        """Note chaque geste.

        Args:
            _: Session de la base.
            evenement: Ce qui est arrivé.
        """
        recus.append(("tout", evenement.geste, evenement.avant))

    async def fins(_: AsyncSession, evenement: Evenement[Fiche]) -> None:
        """Note les suppressions.

        Args:
            _: Session de la base.
            evenement: Ce qui est arrivé.
        """
        recus.append(("fins", evenement.geste, evenement.avant))

    session = ouvrir([fiches.abonner(fins, Geste.SUPPRIME), fiches.abonner(tout)])
    avant = Fiche(nom="Kouasi")
    for evenement in (
        Evenement(Geste.AJOUTE, FICHE),
        Evenement(Geste.MODIFIE, FICHE, avant),
        Evenement(Geste.SUPPRIME, FICHE),
    ):
        assert asyncio.run(fiches.annoncer(session, evenement))
        assert not asyncio.run(autres.annoncer(session, evenement))
    assert recus == [
        ("tout", Geste.AJOUTE, None),
        ("tout", Geste.MODIFIE, avant),
        ("fins", Geste.SUPPRIME, None),
        ("tout", Geste.SUPPRIME, None),
    ]
    # Sans abonné, le module n'a pas à lire l'élément d'avant.
    assert fiches.ecoutees(session, Geste.REMIS)
    assert not autres.ecoutees(session, Geste.REMIS)
    seul = ouvrir([fiches.abonner(fins, Geste.SUPPRIME)])
    assert not fiches.ecoutees(seul, Geste.REMIS)
    assert not asyncio.run(fiches.annoncer(seul, Evenement(Geste.REMIS, FICHE)))


def test_un_refus_arrete_les_suivants_et_remonte() -> None:
    fiches = Annonces[Fiche]("Fiches")
    recus: list[str] = []

    async def refuser(_session: AsyncSession, _evenement: Evenement[Fiche]) -> None:
        """Refuse tout.

        Args:
            _session: Session de la base.
            _evenement: Ce qui est arrivé.

        Raises:
            ValueError: Toujours.
        """
        raise ValueError("le stock est vide")

    async def suivre(_session: AsyncSession, _evenement: Evenement[Fiche]) -> None:
        """Note qu'il a été appelé.

        Args:
            _session: Session de la base.
            _evenement: Ce qui est arrivé.
        """
        recus.append("suivant")

    session = ouvrir([fiches.abonner(refuser), fiches.abonner(suivre)])
    with pytest.raises(ValueError, match="le stock est vide"):
        asyncio.run(fiches.annoncer(session, Evenement(Geste.AJOUTE, FICHE)))
    assert recus == []
    # La session peut encore annoncer.
    assert EN_COURS not in session.info


def test_chacun_apprend_les_gestes_dans_l_ordre_ou_ils_sont_faits() -> None:
    fiches = Annonces[Fiche]("Fiches")
    recus: list[tuple[Geste, str]] = []
    corrigee = Fiche(nom="Kouassi Awa")

    async def corriger(session: AsyncSession, _: Evenement[Fiche]) -> None:
        """Corrige la fiche qui vient d'être ajoutée, ce qui s'annonce aussi.

        Args:
            session: Session de la base.
            _: Ce qui est arrivé.
        """
        assert await fiches.annoncer(session, Evenement(Geste.MODIFIE, corrigee, FICHE))

    async def noter(_: AsyncSession, evenement: Evenement[Fiche]) -> None:
        """Garde le dernier nom connu.

        Args:
            _: Session de la base.
            evenement: Ce qui est arrivé.
        """
        recus.append((evenement.geste, evenement.element.nom))

    session = ouvrir([fiches.abonner(corriger, Geste.AJOUTE), fiches.abonner(noter)])
    asyncio.run(fiches.annoncer(session, Evenement(Geste.AJOUTE, FICHE)))
    # À l'envers, « noter » garderait l'ancien nom.
    assert recus == [(Geste.AJOUTE, "Kouassi"), (Geste.MODIFIE, "Kouassi Awa")]


class Courte(BaseModel):
    """Ce qu'un abonné enregistre.

    Attributes:
        objet: Un texte court.
    """

    objet: str = Field(max_length=3)


@pytest.mark.parametrize("metier", [True, False])
def test_ce_qu_un_abonne_ne_peut_pas_enregistrer_porte_le_nom_de_son_module(
    metier: bool,
) -> None:
    fiches = Annonces[Fiche]("Fiches")

    async def suivre(_session: AsyncSession, evenement: Evenement[Fiche]) -> None:
        """Enregistre ce que son module n'admet pas.

        Args:
            _session: Session de la base.
            evenement: Ce qui est arrivé.

        Raises:
            SaisieRefuseeError: Le métier refuse. Sinon, c'est la forme.
        """
        if metier:
            raise SaisieRefuseeError({"objet": "Il est déjà pris."})
        Courte(objet=evenement.element.nom)

    abonnements = reunir([Module("Relances", (), APIRouter(), (fiches.abonner(suivre),))])
    with pytest.raises(SuiteRefuseeError) as refus:
        asyncio.run(fiches.annoncer(ouvrir(abonnements), Evenement(Geste.AJOUTE, FICHE)))
    assert refus.value.module == "Relances"
    assert isinstance(refus.value.refus, SaisieRefuseeError) is metier


def test_des_abonnes_qui_se_repondent_sont_arretes() -> None:
    fiches = Annonces[Fiche]("Fiches")

    async def repondre(session: AsyncSession, evenement: Evenement[Fiche]) -> None:
        """Change la fiche dont on lui parle, ce qui l'annonce encore.

        Args:
            session: Session de la base.
            evenement: Ce qui est arrivé.
        """
        await fiches.annoncer(session, evenement)

    session = ouvrir([fiches.abonner(repondre)])
    with pytest.raises(AnnonceSansFinError, match=r"« Fiches » .*repondre"):
        asyncio.run(fiches.annoncer(session, Evenement(Geste.MODIFIE, FICHE)))


def test_une_base_ouverte_sans_les_abonnes_le_dit() -> None:
    # Ne rien annoncer en silence donnerait une facture sans sa relance.
    fiches = Annonces[Fiche]("Fiches")
    with pytest.raises(RuntimeError, match=r"base\.abonnements = reunir\(MODULES\)"):
        asyncio.run(fiches.annoncer(ouvrir(None), Evenement(Geste.AJOUTE, FICHE)))


def test_les_abonnements_suivent_l_ordre_des_modules() -> None:
    fiches = Annonces[Fiche]("Fiches")

    async def rien(_session: AsyncSession, _evenement: Evenement[Fiche]) -> None:
        """Ne fait rien.

        Args:
            _session: Session de la base.
            _evenement: Ce qui est arrivé.
        """

    premier, second = fiches.abonner(rien, Geste.AJOUTE), fiches.abonner(rien, Geste.REMIS)
    modules = (
        Module("Achats", (), APIRouter(), (premier,)),
        Module("Stocks", (), APIRouter()),
        Module("Ventes", (), APIRouter(), (second,)),
    )
    assert reunir(modules) == (
        replace(premier, module="Achats"),
        replace(second, module="Ventes"),
    )
