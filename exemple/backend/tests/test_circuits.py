"""Circuits de validation dans une vraie base : une dépense envoyée, validée, puis verrouillée."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.base.audit import tenir_le_journal
from app.base.connexion import Base, agir_pour
from app.base.corbeille import jeter, remettre
from app.base.evenements import Annonces
from app.base.modeles import DuClient, Jetable, Modele
from app.base.periodes import interdire_les_chevauchements
from app.base.portees import SIENNES, dire_les_limites, sans_limite
from app.base.tables import (
    CORBEILLE,
    ajouter_une_corbeille,
    creer_table_du_client,
    limiter,
    suivre_les_changements,
)
from app.base.verrous import VerrouilleError
from app.circuits import demandes
from app.circuits.circuit import Circuit
from app.circuits.modeles import Decision, Demande, VersionDuCircuit
from app.circuits.regles import SEULE, Etape, Regles, Tranche
from app.circuits.tables import (
    ne_plus_suivre_un_circuit,
    suivre_un_circuit,
    verrouiller_avec,
)
from app.comptes.modeles import Compte
from app.droits.catalogue import Catalogue, Droit
from app.droits.modeles import MEMBRE
from app.droits.politique import Politiques
from app.erreurs import ProblemeError
from app.saisie import SaisieRefuseeError
from tests.donnees import Adresses, creer_compte, creer_role, jouer, ouverte
from tests.scene import Scene

TABLE = "essai_depenses"
LIGNES = "essai_lignes_de_depenses"
LIRE, MODIFIER, SUPPRIMER = "depenses.lire", "depenses.modifier", "depenses.supprimer"
REGLER, ROUVRIR = "depenses.regler", "depenses.rouvrir"
DROITS = (
    Droit(LIRE, "Voir les dépenses", membre=True),
    Droit(MODIFIER, "Modifier une dépense", membre=True),
    Droit(REGLER, "Régler le circuit des dépenses", sensible=True),
    Droit(ROUVRIR, "Rouvrir une dépense", sensible=True),
)
CATALOGUE = Catalogue()
CATALOGUE.declarer("Dépenses", DROITS)


class Depense(Jetable, Modele):
    """Table d'exemple, créée par « creer_les_tables ».

    Attributes:
        objet: Ce qui la nomme.
        montant: Ce qui choisit les étapes.
        payee: Reste changeable après l'accord.
        taux: Un nombre à virgule flottante.
        ttc: PostgreSQL le calcule.
    """

    __tablename__ = TABLE

    objet: Mapped[str]
    montant: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))
    payee: Mapped[bool] = mapped_column(default=False)
    taux: Mapped[float] = mapped_column(server_default=sa.FetchedValue())
    ttc: Mapped[Decimal | None] = mapped_column(server_default=sa.FetchedValue())


class LigneDeDepense(DuClient, Modele):
    """Détail d'une dépense.

    Attributes:
        depense_id: La dépense.
        texte: Ce que la ligne dit.
    """

    __tablename__ = LIGNES

    depense_id: Mapped[UUID]
    texte: Mapped[str]


class FicheDeDepense(BaseModel):
    """Une dépense, telle que l'API la rendrait.

    Attributes:
        id: Son identifiant.
        objet: Son nom.
        payee: Vrai si elle est payée.
    """

    id: UUID
    objet: str
    payee: bool


async def decrire(session: AsyncSession, id: UUID) -> FicheDeDepense | None:
    """Lit une dépense, comme le « depot.py » d'un module.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        La dépense, ou None si la personne ne la voit pas.
    """
    ligne = await session.scalar(sa.select(Depense).where(Depense.id == id))
    return ligne and FicheDeDepense(id=ligne.id, objet=ligne.objet, payee=ligne.payee)


ANNONCES = Annonces[FicheDeDepense]("Dépenses")
CIRCUIT = Circuit(
    Depense,
    nom="objet",
    champ="montant",
    libelle="Montant",
    adresse="/depenses/",
    lire=LIRE,
    modifier=MODIFIER,
    regler=REGLER,
    rouvrir=ROUVRIR,
    annonces=ANNONCES,
    decrire=decrire,
)


def creer_les_tables() -> None:
    """Fait ce que ferait la migration d'un module qui suit un circuit."""
    creer_table_du_client(
        TABLE,
        sa.Column("objet", sa.Text, nullable=False),
        sa.Column("montant", sa.Numeric(14, 2)),
        sa.Column("payee", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("taux", sa.Double, nullable=False, server_default="1100"),
        sa.Column("ttc", sa.Numeric(16, 2), sa.Computed("montant * 1.18", persisted=True)),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)
    tenir_le_journal(TABLE, nom="objet")
    suivre_un_circuit(TABLE, libres=("payee",))
    creer_table_du_client(
        LIGNES,
        sa.Column("depense_id", sa.Uuid, nullable=False),
        sa.Column("texte", sa.Text, nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "depense_id"], [f"{TABLE}.tenant_id", f"{TABLE}.id"], ondelete="cascade"
        ),
    )
    tenir_le_journal(LIGNES, nom="texte", element="depense_id")
    verrouiller_avec(LIGNES, TABLE, colonne="depense_id")


@dataclass
class Clinique:
    """Une clinique qui valide ses dépenses.

    Attributes:
        base: La base ouverte.
        adresses: Ses adresses.
        client: Son identifiant.
        koffi: Saisit les dépenses.
        awa: Tient la caisse.
        mariam: Dirige.
        caisse: Clé du rôle d'Awa.
    """

    base: Base
    adresses: Adresses
    client: UUID
    koffi: Compte
    awa: Compte
    mariam: Compte
    caisse: str

    async def par[T](self, qui: Compte, travail: Callable[[AsyncSession], Awaitable[T]]) -> T:
        """Fait un travail au nom d'une personne, et le valide.

        Args:
            qui: La personne.
            travail: Fonction asynchrone qui reçoit la session.

        Returns:
            Ce que le travail rend.
        """
        async with self.base.session(self.client) as session:
            await agir_pour(session, qui.id)
            await dire_les_limites(session, {})
            return await travail(session)

    async def regler(self, *tranches: Tranche) -> None:
        """Règle le circuit des dépenses.

        Args:
            *tranches: Le circuit. Par défaut, Awa jusqu'à 100 000 F, puis Awa et Mariam.
        """
        regles: Regles = tranches or (
            Tranche((Etape("Caisse", roles=(self.caisse,)),), jusqu_a=Decimal(100_000)),
            Tranche(
                (
                    Etape("Caisse", roles=(self.caisse,)),
                    Etape("Direction", comptes=(self.mariam.id,)),
                )
            ),
        )

        async def ecrire(session: AsyncSession) -> None:
            """Écrit le circuit.

            Args:
                session: Session de Mariam.
            """
            en_place = await demandes.en_vigueur(session, TABLE)
            await demandes.regler(
                session, CIRCUIT, regles, depuis=en_place.numero if en_place else 0
            )

        await self.par(self.mariam, ecrire)

    async def saisir(self, qui: Compte, montant: int | None = 800_000) -> UUID:
        """Ajoute une dépense.

        Args:
            qui: Qui l'ajoute.
            montant: Son montant.

        Returns:
            Son identifiant.
        """

        async def ajouter(session: AsyncSession) -> UUID:
            """Ajoute la ligne.

            Args:
                session: Session de la personne.

            Returns:
                Son identifiant.
            """
            ligne = Depense(objet="Groupe électrogène", montant=montant and Decimal(montant))
            session.add(ligne)
            await session.flush()
            return ligne.id

        return await self.par(qui, ajouter)

    async def changer(self, qui: Compte, depense: UUID, **valeurs: object) -> None:
        """Modifie une dépense, par une requête qui ne regarde rien.

        Args:
            qui: Qui la modifie.
            depense: La dépense.
            **valeurs: Ce qui change.
        """

        async def ecrire(session: AsyncSession) -> None:
            """Écrit les valeurs.

            Args:
                session: Session de la personne.
            """
            await session.execute(sa.update(Depense).where(Depense.id == depense).values(**valeurs))

        await self.par(qui, ecrire)

    async def envoyer(self, qui: Compte, depense: UUID) -> Demande:
        """Envoie une dépense pour validation.

        Args:
            qui: Qui l'envoie.
            depense: La dépense.

        Returns:
            La demande.
        """

        async def faire(session: AsyncSession) -> Demande:
            """Envoie.

            Args:
                session: Session de la personne.

            Returns:
                La demande.
            """
            ligne = (await session.scalars(sa.select(Depense).where(Depense.id == depense))).one()
            return await demandes.envoyer(session, CIRCUIT, ligne)

        return await self.par(qui, faire)

    async def decider(
        self, qui: Compte, demande: Demande, geste: demandes.Reponse, etape: int, motif: str = ""
    ) -> Demande:
        """Décide sur une demande.

        Args:
            qui: Qui décide.
            demande: La demande.
            geste: « valide », « renvoie » ou « refuse ».
            etape: L'étape qu'elle a sous les yeux.
            motif: Pourquoi.

        Returns:
            La demande, après la décision.
        """

        async def faire(session: AsyncSession) -> Demande:
            """Décide.

            Args:
                session: Session de la personne.

            Returns:
                La demande.
            """
            droits = await Politiques(CATALOGUE).lire(session, self.client)
            return await demandes.decider(
                session, CIRCUIT, droits, demande.id, geste, etape=etape, motif=motif
            )

        return await self.par(qui, faire)

    async def rouvrir(
        self,
        qui: Compte,
        demande: Demande,
        motif: str = "Mauvais devis",
        *,
        vue: tuple[str, int] | None = None,
    ) -> Demande:
        """Remet une dépense en préparation.

        Args:
            qui: Qui la rouvre.
            demande: La demande.
            motif: Pourquoi.
            vue: L'état et l'étape que la personne a sous les yeux. Absents : ceux de la base.

        Returns:
            La demande.
        """

        async def faire(session: AsyncSession) -> Demande:
            """Rouvre la demande.

            Args:
                session: Session de la base.

            Returns:
                La demande.
            """
            requete = sa.select(Demande.etat, Demande.etape).where(Demande.id == demande.id)
            etat, etape = vue or (await session.execute(requete)).one()
            return await demandes.rouvrir(
                session, CIRCUIT, demande.id, etat=etat, etape=etape, motif=motif
            )

        return await self.par(qui, faire)

    async def reprendre(self, qui: Compte, demande: Demande) -> Demande:
        """Reprend une demande.

        Args:
            qui: Qui la reprend.
            demande: La demande.

        Returns:
            La demande.
        """
        return await self.par(qui, lambda session: demandes.reprendre(session, CIRCUIT, demande.id))


async def attendre(tache: asyncio.Task[Any]) -> None:
    """Laisse à une tâche le temps d'arriver au verrou qu'elle doit attendre.

    Args:
        tache: La tâche.
    """
    await asyncio.wait([tache], timeout=0.5)
    assert not tache.done(), "elle devait attendre l'autre"


@pytest.fixture(name="c")
async def clinique(base_a_jour: Adresses, scene: Scene) -> AsyncGenerator[Clinique]:
    """Prépare une clinique, dont le circuit est réglé.

    Args:
        base_a_jour: Adresses de la base.
        scene: Deux clients.

    Yields:
        La clinique.
    """
    await asyncio.to_thread(jouer, base_a_jour, creer_les_tables)
    async with ouverte(base_a_jour.application) as base:
        base.abonnements = ()
        caisse = await creer_role(base, scene.acme, "Caisse", LIRE)
        koffi, awa, mariam = [
            await creer_compte(
                base, scene.acme, f"{nom}@acme.ci", nom=nom.title(), role=role, mot_de_passe="x"
            )
            for nom, role in (("koffi", MEMBRE), ("awa", caisse), ("mariam", MEMBRE))
        ]
        preparee = Clinique(base, base_a_jour, scene.acme, koffi, awa, mariam, caisse)
        await preparee.regler()
        yield preparee


@pytest.mark.anyio
async def test_une_depense_passe_par_ses_deux_etapes(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)
    demande = await c.envoyer(c.koffi, depense)
    assert (demande.etat, demande.etape, demande.nom) == ("a_valider", 1, "Groupe électrogène")
    assert demande.envoyee_par == c.koffi.id
    assert demande.auteurs == [c.koffi.id]
    # Mariam n'est pas de la première étape.
    with pytest.raises(ProblemeError, match="Caisse") as refusee:
        await c.decider(c.mariam, demande, "valide", 1)
    assert refusee.value.status_code == 403
    demande = await c.decider(c.awa, demande, "valide", 1)
    assert (demande.etat, demande.etape) == ("a_valider", 2)
    demande = await c.decider(c.mariam, demande, "valide", 2, "Vu avec le fournisseur")
    assert demande.etat == "validee"

    async def lues(session: AsyncSession) -> list[tuple[int, str, UUID | None, str | None]]:
        """Lit les décisions.

        Args:
            session: Session de Mariam.

        Returns:
            Étape, geste, auteur et motif.
        """
        lignes = await session.scalars(sa.select(Decision).order_by(Decision.etape))
        return [(d.etape, d.geste, d.par, d.motif) for d in lignes]

    assert await c.par(c.mariam, lues) == [
        (1, "valide", c.awa.id, None),
        (2, "valide", c.mariam.id, "Vu avec le fournisseur"),
    ]


@pytest.mark.anyio
async def test_une_petite_depense_n_a_qu_une_etape(c: Clinique) -> None:
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi, 5_000))
    assert (await c.decider(c.awa, demande, "valide", 1)).etat == "validee"


@pytest.mark.parametrize("etat", ["a_valider", "validee", "refusee"])
@pytest.mark.anyio
async def test_un_element_dans_un_circuit_ne_change_plus(c: Clinique, etat: str) -> None:
    depense = await c.saisir(c.koffi, 5_000)
    demande = await c.envoyer(c.koffi, depense)
    if etat != "a_valider":
        geste: demandes.Reponse = "valide" if etat == "validee" else "refuse"
        await c.decider(c.awa, demande, geste, 1, "Non prévu")
    with pytest.raises(VerrouilleError) as refus:
        await c.changer(c.koffi, depense, montant=Decimal(900_000))
    assert refus.value.etat == etat

    async def effacer(session: AsyncSession) -> None:
        """Efface la ligne pour de bon, sans passer par la corbeille.

        Args:
            session: Session de Koffi.
        """
        await session.execute(sa.delete(Depense).where(Depense.id == depense))

    async def tout_permettre(session: AsyncSession) -> None:
        """Change la ligne là où l'application agit d'elle-même.

        Args:
            session: Session de Koffi.
        """
        async with sans_limite(session):
            await session.execute(sa.update(Depense).values(objet="Autre chose"))

    async def detailler(session: AsyncSession) -> None:
        """Ajoute une ligne de détail.

        Args:
            session: Session de Koffi.
        """
        session.add(LigneDeDepense(depense_id=depense, texte="Transport"))

    for travail in (tout_permettre, detailler):
        with pytest.raises(VerrouilleError):
            await c.par(c.koffi, travail)
    if etat == "refusee":
        await c.par(c.koffi, effacer)
    else:
        with pytest.raises(VerrouilleError):
            await c.par(c.koffi, effacer)


@pytest.mark.anyio
async def test_seule_une_depense_refusee_va_a_la_corbeille(c: Clinique) -> None:
    for geste, permis in (("valide", False), ("refuse", True)):
        depense = await c.saisir(c.koffi, 5_000)
        demande = await c.envoyer(c.koffi, depense)

        async def supprimer(session: AsyncSession, depense: UUID = depense) -> None:
            """Met la dépense dans la corbeille.

            Args:
                session: Session de Koffi.
                depense: La dépense.
            """
            ligne = (await session.scalars(sa.select(Depense).where(Depense.id == depense))).one()
            await jeter(session, Depense, ligne.id, ligne.version)

        with pytest.raises(VerrouilleError):
            await c.par(c.koffi, supprimer)
        await c.decider(c.awa, demande, geste, 1, "Non prévu")  # pyright: ignore[reportArgumentType]
        if permis:
            await c.par(c.koffi, supprimer)
        else:
            with pytest.raises(VerrouilleError):
                await c.par(c.koffi, supprimer)


@pytest.mark.anyio
async def test_une_colonne_libre_change_apres_l_accord_seulement(c: Clinique) -> None:
    depense = await c.saisir(c.koffi, 5_000)
    demande = await c.envoyer(c.koffi, depense)
    with pytest.raises(VerrouilleError):
        await c.changer(c.koffi, depense, payee=True)
    await c.decider(c.awa, demande, "valide", 1)
    await c.changer(c.koffi, depense, payee=True)
    with pytest.raises(VerrouilleError):
        await c.changer(c.koffi, depense, payee=False, montant=Decimal(1))

    async def arrondir(session: AsyncSession) -> None:
        """Change un nombre, là où PostgreSQL les écrirait tous les deux « 1e+03 ».

        Args:
            session: Session de Koffi.
        """
        await session.execute(sa.text("set local extra_float_digits = -15"))
        await session.execute(sa.update(Depense).values(taux=1400))

    with pytest.raises(VerrouilleError):
        await c.par(c.koffi, arrondir)


@pytest.mark.anyio
async def test_renvoyee_elle_se_corrige_et_recommence_du_debut(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)
    demande = await c.envoyer(c.koffi, depense)
    await c.decider(c.awa, demande, "valide", 1)
    with pytest.raises(SaisieRefuseeError) as sans_motif:
        await c.decider(c.mariam, demande, "renvoie", 2, "  ")
    assert list(sans_motif.value.refus) == ["motif"]
    assert (await c.decider(c.mariam, demande, "renvoie", 2, "Un devis de moins")).etat == (
        "renvoyee"
    )
    await c.changer(c.koffi, depense, montant=Decimal(700_000))
    seconde = await c.envoyer(c.koffi, depense)
    assert (seconde.etape, seconde.valeur) == (1, "700000.00")
    assert seconde.id != demande.id


@pytest.mark.anyio
async def test_une_liste_dit_ou_en_est_chaque_element(c: Clinique) -> None:
    prete, envoyee, renvoyee = [await c.saisir(c.koffi) for _ in range(3)]
    await c.envoyer(c.koffi, envoyee)
    demande = await c.envoyer(c.koffi, renvoyee)
    await c.decider(c.awa, demande, "renvoie", 1, "Le devis manque")
    async with c.base.session(c.client) as session:
        etats = await demandes.lire_les_etats(session, TABLE, [prete, envoyee, renvoyee])
        # Les éléments d'un autre module peuvent avoir le même identifiant.
        ailleurs = await demandes.lire_les_etats(session, "factures", [envoyee])
        assert await demandes.lire_les_etats(session, TABLE, []) == {}
    # Une demande finie ne compte plus : l'élément est de nouveau en préparation.
    assert etats == {
        prete: "en_preparation",
        envoyee: "a_valider",
        renvoyee: "en_preparation",
    }
    assert ailleurs == {envoyee: "en_preparation"}


@pytest.mark.anyio
async def test_koffi_reprend_sa_demande_tant_que_personne_n_a_decide(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)
    demande = await c.envoyer(c.koffi, depense)
    with pytest.raises(ProblemeError) as autre:
        await c.reprendre(c.awa, demande)
    assert autre.value.status_code == 403
    assert (await c.reprendre(c.koffi, demande)).etat == "reprise"
    demande = await c.envoyer(c.koffi, depense)
    await c.decider(c.awa, demande, "valide", 1)
    with pytest.raises(ProblemeError, match="Awa a déjà validé"):
        await c.reprendre(c.koffi, demande)


@pytest.mark.parametrize("etat", ["a_valider", "validee", "refusee"])
@pytest.mark.anyio
async def test_rouvrir_remet_en_preparation(c: Clinique, etat: str) -> None:
    depense = await c.saisir(c.koffi, 5_000)
    demande = await c.envoyer(c.koffi, depense)
    if etat != "a_valider":
        await c.decider(c.awa, demande, "valide" if etat == "validee" else "refuse", 1, "Vu")
    with pytest.raises(SaisieRefuseeError):
        await c.rouvrir(c.mariam, demande, "")
    assert (await c.rouvrir(c.mariam, demande)).etat == "rouverte"
    await c.changer(c.koffi, depense, montant=Decimal(6_000))
    with pytest.raises(ProblemeError) as deux_fois:
        await c.rouvrir(c.mariam, demande)
    assert deux_fois.value.status_code == 409


@pytest.mark.parametrize("vue", [("a_valider", 1), ("validee", 1), ("a_valider", 2)])
@pytest.mark.anyio
async def test_on_ne_rouvre_pas_ce_que_l_on_n_a_pas_vu(c: Clinique, vue: tuple[str, int]) -> None:
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi, 5_000))
    await c.decider(c.awa, demande, "refuse", 1, "Hors budget")
    with pytest.raises(ProblemeError, match="Awa a déjà refusé") as trop_tard:
        await c.rouvrir(c.mariam, demande, vue=vue)
    assert trop_tard.value.status_code == 409
    assert (await c.rouvrir(c.mariam, demande, vue=("refusee", 1))).etat == "rouverte"


@pytest.mark.anyio
async def test_une_decision_arrivee_trop_tard_dit_qui_a_decide(c: Clinique) -> None:
    await c.regler(Tranche((Etape("Accord", comptes=(c.awa.id, c.mariam.id)),)))
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    await c.decider(c.mariam, demande, "valide", 1)
    with pytest.raises(ProblemeError, match="Mariam a déjà validé") as tard:
        await c.decider(c.awa, demande, "refuse", 1, "Trop cher")
    assert tard.value.status_code == 409


@pytest.mark.anyio
async def test_un_clic_sur_l_etape_d_avant_ne_valide_pas_la_suivante(c: Clinique) -> None:
    deux = (Etape("Un", comptes=(c.awa.id, c.mariam.id)), Etape("Deux", comptes=(c.awa.id,)))
    await c.regler(Tranche(deux))
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    await c.decider(c.mariam, demande, "valide", 1)
    with pytest.raises(ProblemeError, match="Mariam a déjà validé"):
        await c.decider(c.awa, demande, "valide", 1)
    assert (await c.decider(c.awa, demande, "valide", 2)).etat == "validee"


@pytest.mark.anyio
async def test_qui_a_modifie_est_auteur_meme_apres_un_renvoi(c: Clinique) -> None:
    # Koffi ajoute 1 F, Awa écrit le vrai montant : c'est sa saisie.
    depense = await c.saisir(c.koffi, 1)
    await c.changer(c.awa, depense, montant=Decimal(90_000))
    demande = await c.envoyer(c.koffi, depense)
    assert {*demande.auteurs} == {c.koffi.id, c.awa.id}
    with pytest.raises(ProblemeError, match="Vous avez saisi"):
        await c.decider(c.awa, demande, "valide", 1)
    # Refuser aussi : elle écarterait sa saisie sans que personne d'autre la voie.
    with pytest.raises(ProblemeError, match="Vous avez saisi"):
        await c.decider(c.awa, demande, "refuse", 1, "Je me suis trompée")
    await c.rouvrir(c.mariam, demande)
    await c.changer(c.koffi, depense, objet="Groupe")
    assert c.awa.id in (await c.envoyer(c.koffi, depense)).auteurs


@pytest.mark.anyio
async def test_retirer_du_detail_fait_de_soi_un_auteur(c: Clinique) -> None:
    depense, autre = await c.saisir(c.koffi), await c.saisir(c.koffi)

    async def detailler(session: AsyncSession) -> None:
        """Ajoute une remise.

        Args:
            session: Session de Koffi.
        """
        session.add(LigneDeDepense(depense_id=depense, texte="Remise de 500 000 F"))

    await c.par(c.koffi, detailler)

    async def deplacer(session: AsyncSession) -> None:
        """Range la remise sous une autre dépense : la première n'en dirait rien.

        Args:
            session: Session d'Awa.
        """
        await session.execute(sa.update(LigneDeDepense).values(depense_id=autre))

    with pytest.raises(DBAPIError, match="ne passe pas d'un élément à un autre"):
        await c.par(c.awa, deplacer)

    async def retirer(session: AsyncSession) -> None:
        """Retire la remise.

        Args:
            session: Session d'Awa.
        """
        await session.execute(sa.delete(LigneDeDepense))

    await c.par(c.awa, retirer)
    assert {*(await c.envoyer(c.koffi, depense)).auteurs} == {c.koffi.id, c.awa.id}


@pytest.mark.anyio
async def test_changer_en_jetant_fait_de_soi_un_auteur(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)

    async def jeter_autrement(session: AsyncSession) -> None:
        """Change le montant dans la requête qui jette la dépense.

        Args:
            session: Session d'Awa.
        """
        await session.execute(sa.text(f"select set_config('{CORBEILLE}', 'ouverte', true)"))
        await session.execute(
            sa.update(Depense).values(montant=Decimal(90_000), supprime_le=sa.func.now())
        )

    await c.par(c.awa, jeter_autrement)

    async def remettre_la_ligne(session: AsyncSession) -> None:
        """Sort la dépense de la corbeille.

        Args:
            session: Session de Mariam.
        """
        assert await remettre(session, Depense, depense)

    await c.par(c.mariam, remettre_la_ligne)
    # Mariam n'a rien changé d'autre : remettre n'est pas saisir.
    assert {*(await c.envoyer(c.koffi, depense)).auteurs} == {c.koffi.id, c.awa.id}


@pytest.mark.anyio
async def test_payer_ne_fait_pas_de_soi_un_auteur(c: Clinique) -> None:
    depense = await c.saisir(c.koffi, 5_000)
    demande = await c.envoyer(c.koffi, depense)
    await c.decider(c.awa, demande, "valide", 1)
    await c.changer(c.awa, depense, payee=True, version=2)
    await c.rouvrir(c.mariam, demande)
    demande = await c.envoyer(c.koffi, depense)
    assert demande.auteurs == [c.koffi.id]
    assert (await c.decider(c.awa, demande, "valide", 1)).etat == "validee"


@pytest.mark.anyio
async def test_changer_le_detail_fait_de_soi_un_auteur(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)

    async def detailler(session: AsyncSession) -> None:
        """Ajoute une ligne de détail.

        Args:
            session: Session de Mariam.
        """
        session.add(LigneDeDepense(depense_id=depense, texte="Transport"))

    await c.par(c.mariam, detailler)
    assert {*(await c.envoyer(c.koffi, depense)).auteurs} == {c.koffi.id, c.mariam.id}


@pytest.mark.anyio
async def test_decider_seul_garde_la_liste_de_qui_le_pouvait(c: Clinique) -> None:
    await c.regler(Tranche((Etape("Caisse", roles=(c.caisse,), sa_saisie=SEULE),)))
    demande = await c.envoyer(c.awa, await c.saisir(c.awa))
    fatou = await creer_compte(c.base, c.client, "fatou@acme.ci", role=c.caisse, mot_de_passe="x")
    with pytest.raises(ProblemeError, match="une autre personne peut décider"):
        await c.decider(c.awa, demande, "valide", 1)

    async def partir(session: AsyncSession) -> None:
        """Désactive le compte de Fatou.

        Args:
            session: Session de Mariam.
        """
        await session.execute(sa.update(Compte).where(Compte.id == fatou.id).values(actif=False))

    await c.par(c.mariam, partir)
    # Invitée, mais jamais venue : elle ne peut pas décider non plus.
    await creer_compte(c.base, c.client, "invitee@acme.ci", role=c.caisse)
    await c.decider(c.awa, demande, "valide", 1)

    async def gardes(session: AsyncSession) -> list[UUID] | None:
        """Lit qui pouvait décider.

        Args:
            session: Session de Mariam.

        Returns:
            La liste gardée.
        """
        return await session.scalar(sa.select(Decision.candidats))

    assert await c.par(c.mariam, gardes) == [c.awa.id]


@pytest.mark.anyio
async def test_une_demande_en_cours_garde_ses_etapes(c: Clinique) -> None:
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    await c.regler(Tranche((Etape("Direction", comptes=(c.mariam.id,)),)))
    assert (await c.decider(c.awa, demande, "valide", 1)).etape == 2

    async def numeros(session: AsyncSession) -> list[int]:
        """Lit les versions du circuit.

        Args:
            session: Session de Mariam.

        Returns:
            Leurs numéros.
        """
        return [
            *await session.scalars(
                sa.select(VersionDuCircuit.numero).order_by(VersionDuCircuit.numero)
            )
        ]

    assert await c.par(c.mariam, numeros) == [1, 2]


@pytest.mark.anyio
async def test_un_circuit_change_par_un_autre_n_est_pas_ecrase(c: Clinique) -> None:
    regles = (Tranche((Etape("Direction", comptes=(c.mariam.id,)),)),)
    with pytest.raises(ProblemeError) as depasse:
        await c.par(c.mariam, lambda session: demandes.regler(session, CIRCUIT, regles, depuis=0))
    assert depasse.value.status_code == 409
    with pytest.raises(SaisieRefuseeError):
        await c.par(c.mariam, lambda session: demandes.regler(session, CIRCUIT, (), depuis=1))
    inconnu = (Tranche((Etape("Qui", roles=("caisse",), comptes=(uuid7(),)),)),)
    with pytest.raises(SaisieRefuseeError) as refus:
        await c.par(c.mariam, lambda session: demandes.regler(session, CIRCUIT, inconnu, depuis=1))
    assert {*refus.value.refus} == {
        "tranches.0.etapes.0.roles",
        "tranches.0.etapes.0.comptes",
    }


@pytest.mark.anyio
async def test_un_envoi_impossible_dit_pourquoi(c: Clinique) -> None:
    with pytest.raises(SaisieRefuseeError) as vide:
        await c.envoyer(c.koffi, await c.saisir(c.koffi, None))
    assert list(vide.value.refus) == ["montant"]
    depense = await c.saisir(c.koffi)
    await c.envoyer(c.koffi, depense)
    with pytest.raises(ProblemeError, match="déjà") as deux_fois:
        await c.envoyer(c.koffi, depense)
    assert deux_fois.value.status_code == 409


def test_sans_circuit_regle_l_envoi_est_refuse(base_a_jour: Adresses, scene: Scene) -> None:
    jouer(base_a_jour, creer_les_tables)

    async def envoyer(base: Base) -> None:
        """Envoie une dépense.

        Args:
            base: La base ouverte.
        """
        koffi = await creer_compte(base, scene.acme, "koffi@acme.ci")
        c = Clinique(base, base_a_jour, scene.acme, koffi, koffi, koffi, "")
        with pytest.raises(ProblemeError) as refus:
            await c.envoyer(koffi, await c.saisir(koffi))
        assert (refus.value.status_code, refus.value.genre) == (409, demandes.SANS_CIRCUIT)

    scene.faire(envoyer)


@pytest.mark.parametrize(
    "ordre",
    [
        "update demandes_de_validation set etat = 'validee'",
        "update demandes_de_validation set etapes = '[]'",
        "delete from demandes_de_validation",
        "update decisions_de_validation set motif = 'autre'",
        "delete from decisions_de_validation",
        "update circuits_de_validation set regles = '[]'",
        "delete from circuits_de_validation",
    ],
)
@pytest.mark.anyio
async def test_l_application_ne_reecrit_pas_l_histoire(c: Clinique, ordre: str) -> None:
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    await c.decider(c.awa, demande, "valide", 1)

    async def tricher(session: AsyncSession) -> None:
        """Donne l'ordre.

        Args:
            session: Session de Koffi.
        """
        await session.execute(sa.text(ordre))

    with pytest.raises(DBAPIError, match="ne se modifie"):
        await c.par(c.koffi, tricher)


@pytest.mark.anyio
async def test_la_base_ne_croit_pas_une_decision_mal_faite(c: Clinique) -> None:
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))

    def ecrire(**champs: object) -> Callable[[AsyncSession], Awaitable[None]]:
        """Prépare une décision écrite sans « demandes.py ».

        Args:
            **champs: Ses valeurs.

        Returns:
            De quoi l'écrire.
        """

        async def faire(session: AsyncSession) -> None:
            """Écrit la décision.

            Args:
                session: Session de Koffi.
            """
            session.add(Decision(demande_id=demande.id, **champs))

        return faire

    # Sauter à la dernière étape, ou reprendre la demande d'un autre.
    for champs in ({"etape": 2, "geste": "valide"}, {"etape": 1, "geste": "reprend"}):
        with pytest.raises(VerrouilleError):
            await c.par(c.awa, ecrire(**champs))
    # Refuser sans dire pourquoi.
    with pytest.raises(DBAPIError, match="motif"):
        await c.par(c.awa, ecrire(etape=1, geste="refuse", motif=" "))
    # Signer du nom d'un autre.
    await c.par(c.awa, ecrire(etape=1, geste="valide", par=c.mariam.id))

    async def signataire(session: AsyncSession) -> UUID | None:
        """Lit qui a décidé.

        Args:
            session: Session de Koffi.

        Returns:
            Son compte.
        """
        return await session.scalar(sa.select(Decision.par))

    assert await c.par(c.koffi, signataire) == c.awa.id


@pytest.mark.anyio
async def test_une_decision_ecartee_par_la_base_ne_compte_pas(c: Clinique) -> None:
    ancienne = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    await c.decider(c.awa, ancienne, "valide", 1)
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))

    async def glisser(session: AsyncSession) -> None:
        """Ajoute une décision qui porte l'identifiant d'une autre : la base l'écarte sans bruit.

        Args:
            session: Session de Koffi.
        """
        prise = await session.scalar(sa.select(Decision.id))
        await session.execute(
            insert(Decision)
            .values(id=prise, demande_id=demande.id, etape=1, geste="valide")
            .on_conflict_do_nothing()
        )

    await c.par(c.koffi, glisser)
    # Toujours à la première étape : Awa peut y décider.
    assert (await c.decider(c.awa, demande, "valide", 1)).etape == 2

    async def deux_a_la_fois(session: AsyncSession) -> None:
        """Valide et refuse dans la même requête.

        Args:
            session: Session de Mariam.
        """
        communs = {"demande_id": demande.id, "etape": 2, "motif": "Vu"}
        await session.execute(
            insert(Decision).values(
                [
                    communs | {"id": uuid7(), "geste": "valide"},
                    communs | {"id": uuid7(), "geste": "refuse"},
                ]
            )
        )

    with pytest.raises(VerrouilleError):
        await c.par(c.mariam, deux_a_la_fois)


@pytest.mark.anyio
async def test_une_ligne_n_entre_pas_dans_un_element_que_l_on_ne_voit_pas(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)

    def poser_les_portees() -> None:
        """Limite les dépenses à leur auteur, comme la migration d'un module."""
        limiter(TABLE, lire=LIRE, modifier=MODIFIER, supprimer=SUPPRIMER)

    await asyncio.to_thread(jouer, c.adresses, poser_les_portees)
    async with c.base.session(c.client) as session:
        await agir_pour(session, c.awa.id)
        await dire_les_limites(session, {LIRE: SIENNES})
        session.add(LigneDeDepense(depense_id=depense, texte="Transport"))
        # Sans la voir, elle n'attendrait pas un envoi en cours.
        with pytest.raises(DBAPIError, match="n'existe pas"):
            await session.flush()
        await session.rollback()


@pytest.mark.anyio
async def test_une_demande_porte_au_moins_une_etape(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)
    modele = await c.envoyer(c.koffi, await c.saisir(c.koffi))

    async def envoyer(session: AsyncSession) -> None:
        """Envoie une dépense que personne n'aurait à valider.

        Args:
            session: Session de Koffi.
        """
        session.add(
            Demande(
                module=TABLE,
                element_id=depense,
                circuit_id=modele.circuit_id,
                etapes=[],
                valeur="1",
                nom="Fausse",
            )
        )

    with pytest.raises(DBAPIError, match="demande_avec_etapes"):
        await c.par(c.koffi, envoyer)


@pytest.mark.anyio
async def test_une_depense_jetee_ne_s_envoie_pas(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)
    modele = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    async with c.base.session(c.client) as session:
        await agir_pour(session, c.koffi.id)
        await dire_les_limites(session, {})
        ligne = (await session.scalars(sa.select(Depense).where(Depense.id == depense))).one()
        await c.par(c.koffi, lambda autre: jeter(autre, Depense, depense, 1))
        with pytest.raises(ProblemeError) as absente:
            await demandes.envoyer(session, CIRCUIT, ligne)
        assert absente.value.status_code == 404

    async def forcer(session: AsyncSession) -> None:
        """L'envoie depuis la corbeille, sans « demandes.py ».

        Args:
            session: Session de Koffi.
        """
        await session.execute(sa.text(f"select set_config('{CORBEILLE}', 'ouverte', true)"))
        session.add(
            Demande(
                module=TABLE,
                element_id=depense,
                circuit_id=modele.circuit_id,
                etapes=modele.etapes,
                valeur="1",
                nom="Fausse",
            )
        )

    with pytest.raises(DBAPIError, match="n'existe pas"):
        await c.par(c.koffi, forcer)


@pytest.mark.anyio
async def test_une_demande_ne_porte_que_sur_un_element_en_place(c: Clinique) -> None:
    depense = await c.saisir(c.koffi)
    premiere = await c.envoyer(c.koffi, depense)

    def ajouter(**champs: object) -> Callable[[AsyncSession], Awaitable[None]]:
        """Prépare une demande écrite sans « demandes.py ».

        Args:
            **champs: Ce qui change par rapport à une demande juste.

        Returns:
            De quoi l'écrire.
        """
        justes: dict[str, object] = {
            "module": TABLE,
            "element_id": depense,
            "circuit_id": premiere.circuit_id,
            "etapes": premiere.etapes,
            "valeur": "1",
            "nom": "Fausse",
        }

        async def faire(session: AsyncSession) -> None:
            """Écrit la demande.

            Args:
                session: Session de Koffi.
            """
            session.add(Demande(**(justes | champs)))

        return faire

    faux: list[dict[str, object]] = [
        {},
        {"element_id": uuid7()},
        {"module": "comptes", "element_id": c.koffi.id},
    ]
    for champs in faux:
        with pytest.raises(DBAPIError):
            await c.par(c.koffi, ajouter(**champs))


@pytest.mark.anyio
async def test_un_changement_commence_avant_l_envoi_est_dans_la_demande(c: Clinique) -> None:
    depense = await c.saisir(c.koffi, 5_000)
    async with c.base.session(c.client) as session:
        await agir_pour(session, c.awa.id)
        await dire_les_limites(session, {})
        await session.execute(sa.update(Depense).values(montant=Decimal(900_000)))
        envoi = asyncio.create_task(c.envoyer(c.koffi, depense))
        await attendre(envoi)
    demande = await envoi
    assert (demande.valeur, len(demande.etapes)) == ("900000.00", 2)
    assert {*demande.auteurs} == {c.koffi.id, c.awa.id}


@pytest.mark.anyio
async def test_un_changement_arrive_pendant_l_envoi_est_refuse(c: Clinique) -> None:
    depense = await c.saisir(c.koffi, 5_000)

    async def detailler(session: AsyncSession) -> None:
        """Ajoute une ligne de détail.

        Args:
            session: Session de Koffi.
        """
        session.add(LigneDeDepense(depense_id=depense, texte="Transport"))

    async with c.base.session(c.client) as session:
        await agir_pour(session, c.koffi.id)
        await dire_les_limites(session, {})
        ligne = (await session.scalars(sa.select(Depense))).one()
        await demandes.envoyer(session, CIRCUIT, ligne)
        changements = [
            asyncio.create_task(c.changer(c.awa, depense, montant=Decimal(900_000))),
            asyncio.create_task(c.par(c.awa, detailler)),
        ]
        for changement in changements:
            await attendre(changement)
    for changement in changements:
        with pytest.raises(VerrouilleError):
            await changement


@pytest.mark.anyio
async def test_deux_decisions_au_meme_instant_n_en_font_qu_une(c: Clinique) -> None:
    await c.regler(Tranche((Etape("Accord", comptes=(c.awa.id, c.mariam.id)),)))
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    rendus = await asyncio.gather(
        c.decider(c.awa, demande, "valide", 1),
        c.decider(c.mariam, demande, "refuse", 1, "Trop cher"),
        return_exceptions=True,
    )
    refus = [rendu for rendu in rendus if isinstance(rendu, ProblemeError)]
    assert len(refus) == 1
    assert refus[0].status_code == 409


@pytest.mark.anyio
async def test_l_application_seule_ne_decide_de_rien(c: Clinique) -> None:
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    async with c.base.session(c.client) as session:
        with pytest.raises(RuntimeError, match="agir_pour"):
            await demandes.reprendre(session, CIRCUIT, demande.id)


@pytest.mark.anyio
async def test_un_autre_client_ne_voit_aucune_demande(c: Clinique, scene: Scene) -> None:
    demande = await c.envoyer(c.koffi, await c.saisir(c.koffi))
    espion = await creer_compte(c.base, scene.globex, "espion@globex.ci", mot_de_passe="x")
    ailleurs = Clinique(c.base, c.adresses, scene.globex, espion, espion, espion, "")

    async def compter(session: AsyncSession) -> list[int | None]:
        """Compte ce que l'autre client voit.

        Args:
            session: Session de l'espion.

        Returns:
            Demandes, décisions et circuits.
        """
        return [
            await session.scalar(sa.select(sa.func.count()).select_from(table))
            for table in (Demande, Decision, VersionDuCircuit)
        ]

    assert await ailleurs.par(espion, compter) == [0, 0, 0]
    with pytest.raises(ProblemeError) as absente:
        await ailleurs.decider(espion, demande, "valide", 1)
    assert absente.value.status_code == 404


@pytest.mark.anyio
async def test_le_journal_garde_l_envoi_et_la_decision(c: Clinique) -> None:
    depense = await c.saisir(c.koffi, 5_000)
    demande = await c.envoyer(c.koffi, depense)
    await c.decider(c.awa, demande, "refuse", 1, "Hors budget")

    async def gestes(session: AsyncSession) -> set[tuple[str, UUID | None]]:
        """Lit l'histoire de la dépense.

        Args:
            session: Session de Mariam.

        Returns:
            Tables touchées, et par qui.
        """
        lues = await session.execute(
            sa.text("select source, auteur from audit where element = :depense"),
            {"depense": depense},
        )
        return {(source, auteur) for source, auteur in lues}

    assert await c.par(c.mariam, gestes) == {
        (TABLE, c.koffi.id),
        ("demandes_de_validation", c.koffi.id),
        ("demandes_de_validation", c.awa.id),
        ("decisions_de_validation", c.awa.id),
    }


@pytest.mark.anyio
async def test_retirer_le_circuit_rend_les_elements_libres(
    c: Clinique, base_a_jour: Adresses
) -> None:
    depense = await c.saisir(c.koffi)
    await c.decider(c.awa, await c.envoyer(c.koffi, depense), "valide", 1)

    def retirer() -> None:
        """Fait ce que ferait « downgrade »."""
        op.execute("select set_config('kora.migration', 'oui', true)")
        ne_plus_suivre_un_circuit(TABLE)

    await asyncio.to_thread(jouer, base_a_jour, retirer)
    await c.changer(c.koffi, depense, montant=Decimal(1))

    async def restent(session: AsyncSession) -> int | None:
        """Compte les demandes.

        Args:
            session: Session de Koffi.

        Returns:
            Leur nombre.
        """
        return await session.scalar(sa.select(sa.func.count()).select_from(Demande))

    assert await c.par(c.koffi, restent) == 0


@pytest.mark.anyio
async def test_une_migration_de_plus_change_les_colonnes_libres(
    c: Clinique, base_a_jour: Adresses
) -> None:
    depense = await c.saisir(c.koffi, 5_000)
    await c.decider(c.awa, await c.envoyer(c.koffi, depense), "valide", 1)

    await asyncio.to_thread(jouer, base_a_jour, lambda: suivre_un_circuit(TABLE))
    with pytest.raises(VerrouilleError):
        await c.changer(c.koffi, depense, payee=True)

    await asyncio.to_thread(jouer, base_a_jour, lambda: suivre_un_circuit(TABLE, libres=("payee",)))
    await c.changer(c.koffi, depense, payee=True)


@pytest.mark.parametrize(
    ("valeur", "dit"),
    [
        ("Groupe électrogène", "Groupe électrogène"),
        (date(2026, 1, 31), "31/01/2026"),
        (time(8, 5), "8\u00a0h\u00a005"),
        (datetime(2026, 3, 12, 20, 30), "12/03/2026 à 20\u00a0h\u00a030"),  # noqa: DTZ001
        (Decimal("1250000.50"), "1\u202f250\u202f000,50"),
        (Decimal("-800.00"), "-800"),
        (1200, "1\u202f200"),
    ],
)
def test_le_nom_se_lit_comme_dans_les_pages(valeur: object, dit: str) -> None:
    assert demandes.ecrire_le_nom(valeur) == dit


def test_un_circuit_demande_une_table_suivie(base_a_jour: Adresses) -> None:
    def sans_journal() -> None:
        """Suit un circuit avec une table que le journal ne connaît pas."""
        creer_table_du_client("essai_nue", sa.Column("nom", sa.Text, nullable=False))
        suivre_les_changements("essai_nue")
        suivre_un_circuit("essai_nue")

    def colonne_inconnue() -> None:
        """Nomme une colonne libre qui n'existe pas."""
        creer_table_du_client("essai_nue", sa.Column("nom", sa.Text, nullable=False))
        suivre_les_changements("essai_nue")
        tenir_le_journal("essai_nue", nom="nom")
        suivre_un_circuit("essai_nue", libres=("payee",))

    def detail_mal_suivi() -> None:
        """Verrouille un détail dont le journal ne dit pas à quel élément il appartient."""
        creer_les_tables()
        creer_table_du_client("essai_nue", sa.Column("depense_id", sa.Uuid, nullable=False))
        tenir_le_journal("essai_nue", nom="id")
        verrouiller_avec("essai_nue", TABLE, colonne="depense_id")

    for geste, raison in (
        (sans_journal, "tenir_le_journal"),
        (colonne_inconnue, "payee"),
        (detail_mal_suivi, "element="),
    ):
        with pytest.raises(ValueError, match=raison):
            jouer(base_a_jour, geste)


@pytest.mark.anyio
async def test_rouvrir_ne_reprend_pas_une_place_deja_donnee(c: Clinique) -> None:
    """Refusée, une réservation libère la salle. Rouverte, elle la redemande."""

    def reserver_une_salle() -> None:
        """Donne aux dépenses une salle et deux heures, comme la migration d'un module."""
        for colonne in ("salle text", "de timestamp", "a timestamp"):
            op.execute(f"alter table {TABLE} add column {colonne}")
        interdire_les_chevauchements(TABLE, "salle", debut="de", fin="a")

    await asyncio.to_thread(jouer, c.adresses, reserver_une_salle)

    async def prendre(depense: UUID, heures: tuple[int, int]) -> None:
        """Réserve la salle pour une dépense.

        Args:
            depense: La dépense.
            heures: Du début à la fin.
        """
        de, a = (f"2027-03-12T{heure}:00" for heure in heures)
        ordre = sa.text(
            f"update {TABLE} set salle = 'S', de = cast(cast(:de as text) as timestamp),"  # noqa: S608
            " a = cast(cast(:a as text) as timestamp) where id = :id"
        )
        await c.par(c.koffi, lambda s: s.execute(ordre, {"de": de, "a": a, "id": depense}))

    premiere, seconde = await c.saisir(c.koffi, 5_000), await c.saisir(c.koffi, 5_000)
    await prendre(premiere, (20, 22))
    demande = await c.envoyer(c.koffi, premiere)
    with pytest.raises(DBAPIError, match="période déjà prise"):
        await prendre(seconde, (21, 23))
    await c.decider(c.awa, demande, "refuse", 1, "Hors budget")
    await prendre(seconde, (21, 23))
    with pytest.raises(DBAPIError, match="période déjà prise"):
        await c.rouvrir(c.mariam, demande, vue=("refusee", 1))
    # Rien n'a bougé : elle se rouvre dès que la salle est libre.
    await prendre(seconde, (22, 23))
    assert (await c.rouvrir(c.mariam, demande, vue=("refusee", 1))).etat == "rouverte"
