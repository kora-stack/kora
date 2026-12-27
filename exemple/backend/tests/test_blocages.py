"""Blocages : prévenir qu'une étape n'a personne pour décider, et montrer ce qui y attend déjà."""

from collections.abc import Generator
from dataclasses import replace
from decimal import Decimal
from random import Random
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from httpx2 import Cookies
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.connexion import Base
from app.base.portees import EQUIPE, SIENNES, TOUTES, Portee
from app.circuits import regles
from app.circuits.regles import (
    JAMAIS,
    PLAFOND,
    SEULE,
    Etape,
    Personne,
    SaSaisie,
    Tranche,
    Valeur,
    candidats,
    ecrire,
    refus,
    trouver_les_bloques,
)
from app.comptes.droits import GERER_LES_COMPTES
from app.comptes.modeles import Compte
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.module import Module
from tests.donnees import Adresses, Horloge, creer_role
from tests.scene import Scene, connecter, proteger
from tests.test_circuits_routes import (
    A_PORTEE,
    CIRCUIT,
    LIRE,
    MODULE,
    TABLE,
    VALIDATION,
    Clinique,
    etape,
    ouvrir_la_clinique,
    tranche,
)

BLOCAGES = f"{VALIDATION}/blocages"
CHEF = Etape("Chef", roles=("chef",))
NORD, SUD = uuid7(), uuid7()


def personne(*roles: str, equipe: UUID | None = None, voit: Portee | None = TOUTES) -> Personne:
    """Fabrique une personne.

    Args:
        *roles: Ses rôles.
        equipe: Son équipe.
        voit: Éléments qu'elle voit.

    Returns:
        La personne.
    """
    equipes = frozenset({equipe} if equipe else ())
    return Personne(uuid7(), frozenset(roles), equipes, voit)


AWA, KOFFI, YAO = personne("chef", equipe=NORD), personne(equipe=NORD), personne(equipe=SUD)


@pytest.mark.parametrize(
    ("voulue", "valeur", "personnes", "auteurs", "bloques"),
    [
        # Awa décide pour les autres, et reste seule devant sa propre saisie.
        (CHEF, Decimal(5), [AWA, KOFFI], [AWA, KOFFI], {AWA.compte}),
        (replace(CHEF, sa_saisie=SEULE), Decimal(5), [AWA, KOFFI], [AWA, KOFFI], None),
        (CHEF, Decimal(5), [AWA, personne("chef")], [AWA], None),
        (CHEF, Decimal(5), [KOFFI], [KOFFI], set[UUID]()),
        # Un chef qui ne voit rien du module ne décide pas.
        (CHEF, Decimal(5), [personne("chef", voit=None)], [KOFFI], set[UUID]()),
        # Le plafond suffit jusqu'à la limite de cette partie du circuit, pas au-delà.
        (
            replace(CHEF, sa_saisie=PLAFOND, plafond=Decimal(100)),
            Decimal(100),
            [AWA],
            [AWA],
            None,
        ),
        (
            replace(CHEF, sa_saisie=PLAFOND, plafond=Decimal(100)),
            Decimal("Infinity"),
            [AWA],
            [AWA],
            {AWA.compte},
        ),
        # Personne ne décide pour l'équipe du sud.
        (replace(CHEF, meme_equipe=True), "Achat", [AWA, YAO], [KOFFI, YAO], {YAO.compte}),
        (CHEF, "Achat", [replace(AWA, voit=EQUIPE)], [KOFFI, YAO], {YAO.compte}),
        # Tous ceux qui saisissent sont bloqués, mais Awa déciderait pour quelqu'un du nord.
        (replace(CHEF, meme_equipe=True), "Achat", [AWA], [YAO], {YAO.compte}),
        (CHEF, Decimal(5), [AWA], [], None),
    ],
)
def test_qui_resterait_bloque(
    voulue: Etape,
    valeur: Valeur,
    personnes: list[Personne],
    auteurs: list[Personne],
    bloques: set[UUID] | None,
) -> None:
    assert trouver_les_bloques(voulue, valeur, personnes, auteurs) == bloques


@pytest.mark.parametrize("sa_saisie", [JAMAIS, SEULE, PLAFOND])
@pytest.mark.parametrize("meme_equipe", [False, True])
def test_les_bloques_sont_ceux_que_la_decision_refuserait(
    sa_saisie: SaSaisie, meme_equipe: bool
) -> None:
    """Compare le calcul rapide à la décision elle-même, sur des équipes tirées au hasard.

    Args:
        sa_saisie: Ce que l'étape permet à l'auteur.
        meme_equipe: Vrai si un rôle ne décide que pour son équipe.
    """
    hasard = Random(15)  # noqa: S311
    for _ in range(300):
        gens = [
            personne(
                *hasard.choice([("chef",), (), ()]),
                equipe=hasard.choice([NORD, SUD, None]),
                voit=hasard.choice([TOUTES, EQUIPE, SIENNES, None]),
            )
            for _ in range(hasard.randint(1, 5))
        ]
        nommes = tuple(qui.compte for qui in gens if hasard.random() < 0.2)
        voulue = Etape(
            "Chef", ("chef",), nommes, meme_equipe, sa_saisie, Decimal(100), document=None
        )
        valeur = Decimal(hasard.choice([50, 500]))
        attendus: set[UUID] = set()
        for auteur in gens:
            peuvent = candidats(voulue, gens, ajoute_par=auteur, envoye_par=auteur)
            if all(refus(voulue, qui, peuvent, {auteur.compte}, valeur) for qui in peuvent):
                attendus.add(auteur.compte)
        # Vide : personne ne décide, qui que soit l'auteur.
        assert (trouver_les_bloques(voulue, valeur, gens, gens) or attendus) == attendus
        assert (trouver_les_bloques(voulue, valeur, gens, gens) is None) == (not attendus)


def test_mille_personnes_qui_decident_ne_figent_pas_l_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Comparer chacun à tous ferait un million de calculs, pendant que les autres attendent.

    Args:
        monkeypatch: De quoi compter les calculs.
    """
    gens = [personne("chef", equipe=NORD) for _ in range(1000)]
    faits = 0
    vrai = regles._designe  # pyright: ignore[reportPrivateUsage]

    def compter(
        voulue: Etape,
        qui: Personne,
        *,
        ajoute_par: Personne | None,
        envoye_par: Personne | None,
    ) -> bool:
        """Compte un calcul, puis le fait.

        Args:
            voulue: L'étape.
            qui: La personne.
            ajoute_par: Qui a ajouté l'élément.
            envoye_par: Qui l'a envoyé.

        Returns:
            Vrai si l'étape désigne la personne.
        """
        nonlocal faits
        faits += 1
        return vrai(voulue, qui, ajoute_par=ajoute_par, envoye_par=envoye_par)

    monkeypatch.setattr(regles, "_designe", compter)
    assert trouver_les_bloques(CHEF, "Achat", gens, gens) is None
    assert faits < 3 * len(gens)


@pytest.fixture(name="c")
def clinique(base_a_jour: Adresses, scene: Scene, horloge: Horloge) -> Generator[Clinique]:
    """Prépare une clinique où Awa valide, puis Mariam au-delà de 100 000 F.

    Args:
        base_a_jour: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.

    Yields:
        La clinique. Mariam, seule à la direction, saisit aussi.
    """
    with ouvrir_la_clinique(base_a_jour, scene, horloge) as prete:
        prete.regler()
        yield prete


def desactiver(c: Clinique, prenom: str) -> None:
    """Désactive un compte, sans passer par la page.

    Args:
        c: La clinique.
        prenom: La personne.
    """

    async def fermer(base: Base) -> None:
        """Ferme le compte.

        Args:
            base: La base ouverte.
        """
        async with base.session(c.scene.acme) as session:
            await session.execute(
                sa.update(Compte).where(Compte.id == c.comptes[prenom].id).values(actif=False)
            )

    c.scene.faire(fermer)


def test_une_etape_sans_personne_se_dit_avec_qui_est_parti(c: Clinique) -> None:
    avant = c["mariam"].get(BLOCAGES).json()
    assert avant == {
        "etapes": [
            {
                "titre": "Dépenses",
                "etape": "Direction",
                "auteurs": ["Mariam"],
                "nombre": 1,
                "partis": [],
            }
        ],
        "demandes": [],
        "nombre": 0,
    }
    grosse, petite = c.saisir(montant=800_000), c.saisir()
    demande = c.envoyer("koffi", grosse).json()["id"]
    assert c.envoyer("koffi", petite).status_code == 201
    assert c.decider("awa", demande).status_code == 200
    assert c["mariam"].get(BLOCAGES).json()["demandes"] == []
    # Fatou règle aussi le circuit, mais ne valide rien. Mariam s'en va.
    c.accueillir("fatou", ADMINISTRATEUR)
    proteger(c["fatou"], c.horloge)
    c.cookies["fatou"] = Cookies(c.visite.cookies)
    desactiver(c, "mariam")
    lus = c["fatou"].get(BLOCAGES).json()
    (direction,) = lus["etapes"]
    assert (direction["auteurs"], direction["nombre"], direction["partis"]) == ([], 0, ["Mariam"])
    assert [d["id"] for d in lus["demandes"]] == [demande]
    assert (lus["demandes"][0]["etape"], lus["nombre"]) == ("Direction", 1)


def test_un_circuit_sans_blocage_ne_dit_rien(c: Clinique) -> None:
    seule = etape("Direction", c.comptes["mariam"], sa_saisie="seule")
    c.regler(tranche(seule), version=1)
    assert c["mariam"].get(BLOCAGES).json()["etapes"] == []


def test_la_meme_etape_dans_deux_limites_ne_se_dit_qu_une_fois(c: Clinique) -> None:
    direction = etape("Direction", c.comptes["mariam"])
    c.regler(tranche(direction, jusqu_a="10"), tranche(direction), version=1)
    assert len(c["mariam"].get(BLOCAGES).json()["etapes"]) == 1


def test_un_autre_client_reste_a_part(c: Clinique) -> None:
    """Le même circuit, réglé chez Globex où personne ne valide, n'apparaît que chez Globex.

    Args:
        c: La clinique.
    """
    c.regler(tranche(etape("Direction", c.comptes["mariam"], sa_saisie="seule")), version=1)
    globex = c.scene.globex
    c.scene.inscrire("patron@globex.ci", role=ADMINISTRATEUR, client=globex)

    async def regler_ailleurs(session: AsyncSession) -> None:
        """Règle le circuit de Globex, avec un rôle que personne n'y a.

        Args:
            session: Session de Globex.
        """
        await session.execute(
            sa.text(
                "insert into circuits_de_validation (id, module, numero, regles) "
                "values (gen_random_uuid(), :module, 1, :regles)"
            ).bindparams(sa.bindparam("regles", type_=sa.JSON)),
            {"module": TABLE, "regles": ecrire((Tranche((Etape("Siège", roles=("siege",)),)),))},
        )

    c.par("mariam", regler_ailleurs, client=globex)
    assert c["mariam"].get(BLOCAGES).json() == {"etapes": [], "demandes": [], "nombre": 0}
    with c.scene.ouvrir("globex", modules=(MODULE,)) as visite:
        connecter(visite, "patron@globex.ci")
        proteger(visite, c.horloge)
        assert [e["etape"] for e in visite.get(BLOCAGES).json()["etapes"]] == ["Siège"]


def test_qui_ajoute_sans_modifier_saisit_aussi(
    base_a_jour: Adresses, scene: Scene, horloge: Horloge
) -> None:
    """Fatou, seule au guichet, ajoute sans pouvoir modifier : ce qu'elle envoie serait bloqué.

    Args:
        base_a_jour: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.
    """
    module = Module(
        "Dépenses",
        (*A_PORTEE, Droit("depenses.ajouter", "Ajouter une dépense")),
        APIRouter(),
        circuit=replace(CIRCUIT, ajouter="depenses.ajouter"),
    )
    with ouvrir_la_clinique(base_a_jour, scene, horloge, module=module) as c:
        guichet = scene.faire(
            lambda base: creer_role(base, scene.acme, "Guichet", LIRE, "depenses.ajouter")
        )
        fatou = c.accueillir("fatou", guichet)
        c.regler(tranche(etape("Guichet", fatou)))
        (seule,) = c["mariam"].get(BLOCAGES).json()["etapes"]
        assert (seule["auteurs"], seule["nombre"]) == (["Fatou"], 1)


def test_qui_n_y_peut_rien_ne_les_voit_pas(c: Clinique) -> None:
    assert c["koffi"].get(BLOCAGES).status_code == 403


def test_qui_gere_les_comptes_est_prevenu_sans_voir_les_demandes(c: Clinique) -> None:
    c.envoyer("koffi", c.saisir())
    desactiver(c, "awa")
    role = c.scene.faire(lambda base: creer_role(base, c.scene.acme, "Accueil", GERER_LES_COMPTES))
    c.accueillir("fatou", role)
    proteger(c["fatou"], c.horloge)
    lus = c.visite.get(BLOCAGES).json()
    # Elle n'a pas le droit de lire les dépenses : le nombre lui suffit.
    assert (lus["demandes"], lus["nombre"]) == ([], 1)
    assert {e["etape"] for e in lus["etapes"]} == {"Caisse", "Direction"}
