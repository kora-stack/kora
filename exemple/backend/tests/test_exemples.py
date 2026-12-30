"""Valeurs de « kora demo » : elles se lisent comme de vraies données, et n'en sont pas."""

import datetime
import re
from decimal import Decimal
from typing import cast

import pytest

from app.contacts import PAYS, CodePays, lire_un_telephone
from app.formes import lire_une_forme
from outils.exemples import Champ, Tirage

JOUR = datetime.date(2026, 12, 26)


def valeurs(champ: Champ, module: str = "factures", element: str = "une facture") -> list[object]:
    """Tire quarante valeurs d'un champ.

    Args:
        champ: Le champ.
        module: Son module.
        element: Nom d'un élément.

    Returns:
        Les valeurs.
    """
    tirage = Tirage(module, element, JOUR)
    return [tirage.element_numero(n, [champ], {"clients": ["a", "b"]})["x"] for n in range(1, 41)]


@pytest.mark.parametrize(
    ("libelle", "forme"),
    [
        ("Numéro", r"F-2026-\d{3}"),
        ("Numéro du client", r"F-2026-\d{3}"),
        ("N° de dossier", r"F-2026-\d{3}"),
        ("Référence", r"F-2026-\d{3}"),
        ("Téléphone", r"00 00 00 00 \d\d"),
        ("Adresse e-mail", r"[a-z.]+\d+@exemple\.test"),
        ("Adresse", r"\d+, .+, [A-Z].+"),
        ("Prénom", r"[A-Z][\w-]+"),
        ("Patient", r"[A-Z][\w-]+ [A-Z].+"),
        ("Groupe sanguin", r"Groupe sanguin \d+"),
        ("Code postal", r"BP \d+"),
        ("Nombre d'enfants", r"\d+"),
        # « nom » et « mobile » n'y sont que des morceaux de mots.
        ("Autonomie", r"Autonomie \d+"),
        ("Dénomination", r"Dénomination \d+"),
        ("Automobile", r"Automobile \d+"),
    ],
)
def test_un_texte_suit_son_libelle(libelle: str, forme: str) -> None:
    for valeur in valeurs(Champ("x", libelle, "texte")):
        assert re.fullmatch(forme, str(valeur)), valeur


def test_un_numero_ne_sert_qu_une_fois() -> None:
    numeros = valeurs(Champ("x", "Référence", "texte"), "bons-de-commande", "un bon de commande")
    assert numeros[0] == "BDC-2026-001"
    assert len(set(numeros)) == len(numeros)


def test_une_somme_un_nombre_et_un_choix_conviennent_au_contrat() -> None:
    assert all(re.fullmatch(r"\d+\.00", str(v)) for v in valeurs(Champ("x", "Montant", "argent")))
    assert all(isinstance(v, int) and v > 0 for v in valeurs(Champ("x", "Quantité", "entier")))
    assert set(valeurs(Champ("x", "Statut", "choix", codes=("a", "b")))) == {"a", "b"}
    assert set(valeurs(Champ("x", "Payée", "oui-non"))) == {True, False}
    assert set(valeurs(Champ("x", "Année", "entier"))) <= set(range(2021, 2027))


def test_plusieurs_choix_viennent_de_la_liste_dans_son_ordre() -> None:
    tires = cast(
        "list[list[str]]", valeurs(Champ("x", "Allergies", "choix-multiple", codes=("c", "a", "b")))
    )
    assert {len(tire) for tire in tires} == {1, 2, 3}
    assert all(tire == [code for code in ("c", "a", "b") if code in tire] for tire in tires)
    assert None in valeurs(Champ("x", "Allergies", "choix-multiple", True, ("a", "b")))


def test_les_dates_se_tiennent() -> None:
    champs = [
        Champ("jour", "Date", "date"),
        Champ("fin", "Échéance", "date"),
        Champ("ne", "Né le", "date"),
    ]
    tirage = Tirage("factures", "une facture", JOUR)
    precedent = datetime.date.min
    for rang in range(1, 41):
        element = tirage.element_numero(rang, champs, {})
        jour, fin, ne = (datetime.date.fromisoformat(str(element[c.nom])) for c in champs)
        assert ne.year < jour.year - 17
        assert JOUR - datetime.timedelta(days=90) <= jour <= JOUR
        assert jour < fin <= jour + datetime.timedelta(days=60)
        # Le plus récent vient en dernier : la liste le montre en premier.
        assert precedent <= jour
        precedent = jour
    assert precedent == JOUR


def test_un_champ_facultatif_reste_parfois_vide_un_autre_jamais() -> None:
    assert None in valeurs(Champ("x", "Remarque", "texte-long", facultatif=True))
    assert None not in valeurs(Champ("x", "Remarque", "texte-long"))
    # « null » garderait les fichiers d'avant : le contrat veut une liste.
    assert valeurs(Champ("x", "Scan", "fichier", facultatif=True))[0] == []


def test_un_lien_designe_ce_qui_existe() -> None:
    assert set(valeurs(Champ("x", "Client", "lien", cible="clients"))) == {"a", "b"}
    vide = valeurs(Champ("x", "Médecin", "lien", facultatif=True, cible="medecins"))
    assert set(vide) == {None}


def test_les_lignes_ont_leurs_propres_valeurs() -> None:
    place = Champ("place", "Place", "texte")
    film = Champ("film", "Film", "lien", cible="clients")
    lignes = Champ("x", "Billets", "lignes", element="un billet", champs=(place, film))
    par_element = cast("list[list[dict[str, object]]]", valeurs(lignes))
    # Une à trois par élément, toutes neuves et toutes différentes.
    assert {len(billets) for billets in par_element} == {1, 2, 3}
    billets = [billet for billets in par_element for billet in billets]
    assert {billet["id"] for billet in billets} == {None}
    assert {billet["film"] for billet in billets} == {"a", "b"}
    assert len({billet["place"] for billet in billets}) == len(billets)
    # Les autres champs reçoivent ce qu'ils auraient eu sans elles.
    tirages = [Tirage("a", "une vente", JOUR) for _ in range(2)]
    seul, suivi = (
        [t.element_numero(n, champs, {"clients": ["a"]})["place"] for n in range(1, 9)]
        for t, champs in zip(tirages, ([place], [lignes, place]), strict=True)
    )
    assert seul == suivi


def test_une_commande_reprise_ne_redonne_pas_les_memes_couples() -> None:
    champs = [Champ(nom, nom, "lien", cible=nom) for nom in ("salaries", "salles")]
    liens = {nom: [f"{nom}-{n}" for n in range(40)] for nom in ("salaries", "salles")}
    premiere, reprise, pareille = (
        [tirage.element_numero(rang, champs, liens) for rang in range(1, 12)]
        for tirage in (
            Tirage("affectations", "une affectation", JOUR),
            Tirage("affectations", "une affectation", JOUR, deja=29),
            Tirage("affectations", "une affectation", JOUR, deja=29),
        )
    )
    assert not [couple for couple in reprise if couple in premiere]
    assert reprise == pareille


def test_un_lien_qui_ne_se_repete_pas_ne_s_invente_qu_une_fois() -> None:
    acteur = Champ("acteur", "Acteur", "lien", cible="clients")
    lignes = Champ("x", "Rôles", "lignes", element="un rôle", champs=(acteur,), une_fois="acteur")
    par_element = cast("list[list[dict[str, object]]]", valeurs(lignes))
    choisis = [[role["acteur"] for role in roles] for roles in par_element]
    assert all(len(ids) == len(set(ids)) for ids in choisis)
    # « a » et « b » : deux au plus, au lieu de trois.
    assert {len(ids) for ids in choisis} == {1, 2}


def test_une_ligne_sans_rien_a_designer_ne_s_invente_pas() -> None:
    film = Champ("film", "Film", "lien", cible="films")
    lignes = Champ("x", "Billets", "lignes", element="un billet", champs=(film,))
    assert valeurs(lignes) == [[]] * 40


def test_les_memes_valeurs_reviennent_et_un_module_ne_change_pas_les_autres() -> None:
    champ = Champ("x", "Patient", "texte")
    assert valeurs(champ) == valeurs(champ)
    assert valeurs(champ) != valeurs(champ, "relances")


def test_un_element_refuse_change_de_numero_de_nom_et_de_date() -> None:
    champs = [Champ("x", "Numéro", "texte"), Champ("jour", "Date", "date")]
    tirage = Tirage("factures", "une facture", JOUR)
    premier, second, troisieme = (tirage.element_numero(3, champs, {}, n) for n in range(3))
    assert (premier["x"], second["x"]) == ("F-2026-003", "F-2026-043")
    assert str(premier["jour"]) < str(second["jour"]) < str(troisieme["jour"]) < str(JOUR)
    # Il y a peu de structures : leur nom peut être ce qui est déjà pris.
    clients = Tirage("clients", "un client", JOUR)
    nom = [Champ("x", "Nom", "texte")]
    assert len({str(clients.element_numero(1, nom, {}, essai)["x"]) for essai in range(1, 40)}) > 30


def test_un_patient_n_est_pas_son_medecin() -> None:
    champs = [Champ("a", "Patient", "texte"), Champ("b", "Médecin", "texte")]
    tirage = Tirage("rendez-vous", "un rendez-vous", JOUR, 300)
    assert all(e["a"] != e["b"] for n in range(300) if (e := tirage.element_numero(n, champs, {})))


def test_un_produit_ne_porte_pas_le_nom_d_une_personne() -> None:
    noms = valeurs(Champ("x", "Nom", "texte"), "produits", "un produit frais")
    assert noms[0] == "Produit frais 1"


def test_un_prix_de_vente_depasse_un_prix_d_achat() -> None:
    champs = [Champ("a", "Prix d'achat", "argent"), Champ("b", "Prix de vente", "argent")]
    tirage = Tirage("produits", "un produit", JOUR)
    for rang in range(1, 41):
        element = tirage.element_numero(rang, champs, {})
        assert Decimal(str(element["b"])) >= Decimal(str(element["a"]))


def test_une_marge_est_plus_petite_que_son_montant() -> None:
    champs = [Champ("montant", "Montant", "argent"), Champ("marge", "Marge", "argent")]
    tirage = Tirage("factures", "une facture", JOUR)
    for rang in range(1, 41):
        element = tirage.element_numero(rang, champs, {})
        assert 0 < Decimal(str(element["marge"])) < Decimal(str(element["montant"])) / 2


@pytest.mark.parametrize(
    ("libelle", "type_"),
    [
        ("Rayon", "entier"),
        ("Poids", "nombre"),
        ("Prix", "argent"),
        ("Acheté le", "date"),
        ("Séance", "date-heure"),
        ("Code", "texte"),
        ("Téléphone", "texte"),
        ("Adresse e-mail", "texte"),
        ("Ville", "texte"),
        ("Objet", "texte"),
        ("Adresse", "texte"),
        ("Patient", "texte"),
        ("Code postal", "texte"),
        ("Nombre de places", "texte"),
        ("Autonomie", "texte"),
    ],
)
def test_une_valeur_unique_ne_sert_qu_une_fois(libelle: str, type_: str) -> None:
    donnees = valeurs(Champ("x", libelle, type_, unique=True))
    assert len(set(donnees)) == len(donnees)


@pytest.mark.parametrize(
    ("genre", "minimum", "maximum"),
    [
        ("entier", "0", "50"),
        ("entier", "1900", "2100"),
        ("entier", "", "-10"),
        ("nombre", "36.5", "42"),
        ("nombre", "0.25", "0.75"),
        ("argent", "1000", ""),
        ("argent", "0", "99.99"),
    ],
)
def test_un_nombre_reste_entre_ses_bornes(genre: str, minimum: str, maximum: str) -> None:
    """L'API refuserait un exemple hors des bornes, et « kora demo » s'arrêterait."""
    champ = Champ("x", "Mesure", genre, minimum=minimum, maximum=maximum)
    tires = [Decimal(str(v)) for v in valeurs(champ)]
    assert len(set(tires)) > 5
    assert not minimum or min(tires) >= Decimal(minimum)
    assert not maximum or max(tires) <= Decimal(maximum)


def test_un_nombre_unique_reste_entre_ses_bornes() -> None:
    champ = Champ("x", "Casier", "entier", unique=True, minimum="100", maximum="299")
    casiers = valeurs(champ)
    assert len(set(casiers)) == len(casiers)
    assert all(100 <= int(str(casier)) <= 299 for casier in casiers)


@pytest.mark.parametrize(("minimum", "maximum"), [("1", ""), ("", "-1")])
def test_un_nombre_unique_a_une_seule_borne_ne_s_epuise_pas(minimum: str, maximum: str) -> None:
    """« kora demo --nombre 200 » s'arrêtait à 101 : la borne absente était inventée."""
    champ = Champ("x", "Carte", "entier", unique=True, minimum=minimum, maximum=maximum)
    tirage = Tirage("membres", "un membre", JOUR)
    cartes = [tirage.element_numero(rang, [champ], {})["x"] for rang in range(1, 301)]
    assert len(set(cartes)) == 300
    assert all((int(str(carte)) > 0) == bool(minimum) for carte in cartes)


@pytest.mark.parametrize(
    ("libelle", "genre", "minimum", "maximum"),
    [("Prix", "argent", "", "1000000"), ("Prix", "argent", "0.01", "")],
)
def test_une_borne_large_laisse_un_exemple_credible(
    libelle: str, genre: str, minimum: str, maximum: str
) -> None:
    """La borne que le champ n'a pas ne doit pas écarter ce que son libellé suggère."""
    libre = valeurs(Champ("x", libelle, genre))
    assert valeurs(Champ("x", libelle, genre, minimum=minimum, maximum=maximum)) == libre


def test_un_numero_donne_tout_seul_ne_s_invente_pas() -> None:
    champs = [Champ("fiche", "Fiche", "numero"), Champ("panne", "Panne", "texte")]
    assert list(Tirage("fiches", "une fiche", JOUR).element_numero(1, champs, {})) == ["panne"]


def test_un_nombre_ressemble_a_ce_que_dit_son_unite() -> None:
    corps = [float(str(v)) for v in valeurs(Champ("x", "Température", "nombre", unite="°C"))]
    assert all(36 <= valeur <= 39 for valeur in corps)
    assert all(
        re.fullmatch(r"[0-9]+\.[0-9]", str(v)) for v in valeurs(Champ("x", "Poids", "nombre"))
    )
    durees = valeurs(Champ("x", "Durée", "entier", unite="min"))
    assert set(durees) <= {15, 30, 45, 60}


def test_une_heure_est_celle_d_un_lieu_ouvert() -> None:
    heures = [str(v) for v in valeurs(Champ("x", "Heure", "heure"))]
    assert all(re.fullmatch(r"(0[89]|1[0-8]):(00|15|30|45)", heure) for heure in heures)
    for valeur in valeurs(Champ("x", "Rendez-vous", "date-heure")):
        jour, _, heure = str(valeur).partition("T")
        assert JOUR - datetime.timedelta(days=90) <= datetime.date.fromisoformat(jour) <= JOUR
        assert re.fullmatch(r"[0-9]{2}:[0-9]{2}", heure)


@pytest.mark.parametrize("forme", ["AA-000-AA", "CI-0000", "00", "AAAA 0"])
def test_un_texte_suit_sa_forme(forme: str) -> None:
    for unique in (False, True):
        # Le libellé dit « numéro » : la forme compte d'abord.
        champ = Champ("x", "Numéro de plaque", "texte", unique=unique, forme=forme)
        tirees = [str(valeur) for valeur in valeurs(champ)]
        assert [lire_une_forme(tiree, forme) for tiree in tirees] == tirees
        assert len(set(tirees)) == len(tirees)


@pytest.mark.parametrize("pays", PAYS)
def test_un_telephone_suit_la_regle_de_son_pays(pays: CodePays) -> None:
    for unique in (False, True):
        tirees = [
            str(v) for v in valeurs(Champ("x", "Mobile", "telephone", unique=unique, pays=pays))
        ]
        # Déjà écrit comme l'API le garde : elle ne le change pas.
        assert [lire_un_telephone(tiree, pays) for tiree in tirees] == tirees
        assert not unique or len(set(tirees)) == len(tirees)


@pytest.mark.parametrize(
    ("genre", "forme"),
    [
        ("telephone", r"00 00 00 00 \d\d"),
        ("email", r"[a-z.]+\d+@exemple\.test"),
        ("web", r"https://exemple\.test/f/\d+"),
    ],
)
def test_un_contact_suit_son_type_plutot_que_son_libelle(genre: str, forme: str) -> None:
    """« Contact » ne dit rien : le type, lui, dit ce que l'API acceptera."""
    for unique in (False, True):
        tirees = [str(v) for v in valeurs(Champ("x", "Contact", genre, unique=unique))]
        assert all(re.fullmatch(forme, valeur) for valeur in tirees), tirees
        assert not unique or len(set(tirees)) == len(tirees)


def test_une_periode_dure_peu() -> None:
    champs = [
        Champ("debut", "Début", "date-heure"),
        Champ("fin", "Date limite de fin", "date-heure", suivie="debut", finit=True),
    ]
    tirage = Tirage("seances", "une séance", JOUR)
    for rang in range(1, 41):
        element = cast("dict[str, str]", tirage.element_numero(rang, champs, {}))
        debut, fin = (datetime.datetime.fromisoformat(element[nom]) for nom in ("debut", "fin"))
        assert datetime.timedelta() < fin - debut <= datetime.timedelta(hours=3)


@pytest.mark.parametrize("genre", ["date", "date-heure"])
@pytest.mark.parametrize("meme_jour", [False, True])
@pytest.mark.parametrize(
    ("premiere_unique", "suivante_unique"), [(False, False), (True, True), (False, True)]
)
def test_une_date_en_suit_une_autre(
    genre: str, *, meme_jour: bool, premiere_unique: bool, suivante_unique: bool
) -> None:
    # Dans le désordre, comme un schéma peut les écrire.
    champs = [
        Champ("menage", "Ménage", genre, suivie="depart", meme_jour=meme_jour),
        Champ(
            "depart",
            "Départ",
            genre,
            suivie="arrivee",
            meme_jour=meme_jour,
            unique=suivante_unique,
        ),
        Champ("arrivee", "Date limite d'arrivée", genre, unique=premiere_unique),
    ]
    tirage = Tirage("sejours", "un séjour", JOUR)
    departs: list[str] = []
    for rang in range(1, 41):
        element = cast("dict[str, str]", tirage.element_numero(rang, champs, {}))
        arrivee, depart, menage = (element[nom] for nom in ("arrivee", "depart", "menage"))
        assert len(arrivee) == len(depart) == len(menage)
        assert (arrivee <= depart <= menage) if meme_jour else (arrivee < depart < menage)
        departs.append(depart)
    assert not suivante_unique or len(set(departs)) == len(departs)
