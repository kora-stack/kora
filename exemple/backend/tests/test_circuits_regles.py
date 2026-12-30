"""Règles des circuits de validation : quelles étapes, qui décide, et sur sa propre saisie.

Aucune base ici : tout se calcule avec ce que la base a déjà rendu.
"""

from dataclasses import replace
from decimal import Decimal
from uuid import UUID, uuid7

import pytest

from app.base.portees import EQUIPE, SIENNES, TOUTES, Portee
from app.circuits.regles import (
    JAMAIS,
    PLAFOND,
    SEULE,
    Etape,
    Personne,
    Suppleance,
    Tranche,
    candidats,
    choisir,
    controler,
    ecrire,
    exiger_la_somme,
    lire,
    refus,
    suppleants,
)
from app.saisie import SaisieRefuseeError

CAISSE = Etape("Caisse", roles=("caisse",))
COMPTABILITE = Etape("Comptabilité", roles=("comptabilite",))
DIRECTION = Etape("Direction", comptes=(uuid7(),))
MONTANTS = (
    Tranche((CAISSE,), jusqu_a=Decimal(100_000)),
    Tranche((COMPTABILITE, DIRECTION)),
)
TYPES = (Tranche((CAISSE,), valeur="Fournitures"), Tranche((DIRECTION,), valeur="Voyage"))


DEUX = (
    Tranche((CAISSE,), jusqu_a=Decimal(500_000), valeur="Materiel"),
    Tranche((COMPTABILITE, DIRECTION), valeur="Materiel"),
    Tranche((DIRECTION,), valeur="Voyage"),
)


@pytest.mark.parametrize(
    ("choix", "montant", "etapes"),
    [
        ("Materiel", "500000", ["Caisse"]),
        ("Materiel", "500000.01", ["Comptabilité", "Direction"]),
        ("Materiel", "-800000", ["Comptabilité", "Direction"]),
        ("Voyage", "10", ["Direction"]),
    ],
)
def test_un_choix_et_un_montant_choisissent_les_etapes(
    choix: str, montant: str, etapes: list[str]
) -> None:
    choisies = choisir(DEUX, choix, Decimal(montant))
    assert choisies is not None
    assert [etape.nom for etape in choisies] == etapes
    assert choisir(DEUX, "Formation", Decimal(montant)) is None


def test_la_somme_ne_se_demande_que_si_elle_sert() -> None:
    plafonnee = replace(DIRECTION, sa_saisie=PLAFOND, plafond=Decimal(50_000))
    assert exiger_la_somme(DEUX, "Materiel")
    assert not exiger_la_somme(DEUX, "Voyage")
    assert exiger_la_somme((Tranche((plafonnee,), valeur="Voyage"),), "Voyage")
    # Réglé quand seule la somme comptait.
    assert exiger_la_somme(MONTANTS, "Voyage")


def test_un_critere_de_plus_ou_de_moins_garde_des_etapes() -> None:
    # Réglé quand un seul critère comptait : ces étapes valent encore.
    assert choisir(TYPES, "Voyage", Decimal(800_000)) == (DIRECTION,)
    assert choisir(MONTANTS, "Voyage", Decimal(800_000)) == (COMPTABILITE, DIRECTION)
    # Le montant ne compte plus : les étapes les plus exigeantes, jamais les plus légères.
    assert choisir(DEUX, "Materiel") == (COMPTABILITE, DIRECTION)


@pytest.mark.parametrize(
    ("regles", "champ"),
    [
        ((Tranche((CAISSE,)),), "tranches.0.valeur"),
        ((*DEUX[:1], DEUX[2]), "tranches.0.jusqu_a"),
        ((DEUX[0], DEUX[0], *DEUX[1:]), "tranches.1.jusqu_a"),
        ((DEUX[1], DEUX[1], DEUX[2]), "tranches.0.jusqu_a"),
        # Séparées, on ne voit plus qu'elles se suivent.
        ((DEUX[0], DEUX[2], DEUX[1]), "tranches.2.valeur"),
        ((*DEUX, Tranche((CAISSE,), valeur="Formation")), "tranches.3.valeur"),
    ],
)
def test_un_circuit_a_deux_criteres_mal_regle_est_refuse(
    regles: tuple[Tranche, ...], champ: str
) -> None:
    with pytest.raises(SaisieRefuseeError) as refusee:
        controler(regles, choix=("Materiel", "Voyage"), somme=True)
    assert champ in refusee.value.refus


def test_un_circuit_a_deux_criteres_bien_regle_passe() -> None:
    plafonnee = replace(DIRECTION, sa_saisie=PLAFOND, plafond=Decimal(50_000))
    # Chaque choix repart de zéro : la limite d'un voyage peut être plus basse que la précédente.
    regles = (
        *DEUX[:2],
        Tranche((CAISSE,), jusqu_a=Decimal(1000), valeur="Voyage"),
        Tranche((plafonnee,), valeur="Voyage"),
    )
    controler(regles, choix=("Materiel", "Voyage"), somme=True)
    assert lire(ecrire(regles)) == regles


def test_un_circuit_regle_pour_un_choix_ne_dit_rien_d_un_montant() -> None:
    # Le module a changé de champ : personne n'a encore dit qui valide un montant.
    assert choisir(TYPES, Decimal(800_000)) is None
    assert choisir(MONTANTS, "Voyage") is None


def personne(*roles: str, equipe: UUID | None = None, voit: Portee | None = TOUTES) -> Personne:
    """Crée une personne.

    Args:
        *roles: Clés de ses rôles.
        equipe: Son équipe, si elle en a une.
        voit: Éléments du module qu'elle peut voir.

    Returns:
        La personne.
    """
    return Personne(uuid7(), frozenset(roles), frozenset([equipe] if equipe else []), voit)


@pytest.mark.parametrize(
    ("montant", "etapes"),
    [
        ("0", ["Caisse"]),
        ("100000", ["Caisse"]),
        ("100000.01", ["Comptabilité", "Direction"]),
        ("800000", ["Comptabilité", "Direction"]),
        # Un remboursement de 800 000 F ne passe pas pour une petite somme.
        ("-800000", ["Comptabilité", "Direction"]),
    ],
)
def test_le_montant_choisit_les_etapes(montant: str, etapes: list[str]) -> None:
    choisies = choisir(MONTANTS, Decimal(montant))
    assert choisies is not None
    assert [etape.nom for etape in choisies] == etapes


def test_le_choix_d_une_liste_choisit_les_etapes() -> None:
    assert choisir(TYPES, "Voyage") == (DIRECTION,)
    # Un choix ajouté depuis à la liste : personne n'a dit qui le valide.
    assert choisir(TYPES, "Travaux") is None


def test_un_circuit_ecrit_puis_lu_est_le_meme() -> None:
    fine = replace(
        CAISSE, sa_saisie=PLAFOND, plafond=Decimal("5000.50"), meme_equipe=True, document="devis"
    )
    regles = (Tranche((fine,), jusqu_a=Decimal("0.10")), *MONTANTS)
    ecrites = ecrire(regles)
    assert lire(ecrites) == regles
    # Un nombre à virgule de JSON serait arrondi : la somme y est un texte.
    assert "0.10" in str(ecrites)


def test_un_circuit_d_avant_les_documents_se_relit() -> None:
    ecrites = ecrire(MONTANTS)
    for tranche in ecrites:
        for etape in tranche["etapes"]:
            del etape["document"]
    assert lire(ecrites) == MONTANTS


@pytest.mark.parametrize(
    ("regles", "champ"),
    [
        ((), "tranches"),
        ((Tranche(()),), "tranches.0.etapes"),
        ((Tranche((CAISSE,), jusqu_a=Decimal(10)),), "tranches.0.jusqu_a"),
        ((Tranche((CAISSE,)), Tranche((CAISSE,))), "tranches.0.jusqu_a"),
        (
            (
                Tranche((CAISSE,), jusqu_a=Decimal(10)),
                Tranche((CAISSE,), jusqu_a=Decimal(10)),
                Tranche((CAISSE,)),
            ),
            "tranches.1.jusqu_a",
        ),
        ((Tranche((CAISSE,), jusqu_a=Decimal(-1)), Tranche((CAISSE,))), "tranches.0.jusqu_a"),
        ((Tranche((CAISSE,), valeur="Voyage"),), "tranches.0.valeur"),
        ((Tranche((Etape(" ", roles=("caisse",)),)),), "tranches.0.etapes.0.nom"),
        ((Tranche((Etape("Vide"),)),), "tranches.0.etapes.0.roles"),
        (
            (Tranche((Etape("Chef", comptes=(uuid7(),), meme_equipe=True),)),),
            "tranches.0.etapes.0.meme_equipe",
        ),
        ((Tranche((replace(CAISSE, sa_saisie=PLAFOND),)),), "tranches.0.etapes.0.plafond"),
        ((Tranche((replace(CAISSE, plafond=Decimal(5)),)),), "tranches.0.etapes.0.plafond"),
        ((Tranche((CAISSE,) * 11),), "tranches.0.etapes"),
        # Ce module ne reçoit pas de fichiers.
        ((Tranche((replace(CAISSE, document="devis"),)),), "tranches.0.etapes.0.document"),
        (
            (Tranche((CAISSE,), jusqu_a=Decimal("10.001")), Tranche((CAISSE,))),
            "tranches.0.jusqu_a",
        ),
        (
            (Tranche((replace(CAISSE, sa_saisie=PLAFOND, plafond=Decimal("1e40")),)),),
            "tranches.0.etapes.0.plafond",
        ),
    ],
)
def test_un_circuit_mal_regle_est_refuse(regles: tuple[Tranche, ...], champ: str) -> None:
    with pytest.raises(SaisieRefuseeError) as refusee:
        controler(regles, choix=None)
    assert champ in refusee.value.refus


@pytest.mark.parametrize(
    ("regles", "champ"),
    [
        ((*TYPES, TYPES[0]), "tranches.2.valeur"),
        ((Tranche((CAISSE,)),), "tranches.0.valeur"),
        ((Tranche((CAISSE,), valeur="Loyer"),), "tranches.0.valeur"),
        ((Tranche((CAISSE,), jusqu_a=Decimal(5), valeur="Voyage"),), "tranches.0.jusqu_a"),
        # Sans montant, « jusqu'à 5 000 F » ne veut rien dire.
        (
            (Tranche((replace(CAISSE, sa_saisie=PLAFOND, plafond=Decimal(5)),), valeur="Voyage"),),
            "tranches.0.etapes.0.sa_saisie",
        ),
    ],
)
def test_un_circuit_par_choix_mal_regle_est_refuse(regles: tuple[Tranche, ...], champ: str) -> None:
    with pytest.raises(SaisieRefuseeError) as refusee:
        controler(regles, choix=("Fournitures", "Voyage"))
    assert champ in refusee.value.refus


def test_un_circuit_bien_regle_passe() -> None:
    controler(MONTANTS, choix=None)
    controler(TYPES, choix=("Fournitures", "Voyage"))


def test_un_role_ou_une_personne_designe_qui_decide() -> None:
    awa, koffi, mariam = personne("caisse"), personne("membre"), personne("membre")
    etape = Etape("Caisse", roles=("caisse", "comptabilite"), comptes=(mariam.compte,))
    trouves = candidats(etape, [awa, koffi, mariam], ajoute_par=koffi, envoye_par=koffi)
    assert trouves == {awa.compte, mariam.compte}


def test_le_chef_decide_pour_son_equipe() -> None:
    pharmacie, accueil = uuid7(), uuid7()
    koffi = personne("membre", equipe=pharmacie)
    chef, autre = personne("chef", equipe=pharmacie), personne("chef", equipe=accueil)
    etape = Etape("Chef de service", roles=("chef",), meme_equipe=True)
    assert candidats(etape, [koffi, chef, autre], ajoute_par=koffi, envoye_par=chef) == {
        chef.compte
    }
    # Ajoutée par l'application : c'est l'équipe de qui l'envoie.
    assert candidats(etape, [koffi, chef, autre], ajoute_par=None, envoye_par=koffi) == {
        chef.compte
    }
    assert candidats(etape, [chef, autre], ajoute_par=None, envoye_par=None) == frozenset()


def test_l_equipe_ne_limite_pas_une_personne_nommee() -> None:
    koffi, mariam = personne("membre", equipe=uuid7()), personne("membre")
    etape = Etape("Direction", roles=("chef",), comptes=(mariam.compte,), meme_equipe=True)
    assert candidats(etape, [mariam], ajoute_par=koffi, envoye_par=koffi) == {mariam.compte}


def test_qui_ne_voit_pas_l_element_ne_decide_pas() -> None:
    equipe = uuid7()
    koffi = personne("membre", equipe=equipe)
    sans = personne("caisse", voit=None)
    les_siennes = personne("caisse", voit=SIENNES)
    voisine = personne("caisse", equipe=equipe, voit=EQUIPE)
    lointaine = personne("caisse", equipe=uuid7(), voit=EQUIPE)
    toutes = personne("caisse")
    trouves = candidats(
        CAISSE, [sans, les_siennes, voisine, lointaine, toutes], ajoute_par=koffi, envoye_par=koffi
    )
    assert trouves == {voisine.compte, toutes.compte}
    # La sienne, elle la voit. La règle sur sa propre saisie décide ensuite.
    assert candidats(CAISSE, [les_siennes], ajoute_par=les_siennes, envoye_par=None) == {
        les_siennes.compte
    }


def test_qui_n_est_pas_de_l_etape_ne_decide_pas() -> None:
    assert refus(CAISSE, uuid7(), frozenset([uuid7()]), frozenset(), None) is not None


def test_sa_propre_saisie_jamais() -> None:
    awa, mariam = uuid7(), uuid7()
    tous = frozenset([awa, mariam])
    assert CAISSE.sa_saisie == JAMAIS
    assert refus(CAISSE, awa, tous, frozenset([awa]), Decimal(1)) is not None
    assert refus(CAISSE, mariam, tous, frozenset([awa]), Decimal(1)) is None
    assert refus(CAISSE, awa, frozenset([awa]), frozenset([awa]), Decimal(1)) is not None


def test_sa_propre_saisie_si_personne_d_autre_ne_le_peut() -> None:
    awa, mariam, koffi = uuid7(), uuid7(), uuid7()
    etape = replace(CAISSE, sa_saisie=SEULE)
    assert refus(etape, awa, frozenset([awa, mariam]), frozenset([awa]), None) is not None
    assert refus(etape, awa, frozenset([awa]), frozenset([awa]), None) is None
    # Toutes deux auteures : chacune attendrait l'autre pour toujours.
    assert (
        refus(etape, awa, frozenset([awa, mariam]), frozenset([awa, mariam, koffi]), None) is None
    )


@pytest.mark.parametrize(
    ("montant", "permis"),
    [("5000", True), ("5000.01", False), ("-5000", True), ("-5000.01", False)],
)
def test_sa_propre_saisie_jusqu_a_un_montant(montant: str, permis: bool) -> None:
    awa, mariam = uuid7(), uuid7()
    etape = replace(CAISSE, sa_saisie=PLAFOND, plafond=Decimal(5000))
    dit = refus(etape, awa, frozenset([awa, mariam]), frozenset([awa]), Decimal(montant))
    assert (dit is None) is permis


def test_un_plafond_sans_montant_ne_permet_rien() -> None:
    awa = uuid7()
    etape = replace(CAISSE, sa_saisie=PLAFOND, plafond=Decimal(5000))
    assert refus(etape, awa, frozenset([awa]), frozenset([awa]), "Voyage") is not None


def test_un_remplacant_decide_pour_qui_l_etape_designe() -> None:
    koffi, awa, fatou, yao = personne(), personne("caisse"), personne(), personne(voit=SIENNES)
    connues: dict[UUID | None, Personne] = {p.compte: p for p in (koffi, awa, fatou, yao)}

    def trouver(
        *couples: tuple[Personne, Personne],
        auteur: Personne = koffi,
        choisi_par: UUID | None = None,
    ) -> dict[UUID, UUID]:
        """Cherche les remplaçants d'une étape que seule Awa décide.

        Args:
            *couples: Une personne absente, puis celle qui la remplace.
            auteur: Qui a saisi l'élément.
            choisi_par: Qui a choisi les remplaçants.

        Returns:
            Pour chaque remplaçant, qui il remplace.
        """
        return suppleants(
            {awa.compte},
            [Suppleance(absent.compte, autre.compte, choisi_par) for absent, autre in couples],
            connues,
            ajoute_par=auteur,
            auteurs={auteur.compte},
        )

    assert trouver((awa, fatou)) == {fatou.compte: awa.compte}
    # Un remplaçant n'est pas remplacé à son tour, et l'étape ne désigne pas Koffi.
    assert trouver((fatou, koffi), (koffi, fatou)) == {}
    # Yao ne voit que ses propres éléments.
    assert trouver((awa, yao)) == {}
    # Awa choisirait qui valide sa propre saisie.
    assert trouver((awa, fatou), auteur=awa) == {}
    # Koffi aussi, en faisant remplacer Awa.
    assert trouver((awa, fatou), auteur=koffi, choisi_par=koffi.compte) == {}
    assert trouver((awa, fatou), auteur=koffi, choisi_par=awa.compte) == {fatou.compte: awa.compte}


def test_le_plafond_ne_sert_pas_a_qui_remplace() -> None:
    awa, fatou = uuid7(), uuid7()
    etape = replace(CAISSE, sa_saisie=PLAFOND, plafond=Decimal(100_000))
    tous = frozenset([awa, fatou])
    assert refus(etape, fatou, tous, frozenset([fatou]), Decimal(1), remplace=True) is not None
    assert refus(etape, fatou, tous, frozenset(), Decimal(1), remplace=True) is None


def test_qui_est_deja_de_l_etape_decide_en_son_nom() -> None:
    awa, fatou = personne("caisse"), personne("caisse")
    trouves = suppleants(
        {awa.compte, fatou.compte},
        [Suppleance(awa.compte, fatou.compte, None)],
        {fatou.compte: fatou},
        ajoute_par=None,
        auteurs=(),
    )
    assert trouves == {}
