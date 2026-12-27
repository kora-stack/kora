"""Verrou d'un élément qui suit un circuit de validation.

PostgreSQL le tient (app/circuits/tables.py) : une dépense envoyée ne change plus, même par une
requête écrite à la main. Ce fichier donne au refus de la base une phrase pour la personne.
"""

from sqlalchemy.exc import SQLAlchemyError

VERROUILLE = "KO409"
"""Code de l'erreur que lève PostgreSQL. Le détail dit où en est la demande."""

A_VALIDER = "a_valider"
VALIDEE = "validee"
REFUSEE = "refusee"
RENVOYEE = "renvoyee"
REPRISE = "reprise"
ROUVERTE = "rouverte"

EN_PLACE = (A_VALIDER, VALIDEE, REFUSEE)
"""États d'une demande qui verrouillent son élément. Les autres le rendent à qui le prépare."""

DEPASSEE = "depassee"
"""Détail de l'erreur quand c'est une décision que la base refuse, et non un changement."""

_PHRASES = {
    A_VALIDER: "Cet élément attend une validation : il ne change plus d'ici là.",
    VALIDEE: "Cet élément est validé : il ne change plus.",
    REFUSEE: "Cet élément a été refusé : il ne change plus.",
}


class VerrouilleError(Exception):
    """Une personne change un élément que son circuit de validation protège.

    L'API répond 409 avec ce message, et rien n'est enregistré.

    Attributes:
        etat: Où en est la demande : « a_valider », « validee » ou « refusee ». « depassee » si
            la décision elle-même n'était plus possible.
    """

    def __init__(self, etat: str) -> None:
        """Explique le refus.

        Args:
            etat: Où en est la demande.
        """
        super().__init__(_PHRASES.get(etat, "Cette demande a changé entre-temps."))
        self.etat = etat


def refus_du_verrou(erreur: SQLAlchemyError) -> VerrouilleError | None:
    """Reconnaît le refus du verrou (app/circuits/tables.py).

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        Le refus, prêt à montrer, ou None si l'erreur dit autre chose.
    """
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    if getattr(origine, "sqlstate", None) != VERROUILLE:
        return None
    return VerrouilleError(str(getattr(origine, "detail", "")))
