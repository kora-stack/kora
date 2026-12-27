"""Remplaçants : qui décide pendant une absence, ce qu'il ne peut pas faire, et qui le choisit."""

from collections.abc import Generator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.audit import Trace
from app.base.connexion import Base
from app.circuits import remplacants
from app.circuits.modeles import Remplacement
from app.circuits.regles import Suppleance
from app.comptes.modeles import Compte, RoleDuCompte
from app.droits.modeles import MEMBRE
from tests.donnees import Adresses, Horloge, creer_role
from tests.scene import Scene
from tests.test_circuits_routes import (
    DEMANDES,
    LIRE,
    TABLE,
    VALIDATION,
    Clinique,
    etape,
    ouvrir_la_clinique,
    tranche,
)

REMPLACEMENTS = f"{VALIDATION}/remplacements"
DECIDEURS = f"{VALIDATION}/decideurs"


@pytest.fixture(name="c")
def clinique(base_a_jour: Adresses, scene: Scene, horloge: Horloge) -> Generator[Clinique]:
    """Prépare une clinique où Fatou, simple membre, peut remplacer Mariam.

    Args:
        base_a_jour: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.

    Yields:
        La clinique. Awa valide d'abord, puis Mariam au-delà de 100 000 F.
    """
    with ouvrir_la_clinique(base_a_jour, scene, horloge) as prete:
        prete.accueillir("fatou", MEMBRE)
        prete.regler()
        yield prete


def saisie(
    c: Clinique, remplacant: str, absent: str | None = None, *, dans: int = 0, heures: float = 1
) -> dict[str, Any]:
    """Écrit un remplacement comme la page l'enverrait.

    Args:
        c: La clinique.
        remplacant: Prénom de qui remplace.
        absent: Prénom de la personne absente. None pour soi-même.
        dans: Heures avant le début.
        heures: Durée, en heures.

    Returns:
        Le corps de la demande.
    """
    du = c.horloge.heure + timedelta(hours=dans)
    return {
        "absent": str(c.comptes[absent].id) if absent else None,
        "remplacant": str(c.comptes[remplacant].id),
        "du": du.isoformat(),
        "jusqu_a": (du + timedelta(hours=heures)).isoformat(),
    }


def choisir(c: Clinique, qui: str, remplacant: str, **champs: Any) -> dict[str, Any]:  # noqa: ANN401
    """Fait remplacer une personne.

    Args:
        c: La clinique.
        qui: Prénom de qui le demande.
        remplacant: Prénom de qui remplace.
        **champs: Ce que « saisie » reçoit d'autre.

    Returns:
        Le remplacement.
    """
    rendu = c[qui].post(REMPLACEMENTS, json=saisie(c, remplacant, **champs))
    assert rendu.status_code == 201, rendu.text
    return rendu.json()


def a_la_direction(c: Clinique, qui: str = "koffi") -> str:
    """Mène une dépense de 800 000 F jusqu'à l'étape de Mariam.

    Args:
        c: La clinique.
        qui: Prénom de qui la saisit et l'envoie.

    Returns:
        La demande.
    """
    demande = c.envoyer(qui, c.saisir(qui, 800_000)).json()["id"]
    assert c.decider("awa", demande).status_code == 200
    return demande


def test_fatou_decide_a_la_place_de_mariam(c: Clinique) -> None:
    demande = a_la_direction(c)
    assert (c.attend("mariam"), c.attend("fatou")) == ([demande], [])
    choisi = choisir(c, "mariam", "fatou")
    assert (choisi["absent"]["nom"], choisi["remplacant"]["nom"]) == ("Mariam", "Fatou")
    assert (choisi["choisi_par"], choisi["ne_voit_pas"]) == ("Mariam", [])
    en_attente = c["fatou"].get(DEMANDES).json()["elements"]
    assert [(d["id"], d["remplace"]) for d in en_attente] == [(demande, "Mariam")]
    assert c["mariam"].get(DEMANDES).json()["elements"][0]["remplace"] is None
    lue = c["fatou"].get(f"{DEMANDES}/{demande}").json()
    assert (lue["attend"], lue["remplace"]) == (["Mariam", "Fatou (pour Mariam)"], "Mariam")
    validee = c.decider("fatou", demande, numero=2)
    assert validee.status_code == 200, validee.text
    assert validee.json()["etat"] == "validee"
    assert [(d["par"], d["a_la_place_de"]) for d in validee.json()["decisions"]] == [
        ("Awa", None),
        ("Fatou", "Mariam"),
    ]


def test_un_remplacement_vaut_de_son_debut_a_sa_fin(c: Clinique) -> None:
    demande = a_la_direction(c)
    choisir(c, "mariam", "fatou", dans=1)
    assert c.attend("fatou") == []
    assert c.decider("fatou", demande, numero=2).status_code == 403
    c.horloge.avancer(timedelta(hours=1))
    assert c.attend("fatou") == [demande]
    c.horloge.avancer(timedelta(hours=1))
    assert c.attend("fatou") == []
    assert c.decider("fatou", demande, numero=2).status_code == 403
    # Terminé, il ne se montre plus.
    assert c["fatou"].get(REMPLACEMENTS).json()["elements"] == []


def test_un_role_se_remplace_comme_une_personne(c: Clinique) -> None:
    choisir(c, "awa", "fatou")
    demande = c.envoyer("koffi", c.saisir()).json()["id"]
    assert c.attend("fatou") == [demande]
    assert c.decider("fatou", demande).json()["decisions"][0]["a_la_place_de"] == "Awa"


def test_mariam_ne_choisit_pas_qui_valide_sa_propre_saisie(c: Clinique) -> None:
    choisir(c, "mariam", "fatou")
    demande = a_la_direction(c, "mariam")
    assert c.attend("fatou") == []
    assert c.decider("fatou", demande, numero=2).status_code == 403
    assert c["fatou"].get(f"{DEMANDES}/{demande}").json()["nombre"] == 0


def test_un_remplacant_ne_valide_pas_sa_propre_saisie(c: Clinique) -> None:
    choisir(c, "mariam", "koffi")
    demande = a_la_direction(c)
    refus = c.decider("koffi", demande, numero=2)
    assert refus.status_code == 403
    assert "Vous avez saisi cet élément" in refus.json()["detail"]
    assert c.attend("koffi") == []


def test_seule_si_personne_d_autre_ne_le_peut_compte_les_remplacants(c: Clinique) -> None:
    c.regler(tranche(etape("Caisse", roles=(c.caisse,), sa_saisie="seule")), version=1)
    choisir(c, "awa", "fatou")
    demande = c.envoyer("fatou", c.saisir("fatou")).json()["id"]
    # Awa peut encore décider : Fatou ne se valide pas elle-même.
    assert (c.attend("fatou"), c.attend("awa")) == ([], [demande])


def test_le_plafond_de_l_absente_ne_sert_pas_a_son_remplacant(c: Clinique) -> None:
    direction = etape("Direction", c.comptes["mariam"], sa_saisie="plafond", plafond="100000")
    c.regler(tranche(direction), version=1)
    choisir(c, "mariam", "koffi")
    demande = c.envoyer("koffi", c.saisir("koffi", 90_000)).json()["id"]
    assert c.attend("koffi") == []
    refus = c.decider("koffi", demande)
    assert (refus.status_code, refus.json()["detail"]) == (
        403,
        "Vous avez saisi cet élément : une autre personne doit décider.",
    )


def test_un_auteur_ne_choisit_pas_qui_remplace_celle_qui_valide(c: Clinique) -> None:
    demande = c.envoyer("mariam", c.saisir("mariam")).json()["id"]
    choisir(c, "mariam", "fatou", absent="awa")
    assert c.attend("fatou") == []
    assert c.decider("fatou", demande).status_code == 403
    # Sur la dépense d'un autre, ce choix vaut.
    autre = c.envoyer("koffi", c.saisir()).json()["id"]
    assert c.attend("fatou") == [autre]


def test_un_remplacement_ne_donne_pas_deux_accords_a_la_meme_personne(c: Clinique) -> None:
    demande = a_la_direction(c)
    choisir(c, "mariam", "awa")
    assert c.attend("awa") == []
    refus = c.decider("awa", demande, numero=2)
    assert refus.status_code == 403
    assert "déjà validé une étape" in refus.json()["detail"]
    # Mariam peut encore décider, ou choisir une autre personne.
    choisir(c, "mariam", "fatou")
    assert c["awa"].get(f"{DEMANDES}/{demande}").json()["attend"] == [
        "Mariam",
        "Fatou (pour Mariam)",
    ]
    assert c.decider("fatou", demande, numero=2).json()["etat"] == "validee"


def test_qui_a_remplace_a_une_etape_ne_decide_pas_a_la_suivante(c: Clinique) -> None:
    choisir(c, "awa", "mariam")
    choisir(c, "awa", "fatou")
    choisir(c, "mariam", "fatou")
    premiere, seconde = (c.envoyer("koffi", c.saisir("koffi", 800_000)).json()["id"] for _ in "12")
    # Fatou remplace les deux.
    assert c.decider("fatou", premiere).status_code == 200
    assert c.decider("fatou", premiere, numero=2).status_code == 403
    # Mariam a remplacé Awa : à son étape, il faut une autre personne.
    assert c.decider("mariam", seconde).status_code == 200
    assert seconde not in c.attend("mariam")
    assert c.decider("mariam", seconde, numero=2).status_code == 403
    assert c.decider("fatou", seconde, numero=2).json()["etat"] == "validee"


def test_un_role_retire_a_l_absente_arrete_son_remplacant(c: Clinique) -> None:
    demande = c.envoyer("koffi", c.saisir()).json()["id"]
    choisir(c, "awa", "fatou")
    assert c.attend("fatou") == [demande]

    async def retirer(session: AsyncSession) -> None:
        """Retire à Awa le rôle qui tient la caisse.

        Args:
            session: Session de la base.
        """
        await session.execute(
            sa.delete(RoleDuCompte).where(
                RoleDuCompte.compte_id == c.comptes["awa"].id, RoleDuCompte.cle == c.caisse
            )
        )

    c.par("mariam", retirer)
    assert c.attend("fatou") == []
    assert c.decider("fatou", demande).status_code == 403


def test_un_remplacant_ne_se_fait_pas_remplacer(c: Clinique) -> None:
    demande = a_la_direction(c)
    choisir(c, "mariam", "fatou")
    choisir(c, "fatou", "awa")
    assert c.attend("awa") == []
    assert c.decider("awa", demande, numero=2).status_code == 403


def test_qui_ne_voit_que_les_siennes_ne_remplace_pas(c: Clinique) -> None:
    demande = a_la_direction(c)
    assert choisir(c, "mariam", "yao")["ne_voit_pas"] == ["Dépenses"]
    assert c.attend("yao") == []
    assert c.decider("yao", demande, numero=2).status_code == 404


def test_qui_ne_voit_que_son_equipe_le_sait_d_avance(c: Clinique) -> None:
    binta = c.scene.faire(
        lambda base: creer_role(base, c.scene.acme, "Équipe", LIRE, limites={LIRE: "equipe"})
    )
    c.accueillir("binta", binta)
    choisi = choisir(c, "mariam", "binta")
    assert (choisi["ne_voit_pas"], choisi["voit_son_equipe"]) == ([], ["Dépenses"])
    demande = a_la_direction(c)
    assert c.attend("binta") == []
    assert c.decider("binta", demande, numero=2).status_code == 404


@pytest.mark.parametrize("parti", ["mariam", "fatou"])
def test_un_compte_desactive_arrete_le_remplacement(c: Clinique, parti: str) -> None:
    choisir(c, "mariam", "fatou")

    async def lire(base: Base) -> list[Suppleance]:
        """Désactive le compte, puis cherche qui remplace qui.

        Args:
            base: La base ouverte.

        Returns:
            Les remplacements.
        """
        async with base.session(c.scene.acme) as session:
            assert len(await remplacants.en_cours(session)) == 1
            await session.execute(
                sa.update(Compte).where(Compte.id == c.comptes[parti].id).values(actif=False)
            )
            return await remplacants.en_cours(session)

    assert c.scene.faire(lire) == []


def test_chacun_choisit_pour_soi_et_qui_regle_tout_pour_les_autres(c: Clinique) -> None:
    refus = c["koffi"].post(REMPLACEMENTS, json=saisie(c, "koffi", "mariam"))
    assert refus.status_code == 403
    choisi = choisir(c, "mariam", "fatou", absent="awa")
    assert (choisi["absent"]["nom"], choisi["choisi_par"]) == ("Awa", "Mariam")
    # Mariam voit tout, Awa et Fatou le leur, Koffi rien.
    lus = {nom: c[nom].get(REMPLACEMENTS).json() for nom in ("mariam", "awa", "fatou", "koffi")}
    assert {nom: len(lu["elements"]) for nom, lu in lus.items()} == {
        "mariam": 1,
        "awa": 1,
        "fatou": 1,
        "koffi": 0,
    }
    assert {nom: (lu["peut_decider"], lu["tous"]) for nom, lu in lus.items()} == {
        "mariam": (True, True),
        "awa": (True, False),
        "fatou": (False, False),
        "koffi": (False, False),
    }
    adresse = f"{REMPLACEMENTS}/{choisi['id']}"
    assert c["koffi"].delete(adresse).status_code == 404
    assert c["fatou"].delete(adresse).status_code == 403
    assert c["awa"].delete(adresse).status_code == 204
    assert c["mariam"].delete(adresse).status_code == 404


def test_choisir_redemande_le_mot_de_passe(c: Clinique) -> None:
    c.horloge.avancer(timedelta(minutes=20))
    refus = c["awa"].post(REMPLACEMENTS, json=saisie(c, "fatou"))
    assert (refus.status_code, refus.json()["type"]) == (403, "kora:preuve-necessaire")


def test_un_remplacement_impossible_dit_pourquoi(c: Clinique) -> None:
    def refuser(**champs: object) -> str:
        """Demande un remplacement qui ne convient pas.

        Args:
            **champs: Ce qui diffère d'un remplacement ordinaire.

        Returns:
            Le champ refusé.
        """
        rendu = c["mariam"].post(REMPLACEMENTS, json=saisie(c, "fatou") | champs)
        assert rendu.status_code == 422, rendu.text
        return rendu.json()["erreurs"][0]["champ"]

    maintenant = c.horloge.heure
    assert refuser(remplacant=str(c.comptes["mariam"].id)) == "body.remplacant"
    assert refuser(remplacant=str(uuid7())) == "body.remplacant"
    assert refuser(absent=str(uuid7())) == "body.absent"
    assert refuser(jusqu_a=maintenant.isoformat()) == "body.jusqu_a"
    assert (
        refuser(
            du=(maintenant - timedelta(days=2)).isoformat(),
            jusqu_a=(maintenant - timedelta(days=1)).isoformat(),
        )
        == "body.jusqu_a"
    )
    assert refuser(jusqu_a=(maintenant + timedelta(days=400)).isoformat()) == "body.jusqu_a"
    # Une faute de frappe sur l'année, puis une date que le calendrier n'a pas.
    loin = maintenant + timedelta(days=400)
    fin = (loin + timedelta(days=1)).isoformat()
    assert refuser(du=loin.isoformat(), jusqu_a=fin) == "body.du"
    assert refuser(jusqu_a="9999-12-31T23:59:59-12:00") == "body.jusqu_a"
    choisir(c, "mariam", "fatou")
    assert refuser() == "body.remplacant"
    choisir(c, "mariam", "fatou", dans=1)


def test_une_personne_n_a_pas_plus_de_vingt_remplacements(
    c: Clinique, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(remplacants, "PAR_PERSONNE", 2)
    choisir(c, "mariam", "fatou")
    choisir(c, "awa", "mariam")
    choisir(c, "mariam", "koffi")
    refus = c["mariam"].post(REMPLACEMENTS, json=saisie(c, "yao"))
    assert (refus.status_code, refus.json()["detail"]) == (
        409,
        "2 remplacements au plus par personne. Arrêtez-en un d'abord.",
    )


def test_seul_qui_decide_ou_regle_cherche_dans_les_comptes(c: Clinique) -> None:
    codes = {nom: c[nom].get(DECIDEURS).status_code for nom in ("mariam", "awa", "koffi")}
    assert codes == {"mariam": 200, "awa": 200, "koffi": 403}


def test_les_remplacements_d_un_autre_client_n_existent_pas(c: Clinique) -> None:
    choisi = choisir(c, "mariam", "fatou")

    async def lire(session: AsyncSession) -> list[UUID]:
        """Lit les remplacements du client de la session.

        Args:
            session: Session de la base.

        Returns:
            Leurs identifiants.
        """
        return [*await session.scalars(sa.select(Remplacement.id))]

    assert c.par("mariam", lire) == [UUID(choisi["id"])]
    assert c.par("mariam", lire, client=c.scene.globex) == []


def test_le_journal_dit_qui_remplace_qui(c: Clinique) -> None:
    demande = a_la_direction(c)
    choisi = choisir(c, "mariam", "fatou")
    assert c.decider("fatou", demande, numero=2).status_code == 200
    assert c["mariam"].delete(f"{REMPLACEMENTS}/{choisi['id']}").status_code == 204
    lignes = c["mariam"].get("/api/journal", params={"source": "remplacements"}).json()["elements"]
    assert [(li["geste"], li["auteur"], li["nom"], li["fiche"]) for li in lignes] == [
        ("supprime", "Mariam", "Fatou", "Mariam"),
        ("ajoute", "Mariam", "Fatou", "Mariam"),
    ]

    async def gardee(session: AsyncSession) -> object:
        """Lit la dernière décision dans le journal.

        Args:
            session: Session de la base.

        Returns:
            La personne à la place de qui elle a été prise.
        """
        lue = await session.scalar(
            sa.select(Trace.apres)
            .where(Trace.source == "decisions_de_validation")
            .order_by(Trace.le.desc())
            .limit(1)
        )
        return (lue or {}).get("a_la_place_de")

    assert c.par("mariam", gardee) == str(c.comptes["mariam"].id)


def test_une_demande_en_cours_suffit_pour_se_faire_remplacer(c: Clinique) -> None:
    demande = c.envoyer("koffi", c.saisir()).json()["id"]
    c.regler(tranche(etape("Direction", c.comptes["mariam"])), version=1)
    # La demande garde ses étapes : Awa y décide encore.
    assert c.attend("awa") == [demande]
    assert c["awa"].get(REMPLACEMENTS).json()["peut_decider"]
    assert c["awa"].get(DECIDEURS).status_code == 200
    assert c.decider("awa", demande).status_code == 200
    assert not c["awa"].get(REMPLACEMENTS).json()["peut_decider"]


def test_les_circuits_d_une_personne_suivent_la_derniere_version(c: Clinique) -> None:
    assert c["awa"].get(REMPLACEMENTS).json()["peut_decider"]
    c.regler(tranche(etape("Direction", c.comptes["mariam"])), version=1)
    assert not c["awa"].get(REMPLACEMENTS).json()["peut_decider"]
    assert c["mariam"].get(f"{VALIDATION}/circuits/{TABLE}/versions").json()[0]["numero"] == 2
