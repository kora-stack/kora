"""Valeurs uniques : deux livres d'une bibliothèque n'ont jamais le même code."""

import io
from collections.abc import Collection, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any, cast
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter, Query
from fastapi.testclient import TestClient
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from xlsxwriter import Workbook  # pyright: ignore[reportMissingTypeStubs]

from app.base import corbeille
from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.evenements import Annonces, Evenement, Geste
from app.base.liens import Lien
from app.base.modeles import Jetable, Modele
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    index_unique,
    ne_plus_rendre_unique,
    rendre_unique,
    suivre_les_changements,
)
from app.base.unicite import PRIS, champs_uniques, lire_les_prises, unique
from app.comptes.acces import droit
from app.contrats.commun import ControleDImport
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.forme import Forme
from app.module import Module
from app.saisie import SaisieRefuseeError
from app.tableur.classeur import Classeur, Colonne
from app.tableur.entree import EntreeExcel
from app.tableur.importation import Import
from tests.donnees import jouer
from tests.scene import Scene, connecter

TABLE = "livres_de_test"
LIRE = "livres.lire"
ADRESSE = "/api/livres-de-test"
DETAIL = "« Code » : un autre élément a déjà cette valeur."


class Livre(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        titre: Son titre.
        code: Son code, que deux livres n'ont jamais.
        rayon: Un nombre, unique lui aussi.
        vitrine: La vitrine qui le montre : un seul livre par vitrine.
        depot: Téléphone de qui l'a déposé : un seul livre par personne.
    """

    __tablename__ = TABLE

    titre: Mapped[str]
    code: Mapped[str | None] = mapped_column(info=unique("Code"))
    rayon: Mapped[int | None] = mapped_column(sa.BigInteger, info=unique("Rayon"))
    vitrine: Mapped[UUID | None] = mapped_column(info=unique("Vitrine"))
    depot: Mapped[str | None] = mapped_column(info=unique("Dépôt", chiffres=True))


class LivreSaisi(Forme):
    """Ce qu'une personne remplit."""

    titre: str = Field(min_length=1)
    code: str | None = None
    rayon: int | None = Field(default=None, le=9007199254740991)
    vitrine: UUID | None = None
    depot: str | None = None


class LivreLu(LivreSaisi):
    """Un livre."""

    id: UUID
    version: int


DROITS = (Droit(LIRE, "Voir les livres", membre=True),)
routeur = APIRouter(prefix=ADRESSE)
ailleurs = APIRouter(prefix="/api/prets-de-test")


def rendre(ligne: Livre) -> LivreLu:
    """Met une ligne dans la forme de l'API.

    Args:
        ligne: La ligne.

    Returns:
        Le livre.
    """
    return LivreLu(
        id=ligne.id,
        version=ligne.version,
        titre=ligne.titre,
        code=ligne.code,
        rayon=ligne.rayon,
        vitrine=ligne.vitrine,
        depot=ligne.depot,
    )


async def ajouter(session: SessionDuClient, saisie: LivreSaisi) -> LivreLu:
    """Ajoute un livre, sans penser à son code.

    Args:
        session: Session de la base.
        saisie: Ses champs.

    Returns:
        Le livre.
    """
    ligne = Livre(**saisie.model_dump())
    session.add(ligne)
    await session.flush()
    return rendre(ligne)


async def modifier(session: SessionDuClient, id: UUID, saisie: LivreSaisi) -> LivreLu:
    """Remplace les champs d'un livre.

    Args:
        session: Session de la base.
        id: Son identifiant.
        saisie: Ses champs.

    Returns:
        Le livre.
    """
    ordre = sa.update(Livre).where(Livre.id == id).values(**saisie.model_dump()).returning(Livre)
    return rendre((await session.scalars(ordre)).one())


async def jeter(session: SessionDuClient, id: UUID, version: Annotated[int, Query()]) -> None:
    """Met un livre dans la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.
        version: Version que la personne a lue.
    """
    assert await corbeille.jeter(session, Livre, id, version)


async def remettre(session: SessionDuClient, id: UUID) -> LivreLu:
    """Sort un livre de la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        Le livre.
    """
    ligne = await corbeille.remettre(session, Livre, id)
    assert ligne
    return rendre(ligne)


ENTREE = UUID(int=1)
"""La seule vitrine, près de la porte."""


async def chercher_les_vitrines(
    _session: AsyncSession, noms: Collection[str]
) -> Mapping[str, Sequence[UUID]]:
    """Donne les vitrines qui portent chaque nom.

    Args:
        _session: Session de la base.
        noms: Les noms lus dans le fichier.

    Returns:
        L'identifiant de « Entrée », si elle est nommée.
    """
    return {nom: [ENTREE] for nom in noms if nom == "Entrée"}


async def rien(*_recus: object) -> dict[UUID, str]:
    """Tient la place de ce que l'import n'appelle pas.

    Args:
        *_recus: Ce qui serait donné.

    Returns:
        Rien.
    """
    return {}


def verifier(saisie: LivreSaisi) -> LivreSaisi:
    """Fait ce que « metier.py » d'un module peut faire : refuser un champ, en changer un autre.

    Args:
        saisie: Ses champs.

    Returns:
        Les mêmes, sans le « n° » écrit devant le code.

    Raises:
        SaisieRefuseeError: Le titre est « Interdit ».
    """
    if saisie.titre == "Interdit":
        raise SaisieRefuseeError({"titre": "Ce livre ne se prête pas."})
    code = saisie.code and saisie.code.removeprefix("n°")
    return saisie.model_copy(update={"code": code})


IMPORT = Import(
    Classeur(
        "Livres",
        LivreLu,
        (
            Colonne("Titre", "titre"),
            Colonne("Code", "code"),
            Colonne("Rayon", "rayon"),
            Colonne("Vitrine", "vitrine"),
            Colonne("Dépôt", "depot"),
        ),
    ),
    LivreSaisi,
    verifier,
    liens={"vitrine": Lien(rien, rien, LIRE, chercher_les_vitrines)},
    uniques=Livre,
)


async def controler(entree: EntreeExcel) -> ControleDImport:
    """Dit ce que donnerait un fichier.

    Args:
        entree: Le fichier.

    Returns:
        Ce qui ne va pas.
    """
    return await entree.controler(IMPORT)


PRETS = Annonces[LivreSaisi]("Prêts")


async def annoncer(session: SessionDuClient, saisie: LivreSaisi) -> None:
    """Dit qu'un prêt vient d'être ajouté. Le module des livres l'écoute.

    Args:
        session: Session de la base.
        saisie: Le prêt.
    """
    await PRETS.annoncer(session, Evenement(Geste.AJOUTE, saisie))


async def ranger(session: AsyncSession, evenement: Evenement[LivreSaisi]) -> None:
    """Ajoute le livre d'un prêt.

    Args:
        session: Session de la base.
        evenement: Ce qui est arrivé.
    """
    await ajouter(session, evenement.element)


_ACCES = [droit(LIRE)]
routeur.add_api_route("", ajouter, methods=["POST"], dependencies=_ACCES)
routeur.add_api_route("/{id}", modifier, methods=["PUT"], dependencies=_ACCES)
routeur.add_api_route("/{id}", jeter, methods=["DELETE"], dependencies=_ACCES, status_code=204)
routeur.add_api_route("/corbeille/{id}", remettre, methods=["POST"], dependencies=_ACCES)
routeur.add_api_route("/import/controle", controler, methods=["POST"], dependencies=_ACCES)
ailleurs.add_api_route("", ajouter, methods=["POST"], dependencies=_ACCES)
ailleurs.add_api_route("/annonce", annoncer, methods=["POST"], dependencies=_ACCES)

MODULES = (
    Module("Livres", DROITS, routeur, (PRETS.abonner(ranger),)),
    Module("Prêts", (), ailleurs),
)


def creer_la_table() -> None:
    """Crée la table des livres, dont le code n'est pas encore unique."""
    creer_table_du_client(
        TABLE,
        sa.Column("titre", sa.Text, nullable=False),
        sa.Column("code", sa.Text),
        sa.Column("rayon", sa.BigInteger),
        sa.Column("vitrine", sa.Uuid),
        sa.Column("depot", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)


def creer_les_regles() -> None:
    """Rend le code, le rayon et la vitrine uniques."""
    for colonne in ("code", "rayon", "vitrine"):
        rendre_unique(TABLE, colonne)
    rendre_unique(TABLE, "depot", chiffres=True)


@pytest.fixture
def awa(scene: Scene) -> Iterator[TestClient]:
    """Connecte Awa, qui tient la bibliothèque.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_la_table, creer_les_regles)
    scene.inscrire("awa@exemple.ci", role=ADMINISTRATEUR)
    with scene.ouvrir(modules=MODULES, abonnes=MODULES, developpement=True) as visite:
        connecter(visite, "awa@exemple.ci")
        yield visite


def poser(visite: TestClient, code: str | None, **champs: object) -> dict[str, Any]:
    """Ajoute un livre.

    Args:
        visite: Le navigateur.
        code: Son code.
        **champs: Autres champs.

    Returns:
        Le livre.
    """
    reponse = visite.post(ADRESSE, json={"titre": "Yaaba", "code": code} | champs)
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def classeur(*lignes: tuple[object, ...]) -> bytes:
    """Écrit un fichier Excel de livres.

    Args:
        *lignes: Les lignes, sous les titres.

    Returns:
        Le fichier.
    """
    contenu = io.BytesIO()
    with cast("Any", Workbook(contenu, {"in_memory": True})) as fichier:
        feuille = fichier.add_worksheet("Livres")
        for rang, ligne in enumerate([("Titre", "Code", "Rayon", "Vitrine", "Dépôt"), *lignes]):
            feuille.write_row(rang, 0, ligne)
    return contenu.getvalue()


@pytest.mark.parametrize("code", ["BL-12", "bl-12"])
def test_le_refus_vient_sous_le_champ(awa: TestClient, code: str) -> None:
    """Les majuscules ne comptent pas, et la phrase ne dit pas quel livre a ce code."""
    poser(awa, "BL-12")
    reponse = awa.post(ADRESSE, json={"titre": "Autre", "code": code})
    assert reponse.status_code == 409
    assert reponse.json()["detail"] == DETAIL
    assert reponse.json()["erreurs"] == [{"champ": "body.code", "message": PRIS}]


def test_modifier_refuse_aussi_mais_pas_sa_propre_valeur(awa: TestClient) -> None:
    """Un livre garde son code. Il ne prend pas celui d'un autre."""
    poser(awa, "BL-1", rayon=1)
    second = f"{ADRESSE}/{poser(awa, 'BL-2', rayon=2)['id']}"
    garde = {"titre": "Corrigé", "code": "bl-2", "rayon": 2}
    assert awa.put(second, json=garde).status_code == 200
    reponse = awa.put(second, json=garde | {"rayon": 1})
    assert (reponse.status_code, reponse.json()["erreurs"][0]["champ"]) == (409, "body.rayon")


def test_un_livre_sans_code_ne_gene_personne(awa: TestClient) -> None:
    """Une valeur vide ne compte pas."""
    assert poser(awa, None)["id"] != poser(awa, None)["id"]


def test_supprimer_libere_le_code_et_remettre_peut_etre_refuse(awa: TestClient) -> None:
    """La corbeille le dit en une phrase, sans désigner un champ que la page ne montre pas."""
    premier = poser(awa, "BL-12")
    adresse = f"{ADRESSE}/{premier['id']}"
    assert awa.delete(adresse, params={"version": premier["version"]}).status_code == 204
    second = poser(awa, "BL-12")
    refus = awa.post(f"{ADRESSE}/corbeille/{premier['id']}")
    assert (refus.status_code, refus.json()["detail"]) == (409, DETAIL)
    assert refus.json().get("erreurs") is None
    awa.delete(f"{ADRESSE}/{second['id']}", params={"version": second["version"]})
    assert awa.post(f"{ADRESSE}/corbeille/{premier['id']}").json()["code"] == "BL-12"


def test_quatre_personnes_ensemble_n_en_font_qu_un(awa: TestClient) -> None:
    """C'est la base qui tranche : lire avant d'enregistrer ne suffirait pas."""
    demande = {"titre": "Yaaba", "code": "BL-12"}
    with ThreadPoolExecutor(4) as fils:
        envois = [fils.submit(awa.post, ADRESSE, json=demande) for _ in range(4)]
        reponses = [fil.result().status_code for fil in envois]
    assert sorted(reponses) == [200, 409, 409, 409]


def test_un_autre_client_peut_avoir_le_meme(scene: Scene, awa: TestClient) -> None:
    """La règle s'arrête aux murs de chaque client."""
    poser(awa, "BL-12")
    assert scene.faire(lambda base: _ajouter_chez(base, scene.globex)) == "BL-12"


async def _ajouter_chez(base: Base, client: UUID) -> str | None:
    """Ajoute le livre BL-12 chez un client.

    Args:
        base: La base.
        client: Le client.

    Returns:
        Son code.
    """
    async with base.session(client) as session:
        ligne = Livre(titre="Yaaba", code="BL-12")
        session.add(ligne)
        await session.flush()
        return ligne.code


def test_un_autre_module_n_accuse_pas_un_champ_de_la_page(awa: TestClient) -> None:
    """Un prêt qui fait ajouter un livre dit pourquoi il échoue, sans montrer du doigt « Code »."""
    poser(awa, "BL-12")
    refus = awa.post("/api/prets-de-test", json={"titre": "Yaaba", "code": "BL-12"})
    assert (refus.status_code, refus.json()["detail"]) == (409, DETAIL)
    assert refus.json().get("erreurs") is None


def test_le_refus_d_un_module_qui_ecoute_dit_son_nom(awa: TestClient) -> None:
    """Sans lui, la personne chercherait un champ « Code » dans son prêt."""
    poser(awa, "BL-12")
    refus = awa.post("/api/prets-de-test/annonce", json={"titre": "Yaaba", "code": "BL-12"})
    assert (refus.status_code, refus.json().get("erreurs")) == (409, None)
    debut = "Rien n'a été enregistré : « Livres » suit ce changement, et ne l'accepte pas. "
    assert refus.json()["detail"] == debut + DETAIL


def test_l_import_dit_les_codes_deja_pris(awa: TestClient) -> None:
    """Dans la base, et plus haut dans le fichier. Tout est dit en une fois."""
    poser(awa, "BL-1", rayon=7)
    fichier = classeur(
        ("Neuf", "BL-2", 8),
        ("Déjà là", "bl-1", ""),
        ("Répété", " bl-2 ", 9),
        ("Sans code", "", 7),
    )
    lu = awa.post(f"{ADRESSE}/import/controle", content=fichier).json()
    assert (lu["prets"], lu["a_corriger"]) == (1, 3)
    assert [(refus["ligne"], refus["colonne"], refus["raison"]) for refus in lu["refus"]] == [
        (3, "Code", PRIS),
        (4, "Code", "La ligne 2 a déjà cette valeur."),
        (5, "Rayon", PRIS),
    ]


def refus_du_controle(visite: TestClient, *lignes: tuple[object, ...]) -> list[tuple[int, str]]:
    """Contrôle un fichier, sans rien enregistrer.

    Args:
        visite: Le navigateur.
        *lignes: Les lignes, sous les titres.

    Returns:
        La ligne et la colonne de chaque refus.
    """
    reponse = visite.post(f"{ADRESSE}/import/controle", content=classeur(*lignes))
    assert reponse.status_code == 200, reponse.text
    return [(refus["ligne"], refus["colonne"]) for refus in reponse.json()["refus"]]


def test_un_nombre_trop_grand_est_refuse_sans_interroger_la_base(awa: TestClient) -> None:
    """PostgreSQL échouerait sur ce nombre, et la personne lirait « Erreur interne »."""
    assert refus_du_controle(awa, ("Grand", "", "99999999999999999999")) == [(2, "Rayon")]


def test_un_lien_unique_se_compare_par_ce_qu_il_designe(awa: TestClient) -> None:
    """Le fichier écrit un nom, et la base garde un identifiant."""
    lignes = (("Un", "", "", "Entrée"), ("Deux", "", "", "Entrée"))
    assert refus_du_controle(awa, *lignes) == [(3, "Vitrine")]
    poser(awa, None, vitrine=str(ENTREE))
    assert refus_du_controle(awa, *lignes) == [(2, "Vitrine"), (3, "Vitrine")]


def test_un_telephone_se_compare_par_ses_chiffres(awa: TestClient) -> None:
    """Points, espaces ou rien : c'est le même numéro, à la page comme dans un fichier."""
    poser(awa, None, depot="+225 07 00 00 00 00")
    double = {"titre": "Autre", "depot": "(+225) 07.00.00.00.00"}
    reponse = awa.post(ADRESSE, json=double)
    assert (reponse.status_code, reponse.json()["erreurs"][0]["champ"]) == (409, "body.depot")
    lignes = (("Un", "", "", "", "22507 00000000"), ("Deux", "", "", "", "07 00 00 00 01"))
    assert refus_du_controle(awa, *lignes) == [(2, "Dépôt")]
    assert awa.post(ADRESSE, json=double | {"depot": "07 00 00 00 01"}).status_code == 200


def test_l_import_compare_ce_qui_sera_enregistre(awa: TestClient) -> None:
    """Le module peut changer la valeur : c'est la sienne qui compte, et non celle du fichier."""
    poser(awa, "7")
    assert refus_du_controle(awa, ("Sept", "n°7", ""), ("Huit", "n°8", "")) == [(2, "Code")]


def test_un_autre_refus_n_empeche_pas_de_dire_celui_ci(awa: TestClient) -> None:
    """La personne corrige tout en une fois, que l'autre refus vienne du contrat ou du module."""
    poser(awa, "BL-1")
    lignes = (("Interdit", "BL-1", ""), ("Trop", "bl-1", "99999999999999999999"))
    attendus = {(2, "Titre"), (2, "Code"), (3, "Rayon"), (3, "Code")}
    assert set(refus_du_controle(awa, *lignes)) == attendus


def test_l_import_ne_compte_pas_la_corbeille(awa: TestClient) -> None:
    """Un code libéré peut revenir par un fichier."""
    premier = poser(awa, "BL-1")
    awa.delete(f"{ADRESSE}/{premier['id']}", params={"version": premier["version"]})
    lu = awa.post(f"{ADRESSE}/import/controle", content=classeur(("Neuf", "BL-1", ""))).json()
    assert (lu["prets"], lu["refus"]) == (1, [])


def test_le_modele_dit_ses_champs_uniques() -> None:
    """Dans l'ordre de la table."""
    assert champs_uniques(Livre) == ["code", "rayon", "vitrine", "depot"]


@pytest.mark.anyio
async def test_sans_valeur_rien_n_est_lu() -> None:
    """La session n'est même pas ouverte."""
    assert await lire_les_prises(AsyncSession(), Livre, "code", []) == {}


def test_deux_doublons_deja_la_arretent_la_migration(scene: Scene) -> None:
    """La règle ne se pose pas sur des données qui la contredisent, et se défait."""
    jouer(scene.adresses, creer_la_table)
    livre = "insert into {} (tenant_id, id, titre, code) values ('{}', '{}', 'Yaaba', '{}')"

    def inserer(code: str) -> None:
        """Ajoute un livre, comme le propriétaire de la table.

        Args:
            code: Son code.
        """
        op.execute(livre.format(TABLE, scene.acme, uuid7(), code))

    # Ce que fait « app/migrations/env.py » le temps d'une migration.
    jouer(scene.adresses, lambda: op.execute(f"alter table {TABLE} no force row level security"))
    jouer(scene.adresses, lambda: inserer("BL-1"), lambda: inserer("bl-1"))
    with pytest.raises(RuntimeError, match="1 valeur sert à plusieurs éléments"):
        jouer(scene.adresses, lambda: rendre_unique(TABLE, "code"))
    jouer(
        scene.adresses,
        lambda: rendre_unique(TABLE, "rayon"),
        lambda: ne_plus_rendre_unique(TABLE, "rayon"),
        lambda: rendre_unique(TABLE, "rayon"),
    )


def test_un_long_nom_reste_admis_par_postgresql() -> None:
    """PostgreSQL le couperait, et deux règles se confondraient."""
    table = "interventions_de_maintenance"
    longs = [index_unique(table, f"numero_de_serie_du_moteur_de_secours_{n}") for n in "ab"]
    assert index_unique("livres", "code") == "livres__code_unique"
    assert len({*longs}) == 2
    assert {len(nom) for nom in longs} == {60}


def test_deux_modules_ne_nomment_jamais_la_meme_regle() -> None:
    """Le « Livre code » des prêts, et le « Code » des prêts de livres : deux règles."""
    assert index_unique("prets", "livre_code") != index_unique("prets_livre", "code")


def test_une_colonne_varchar_se_compare_sans_ses_majuscules(scene: Scene) -> None:
    """Une colonne écrite à la main peut borner son texte : la page promet la même chose."""

    def creer() -> None:
        """Crée une table dont le code est un « varchar »."""
        version = sa.Column("version", sa.Integer, nullable=False, server_default="1")
        creer_table_du_client("cotes_de_test", sa.Column("cote", sa.String(20)), version)
        suivre_les_changements("cotes_de_test")
        ajouter_une_corbeille("cotes_de_test")
        rendre_unique("cotes_de_test", "cote")
        regle = op.get_bind().scalar(
            sa.text(
                "select indexdef from pg_indexes where indexname = 'cotes_de_test__cote_unique'"
            )
        )
        assert "lower(" in str(regle)

    jouer(scene.adresses, creer)
