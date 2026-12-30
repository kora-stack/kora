"""Essai d'un circuit, avant de l'enregistrer.

« Une dépense de 150 000 F de Koffi passerait par : Comptabilité, puis Mariam. »
"""

from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.circuits.circuit import Circuit
from app.circuits.demandes import controler_le_circuit, examiner_ensemble
from app.circuits.modeles import Demande
from app.circuits.regles import Regles, Valeur, choisir, ecrire_les_etapes, exiger_la_somme
from app.droits.politique import Politique
from app.saisie import Controle


async def essayer(
    session: AsyncSession,
    circuit: Circuit,
    droits: Politique,
    regles: Regles,
    valeur: str,
    auteur: UUID,
    montant: Decimal | None = None,
) -> list[tuple[str, list[UUID]]]:
    """Dit par qui passerait un élément. N'enregistre rien.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        regles: Les règles à essayer, enregistrées ou non.
        valeur: Un montant ou l'un des choix, en texte.
        auteur: Personne qui saisirait l'élément, et l'enverrait.
        montant: Sa somme, si le circuit suit un choix et une somme. None pour un élément qui n'en
            a pas.

    Returns:
        Pour chaque étape, son nom et les comptes qui pourraient décider. Aucun : la demande y
        resterait bloquée.

    Raises:
        SaisieRefuseeError: Les règles ne conviennent pas, ou ne disent rien de cette valeur.
    """
    await controler_le_circuit(session, circuit, regles)
    controle = Controle()
    lue = _lire_la_valeur(controle, circuit, valeur)
    if circuit.somme and montant is None and exiger_la_somme(regles, valeur):
        controle.refuser("montant", "Remplissez-le : pour ce choix, il dit qui valide.")
    elif montant is not None and not circuit.somme:
        controle.refuser("montant", "Ce circuit ne suit pas une somme en plus.")
    controle.argent("montant", montant)
    controle.finir()
    etapes = choisir(regles, lue, montant)
    if etapes is None:
        controle.refuser("valeur", "Ce circuit ne dit pas qui valide ce choix.")
    controle.finir()
    # Jamais ajoutées à la session : la base ne les voit pas.
    demandes = [
        Demande(
            etapes=ecrire_les_etapes(etapes or ()),
            etape=numero,
            valeur=str(lue),
            montant=montant,
            ajoute_par=auteur,
            envoyee_par=auteur,
            auteurs=[auteur],
        )
        for numero, _ in enumerate(etapes or (), start=1)
    ]
    examens = await examiner_ensemble(session, circuit, droits, demandes)
    return [(examen.etape.nom, examen.decideurs()) for examen in examens]


def _lire_la_valeur(controle: Controle, circuit: Circuit, valeur: str) -> Valeur:
    """Lit ce qui choisirait les étapes.

    Args:
        controle: Reçoit les refus.
        circuit: Le circuit du module.
        valeur: Ce qui a été saisi.

    Returns:
        Le montant, ou le choix.
    """
    if not circuit.montant:
        return valeur
    try:
        montant = Decimal(valeur)
    except InvalidOperation:
        montant = Decimal("nan")
    if not montant.is_finite():
        controle.refuser("valeur", "Un nombre est attendu.")
        return Decimal(0)
    return controle.argent("valeur", montant)
