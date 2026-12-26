"""Catalogue des droits, et décisions prises avec Casbin, sans base."""

import logging
from typing import cast
from uuid import UUID, uuid7

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.droits.catalogue import Catalogue, Droit, DroitMalDeclareError
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE
from app.droits.politique import (
    CONNECTE,
    PUBLIQUE,
    Politique,
    Politiques,
    RoleCree,
    composer,
    permet_a_tous,
)

ACME, GLOBEX = UUID(int=1), UUID(int=2)
COMPTABLE = str(UUID(int=9))
LIRE = Droit("factures.lire", "Voir les factures", lecture=True, membre=True)
REGLER = Droit("factures.regler", "Régler une facture", membre=True)
ANNULER = Droit("factures.annuler", "Annuler une facture")


@pytest.fixture
def catalogue() -> Catalogue:
    """Prépare le catalogue d'un module « Factures ».

    Returns:
        Le catalogue.
    """
    neuf = Catalogue()
    neuf.declarer("Factures", (LIRE, REGLER, ANNULER))
    return neuf


@pytest.mark.parametrize(
    ("droits", "raison"),
    [
        ([Droit("factures", "Voir")], "« module.action »"),
        ([Droit("Factures.Lire", "Voir")], "« module.action »"),
        ([Droit("kora.lire", "Voir")], "réservé"),
        ([Droit("ventes.lire", " ")], "phrase"),
        ([Droit("ventes.lire", "Voir"), Droit("ventes.lire", "Lire")], "déjà déclaré"),
        ([LIRE], "déjà déclaré"),
        ([Droit("ventes.gerer", "Gérer", lecture=True, sensible=True)], "sensible"),
        ([Droit("ventes.gerer", "Gérer", membre=True, sensible=True)], "sensible"),
        ([Droit("ventes.marge", "Voir la marge", champ="marge")], "« table.colonne »"),
        ([Droit("ventes.marge", "Voir la marge", champ="ventes.marge", portee=True)], "tous les"),
    ],
)
def test_un_droit_mal_declare_est_refuse(
    catalogue: Catalogue, droits: list[Droit], raison: str
) -> None:
    with pytest.raises(DroitMalDeclareError, match=raison):
        catalogue.declarer("Ventes", droits)
    # Rien n'entre à moitié.
    assert list(catalogue) == ["factures.lire", "factures.regler", "factures.annuler"]


def test_le_catalogue_se_lit_par_module(catalogue: Catalogue) -> None:
    assert [(m, [d.nom for d in droits]) for m, droits in catalogue.modules()] == [
        ("Factures", ["factures.lire", "factures.regler", "factures.annuler"])
    ]


def test_chaque_role_a_ses_droits_et_pas_les_autres(catalogue: Catalogue) -> None:
    politique = composer(
        catalogue, ACME, 3, [RoleCree(COMPTABLE, "Comptable", frozenset({"factures.annuler"}))]
    )

    attendu = {
        ADMINISTRATEUR: {"factures.lire", "factures.regler", "factures.annuler"},
        MEMBRE: {"factures.lire", "factures.regler"},
        LECTEUR: {"factures.lire"},
        COMPTABLE: {"factures.annuler"},
    }
    for role, permis in attendu.items():
        assert politique.droits([role]) == permis
        for nom in catalogue:
            assert politique.permet([role], nom) is (nom in permis), (role, nom)
        assert politique.permet([role], CONNECTE)
        assert not politique.permet([role], "factures.inconnu")
    assert politique.version == 3
    assert politique.nom(MEMBRE) == "Membre"
    assert politique.nom(COMPTABLE) == "Comptable"


def test_un_role_inconnu_n_a_aucun_droit(catalogue: Catalogue) -> None:
    politique = composer(catalogue, ACME, 0, [])

    assert politique.droits(["chef"]) == frozenset()
    assert not politique.permet(["chef"], "factures.lire")
    assert not politique.permet(["chef"], CONNECTE)
    # Un nom écrit pour ressembler à une règle ne passe pas pour tous.
    assert not politique.permet(["*"], "factures.lire")


def test_les_regles_portent_le_client(catalogue: Catalogue) -> None:
    chez_acme = composer(
        catalogue, ACME, 0, [RoleCree(COMPTABLE, "A", frozenset({"factures.annuler"}))]
    )
    chez_globex = composer(
        catalogue, GLOBEX, 0, [RoleCree(COMPTABLE, "A", frozenset({"factures.lire"}))]
    )

    assert chez_acme.permet([COMPTABLE], "factures.annuler")
    assert not chez_globex.permet([COMPTABLE], "factures.annuler")
    assert {regle[0] for regle in chez_acme.regles()} == {str(ACME)}


def test_un_droit_disparu_du_code_est_ignore(catalogue: Catalogue) -> None:
    politique = composer(
        catalogue, ACME, 0, [RoleCree(COMPTABLE, "A", frozenset({"stocks.lire", "factures.lire"}))]
    )

    assert politique.droits([COMPTABLE]) == {"factures.lire"}
    assert not politique.permet([COMPTABLE], "stocks.lire")


def test_un_droit_sensible_rend_le_role_sensible(catalogue: Catalogue) -> None:
    catalogue.declarer("Coffre", [Droit("coffre.ouvrir", "Ouvrir le coffre", sensible=True)])
    politique = composer(
        catalogue, ACME, 0, [RoleCree(COMPTABLE, "A", frozenset({"coffre.ouvrir"}))]
    )

    # Les droits de plusieurs rôles s'ajoutent, et un seul suffit pour exiger le téléphone.
    assert politique.droits([MEMBRE, COMPTABLE]) == politique.droits([MEMBRE]) | politique.droits(
        [COMPTABLE]
    )
    assert politique.sensible([MEMBRE, COMPTABLE])
    assert politique.droits([]) == frozenset()
    assert not politique.permet([], CONNECTE)
    assert politique.noms([MEMBRE, "disparu"]) == "Membre, Rôle en cours de changement"
    assert politique.sensible([ADMINISTRATEUR])
    assert politique.sensible([COMPTABLE])
    assert not politique.sensible([MEMBRE])


def test_ce_qui_est_public_l_est_sans_client() -> None:
    assert permet_a_tous(PUBLIQUE)
    assert not permet_a_tous(CONNECTE)
    assert not permet_a_tous("factures.lire")


def test_casbin_n_ecrit_pas_les_droits_au_journal(
    catalogue: Catalogue, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        composer(catalogue, ACME, 0, []).permet([LECTEUR], "factures.annuler")
    assert caplog.records == []


@pytest.mark.anyio
async def test_seuls_les_derniers_clients_servis_restent_en_memoire(
    catalogue: Catalogue, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.droits.politique.CLIENTS_GARDES", 2)
    lus: list[UUID] = []

    async def lire(_: object, session: object, client: UUID) -> Politique:
        """Compte les lectures, sans base.

        Args:
            _: Les politiques.
            session: Absente.
            client: Le client.

        Returns:
            Sa politique.
        """
        del session
        lus.append(client)
        return composer(catalogue, client, 1, [])

    monkeypatch.setattr(Politiques, "lire", lire)
    politiques, session = Politiques(catalogue), cast("AsyncSession", None)
    a, b, c = uuid7(), uuid7(), uuid7()
    for client in (a, b, a, c, a, b):
        await politiques.du_client(session, client, 1)
    # « b » est sorti quand « c » est arrivé : « a » venait de servir.
    assert lus == [a, b, c, b]
    await politiques.du_client(session, b, 2)
    assert lus[-1] == b
    assert len(lus) == 5
