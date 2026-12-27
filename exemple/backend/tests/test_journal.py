"""Page « Journal », lue par l'API sur un vrai PostgreSQL."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi.testclient import TestClient

from app.audit.droits import LIRE
from app.audit.lecture import PAR_PAGE
from app.base.audit import ne_plus_tenir_le_journal, noter, tenir_le_journal
from app.base.connexion import Base, agir_pour
from app.base.tables import creer_table_du_client
from app.comptes import gestion
from app.comptes.droits import GERER_LES_COMPTES
from app.comptes.modeles import Compte
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE
from tests.donnees import Horloge, creer_role, executer, jouer
from tests.scene import EMAIL, MOT_DE_PASSE, Scene, connecter, proteger

CHEF = "chef@exemple.ci"
ADRESSE = "/api/journal"

type Ligne = dict[str, Any]


@pytest.fixture
def chef(scene: Scene) -> Iterator[TestClient]:
    """Connecte un administrateur chez « acme », sans double authentification exigée.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    scene.inscrire(CHEF, role=ADMINISTRATEUR, nom="Awa Koné")
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite, CHEF)
        yield visite


def lire(visite: TestClient, **filtre: Any) -> list[Ligne]:  # noqa: ANN401
    """Lit la première page du journal.

    Args:
        visite: Navigateur d'une personne qui en a le droit.
        **filtre: Ce qu'elle veut voir.

    Returns:
        Les lignes, les plus récentes d'abord.
    """
    reponse = visite.get(ADRESSE, params=filtre)
    assert reponse.status_code == 200, reponse.text
    return reponse.json()["elements"]


def faits(lignes: list[Ligne]) -> list[str]:
    """Garde ce que les modules ont noté.

    Args:
        lignes: Lignes du journal, les plus récentes d'abord.

    Returns:
        Les faits, dans l'ordre où ils sont arrivés.
    """
    return [ligne["fait"] for ligne in reversed(lignes) if ligne["geste"] == "fait"]


def noter_plusieurs(scene: Scene, compte: Compte, nombre: int) -> None:
    """Écrit des faits numérotés dans le journal.

    Args:
        scene: L'application.
        compte: Le compte concerné.
        nombre: Nombre de faits.
    """

    async def ecrire(base: Base) -> None:
        """Écrit les faits.

        Args:
            base: La base ouverte.
        """
        async with base.session(compte.tenant_id) as session:
            lu = await session.get_one(Compte, (compte.tenant_id, compte.id))
            for numero in range(nombre):
                await noter(session, f"Fait {numero}", lu)

    scene.faire(ecrire)


def test_la_page_dit_qui_a_fait_quoi(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire("koffi@exemple.ci", nom="Koffi", role=MEMBRE)
    role = chef.post("/api/roles", json={"nom": "Comptable", "droits": [GERER_LES_COMPTES]}).json()
    change = chef.put(f"/api/utilisateurs/{koffi.id}/roles", json={"roles": [role["cle"]]})
    assert change.status_code == 204, change.text

    donne, retire, droit, cree, _, ajoute, connexion, _, inscription = lire(chef)

    # Un rôle se donne et se retire : une ligne pour chacun, sur la fiche de la personne.
    assert (donne["auteur"], donne["geste"], donne["nom"]) == ("Awa Koné", "ajoute", "Comptable")
    assert (retire["auteur"], retire["geste"], retire["nom"]) == ("Awa Koné", "supprime", MEMBRE)
    for ligne in (donne, retire):
        assert (ligne["source"], ligne["element"]) == ("roles_des_comptes", str(koffi.id))
        assert (ligne["source_de_la_fiche"], ligne["fiche"], ligne["soi"]) == (
            "comptes",
            "Koffi",
            False,
        )
    # Un identifiant ne dit rien : le nom du rôle est donné à côté.
    assert donne["apres"]["role_id"] == role["cle"]
    assert donne["noms"][role["cle"]] == "Comptable"
    # Un droit se lit par sa phrase, et la ligne dit de quel rôle.
    assert (droit["geste"], droit["fiche"], droit["element"]) == (
        "ajoute",
        "Comptable",
        role["cle"],
    )
    assert droit["nom"] != GERER_LES_COMPTES
    assert " " in droit["nom"]
    assert (cree["nom"], cree["fiche"], cree["apres"]["nom"]) == ("Comptable", None, "Comptable")
    # Ce que personne n'a demandé n'a pas d'auteur.
    assert (ajoute["auteur"], ajoute["soi"], ajoute["nom"]) == (None, False, "Koffi")
    assert (connexion["auteur"], connexion["soi"], connexion["fait"]) == (
        "Awa Koné",
        True,
        "Connexion",
    )
    assert inscription["caches"] == ["mot_de_passe"]
    assert MOT_DE_PASSE not in chef.get(ADRESSE).text


def test_chaque_filtre_garde_ce_qu_il_dit(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire("koffi@exemple.ci", nom="Koffi")
    chef.post("/api/roles", json={"nom": "Comptable", "droits": [GERER_LES_COMPTES]})
    moi = lire(chef, geste="fait")[0]["element"]
    tout = lire(chef)
    assert {ligne["source"] for ligne in tout} == {
        "comptes",
        "roles_des_comptes",
        "roles",
        "droits_des_roles",
    }

    assert {ligne["auteur"] for ligne in lire(chef, personne=moi)} == {"Awa Koné"}
    assert [ligne["nom"] for ligne in lire(chef, element=str(koffi.id))] == [MEMBRE, "Koffi"]
    deux = lire(chef, source=["roles", "droits_des_roles"])
    assert [ligne["source"] for ligne in deux] == ["droits_des_roles", "roles"]
    assert {ligne["geste"] for ligne in lire(chef, geste="fait")} == {"fait"}
    assert lire(chef, geste="efface") == []
    # Le premier moment est compris, le dernier ne l'est pas.
    milieu = tout[1]["le"]
    assert lire(chef, depuis=milieu) == tout[:2]
    assert lire(chef, jusqu_a=milieu) == tout[2:]
    assert lire(chef, source="roles", geste="ajoute", personne=moi, element=str(koffi.id)) == []


def test_la_suite_ne_repete_ni_n_oublie_rien(scene: Scene, chef: TestClient) -> None:
    compte = scene.inscrire()
    noter_plusieurs(scene, compte, 2 * PAR_PAGE)
    filtre = {"element": str(compte.id)}

    premiere = chef.get(ADRESSE, params=filtre).json()
    # Pendant la lecture, d'autres travaillent.
    noter_plusieurs(scene, compte, 3)
    deuxieme = chef.get(ADRESSE, params={**filtre, "apres": premiere["suite"]}).json()
    derniere = chef.get(ADRESSE, params={**filtre, "apres": deuxieme["suite"]}).json()

    pages = [premiere["elements"], deuxieme["elements"], derniere["elements"]]
    assert [len(page) for page in pages] == [PAR_PAGE, PAR_PAGE, 2]
    assert [ligne["fait"] for page in pages for ligne in page] == [
        *(f"Fait {numero}" for numero in reversed(range(2 * PAR_PAGE))),
        # Son inscription : le compte, puis son rôle.
        None,
        None,
    ]
    assert derniere["suite"] is None


def test_une_page_juste_pleine_n_a_pas_de_suite(scene: Scene, chef: TestClient) -> None:
    compte = scene.inscrire()
    # Son inscription a déjà mis deux lignes : le compte et son rôle.
    noter_plusieurs(scene, compte, PAR_PAGE - 2)
    page = chef.get(ADRESSE, params={"element": str(compte.id)}).json()
    assert (len(page["elements"]), page["suite"]) == (PAR_PAGE, None)


def test_un_client_ne_lit_que_son_journal(scene: Scene, chef: TestClient) -> None:
    ailleurs = scene.inscrire("chef@globex.ci", role=ADMINISTRATEUR, client=scene.globex)
    with scene.ouvrir("globex", developpement=True) as autre:
        connecter(autre, "chef@globex.ci")
        chez_globex = lire(autre)
        assert {ligne["element"] for ligne in chez_globex} == {str(ailleurs.id)}
        ici = lire(chef)
        assert not {ligne["id"] for ligne in ici} & {ligne["id"] for ligne in chez_globex}
        assert lire(chef, element=str(ailleurs.id)) == []
        assert lire(chef, personne=str(ailleurs.id)) == []
        # L'identifiant d'une ligne d'un autre client ne dit même pas qu'elle existe.
        for ligne in (chez_globex[0]["id"], str(uuid7())):
            assert chef.get(ADRESSE, params={"apres": ligne}).json() == {
                "elements": [],
                "suite": None,
            }
        personnes = chef.get(f"{ADRESSE}/personnes").json()["elements"]
        assert [personne["email"] for personne in personnes] == [CHEF]


@pytest.mark.parametrize("adresse", [ADRESSE, f"{ADRESSE}/personnes"])
def test_il_faut_le_droit_de_lire_le_journal(scene: Scene, adresse: str) -> None:
    gerant = scene.faire(lambda base: creer_role(base, scene.acme, "Gérant", GERER_LES_COMPTES))
    auditeur = scene.faire(lambda base: creer_role(base, scene.acme, "Auditeur", LIRE))
    attendus = {MEMBRE: 403, LECTEUR: 403, gerant: 403, auditeur: 200, ADMINISTRATEUR: 200}
    for numero, (role, attendu) in enumerate(attendus.items()):
        scene.inscrire(f"p{numero}@exemple.ci", role=role)
        with scene.ouvrir(developpement=True) as visite:
            assert visite.get(adresse).status_code == 401
            connecter(visite, f"p{numero}@exemple.ci")
            assert visite.get(adresse).status_code == attendu, role


def test_le_journal_exige_la_double_authentification(scene: Scene, visite: TestClient) -> None:
    auditeur = scene.faire(lambda base: creer_role(base, scene.acme, "Auditeur", LIRE))
    scene.inscrire(role=auditeur)
    connecter(visite)
    assert visite.get(ADRESSE).status_code == 403


def test_un_element_garde_un_nom(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire("koffi@exemple.ci", nom="Koffi")

    def donner(role: str) -> None:
        """Donne un rôle à Koffi.

        Args:
            role: Clé du rôle.
        """
        reponse = chef.put(f"/api/utilisateurs/{koffi.id}/roles", json={"roles": [role]})
        assert reponse.status_code == 204, reponse.text

    # Ajouté avant que la table tienne son journal.
    executer(scene.adresses, "alter table roles disable trigger kora_journaliser")
    ancien = scene.faire(lambda base: creer_role(base, scene.acme, "Ancien"))
    executer(scene.adresses, "alter table roles enable trigger kora_journaliser")
    parti = chef.post("/api/roles", json={"nom": "Caisse", "droits": []}).json()["cle"]
    donner(ancien)
    donner(parti)
    donner(MEMBRE)
    # Renommé, puis supprimé : chaque ligne garde le nom qu'il portait ce jour-là.
    chef.put(f"/api/roles/{parti}", json={"nom": "Caisse du soir", "droits": []})
    assert chef.delete(f"/api/roles/{parti}").status_code == 204

    gestes = [
        (ligne["geste"], ligne["nom"])
        for ligne in reversed(lire(chef, element=str(koffi.id), source="roles_des_comptes"))
    ]

    assert gestes == [
        ("ajoute", MEMBRE),
        ("supprime", MEMBRE),
        ("ajoute", "Ancien"),
        ("supprime", "Ancien"),
        ("ajoute", "Caisse"),
        ("supprime", "Caisse"),
        ("ajoute", MEMBRE),
    ]
    noms = [ligne["nom"] for ligne in lire(chef, element=parti)]
    assert noms == ["Caisse du soir", "Caisse du soir", "Caisse"]


def test_un_role_renomme_apres_ne_change_pas_le_passe(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire("koffi@exemple.ci", nom="Koffi")
    cle = chef.post("/api/roles", json={"nom": "Stagiaire", "droits": []}).json()["cle"]
    chef.put(f"/api/utilisateurs/{koffi.id}/roles", json={"roles": [cle]})
    chef.put(f"/api/roles/{cle}", json={"nom": "Directeur", "droits": []})

    donne = lire(chef, element=str(koffi.id), source="roles_des_comptes")[0]
    assert (donne["nom"], donne["noms"][cle]) == ("Stagiaire", "Stagiaire")


def test_un_role_d_avant_la_table_des_roles_garde_son_nom(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire("koffi@exemple.ci", nom="Koffi")
    cle = chef.post("/api/roles", json={"nom": "Comptable", "droits": []}).json()["cle"]
    # Écrite comme elle l'était quand le compte portait lui-même son rôle.
    executer(
        scene.adresses,
        "alter table comptes add column role text, add column role_id uuid",
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        f"update comptes set role_id = '{cle}' where id = '{koffi.id}'",  # noqa: S608
        "alter table comptes drop column role, drop column role_id",
    )
    change = lire(chef, element=str(koffi.id), source="comptes")[0]
    assert (change["apres"], change["noms"]) == ({"role_id": cle}, {cle: "Comptable"})


def test_une_personne_invitee_est_nommee(scene: Scene, chef: TestClient) -> None:
    chef.post("/api/utilisateurs", json={"email": "koffi@exemple.ci", "roles": [MEMBRE]})
    koffi = lire(chef, geste="ajoute", source="comptes")[0]["element"]
    change = chef.put(f"/api/utilisateurs/{koffi}/roles", json={"roles": [LECTEUR]})
    assert change.status_code == 204, change.text

    lignes = lire(chef, element=koffi)

    assert [ligne["geste"] for ligne in lignes] == [
        "ajoute",
        "supprime",
        "fait",
        "ajoute",
        "ajoute",
    ]
    # Sans nom avant sa première entrée, c'est son adresse qui dit de qui il s'agit.
    assert {ligne["fiche"] or ligne["nom"] for ligne in lignes} == {"koffi@exemple.ci"}
    assert not any(ligne["soi"] for ligne in lignes)


def creer_les_conges() -> None:
    """Crée une table de détail, rattachée à un compte."""
    creer_table_du_client(
        "conges",
        sa.Column("jour", sa.Text, nullable=False),
        sa.Column("client", sa.Text),
        sa.Column("compte_id", sa.Uuid, nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "compte_id"], ["comptes.tenant_id", "comptes.id"]),
    )
    tenir_le_journal("conges", nom="jour", element="compte_id")


def changer_le_texte_en_lien() -> None:
    """Remplace le texte « client » par un lien du même nom."""
    op.drop_column("conges", "client")
    op.add_column("conges", sa.Column("client", sa.Uuid))
    op.create_foreign_key(
        "conges_client", "conges", "comptes", ["tenant_id", "client"], ["tenant_id", "id"]
    )


def test_une_ligne_de_detail_et_un_texte_devenu_lien(scene: Scene, chef: TestClient) -> None:
    jouer(scene.adresses, creer_les_conges)
    moi = lire(chef, geste="fait")[0]["element"]

    async def ajouter(base: Base) -> None:
        """Ajoute un congé à la personne connectée, en son nom.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await agir_pour(session, UUID(moi))
            await session.execute(
                sa.text("""
                    insert into conges (id, jour, client, compte_id)
                    values (gen_random_uuid(), 'Noël', 'Awa', :c)
                """),
                {"c": moi},
            )

    scene.faire(ajouter)
    jouer(scene.adresses, changer_le_texte_en_lien)

    conge = lire(chef, source="conges")[0]

    assert (conge["nom"], conge["fiche"]) == ("Noël", "Awa Koné")
    assert conge["source_de_la_fiche"] == "comptes"
    # Son congé n'est pas son compte.
    assert (conge["auteur"], conge["soi"]) == ("Awa Koné", False)
    # Le vieux texte reste lisible, et ne fait pas échouer la page.
    assert conge["apres"]["client"] == "Awa"
    assert conge["noms"] == {moi: "Awa Koné"}


def test_chacun_entre_meme_si_les_comptes_ne_tiennent_pas_de_journal(
    scene: Scene, visite: TestClient
) -> None:
    jouer(scene.adresses, lambda: ne_plus_tenir_le_journal("comptes"))
    scene.inscrire()
    assert connecter(visite).status_code == 200
    assert visite.delete("/api/session").status_code == 204


def test_les_personnes_du_filtre(scene: Scene, chef: TestClient) -> None:
    scene.faire(lambda base: inviter(base, scene.acme, "invite@exemple.ci"))
    parti = scene.inscrire("koffi@exemple.ci", nom="Koffi")
    assert chef.put(f"/api/utilisateurs/{parti.id}/actif", json={"actif": False}).status_code == 204

    def chercher(recherche: str) -> list[str]:
        """Cherche des personnes.

        Args:
            recherche: Ce qui est tapé.

        Returns:
            Leurs noms.
        """
        reponse = chef.get(f"{ADRESSE}/personnes", params={"recherche": recherche})
        return [personne["nom"] for personne in reponse.json()["elements"]]

    # Qui n'est jamais entré n'a pas de nom ; qui n'entre plus a quand même agi.
    assert sorted(chercher("")) == ["Awa Koné", "Koffi", "invite@exemple.ci"]
    assert chercher("kof") == ["Koffi"]
    assert chercher("kone awa") == ["Awa Koné"]
    assert chercher("INVITE@") == ["invite@exemple.ci"]
    assert chercher("%") == []


async def inviter(base: Base, client: UUID, email: str) -> None:
    """Invite une personne, qui n'a encore ni nom ni mot de passe.

    Args:
        base: La base ouverte.
        client: Son client.
        email: Son adresse.
    """
    async with base.session(client) as session:
        await gestion.inviter(session, email, [MEMBRE])


@pytest.mark.parametrize(
    "filtre",
    [
        {"apres": "un"},
        {"geste": "lu"},
        {"depuis": "hier"},
        {"depuis": "2026-12-26T10:00:00"},
        {"depuis": "0001-01-01T00:00:00+14:00"},
        {"jusqu_a": "9999-12-31T23:59:59-14:00"},
        {"source": "a\0b"},
        {"source": "a" * 64},
        {"source": ["comptes"] * 51},
        {"element": "un"},
    ],
)
def test_un_filtre_mal_ecrit_est_refuse(chef: TestClient, filtre: dict[str, Any]) -> None:
    reponse = chef.get(ADRESSE, params=filtre)
    assert reponse.status_code == 422
    assert reponse.headers["content-type"] == "application/problem+json"


def test_un_filtre_sur_le_futur_ne_trouve_rien(chef: TestClient) -> None:
    demain = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert lire(chef, depuis=demain) == []
    assert lire(chef, source="table_disparue") == []


def test_chaque_geste_sur_un_compte_se_lit(scene: Scene, horloge: Horloge) -> None:
    compte = scene.inscrire(CHEF, role=ADMINISTRATEUR)
    with (
        scene.ouvrir(developpement=True) as visite,
        scene.ouvrir(developpement=True) as ailleurs,
    ):
        connecter(visite, CHEF)
        telephone, _ = proteger(visite, horloge)
        connecter(ailleurs, CHEF)
        ailleurs.post("/api/session/code", json={"code": telephone.at(horloge.heure)})
        horloge.avancer(timedelta(seconds=60))
        codes = visite.post("/api/compte/double-authentification/codes")
        assert codes.status_code == 200, codes.text
        autre = next(s for s in visite.get("/api/compte/sessions").json() if not s["courant"])
        assert visite.delete(f"/api/compte/sessions/{autre['id']}").status_code == 204
        retrait = visite.delete("/api/compte/double-authentification")
        assert retrait.status_code == 204, retrait.text
        lien = visite.post("/api/utilisateurs", json={"email": EMAIL, "roles": [MEMBRE]}).json()
        awa = next(
            u["id"]
            for u in visite.get("/api/utilisateurs").json()["elements"]
            if u["email"] == EMAIL
        )
        assert lien["chemin"].startswith("/activer/")
        for geste in ("lien", "depannage"):
            assert visite.post(f"/api/utilisateurs/{awa}/{geste}").is_success

        gestes, sur_awa = lire(visite, element=str(compte.id)), lire(visite, element=awa)
        assert visite.delete("/api/session").status_code == 204
        connecter(visite, CHEF)
        suite = faits(lire(visite, element=str(compte.id)))

    assert faits(gestes) == [
        "Connexion",
        "Double authentification activée",
        "Connexion, avec le code du téléphone",
        "Codes de secours refaits",
        "Autre navigateur déconnecté",
        "Double authentification retirée",
    ]
    assert suite[-2:] == ["Déconnexion", "Connexion"]
    assert {ligne["auteur"] for ligne in gestes if ligne["geste"] == "fait"} == {"chef"}
    assert faits(sur_awa) == [
        "Lien d'invitation créé",
        "Nouveau lien créé",
        "Accès perdu : tout est retiré, nouveau lien créé",
    ]
    assert {ligne["auteur"] for ligne in sur_awa} == {"chef"}


def test_un_essai_rate_n_est_pas_une_connexion(scene: Scene, horloge: Horloge) -> None:
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    with scene.ouvrir() as visite, scene.ouvrir() as ailleurs:
        connecter(visite, CHEF)
        proteger(visite, horloge)
        avant = lire(visite)
        assert connecter(ailleurs, CHEF, "pas le bon mot de passe").status_code == 401
        # Il manque encore le code du téléphone : personne n'est entré.
        assert connecter(ailleurs, CHEF).json()["manque"] == "code"
        assert ailleurs.post("/api/session/code", json={"code": "000000"}).is_client_error
        assert lire(visite) == avant


def test_un_geste_du_serveur_se_lit(scene: Scene, chef: TestClient) -> None:
    # Ce qu'écrit « kora-wrapper stockage » : voir NoterPourTous, dans Kora. Ni auteur, ni élément.
    async def ecrire(base: Base) -> None:
        """Ajoute au journal un geste fait depuis le serveur.

        Args:
            base: Base du test.
        """
        async with base.session(scene.acme) as session:
            await session.execute(
                sa.text(
                    "insert into audit (tenant_id, id, source, geste, fait)"
                    " values (:client, :id, 'serveur', 'fait', 'Fichiers déplacés')"
                ),
                {"client": scene.acme, "id": uuid7()},
            )

    scene.faire(ecrire)
    ligne = lire(chef)[0]
    assert (ligne["source"], ligne["fait"]) == ("serveur", "Fichiers déplacés")
    assert (ligne["auteur"], ligne["nom"], ligne["element"], ligne["soi"]) == (
        None,
        None,
        None,
        False,
    )
    assert lire(chef, source="serveur") == [ligne]
