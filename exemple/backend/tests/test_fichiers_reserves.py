"""Fichiers réservés à un droit : le contrat signé, que Koffi ne voit pas et ne remplace pas."""

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import Field
from starlette.responses import Response as Reponse

from app.base.client import SessionDuClient
from app.base.connexion import Base, agir_pour
from app.base.isolation import IsolationIncompleteError
from app.base.modeles import DuClient, Modele, Suivie
from app.base.portees import SIENNES, Limites, dire_les_limites, sans_limite
from app.base.tables import MIGRATION, creer_table_du_client, limiter, suivre_les_changements
from app.comptes.acces import AccesNonDitError, droit
from app.comptes.modeles import Compte
from app.contrats.commun import FichierJoint, ReglesDeFichier
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE
from app.fichiers import genres
from app.fichiers.champ import Champ, decrire, joindre
from app.fichiers.envoi import EnvoiDeFichier, LectureDeFichier
from app.fichiers.tables import (
    Joint,
    creer_les_fichiers,
    ne_plus_reserver_les_fichiers,
    oublier_les_fichiers,
    reserver_les_fichiers,
)
from app.forme import Forme
from app.module import Module
from app.saisie import SaisieRefuseeError
from tests.donnees import Adresses, creer_role, en_transaction, jouer
from tests.fichiers import PDF
from tests.scene import Scene, connecter

TABLE = "essai_baux"
ADRESSE = "/api/essai-baux"
FAUX = "essai-baux.faux"
LIRE, AJOUTER, MODIFIER, CONTRAT = (
    f"essai-baux.{geste}" for geste in ["lire", "ajouter", "modifier", "contrat"]
)
FICHIERS = {
    "photo": Champ(f"{TABLE}.photo", (genres.JPEG, genres.PDF), 1024, 1),
    "contrat": Champ(f"{TABLE}.contrat"),
}


class LigneBail(DuClient, Suivie, Modele):
    """Un bail d'essai."""

    __tablename__ = TABLE


class FichierDeBail(Joint, Modele):
    """Un fichier d'un bail d'essai."""

    __tablename__ = f"fichiers_de_{TABLE}"


class BailSaisi(Forme):
    """Ce que la page envoie."""

    photo: list[UUID]
    contrat: list[UUID] | None = None


class BailJoints(Forme):
    """De quoi montrer ses fichiers, comme « kora gen » l'écrit."""

    photo: list[FichierJoint]
    contrat: Annotated[list[FichierJoint] | None, Field(json_schema_extra={"x-droit": CONTRAT})]


class Bail(Forme):
    """Ce que l'API rend."""

    id: UUID
    photo: list[UUID]
    contrat: Annotated[list[UUID] | None, Field(json_schema_extra={"x-droit": CONTRAT})]
    joints: BailJoints


routeur = APIRouter(prefix=ADRESSE)


async def rendre(session: SessionDuClient, id: UUID) -> Bail:
    """Lit un bail, sans penser à ce qui est réservé.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        Le bail.

    Raises:
        HTTPException: La personne ne peut pas le voir : 404.
    """
    if await session.scalar(sa.select(LigneBail.id).where(LigneBail.id == id)) is None:
        raise HTTPException(404)
    (joints,) = await decrire(session, FichierDeBail, FICHIERS, [id])
    ids = {nom: [fichier.id for fichier in fichiers] for nom, fichiers in joints.items()}
    return Bail(id=id, joints=BailJoints(**joints), **ids)


async def ajouter(session: SessionDuClient, saisie: BailSaisi) -> Bail:
    """Ajoute un bail.

    Args:
        session: Session de la base.
        saisie: Ses fichiers.

    Returns:
        Le bail.
    """
    ligne = LigneBail()
    session.add(ligne)
    await session.flush()
    await joindre(session, FichierDeBail, FICHIERS, saisie, ligne.id)
    return await rendre(session, ligne.id)


async def modifier(session: SessionDuClient, id: UUID, saisie: BailSaisi) -> Bail:
    """Change les fichiers d'un bail.

    Args:
        session: Session de la base.
        id: Son identifiant.
        saisie: Ses fichiers.

    Returns:
        Le bail.
    """
    await rendre(session, id)
    await joindre(session, FichierDeBail, FICHIERS, saisie, id)
    return await rendre(session, id)


async def regler_photo() -> ReglesDeFichier:
    """Donne les limites du champ « photo ».

    Returns:
        Les limites.
    """
    return FICHIERS["photo"].regles()


async def envoyer_photo(envoi: EnvoiDeFichier) -> FichierJoint:
    """Reçoit une photo.

    Args:
        envoi: L'envoi.

    Returns:
        Le fichier.
    """
    return await envoi.recevoir(FICHIERS["photo"])


async def envoyer_contrat(envoi: EnvoiDeFichier) -> FichierJoint:
    """Reçoit un contrat.

    Args:
        envoi: L'envoi.

    Returns:
        Le fichier.
    """
    return await envoi.recevoir(FICHIERS["contrat"])


async def ouvrir_contrat(
    session: SessionDuClient, id: UUID, fichier: UUID, lecture: LectureDeFichier
) -> Reponse:
    """Rend un contrat.

    Args:
        session: Session de la base.
        id: Identifiant du bail.
        fichier: Identifiant du fichier.
        lecture: La lecture.

    Returns:
        Le fichier.
    """
    await rendre(session, id)
    return await lecture.rendre(FichierDeBail, "contrat", id, fichier)


async def supprimer(session: SessionDuClient, id: UUID) -> None:
    """Efface un bail pour de bon.

    Args:
        session: Session de la base.
        id: Son identifiant.
    """
    await session.execute(sa.delete(LigneBail).where(LigneBail.id == id))


_l_un_ou_l_autre = [droit(AJOUTER, ou=MODIFIER)]
routeur.add_api_route("", ajouter, methods=["POST"], dependencies=[droit(AJOUTER)])
routeur.add_api_route("/{id}", rendre, dependencies=[droit(LIRE)])
routeur.add_api_route("/{id}", modifier, methods=["PUT"], dependencies=[droit(MODIFIER)])
routeur.add_api_route(
    "/{id}", supprimer, methods=["DELETE"], status_code=204, dependencies=[droit(MODIFIER)]
)
routeur.add_api_route("/fichiers/photo", regler_photo, dependencies=_l_un_ou_l_autre)
routeur.add_api_route(
    "/fichiers/photo",
    envoyer_photo,
    methods=["POST"],
    status_code=201,
    dependencies=_l_un_ou_l_autre,
)
routeur.add_api_route(
    "/fichiers/contrat",
    envoyer_contrat,
    methods=["POST"],
    status_code=201,
    dependencies=[droit(CONTRAT)],
)
routeur.add_api_route(
    "/{id}/fichiers/contrat/{fichier}",
    ouvrir_contrat,
    dependencies=[droit(LIRE, avec=CONTRAT)],
    response_model=None,
)

DROITS = (
    Droit(LIRE, "Voir les baux", lecture=True, membre=True, portee=True),
    Droit(AJOUTER, "Ajouter un bail", membre=True),
    Droit(MODIFIER, "Modifier un bail", membre=True, portee=True),
    Droit(CONTRAT, "Voir et changer « Contrat »", champ=f"{TABLE}.contrat"),
)
MODULE = Module("Baux", DROITS, routeur)


def creer_la_table() -> None:
    """Crée la table des baux, dont le contrat n'est pas encore réservé."""
    creer_table_du_client(TABLE)
    suivre_les_changements(TABLE)
    limiter(TABLE, lire=LIRE, modifier=MODIFIER, supprimer=MODIFIER)
    creer_les_fichiers(TABLE)


def reserver_le_contrat() -> None:
    """Réserve le contrat à son droit."""
    reserver_les_fichiers(TABLE, "contrat", droit=CONTRAT)


@pytest.fixture
def chef(scene: Scene, tmp_path: Path) -> Iterator[TestClient]:
    """Connecte Awa, qui administre.

    Args:
        scene: L'application.
        tmp_path: Où sont les fichiers.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_la_table, reserver_le_contrat)
    scene.inscrire("awa@exemple.ci", role=ADMINISTRATEUR)
    with scene.ouvrir(modules=[MODULE], developpement=True, donnees=tmp_path) as visite:
        connecter(visite, "awa@exemple.ci")
        yield visite


def entrer(scene: Scene, tmp_path: Path, role: str | list[str]) -> Any:  # noqa: ANN401
    """Ouvre l'application pour Koffi.

    Args:
        scene: L'application.
        tmp_path: Où sont les fichiers.
        role: Ses rôles.

    Returns:
        Son navigateur, à prendre avec « with », puis à connecter.
    """
    scene.inscrire("koffi@exemple.ci", role=role)
    return scene.ouvrir(modules=[MODULE], developpement=True, donnees=tmp_path)


def envoyer(visite: TestClient, champ: str, nom: str) -> Response:
    """Envoie un fichier, comme la page.

    Args:
        visite: Le navigateur.
        champ: Champ qui le recevra.
        nom: Son nom.

    Returns:
        La réponse.
    """
    return visite.post(
        f"{ADRESSE}/fichiers/{champ}", content=PDF, headers={"x-nom-du-fichier": nom}
    )


def signer(chef: TestClient, nom: str = "salaires.pdf") -> dict[str, Any]:
    """Ajoute un bail avec son contrat.

    Args:
        chef: Navigateur d'Awa.
        nom: Nom du contrat.

    Returns:
        Le bail.
    """
    recu = envoyer(chef, "contrat", nom)
    assert recu.status_code == 201, recu.text
    ajoute = chef.post(ADRESSE, json={"photo": [], "contrat": [recu.json()["id"]]})
    assert ajoute.status_code == 200, ajoute.text
    return ajoute.json()


def test_les_limites_du_champ_se_lisent(chef: TestClient) -> None:
    assert chef.get(f"{ADRESSE}/fichiers/photo").json() == {
        "taille": 1024,
        "nombre": 1,
        "genres": [
            {"nom": "image JPEG", "mime": "image/jpeg", "extensions": [".jpg", ".jpeg", ".jfif"]},
            {"nom": "PDF", "mime": "application/pdf", "extensions": [".pdf"]},
        ],
    }


def test_l_un_des_deux_droits_suffit_pour_envoyer(
    scene: Scene, chef: TestClient, tmp_path: Path
) -> None:
    assert chef
    un, deux = (
        scene.faire(lambda b, d=d: creer_role(b, scene.acme, d, LIRE, d))
        for d in (AJOUTER, MODIFIER)
    )
    for rang, (role, attendu) in enumerate(((un, 201), (deux, 201), (LECTEUR, 403))):
        email = f"p{rang}@exemple.ci"
        scene.inscrire(email, role=role)
        with scene.ouvrir(modules=[MODULE], developpement=True, donnees=tmp_path) as visite:
            connecter(visite, email)
            assert envoyer(visite, "photo", "a.pdf").status_code == attendu, role
            assert visite.get(f"{ADRESSE}/fichiers/photo").status_code == (
                200 if attendu == 201 else 403
            )


@pytest.mark.parametrize("sorte", ["ou", "avec"])
def test_un_droit_inconnu_arrete_l_application(scene: Scene, chef: TestClient, sorte: str) -> None:
    assert chef
    demande = droit(AJOUTER, ou=FAUX) if sorte == "ou" else droit(AJOUTER, avec=FAUX)
    autre = APIRouter(prefix="/api/ailleurs")
    autre.add_api_route("", regler_photo, dependencies=[demande])
    with (
        pytest.raises(AccesNonDitError, match=r"essai-baux\.faux"),
        scene.ouvrir(modules=[Module("Ailleurs", DROITS[:3], autre)]),
    ):
        pass


def test_sans_le_droit_le_fichier_ne_se_voit_ni_ne_s_ouvre(
    scene: Scene, chef: TestClient, tmp_path: Path
) -> None:
    bail = signer(chef)
    (id,) = bail["contrat"]
    assert bail["joints"]["contrat"][0]["nom"] == "salaires.pdf"
    adresse = f"{ADRESSE}/{bail['id']}"
    assert chef.get(f"{adresse}/fichiers/contrat/{id}").content == PDF
    with entrer(scene, tmp_path, MEMBRE) as koffi:
        connecter(koffi, "koffi@exemple.ci")
        lu = koffi.get(adresse).json()
        assert (lu["contrat"], lu["joints"]["contrat"]) == (None, None)
        assert koffi.get(f"{adresse}/fichiers/contrat/{id}").status_code == 403
        assert envoyer(koffi, "contrat", "a.pdf").status_code == 403

        # Ce qu'il a lu, renvoyé tel quel, n'efface rien.
        assert koffi.put(adresse, json={"photo": [], "contrat": None}).status_code == 200
        # Ni une page qui se trompe, ni une demande écrite à la main ne le retire ou le remplace.
        # Le bon identifiant est refusé comme un mauvais : sinon, il se devinerait.
        photo = envoyer(koffi, "photo", "a.pdf").json()["id"]
        for voulu in ([], [photo], [id]):
            refus = koffi.put(adresse, json={"photo": [], "contrat": voulu})
            assert refus.status_code == 422, refus.text
            assert refus.json()["erreurs"] == [
                {
                    "champ": "body.contrat",
                    "message": "Vos rôles ne permettent pas de changer ce champ.",
                }
            ]
    assert chef.get(adresse).json() == bail
    assert chef.put(adresse, json={"photo": [], "contrat": []}).json()["contrat"] == []


def test_supprimer_un_element_ne_demande_pas_le_droit_du_champ(
    scene: Scene, chef: TestClient, tmp_path: Path
) -> None:
    adresse = f"{ADRESSE}/{signer(chef)['id']}"
    with entrer(scene, tmp_path, MEMBRE) as koffi:
        connecter(koffi, "koffi@exemple.ci")
        reponse = koffi.delete(adresse)
        assert reponse.status_code == 204, reponse.text
    assert chef.get(adresse).status_code == 404


def test_baisser_le_nombre_ne_bloque_pas_ce_qui_est_deja_joint(
    chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    un, deux, trois = (envoyer(chef, "contrat", f"{n}.pdf").json()["id"] for n in range(3))
    bail = chef.post(ADRESSE, json={"photo": [], "contrat": [un, deux]}).json()
    adresse = f"{ADRESSE}/{bail['id']}"
    monkeypatch.setitem(FICHIERS, "contrat", Champ(f"{TABLE}.contrat", nombre=1))
    # La page renvoie toute la fiche : corriger autre chose ne demande pas de retirer un fichier.
    for garde in ([un, deux], [deux, un]):
        reponse = chef.put(adresse, json={"photo": [], "contrat": garde})
        assert (reponse.status_code, reponse.json()["contrat"]) == (200, garde), reponse.text
    for trop in ([un, deux, trois], [un, trois]):
        refus = chef.put(adresse, json={"photo": [], "contrat": trop})
        assert refus.json()["erreurs"] == [
            {"champ": "body.contrat", "message": "1 fichier au plus."}
        ]
    # Une fiche neuve suit la nouvelle limite.
    quatre = [envoyer(chef, "contrat", f"n{n}.pdf").json()["id"] for n in range(2)]
    assert chef.post(ADRESSE, json={"photo": [], "contrat": quatre}).status_code == 422
    assert chef.put(adresse, json={"photo": [], "contrat": [deux]}).json()["contrat"] == [deux]


def test_l_application_joint_elle_meme_un_fichier_reserve(chef: TestClient, scene: Scene) -> None:
    bail = signer(chef)

    async def retirer(base: Base) -> None:
        """Retire le contrat au nom d'une personne, puis de l'application.

        Args:
            base: La base.
        """
        base.reserves = {CONTRAT: f"{TABLE}.contrat"}
        async with base.session(scene.acme) as session:
            id = UUID(bail["id"])
            vide = BailSaisi(photo=[], contrat=[])
            awa = await session.scalar(sa.select(Compte.id))
            assert awa
            await agir_pour(session, awa)
            await dire_les_limites(session, {LIRE: "toutes"})
            with pytest.raises(SaisieRefuseeError):
                await joindre(session, FichierDeBail, FICHIERS, vide, id)
            async with sans_limite(session):
                await joindre(session, FichierDeBail, FICHIERS, vide, id)

    scene.faire(retirer)
    assert chef.get(f"{ADRESSE}/{bail['id']}").json()["contrat"] == []


def test_le_droit_du_champ_ne_suffit_pas_pour_ouvrir_un_fichier(
    scene: Scene, chef: TestClient, tmp_path: Path
) -> None:
    bail = signer(chef)
    adresse = f"{ADRESSE}/{bail['id']}/fichiers/contrat/{bail['contrat'][0]}"
    role = scene.faire(lambda b: creer_role(b, scene.acme, "Contrats", CONTRAT))
    with entrer(scene, tmp_path, role) as koffi:
        connecter(koffi, "koffi@exemple.ci")
        assert koffi.get(adresse).status_code == 403
    siennes: Limites = {LIRE: SIENNES}
    limite = scene.faire(
        lambda b: creer_role(b, scene.acme, "Les siens", LIRE, CONTRAT, limites=siennes)
    )
    scene.inscrire("yao@exemple.ci", role=limite)
    with scene.ouvrir(modules=[MODULE], developpement=True, donnees=tmp_path) as yao:
        connecter(yao, "yao@exemple.ci")
        assert yao.get(adresse).status_code == 404


def test_le_journal_ne_dit_pas_le_nom_d_un_fichier_reserve(
    scene: Scene, chef: TestClient, tmp_path: Path
) -> None:
    bail = signer(chef)
    photo = envoyer(chef, "photo", "facade.pdf").json()["id"]
    adresse = f"{ADRESSE}/{bail['id']}"
    chef.put(adresse, json={"photo": [photo], "contrat": bail["contrat"]})
    chef.put(adresse, json={"photo": [photo], "contrat": []})
    assert "salaires.pdf" in chef.get("/api/journal").text
    role = scene.faire(lambda b: creer_role(b, scene.acme, "Auditeur", "journal.lire", LIRE))
    with entrer(scene, tmp_path, role) as koffi:
        connecter(koffi, "koffi@exemple.ci")
        lu = koffi.get("/api/journal")
        assert lu.status_code == 200, lu.text
        assert [e for e in lu.json()["elements"] if "salaires" in str(e)] == []
        # Ce qui n'est pas réservé se lit toujours.
        assert "facade.pdf" in lu.text
        siens = koffi.get("/api/journal", params={"source": f"fichiers_de_{TABLE}"}).json()
    retire, ajoute, signe = siens["elements"]
    assert (retire["geste"], retire["nom"]) == ("supprime", "fichier réservé")
    assert (ajoute["geste"], ajoute["nom"]) == ("ajoute", "facade.pdf")
    assert (signe["nom"], signe["apres"]) == ("fichier réservé", {"champ": "contrat"})


@pytest.mark.anyio
async def test_un_droit_que_la_base_n_applique_pas_empeche_de_demarrer(
    base_a_jour: Adresses,
) -> None:
    async def demarrer() -> bool:
        """Ouvre la base avec les droits du module.

        Returns:
            Vrai si elle sert.
        """
        base = Base(base_a_jour.application)
        base.reserves = {CONTRAT: f"{TABLE}.contrat"}
        try:
            await base.ouvrir()
            return base.prete
        finally:
            await base.fermer()

    jouer(base_a_jour, creer_la_table)
    with pytest.raises(IsolationIncompleteError, match="reserver_les_fichiers"):
        await demarrer()
    jouer(base_a_jour, reserver_le_contrat)
    assert await demarrer()
    jouer(base_a_jour, lambda: ne_plus_reserver_les_fichiers(TABLE, "contrat"))
    with pytest.raises(IsolationIncompleteError, match=CONTRAT):
        await demarrer()


def test_revenir_en_arriere_oublie_les_fichiers_d_un_seul_champ(
    scene: Scene, chef: TestClient
) -> None:
    bail = signer(chef)
    photo = envoyer(chef, "photo", "facade.pdf").json()["id"]
    adresse = f"{ADRESSE}/{bail['id']}"
    chef.put(adresse, json={"photo": [photo], "contrat": bail["contrat"]})

    def oublier() -> None:
        """Retire les photos, comme une migration qui revient en arrière."""
        op.execute(f"select set_config('{MIGRATION}', 'oui', true)")
        oublier_les_fichiers(TABLE, "photo")

    jouer(scene.adresses, oublier)
    lu = chef.get(adresse).json()
    assert (lu["photo"], lu["contrat"]) == ([], bail["contrat"])

    def lire_la_force(connexion: sa.Connection) -> bool:
        """Dit si la règle de séparation vaut encore pour le propriétaire.

        Args:
            connexion: Connexion ouverte.

        Returns:
            Vrai si c'est le cas.
        """
        ordre = "select relforcerowsecurity from pg_class where relname = :nom"
        return bool(connexion.scalar(sa.text(ordre), {"nom": f"fichiers_de_{TABLE}"}))

    assert en_transaction(scene.adresses, lire_la_force)
