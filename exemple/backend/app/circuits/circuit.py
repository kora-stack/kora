"""Ce qu'un module dit du circuit que suivent ses éléments.

Example:
    Le fichier app/modules/depenses/__init__.py::

        CIRCUIT = Circuit(
            depot.LigneDepense,
            nom="objet",
            champ="montant",
            libelle="Montant",
            adresse="/depenses/",
            lire=LIRE,
            modifier=MODIFIER,
            ajouter=AJOUTER,
            regler=REGLER,
            rouvrir=ROUVRIR,
            annonces=depot.ANNONCES,
            decrire=depot.lire,
            documents={"devis": "Devis"},
            fichiers=depot.FichierDeDepense,
        )

        MODULE = Module("Dépenses", DROITS, routeur, circuit=CIRCUIT)

    Sa migration appelle aussi « suivre_un_circuit » (app/circuits/tables.py).
"""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.evenements import Annonces
from app.base.modeles import Jetable, Modele
from app.droits.catalogue import Catalogue, DroitMalDeclareError
from app.fichiers.champ import DECLARES
from app.fichiers.tables import PREFIXE, Joint

if TYPE_CHECKING:
    # À l'exécution, « Module » nomme déjà « Circuit » : chacun attendrait l'autre.
    from app.module import Module


@dataclass(frozen=True, slots=True)
class Circuit:
    """Le circuit de validation d'un module.

    Attributes:
        modele: Sa table, vue par le code. La migration la donne à « suivre_un_circuit ».
        nom: Champ qui nomme un élément, comme « objet ». Il est toujours rempli. S'il parle d'une
            personne, donnez le même à « tenir_le_journal », ou l'application ne démarre pas.
        champ: Champ qui choisit les étapes : une somme d'argent, ou une liste de choix. Ni lui ni
            « nom » ne peut être réservé à un droit : qui décide les voit. Il ne peut pas non plus
            être personnel : chaque demande l'écrit dans le journal.
        libelle: Nom de ce champ pour une personne, comme « Montant ».
        somme: Avec une liste de choix seulement, une somme d'argent qui compte aussi : chaque
            choix a alors ses limites. Vide si le choix suffit. Mêmes interdits que « champ ».
        libelle_somme: Nom de cette somme pour une personne.
        adresse: Page du module, comme « /depenses/ ».
        lire: Droit de voir ses éléments : qui ne l'a pas ne décide pas.
        modifier: Droit de les modifier. Il permet aussi d'envoyer ceux des autres.
        regler: Droit de régler le circuit. Il est sensible : qui l'a choisit qui valide.
        rouvrir: Droit de remettre en préparation un élément validé. Sensible aussi.
        annonces: Ce que le module annonce aux autres. Validé, refusé, renvoyé et rouvert s'y
            ajoutent.
        decrire: Lit un élément tel que l'API le rend, pour ces annonces. « depot.lire » convient.
        ajouter: Droit d'ajouter un élément, s'il est à part. Qui l'a sans pouvoir modifier saisit
            aussi : l'avertissement de blocage en tient compte.
        choix: Pour une liste de choix, ses valeurs et leur nom. Vide pour une somme d'argent.
        documents: Champs de fichiers qu'une étape peut exiger, et leur nom : « devis », « Devis ».
            Aucun ne peut être réservé à un droit : qui décide doit pouvoir l'ouvrir.
        fichiers: Table « fichiers_de_depenses » du module, comme « depot.FichierDeDepense ». Avec
            « documents » seulement. Sa migration la donne à « verrouiller_avec », ou le document
            pourrait être retiré après l'envoi.
        titre: Nom du module, donné par « reunir_les_circuits ».
    """

    modele: type[Jetable]
    nom: str
    champ: str
    libelle: str
    adresse: str
    lire: str
    modifier: str
    regler: str
    rouvrir: str
    annonces: Annonces[Any]
    decrire: Callable[[AsyncSession, UUID], Awaitable[BaseModel | None]]
    ajouter: str = ""
    choix: Mapping[str, str] = field(default_factory=dict[str, str])
    somme: str = ""
    libelle_somme: str = ""
    documents: Mapping[str, str] = field(default_factory=dict[str, str])
    fichiers: type[Joint] | None = None
    titre: str = ""

    @property
    def table(self) -> str:
        """Donne le nom de sa table, qui désigne aussi le circuit dans l'API.

        Returns:
            Par exemple « depenses ».
        """
        return cast("type[Modele]", self.modele).__tablename__

    @property
    def montant(self) -> bool:
        """Dit ce qui choisit les étapes.

        Returns:
            Vrai pour une somme d'argent seule, faux pour une liste de choix.
        """
        return not self.choix


type Circuits = Mapping[str, Circuit]
"""Les circuits de l'application, par table de module, dans l'ordre des modules."""


def reunir_les_circuits(modules: Iterable[Module], droits: Catalogue) -> Circuits:
    """Réunit les circuits de l'application, et refuse celui qui est mal déclaré.

    Args:
        modules: Ses modules.
        droits: Les droits qu'ils ont déclarés.

    Returns:
        Les circuits. Chacun sait de quel module il est.

    Raises:
        DroitMalDeclareError: Un circuit demande un droit qui n'existe pas, laisse sans protection
            un droit qui doit en avoir, ou nomme un champ qui n'existe pas, qui est réservé, ou qui
            n'a pas le genre voulu.
    """
    circuits: dict[str, Circuit] = {}
    for module in modules:
        if module.circuit is None:
            continue
        circuit = replace(module.circuit, titre=module.titre)
        if raison := _defaut(circuit, droits):
            raise DroitMalDeclareError(f"Circuit de validation du module {module.titre} : {raison}")
        if circuit.table in circuits:
            raise DroitMalDeclareError(
                f"Les modules {circuits[circuit.table].titre} et {module.titre} donnent un circuit "
                f"à la même table, « {circuit.table} »."
            )
        circuits[circuit.table] = circuit
    return circuits


def _defaut(circuit: Circuit, droits: Catalogue) -> str:
    """Cherche ce qui ne va pas dans un circuit.

    Args:
        circuit: Le circuit.
        droits: Les droits déclarés.

    Returns:
        La raison du refus, ou un texte vide.
    """
    for nom in (
        circuit.lire,
        circuit.modifier,
        circuit.ajouter or circuit.modifier,
        circuit.regler,
        circuit.rouvrir,
    ):
        if nom not in droits:
            return f"aucun module ne déclare le droit « {nom} »."
    for nom in (circuit.regler, circuit.rouvrir):
        if not droits[nom].sensible:
            return f"le droit « {nom} » doit être déclaré avec « sensible=True »."
    reserves = {droit.champ for droit in droits.values() if droit.champ}
    if circuit.somme and (circuit.montant or not circuit.libelle_somme):
        return (
            "« somme » complète une liste de choix : donnez aussi « choix » et « libelle_somme »."
        )
    for champ in filter(None, (circuit.nom, circuit.champ, circuit.somme)):
        if champ not in cast("type[Modele]", circuit.modele).__mapper__.columns:
            return f"la table « {circuit.table} » n'a pas de champ « {champ} »."
        if f"{circuit.table}.{champ}" in reserves:
            return f"le champ « {champ} » est réservé, et serait montré à tous ceux qui décident."
    if circuit.documents and circuit.fichiers is None:
        return "« documents » demande aussi « fichiers », la table des fichiers du module."
    # Le contrôle du démarrage ne cherche un verrou que sur cette table-là.
    attendue = PREFIXE + circuit.table
    fichiers = cast("type[Modele] | None", circuit.fichiers)
    if fichiers is not None and fichiers.__tablename__ != attendue:
        return f"« fichiers » doit être la table « {attendue} »."
    for champ in circuit.documents:
        if f"{circuit.table}.{champ}" not in DECLARES:
            return f"le module ne reçoit pas de fichiers dans un champ « {champ} »."
        if f"{circuit.table}.{champ}" in reserves:
            return f"le document « {champ} » est réservé : qui décide ne pourrait pas l'ouvrir."
    colonnes = cast("type[Modele]", circuit.modele).__mapper__.columns
    if colonnes[circuit.nom].nullable:
        return f"le champ « {circuit.nom} » peut rester vide, et ne nommerait pas l'élément."
    if circuit.choix and not isinstance(colonnes[circuit.champ].type, sa.String):
        return f"le champ « {circuit.champ} » a une liste de choix, mais n'est pas un texte."
    somme = circuit.champ if circuit.montant else circuit.somme
    # « Float » est aussi un « Numeric » : une somme à virgule flottante serait arrondie.
    if somme and (
        not isinstance(colonnes[somme].type, sa.Numeric)
        or isinstance(colonnes[somme].type, sa.Float)
    ):
        return f"le champ « {somme} » n'est pas une somme d'argent (« Numeric »)." + (
            " Pour une liste de choix, donnez « choix »." if circuit.montant else ""
        )
    return ""
