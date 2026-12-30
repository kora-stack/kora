"""Routes des circuits de validation : régler, envoyer, décider, et ce qui ne se montre pas."""

import asyncio
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter
from fastapi.testclient import TestClient
from httpx2 import Cookies
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.audit import tenir_le_journal
from app.base.connexion import Base, agir_pour
from app.base.evenements import Evenement, Geste
from app.base.isolation import IsolationIncompleteError
from app.base.portees import SIENNES, dire_les_limites, sans_limite
from app.base.tables import creer_table_du_client, limiter
from app.circuits import attente
from app.circuits.circuit import Circuit
from app.circuits.regles import Etape, Tranche
from app.comptes.modeles import Compte
from app.droits.catalogue import Droit, DroitMalDeclareError
from app.droits.modeles import ADMINISTRATEUR, MEMBRE, ROLES, Equipe, MembreDeLEquipe
from app.module import Module
from app.principal import creer_api
from app.saisie import SaisieRefuseeError
from app.secours.tenue import TACHE
from tests.donnees import Adresses, Horloge, creer_role, jouer
from tests.scene import Scene, connecter, proteger
from tests.test_circuits import (
    ANNONCES,
    CIRCUIT,
    DROITS,
    LIGNES,
    LIRE,
    MODIFIER,
    REGLER,
    ROUVRIR,
    SUPPRIMER,
    TABLE,
    Depense,
    FicheDeDepense,
    creer_les_tables,
)
from tests.test_modules import REGLAGES

A_PORTEE = tuple(
    replace(droit, portee=True) if droit.nom in {LIRE, MODIFIER} else droit for droit in DROITS
)
MODULE = Module("Dépenses", A_PORTEE, APIRouter(), circuit=CIRCUIT)
VALIDATION = "/api/validation"
DEMANDES, CIRCUITS = f"{VALIDATION}/demandes", f"{VALIDATION}/circuits"
ELEMENTS = f"{VALIDATION}/elements/{TABLE}"
CHEF = ROLES[ADMINISTRATEUR]


def etape(nom: str, *comptes: Compte, roles: tuple[str, ...] = (), **champs: Any) -> dict[str, Any]:  # noqa: ANN401
    """Écrit une étape comme la page l'enverrait.

    Args:
        nom: Son nom.
        *comptes: Personnes qui décident.
        roles: Clés des rôles qui décident.
        **champs: Ce qui diffère d'une étape ordinaire.

    Returns:
        L'étape.
    """
    ordinaire: dict[str, Any] = {
        "nom": nom,
        "roles": [*roles],
        "comptes": [str(compte.id) for compte in comptes],
        "meme_equipe": False,
        "sa_saisie": "jamais",
        "plafond": None,
        "document": None,
    }
    return ordinaire | champs


def tranche(*etapes: dict[str, Any], jusqu_a: str | None = None) -> dict[str, Any]:
    """Écrit une tranche comme la page l'enverrait.

    Args:
        *etapes: Ses étapes.
        jusqu_a: Montant jusqu'où elle vaut.

    Returns:
        La tranche.
    """
    return {"jusqu_a": jusqu_a, "valeur": None, "etapes": [*etapes]}


@dataclass
class Clinique:
    """Une clinique, où chacun s'est connecté dans le même navigateur.

    Attributes:
        scene: L'application.
        horloge: L'heure du test.
        comptes: Comptes, par prénom.
        visite: Le navigateur.
        cookies: Session de chacun, par prénom.
        caisse: Clé du rôle d'Awa.
    """

    scene: Scene
    horloge: Horloge
    comptes: dict[str, Compte]
    visite: TestClient
    cookies: dict[str, Cookies]
    caisse: str

    def __getitem__(self, prenom: str) -> TestClient:
        """Prend la place d'une personne devant le navigateur.

        Args:
            prenom: Son prénom.

        Returns:
            Le navigateur, avec sa session.
        """
        self.visite.cookies = self.cookies[prenom]
        return self.visite

    def accueillir(self, prenom: str, role: str) -> Compte:
        """Ajoute une personne à la clinique, et la connecte.

        Args:
            prenom: Son prénom, en minuscules.
            role: Son rôle.

        Returns:
            Son compte.
        """
        adresse = f"{prenom}@acme.ci"
        compte = self.scene.inscrire(adresse, nom=prenom.title(), role=role)
        self.visite.cookies = Cookies()
        assert connecter(self.visite, adresse).status_code == 200
        self.comptes[prenom] = compte
        self.cookies[prenom] = Cookies(self.visite.cookies)
        return compte

    def regler(self, *tranches: dict[str, Any], version: int = 0) -> dict[str, Any]:
        """Règle le circuit, au nom de Mariam.

        Args:
            *tranches: Le circuit. Par défaut, Awa jusqu'à 100 000 F, puis Awa et Mariam.
            version: Version que Mariam a sous les yeux.

        Returns:
            Le circuit réglé.
        """
        caisse = etape("Caisse", roles=(self.caisse,))
        voulues = tranches or (
            tranche(caisse, jusqu_a="100000"),
            tranche(caisse, etape("Direction", self.comptes["mariam"])),
        )
        reponse = self["mariam"].put(
            f"{CIRCUITS}/{TABLE}", json={"version": version, "tranches": [*voulues]}
        )
        assert reponse.status_code == 200, reponse.text
        return reponse.json()

    def saisir(
        self, prenom: str = "koffi", montant: int = 5_000, client: UUID | None = None
    ) -> UUID:
        """Ajoute une dépense.

        Args:
            prenom: Qui l'ajoute.
            montant: Son montant.
            client: Son client, « acme » par défaut.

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
            ligne = Depense(objet="Groupe électrogène", montant=Decimal(montant))
            session.add(ligne)
            await session.flush()
            return ligne.id

        return self.par(prenom, ajouter, client=client)

    def par[T](
        self,
        prenom: str,
        travail: Callable[[AsyncSession], Awaitable[T]],
        *,
        client: UUID | None = None,
    ) -> T:
        """Fait un travail dans la base au nom d'une personne.

        Args:
            prenom: La personne.
            travail: Fonction asynchrone qui reçoit la session.
            client: Son client, « acme » par défaut.

        Returns:
            Ce que le travail rend.
        """

        async def faire(base: Base) -> T:
            """Ouvre la session.

            Args:
                base: La base ouverte.

            Returns:
                Ce que le travail rend.
            """
            async with base.session(client or self.scene.acme) as session:
                if client is None:
                    await agir_pour(session, self.comptes[prenom].id)
                    await dire_les_limites(session, {})
                return await travail(session)

        return self.scene.faire(faire)

    def envoyer(self, prenom: str, depense: UUID, version: int = 1) -> Any:  # noqa: ANN401
        """Envoie une dépense pour validation.

        Args:
            prenom: Qui l'envoie.
            depense: La dépense.
            version: Version qu'il a sous les yeux.

        Returns:
            La réponse.
        """
        return self[prenom].post(f"{ELEMENTS}/{depense}", params={"version": version})

    def decider(
        self, prenom: str, demande: str, geste: str = "valide", numero: int = 1, motif: str = ""
    ) -> Any:  # noqa: ANN401
        """Décide sur une demande.

        Args:
            prenom: Qui décide.
            demande: La demande.
            geste: Sa décision.
            numero: Étape qu'elle a sous les yeux.
            motif: Pourquoi.

        Returns:
            La réponse.
        """
        return self[prenom].post(
            f"{DEMANDES}/{demande}/decision",
            json={"geste": geste, "etape": numero, "motif": motif or None},
        )

    def attend(self, prenom: str) -> list[str]:
        """Lit ce qui attend une personne.

        Args:
            prenom: La personne.

        Returns:
            Les demandes.
        """
        rendu = self[prenom].get(DEMANDES)
        assert rendu.status_code == 200, rendu.text
        assert rendu.json()["total"] == len(rendu.json()["elements"])
        return [demande["id"] for demande in rendu.json()["elements"]]


def poser() -> None:
    """Fait ce que ferait la migration du module, portées comprises."""
    creer_les_tables()
    limiter(TABLE, lire=LIRE, modifier=MODIFIER, supprimer=SUPPRIMER)


@contextmanager
def ouvrir_la_clinique(
    adresses: Adresses,
    scene: Scene,
    horloge: Horloge,
    *,
    tables: Callable[[], None] = poser,
    module: Module = MODULE,
) -> Generator[Clinique]:
    """Prépare une clinique où chacun est connecté. Le circuit n'est pas encore réglé.

    Koffi saisit, Awa tient la caisse, Mariam dirige, et Yao ne voit que ses propres dépenses.

    Args:
        adresses: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.
        tables: Ce que fait la migration du module.
        module: Le module.

    Yields:
        La clinique.
    """
    jouer(adresses, tables)
    caisse = scene.faire(lambda base: creer_role(base, scene.acme, "Caisse", LIRE))
    chacun = scene.faire(
        lambda base: creer_role(
            base, scene.acme, "Chacun les siennes", LIRE, MODIFIER, limites={LIRE: SIENNES}
        )
    )
    roles = {"koffi": MEMBRE, "awa": caisse, "mariam": ADMINISTRATEUR, "yao": chacun}
    comptes = {
        nom: scene.inscrire(f"{nom}@acme.ci", nom=nom.title(), role=role)
        for nom, role in roles.items()
    }
    with scene.ouvrir(modules=(module,)) as visite:
        cookies: dict[str, Cookies] = {}
        for nom in roles:
            visite.cookies = Cookies()
            assert connecter(visite, f"{nom}@acme.ci").status_code == 200
            if nom == "mariam":
                # Régler et rouvrir sont des droits sensibles.
                proteger(visite, horloge)
            cookies[nom] = Cookies(visite.cookies)
        yield Clinique(scene, horloge, comptes, visite, cookies, caisse)


@pytest.fixture(name="c")
def clinique(base_a_jour: Adresses, scene: Scene, horloge: Horloge) -> Generator[Clinique]:
    """Prépare la clinique des autres tests.

    Args:
        base_a_jour: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.

    Yields:
        La clinique.
    """
    with ouvrir_la_clinique(base_a_jour, scene, horloge) as prete:
        yield prete


def test_une_depense_se_regle_s_envoie_et_se_valide(c: Clinique) -> None:
    lus = c["mariam"].get(CIRCUITS).json()
    assert {"Caisse", "Membre"} <= {role["nom"] for role in lus["roles"]}
    assert lus["circuits"] == [
        {
            "module": TABLE,
            "titre": "Dépenses",
            "champ": "Montant",
            "choix": None,
            "somme": None,
            "documents": [],
            "version": 0,
            "tranches": [],
            "noms": [],
            "propose": None,
        }
    ]
    regle = c.regler()
    assert regle["version"] == 1
    assert [t["jusqu_a"] for t in regle["tranches"]] == ["100000", None]
    assert {n["nom"] for n in regle["noms"]} == {"Caisse", "Mariam"}
    depense = c.saisir(montant=800_000)
    adresse = f"{ELEMENTS}/{depense}"
    avant = c["koffi"].get(adresse).json()
    assert avant == {
        "etat": "en_preparation",
        "version": 1,
        "champ": "Montant",
        "valeur": "800000.00",
        "choix": False,
        "somme": None,
        "somme_a_remplir": False,
        "manquants": [],
        "peut_envoyer": True,
        "demandes": [],
    }
    envoyee = c.envoyer("koffi", depense)
    assert envoyee.status_code == 201, envoyee.text
    demande = envoyee.json()
    assert demande["champ"] == "Montant"
    assert (demande["valeur"], demande["choix"], demande["nom"]) == (
        "800000.00",
        False,
        "Groupe électrogène",
    )
    assert demande["etapes"] == ["Caisse", "Direction"]
    # Koffi voit qui doit décider, et peut encore reprendre sa demande.
    assert (demande["attend"], demande["nombre"]) == (["Awa"], 1)
    assert demande["gestes"] == ["reprend"]
    assert "Caisse" in demande["refus"]
    assert (c.attend("awa"), c.attend("mariam")) == ([demande["id"]], [])
    ligne = c["awa"].get(DEMANDES).json()["elements"][0]
    assert (ligne["titre"], ligne["adresse"], ligne["etape"], ligne["envoyee_par"]) == (
        "Dépenses",
        "/depenses/",
        "Caisse",
        "Koffi",
    )
    vue = c["awa"].get(f"{DEMANDES}/{demande['id']}").json()
    assert vue["gestes"] == ["valide", "renvoie", "refuse"]
    assert vue["refus"] is None
    assert c.decider("awa", demande["id"]).json()["etape"] == 2
    assert (c.attend("awa"), c.attend("mariam")) == ([], [demande["id"]])
    finie = c.decider("mariam", demande["id"], numero=2, motif="Vu").json()
    assert (finie["etat"], finie["gestes"], finie["attend"]) == ("validee", ["rouvre"], [])
    assert [(d["etape"], d["geste"], d["motif"], d["par"]) for d in finie["decisions"]] == [
        (1, "valide", None, "Awa"),
        (2, "valide", "Vu", "Mariam"),
    ]
    apres = c["koffi"].get(adresse).json()
    assert (apres["etat"], apres["peut_envoyer"]) == ("validee", False)


def test_un_refus_un_renvoi_une_reprise_et_une_reouverture(c: Clinique) -> None:
    c.regler()
    depense = c.saisir()
    demande = c.envoyer("koffi", depense).json()["id"]
    sans_motif = c.decider("awa", demande, "refuse")
    assert sans_motif.status_code == 422
    assert sans_motif.json()["erreurs"][0]["champ"] == "body.motif"
    assert c.decider("awa", demande, "renvoie", motif="Un devis de moins").json()["etat"] == (
        "renvoyee"
    )
    seconde = c.envoyer("koffi", depense).json()["id"]
    assert c["koffi"].post(f"{DEMANDES}/{seconde}/reprise").json()["etat"] == "reprise"
    assert c.attend("awa") == []
    troisieme = c.envoyer("koffi", depense).json()["id"]
    c.decider("awa", troisieme, "refuse", motif="Hors budget")
    pourquoi = {"etat": "refusee", "etape": 1, "motif": "Refusée par erreur"}
    interdite = c["koffi"].post(f"{DEMANDES}/{troisieme}/reouverture", json=pourquoi)
    assert interdite.status_code == 403
    assert ROUVRIR in interdite.json()["detail"]
    rouverte = c["mariam"].post(f"{DEMANDES}/{troisieme}/reouverture", json=pourquoi)
    assert rouverte.json()["etat"] == "rouverte"
    histoire = c["koffi"].get(f"{ELEMENTS}/{depense}").json()
    assert histoire["etat"] == "en_preparation"
    assert [d["etat"] for d in histoire["demandes"]] == ["rouverte", "reprise", "renvoyee"]


def test_un_element_change_entre_temps_ne_part_pas(c: Clinique) -> None:
    c.regler()
    depense = c.saisir()

    async def changer(session: AsyncSession) -> None:
        """Change le montant.

        Args:
            session: Session de Mariam.
        """
        await session.execute(sa.update(Depense).values(montant=Decimal(9), version=2))

    c.par("mariam", changer)
    vue = c["koffi"].get(f"{ELEMENTS}/{depense}").json()
    assert (vue["version"], vue["valeur"]) == (2, "9.00")
    refus = c.envoyer("koffi", depense, version=1)
    assert (refus.status_code, refus.json()["type"]) == (409, "kora:modifie-entre-temps")
    assert c.envoyer("koffi", depense, version=2).status_code == 201
    encore = c.envoyer("koffi", depense, version=2)
    assert (encore.status_code, encore.json()["type"]) == (409, "about:blank")


def test_un_montant_vide_se_voit_avant_l_envoi(c: Clinique) -> None:
    c.regler()
    depense = c.saisir()

    async def vider(session: AsyncSession) -> None:
        """Retire le montant.

        Args:
            session: Session de Koffi.
        """
        await session.execute(sa.update(Depense).values(montant=None))

    c.par("koffi", vider)
    assert c["koffi"].get(f"{ELEMENTS}/{depense}").json()["valeur"] is None
    refus = c.envoyer("koffi", depense)
    assert refus.json()["erreurs"][0]["champ"] == "body.montant"


def test_sans_circuit_regle_l_envoi_dit_quoi_faire(c: Clinique) -> None:
    refus = c.envoyer("koffi", c.saisir())
    assert (refus.status_code, refus.json()["type"]) == (409, "kora:sans-circuit")


def test_une_demande_ne_se_montre_qu_a_qui_voit_l_element(c: Clinique) -> None:
    # Yao est nommé dans l'étape, mais ne voit que ses propres dépenses.
    c.regler(tranche(etape("Accord", c.comptes["awa"], c.comptes["yao"])))
    depense = c.saisir()
    envoyee = c.envoyer("koffi", depense).json()
    assert envoyee["attend"] == ["Awa"]
    demande, adresse = envoyee["id"], f"{ELEMENTS}/{depense}"
    assert c.attend("yao") == []
    raison = {"etat": "a_valider", "etape": 1, "motif": "Pour voir"}
    essais = [
        c["yao"].get(adresse),
        c.envoyer("yao", depense),
        c["yao"].get(f"{DEMANDES}/{demande}"),
        c.decider("yao", demande),
        c["yao"].post(f"{DEMANDES}/{demande}/reprise"),
        c["yao"].post(f"{DEMANDES}/{demande}/reouverture", json=raison),
        c["yao"].get(f"{DEMANDES}/{uuid7()}"),
    ]
    assert [reponse.status_code for reponse in essais] == [404] * len(essais)
    assert c["awa"].get(f"{DEMANDES}/{demande}").json()["decisions"] == []


def test_etre_nomme_ne_donne_pas_le_droit_de_voir(c: Clinique) -> None:
    aucun = c.scene.faire(lambda base: creer_role(base, c.scene.acme, "Aucun"))
    c.accueillir("ines", aucun)
    c.regler(tranche(etape("Accord", c.comptes["awa"], c.comptes["ines"])))
    depense = c.saisir()
    envoyee = c.envoyer("koffi", depense).json()
    assert (envoyee["attend"], c.attend("ines")) == (["Awa"], [])
    essais = [
        c["ines"].get(f"{ELEMENTS}/{depense}"),
        c["ines"].get(f"{DEMANDES}/{envoyee['id']}"),
        c.decider("ines", envoyee["id"]),
    ]
    assert [reponse.status_code for reponse in essais] == [404] * 3


def test_voir_tout_ne_laisse_pas_envoyer_ce_que_l_on_ne_peut_pas_modifier(c: Clinique) -> None:
    c.regler()
    role = c.scene.faire(
        lambda base: creer_role(
            base, c.scene.acme, "Corrige les siennes", LIRE, MODIFIER, limites={MODIFIER: SIENNES}
        )
    )
    c.accueillir("ines", role)
    depense = c.saisir()
    vue = c["ines"].get(f"{ELEMENTS}/{depense}").json()
    assert (vue["etat"], vue["peut_envoyer"]) == ("en_preparation", False)
    assert c.envoyer("ines", depense).status_code == 403
    assert c.envoyer("ines", c.saisir("ines")).status_code == 201


def test_un_module_sans_portee_suit_aussi_un_circuit(
    base_a_jour: Adresses, scene: Scene, horloge: Horloge
) -> None:
    # Aucune table n'appelle « limiter », comme dans une application d'avant les portées.
    sans_portee = module(CIRCUIT)
    with ouvrir_la_clinique(
        base_a_jour, scene, horloge, tables=creer_les_tables, module=sans_portee
    ) as c:
        c.regler()
        depense = c.saisir("awa")
        vue = c["koffi"].get(f"{ELEMENTS}/{depense}")
        assert vue.status_code == 200, vue.text
        assert vue.json()["peut_envoyer"]
        assert c.envoyer("koffi", depense).status_code == 201


def test_au_dela_de_cinq_decideurs_le_nombre_dit_le_reste(c: Clinique) -> None:
    for prenom in ("abla", "binta", "coumba", "dede", "efua"):
        c.scene.inscrire(f"{prenom}@acme.ci", nom=prenom.title(), role=c.caisse)
    caisse = tranche(etape("Caisse", roles=(c.caisse,)))
    c.regler(caisse)
    envoyee = c.envoyer("koffi", c.saisir()).json()
    assert (envoyee["nombre"], len(envoyee["attend"])) == (6, 5)
    corps = {"tranches": [caisse], "valeur": "5", "compte": str(c.comptes["koffi"].id)}
    essai = c["mariam"].post(f"{CIRCUITS}/{TABLE}/essai", json=corps).json()
    assert (essai[0]["nombre"], len(essai[0]["personnes"])) == (6, 5)


def test_un_autre_client_n_atteint_rien(c: Clinique) -> None:
    c.regler()
    depense = c.saisir()
    demande = c.envoyer("koffi", depense).json()["id"]
    globex = c.scene.globex
    c.scene.inscrire("espion@globex.ci", role=ADMINISTRATEUR, client=globex)
    with c.scene.ouvrir("globex", modules=(MODULE,)) as visite:
        connecter(visite, "espion@globex.ci")
        proteger(visite, c.horloge)
        assert visite.get(CIRCUITS).json()["circuits"][0]["version"] == 0
        assert visite.get(f"{CIRCUITS}/{TABLE}/versions").json() == []
        assert visite.get(DEMANDES).json()["total"] == 0
        assert visite.get(f"{ELEMENTS}/{depense}").status_code == 404
        assert visite.get(f"{DEMANDES}/{demande}").status_code == 404
        corps = {"geste": "valide", "etape": 1, "motif": None}
        assert visite.post(f"{DEMANDES}/{demande}/decision", json=corps).status_code == 404
        # Nommer la directrice d'un autre client ne la montre pas.
        voulu = {"version": 0, "tranches": [tranche(etape("Vol", c.comptes["mariam"]))]}
        refus = visite.put(f"{CIRCUITS}/{TABLE}", json=voulu)
        assert refus.status_code == 422
        assert "Mariam" not in refus.text


def test_chaque_geste_demande_son_droit(c: Clinique) -> None:
    c.regler()
    un = {"version": 1, "tranches": [tranche(etape("Moi", c.comptes["koffi"]))]}
    voulu = {"tranches": un["tranches"], "valeur": "1", "compte": None}
    for prenom in ("koffi", "awa"):
        visite = c[prenom]
        assert visite.get(CIRCUITS).json() == {"circuits": [], "roles": []}
        essais = [
            visite.put(f"{CIRCUITS}/{TABLE}", json=un),
            visite.post(f"{CIRCUITS}/{TABLE}/essai", json=voulu),
            visite.get(f"{CIRCUITS}/{TABLE}/versions"),
        ]
        assert [reponse.status_code for reponse in essais] == [403] * 3
    assert REGLER in essais[1].json()["detail"]
    # Awa voit la dépense de Koffi, sans pouvoir la modifier : elle ne l'envoie pas non plus.
    depense = c.saisir()
    assert not c["awa"].get(f"{ELEMENTS}/{depense}").json()["peut_envoyer"]
    assert c.envoyer("awa", depense).status_code == 403
    # La sienne, si : elle attendrait sinon pour toujours.
    assert c.envoyer("awa", c.saisir("awa")).status_code == 201
    inconnu = c["mariam"].get(f"{CIRCUITS}/comptes/versions")
    assert inconnu.status_code == 404


def test_regler_redemande_le_mot_de_passe(c: Clinique) -> None:
    c.horloge.avancer(timedelta(minutes=20))
    refus = c["mariam"].put(f"{CIRCUITS}/{TABLE}", json={"version": 0, "tranches": []})
    assert (refus.status_code, refus.json()["type"]) == (403, "kora:preuve-necessaire")


def proposer(c: Clinique) -> None:
    """Fait proposer un circuit par l'application, comme une nouvelle version.

    Args:
        c: La clinique.
    """
    c.scene.api.state.circuits_de_depart = {
        TABLE: (Tranche((Etape("Contrôle", roles=("Caisse",)), Etape("Accord", roles=(CHEF,)))),)
    }


def test_l_application_propose_un_circuit_sans_rien_changer(c: Clinique) -> None:
    regle = c.regler()
    assert regle["propose"] is None
    proposer(c)

    [lu] = c["mariam"].get(CIRCUITS).json()["circuits"]

    propose = lu.pop("propose")
    assert lu == {nom: valeur for nom, valeur in regle.items() if nom != "propose"}
    assert (propose["nouveau"], propose["absents"]) == (True, [])
    assert {decideur["nom"] for decideur in propose["noms"]} == {"Caisse", CHEF}
    # Qui ne règle pas ce circuit n'en apprend rien.
    for prenom in ("koffi", "awa"):
        assert "Contrôle" not in c[prenom].get(CIRCUITS).text

    # Le reprendre est un réglage ordinaire. Un collègue passé entre-temps n'est pas écrasé.
    depense = c.saisir()
    demande = c.envoyer("koffi", depense).json()
    c.regler(tranche(etape("Direction", c.comptes["mariam"])), version=1)
    voulu = {"version": 1, "tranches": propose["tranches"]}
    refus = c["mariam"].put(f"{CIRCUITS}/{TABLE}", json=voulu)
    assert (refus.status_code, refus.json()["type"]) == (409, "kora:modifie-entre-temps")
    pris = c["mariam"].put(f"{CIRCUITS}/{TABLE}", json={**voulu, "version": 2})
    assert (pris.status_code, pris.json()["version"], pris.json()["propose"]) == (200, 3, None)
    # Une demande déjà partie finit avec les étapes qu'elle avait.
    assert c["awa"].get(f"{DEMANDES}/{demande['id']}").json()["etapes"] == demande["etapes"]


def test_ce_qui_est_propose_reste_chez_chaque_client(c: Clinique) -> None:
    c.regler()
    c.scene.inscrire("chef@globex.ci", role=ADMINISTRATEUR, client=c.scene.globex)
    with c.scene.ouvrir("globex", modules=(MODULE,)) as visite:
        proposer(c)
        connecter(visite, "chef@globex.ci")
        proteger(visite, c.horloge)
        [circuit] = visite.get(CIRCUITS).json()["circuits"]
        # « Caisse » est un rôle de l'autre client : ici, il manque, et rien ne s'applique.
        assert circuit["propose"] == {
            "tranches": [],
            "noms": [],
            "nouveau": False,
            "absents": ["Caisse"],
        }
        assert c.caisse not in visite.get(CIRCUITS).text


def test_un_reglage_impossible_nomme_sa_place(c: Clinique) -> None:
    faux = tranche(etape("Caisse", roles=("inconnu",), plafond="5"))
    refus = c["mariam"].put(f"{CIRCUITS}/{TABLE}", json={"version": 0, "tranches": [faux]})
    assert refus.json()["erreurs"][0]["champ"] == "body.tranches.0.etapes.0.plafond"
    c.regler()
    depasse = c["mariam"].put(
        f"{CIRCUITS}/{TABLE}",
        json={"version": 0, "tranches": [tranche(etape("Caisse", roles=(c.caisse,)))]},
    )
    assert (depasse.status_code, depasse.json()["type"]) == (409, "kora:modifie-entre-temps")
    c.regler(tranche(etape("  Direction ", c.comptes["mariam"], c.comptes["mariam"])), version=1)
    versions = c["mariam"].get(f"{CIRCUITS}/{TABLE}/versions").json()
    assert [version["numero"] for version in versions] == [2, 1]
    assert versions[0]["suivi"]["ajoute_par"] == "Mariam"
    ecrite = versions[0]["tranches"][0]["etapes"][0]
    assert (ecrite["nom"], len(ecrite["comptes"])) == ("Direction", 1)


def test_l_essai_dit_qui_deciderait_sans_rien_enregistrer(c: Clinique) -> None:
    caisse = etape("Caisse", roles=(c.caisse,))
    direction = etape("Direction", c.comptes["mariam"])
    tranches = [tranche(caisse, jusqu_a="100000"), tranche(caisse, direction)]

    def essayer(valeur: str, prenom: str | None = "koffi") -> Any:  # noqa: ANN401
        """Essaie le circuit.

        Args:
            valeur: Montant de la dépense imaginée.
            prenom: Qui la saisirait. None pour Mariam elle-même.

        Returns:
            La réponse.
        """
        compte = str(c.comptes[prenom].id) if prenom else None
        corps = {"tranches": tranches, "valeur": valeur, "compte": compte}
        return c["mariam"].post(f"{CIRCUITS}/{TABLE}/essai", json=corps)

    assert essayer("150000").json() == [
        {"nom": "Caisse", "personnes": ["Awa"], "nombre": 1},
        {"nom": "Direction", "personnes": ["Mariam"], "nombre": 1},
    ]
    # Awa ne valide pas sa propre saisie : personne d'autre n'est à la caisse.
    assert essayer("5000", "awa").json() == [{"nom": "Caisse", "personnes": [], "nombre": 0}]
    assert essayer("150000", None).json()[1]["nombre"] == 0
    for faux in ("beaucoup", "NaN", "1.234", "1e30", "1e1000000"):
        assert essayer(faux).json()["erreurs"][0]["champ"] == "body.valeur"
    assert c["mariam"].get(CIRCUITS).json()["circuits"][0]["version"] == 0
    assert c["koffi"].get(f"{ELEMENTS}/{c.saisir()}").json()["demandes"] == []


def test_les_decideurs_se_cherchent(c: Clinique) -> None:
    trouves = c["mariam"].get(f"{VALIDATION}/decideurs", params={"recherche": "KOFFI"}).json()
    assert trouves["total"] == trouves["pages"] == 1
    assert [(personne["nom"], personne["email"]) for personne in trouves["elements"]] == [
        ("Koffi", "koffi@acme.ci")
    ]
    deux = c["mariam"].get(f"{VALIDATION}/decideurs", params={"nombre": 2, "page": 2}).json()
    assert (deux["total"], deux["pages"], len(deux["elements"])) == (4, 2, 2)


@pytest.mark.parametrize(
    ("regle", "attendus"),
    [
        ({"sa_saisie": "jamais"}, []),
        ({"sa_saisie": "plafond", "plafond": "6000"}, ["petite"]),
        ({"sa_saisie": "seule"}, ["petite", "grande"]),
    ],
)
def test_la_liste_suit_la_regle_sur_sa_propre_saisie(
    c: Clinique, regle: dict[str, Any], attendus: list[str]
) -> None:
    c.regler(tranche(etape("Caisse", roles=(c.caisse,), **regle)))
    demandes = {
        nom: c.envoyer("awa", c.saisir("awa", montant)).json()["id"]
        for nom, montant in (("petite", 5_000), ("grande", 7_000))
    }
    assert c.attend("awa") == [demandes[nom] for nom in attendus]
    for nom, demande in demandes.items():
        code = c.decider("awa", demande).status_code
        assert code == (200 if nom in attendus else 403)


def test_la_liste_suit_les_equipes(c: Clinique) -> None:
    c.regler(tranche(etape("Chef", roles=(c.caisse,), meme_equipe=True)))
    demande = c.envoyer("koffi", c.saisir()).json()
    assert (demande["nombre"], c.attend("awa")) == (0, [])

    async def reunir(session: AsyncSession) -> None:
        """Met Koffi et Awa dans la même équipe.

        Args:
            session: Session de Mariam.
        """
        soins = Equipe(nom="Soins")
        session.add(soins)
        await session.flush()
        session.add_all(
            MembreDeLEquipe(equipe_id=soins.id, compte_id=c.comptes[nom].id)
            for nom in ("koffi", "awa")
        )

    c.par("mariam", reunir)
    assert c.attend("awa") == [demande["id"]]


def test_la_liste_se_lit_par_pages_la_plus_ancienne_d_abord(
    c: Clinique, monkeypatch: pytest.MonkeyPatch
) -> None:
    c.regler()
    envoyees = [c.envoyer("koffi", c.saisir()).json()["id"] for _ in range(3)]
    page = c["awa"].get(DEMANDES, params={"nombre": 2, "page": 2}).json()
    assert (page["total"], page["pages"]) == (3, 2)
    assert [demande["id"] for demande in page["elements"]] == envoyees[2:]
    monkeypatch.setattr(attente, "MAXIMUM", 2)
    assert c.attend("awa") == envoyees[:2]


def test_ce_que_l_on_ne_peut_pas_decider_ne_cache_pas_le_reste(
    c: Clinique, monkeypatch: pytest.MonkeyPatch
) -> None:
    c.regler()
    # Awa ne valide pas les siennes, et elles sont les plus anciennes.
    for _ in range(5):
        c.envoyer("awa", c.saisir("awa"))
    envoyees = [c.envoyer("koffi", c.saisir()).json()["id"] for _ in range(3)]
    monkeypatch.setattr(attente, "MAXIMUM", 2)
    assert c.attend("awa") == envoyees[:2]


def test_les_autres_modules_apprennent_ce_qui_est_decide(c: Clinique) -> None:
    recus: list[tuple[Geste, str]] = []

    async def payer(session: AsyncSession, evenement: Evenement[FicheDeDepense]) -> None:
        """Note le paiement d'une dépense validée, comme le ferait un module « Caisse ».

        Args:
            session: Session de la base.
            evenement: Ce qui est arrivé.

        Raises:
            SaisieRefuseeError: La caisse est vide, au deuxième paiement.
        """
        recus.append((evenement.geste, evenement.element.objet))
        if len(recus) > 1 and evenement.geste is Geste.VALIDE:
            raise SaisieRefuseeError({"solde": "La caisse est vide."})
        if evenement.geste is Geste.VALIDE:
            async with sans_limite(session):
                await session.execute(
                    sa.update(Depense)
                    .where(Depense.id == evenement.element.id)
                    .values(payee=True, version=Depense.version + 1)
                )

    ecoute = Module(
        "Paiements",
        (),
        APIRouter(),
        abonnements=(ANNONCES.abonner(payer, Geste.VALIDE, Geste.REFUSE, Geste.ROUVERT),),
    )
    c.regler()
    premiere, seconde = (c.saisir() for _ in range(2))
    with c.scene.ouvrir(modules=(MODULE,), abonnes=(ecoute,)) as visite:
        connecter(visite, "koffi@acme.ci")
        envois = [
            visite.post(f"{ELEMENTS}/{depense}", params={"version": 1}).json()
            for depense in (premiere, seconde)
        ]
        connecter(visite, "awa@acme.ci")
        corps = {"geste": "valide", "etape": 1, "motif": None}
        adresses = [f"{DEMANDES}/{envoi['id']}/decision" for envoi in envois]
        assert visite.post(adresses[0], json=corps).json()["etat"] == "validee"
        # La suite échoue : rien n'est validé, et la décision n'est pas gardée.
        refusee = visite.post(adresses[1], json=corps)
        assert refusee.status_code == 409
        assert "Paiements" in refusee.json()["detail"]
        reste = visite.get(f"{DEMANDES}/{envois[1]['id']}").json()
        assert (reste["etat"], reste["decisions"]) == ("a_valider", [])
    assert recus == [(Geste.VALIDE, "Groupe électrogène")] * 2

    async def payees(session: AsyncSession) -> set[UUID]:
        """Lit les dépenses payées.

        Args:
            session: Session de Koffi.

        Returns:
            Leurs identifiants.
        """
        return {*await session.scalars(sa.select(Depense.id).where(Depense.payee))}

    assert c.par("koffi", payees) == {premiere}


def test_chaque_fin_s_annonce_et_les_etapes_non(c: Clinique) -> None:
    recus: list[Geste] = []

    async def noter(session: AsyncSession, evenement: Evenement[FicheDeDepense]) -> None:
        """Garde le geste annoncé.

        Args:
            session: Session de la base.
            evenement: Ce qui est arrivé.
        """
        recus.append(evenement.geste)

    gestes = (Geste.VALIDE, Geste.REFUSE, Geste.RENVOYE, Geste.ROUVERT)
    ecoute = Module("Témoin", (), APIRouter(), abonnements=(ANNONCES.abonner(noter, *gestes),))
    c.regler()
    refusee, renvoyee, grande = c.saisir(), c.saisir(), c.saisir(montant=800_000)
    with c.scene.ouvrir(modules=(MODULE,), abonnes=(ecoute,)) as visite:
        c.visite = visite
        un, deux, trois = (
            c.envoyer("koffi", depense).json()["id"] for depense in (refusee, renvoyee, grande)
        )
        assert recus == []
        c.decider("awa", un, "refuse", motif="Hors budget")
        assert recus == [Geste.REFUSE]
        c.decider("awa", deux, "renvoie", motif="Le devis manque")
        assert recus == [Geste.REFUSE, Geste.RENVOYE]
        # Mariam doit encore accepter : payer maintenant serait trop tôt.
        assert c.decider("awa", trois).json()["etape"] == 2
        assert recus == [Geste.REFUSE, Geste.RENVOYE]
        c.decider("mariam", trois, numero=2)
        assert recus[2:] == [Geste.VALIDE]
        raison = {"etat": "validee", "etape": 2, "motif": "Montant faux"}
        c["mariam"].post(f"{DEMANDES}/{trois}/reouverture", json=raison)
        assert recus[3:] == [Geste.ROUVERT]


def test_les_versions_se_lisent_sans_une_requete_pour_chacune(c: Clinique) -> None:
    requetes: list[str] = []

    def noter(*details: object) -> None:
        """Garde une requête de la page.

        La copie de secours se relit en tâche de fond, à tout moment : ses requêtes ne comptent pas.

        Args:
            *details: Ce que donne SQLAlchemy ; le texte de la requête est le troisième.
        """
        tache = asyncio.current_task()
        if tache is None or tache.get_name() != TACHE:
            requetes.append(str(details[2]))

    def lire_les_versions() -> tuple[list[list[str]], int]:
        """Lit les versions, au nom de Mariam.

        Returns:
            Les noms que chacune cite, et combien de requêtes il a fallu.
        """
        requetes.clear()
        event.listen(sa.Engine, "before_cursor_execute", noter)
        try:
            versions = c["mariam"].get(f"{CIRCUITS}/{TABLE}/versions").json()
        finally:
            event.remove(sa.Engine, "before_cursor_execute", noter)
        return [[qui["nom"] for qui in version["noms"]] for version in versions], len(requetes)

    def regler(prenom: str, version: int) -> None:
        """Règle le circuit, avec une personne et la caisse.

        Args:
            prenom: La personne.
            version: Version en place.
        """
        accord = etape("Accord", c.comptes[prenom], roles=(c.caisse,))
        c.regler(tranche(accord), version=version)

    regler("awa", 0)
    seule, avant = lire_les_versions()
    regler("koffi", 1)
    regler("yao", 2)
    trois, apres = lire_les_versions()
    # Chaque version ne nomme que ceux qu'elle cite.
    assert (seule, trois) == (
        [["Caisse", "Awa"]],
        [["Caisse", "Yao"], ["Caisse", "Koffi"], ["Caisse", "Awa"]],
    )
    assert apres == avant > 0


def test_un_visiteur_ne_lit_rien(c: Clinique) -> None:
    with c.scene.ouvrir(modules=(MODULE,)) as visite:
        for adresse in (CIRCUITS, DEMANDES, f"{CIRCUITS}/absent/versions"):
            assert visite.get(adresse).status_code == 401


def test_une_demande_d_un_module_retire_n_existe_plus(c: Clinique) -> None:
    c.regler()
    demande = c.envoyer("koffi", c.saisir()).json()["id"]
    with c.scene.ouvrir() as visite:
        connecter(visite, "awa@acme.ci")
        assert visite.get(DEMANDES).json()["total"] == 0
        assert visite.get(f"{DEMANDES}/{demande}").status_code == 404


def module(circuit: Circuit, *droits: Droit) -> Module:
    """Fabrique un module qui suit un circuit.

    Args:
        circuit: Son circuit.
        *droits: Ses droits. Par défaut, ceux des dépenses.

    Returns:
        Le module.
    """
    return Module("Dépenses", droits or DROITS, APIRouter(), circuit=circuit)


@pytest.mark.parametrize(
    ("modules", "raison"),
    [
        ([module(replace(CIRCUIT, rouvrir="depenses.oublie"))], "depenses.oublie"),
        (
            [module(CIRCUIT, *(replace(droit, sensible=False) for droit in DROITS))],
            "sensible=True",
        ),
        ([module(replace(CIRCUIT, champ="somme"))], "« somme »"),
        (
            [
                module(
                    CIRCUIT,
                    *DROITS,
                    Droit("depenses.montant", "Voir le montant", champ=f"{TABLE}.montant"),
                )
            ],
            "est réservé",
        ),
        # Sans « choix », la page demanderait des montants, et aucun envoi n'aboutirait.
        ([module(replace(CIRCUIT, champ="objet"))], "somme d'argent"),
        ([module(replace(CIRCUIT, champ="taux"))], "somme d'argent"),
        ([module(replace(CIRCUIT, choix={"1": "Un"}))], "texte"),
        ([module(replace(CIRCUIT, nom="montant"))], "peut rester vide"),
        ([module(CIRCUIT), Module("Autres", (), APIRouter(), circuit=CIRCUIT)], "même table"),
    ],
)
def test_un_circuit_mal_declare_empeche_de_demarrer(modules: list[Module], raison: str) -> None:
    with pytest.raises(DroitMalDeclareError, match=raison):
        creer_api(REGLAGES, modules=modules)


FICHIERS = f"fichiers_de_{TABLE}"
RETIRER = f"drop trigger kora_circuit on {TABLE}"
POSER = f"create trigger kora_circuit before update or delete on {TABLE} for each row execute "
DETAILLER = (
    "create trigger kora_circuit before insert or update or delete on {} for each row "
    "execute function kora_circuit_du_detail"
)


@pytest.mark.parametrize(
    ("sans", "ordres"),
    [
        (TABLE, [RETIRER]),
        (TABLE, [f"alter table {TABLE} disable trigger kora_circuit"]),
        (TABLE, [f"alter table {TABLE} enable replica trigger kora_circuit"]),
        # La table a changé de nom depuis : le verrou cherche des demandes qui n'existent pas.
        (TABLE, [RETIRER, f"{POSER}function kora_circuit('depenses_d_avant', '{{}}')"]),
        (TABLE, [RETIRER, f"{POSER}function kora_circuit_du_detail('{TABLE}', 'id')"]),
        (FICHIERS, []),
        (FICHIERS, [f"{DETAILLER.format(FICHIERS)}('depenses_d_avant', 'element_id')"]),
        (
            LIGNES,
            [
                f"drop trigger kora_circuit on {LIGNES}",
                f"{DETAILLER.format(LIGNES)}('depenses_d_avant', 'depense_id')",
            ],
        ),
    ],
)
@pytest.mark.anyio
async def test_sans_verrou_dans_la_base_l_application_refuse_de_demarrer(
    base_a_jour: Adresses, sans: str, ordres: list[str]
) -> None:
    # Ce que « creer_api » demande à la base.
    voulus = creer_api(replace(REGLAGES, base=base_a_jour.application), modules=[MODULE])
    verrous = voulus.state.base.verrous
    assert verrous == {TABLE: ("objet", "montant")}

    async def demarrer() -> bool:
        """Ouvre la base comme l'application.

        Returns:
            Vrai si elle sert.
        """
        base = Base(base_a_jour.application)
        base.verrous = verrous
        try:
            await base.ouvrir()
            return base.prete
        finally:
            await base.fermer()

    def oublier() -> None:
        """Laisse l'une des tables sans verrou qui serve."""
        if sans == FICHIERS:
            creer_table_du_client(sans, sa.Column("element_id", sa.Uuid, nullable=False))
        for ordre in ordres:
            op.execute(ordre)

    jouer(base_a_jour, creer_les_tables)
    assert await demarrer()
    jouer(base_a_jour, oublier)
    with pytest.raises(IsolationIncompleteError, match=f"  - {sans}\n"):
        await demarrer()


@pytest.mark.parametrize(
    ("nom", "personnels", "cites"),
    [
        ("objet", ("montant",), ["montant"]),
        ("ref", ("objet", "montant"), ["montant", "objet"]),
        # Le nom des éléments peut l'être : le journal le lit alors dans leur fiche.
        ("objet", ("objet",), []),
    ],
)
@pytest.mark.anyio
async def test_un_champ_personnel_recopie_par_un_circuit_empeche_de_demarrer(
    base_a_jour: Adresses, nom: str, personnels: tuple[str, ...], cites: list[str]
) -> None:
    def refaire() -> None:
        """Pose un journal où ces champs sont personnels."""
        creer_les_tables()
        op.execute(f"drop trigger kora_journaliser on {TABLE}")
        op.execute(f"alter table {TABLE} add ref text")
        tenir_le_journal(TABLE, nom=nom, personnels=personnels)

    jouer(base_a_jour, refaire)
    base = Base(base_a_jour.application)
    base.verrous = {TABLE: ("objet", "montant")}
    try:
        if cites:
            with pytest.raises(IsolationIncompleteError) as refus:
                await base.ouvrir()
            assert [f"  - {TABLE}.{c}" for c in cites] == [
                ligne for ligne in str(refus.value).splitlines() if ligne.startswith("  - ")
            ]
        else:
            await base.ouvrir()
            assert base.prete
    finally:
        await base.fermer()


def test_un_circuit_par_choix_montre_le_nom_du_choix(c: Clinique) -> None:
    par_choix = replace(
        CIRCUIT, champ="objet", libelle="Genre", choix={"Groupe électrogène": "Matériel"}
    )
    depense = c.saisir()
    awa = etape("Caisse", roles=(c.caisse,))
    with c.scene.ouvrir(modules=(replace(MODULE, circuit=par_choix),)) as visite:
        visite.cookies = c.cookies["mariam"]
        assert visite.get(CIRCUITS).json()["circuits"][0]["choix"] == [
            {"valeur": "Groupe électrogène", "nom": "Matériel"}
        ]
        adresse = f"{CIRCUITS}/{TABLE}"
        voulu = tranche(awa) | {"valeur": "Voyage"}
        inconnu = visite.put(adresse, json={"version": 0, "tranches": [voulu]})
        assert inconnu.json()["erreurs"][0]["champ"] == "body.tranches.0.valeur"
        juste = {"version": 0, "tranches": [voulu | {"valeur": "Groupe électrogène"}]}
        assert visite.put(adresse, json=juste).status_code == 200
        corps = {"tranches": juste["tranches"], "valeur": "Voyage", "compte": None}
        essai = visite.post(f"{adresse}/essai", json=corps)
        assert essai.json()["erreurs"][0]["champ"] == "body.valeur"
        vue = visite.get(f"{ELEMENTS}/{depense}").json()
        assert (vue["champ"], vue["valeur"], vue["choix"]) == ("Genre", "Matériel", True)
        envoi = visite.post(f"{ELEMENTS}/{depense}", params={"version": 1}).json()
        assert (envoi["valeur"], envoi["choix"]) == ("Matériel", True)
    # Le module passe à un montant : la demande en cours garde son choix, et se décide encore.
    vue = c["awa"].get(f"{DEMANDES}/{envoi['id']}").json()
    assert (vue["valeur"], vue["choix"]) == ("Groupe électrogène", True)
    assert c.decider("awa", envoi["id"]).json()["etat"] == "validee"
