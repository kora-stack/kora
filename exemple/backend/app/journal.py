"""Filtres du journal des demandes, celui qu'écrit uvicorn.

Ils ont leur module : avec « kora dev », le processus relancé les cherche par leur nom, et
ne trouverait pas ce qui est défini dans app/__main__.py.
"""

import logging


class SansRecherche(logging.Filter):
    """Retire du journal des demandes ce qui suit « ? » dans l'adresse.

    On y trouve ce que les gens cherchent, souvent le nom ou l'e-mail de quelqu'un.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Raccourcit l'adresse d'une demande.

        Args:
            record: Ligne d'uvicorn. Ses arguments sont le visiteur, la méthode, l'adresse,
                la version de HTTP et le code rendu.

        Returns:
            Toujours vrai : la ligne s'écrit.
        """
        if isinstance(record.args, tuple) and len(record.args) == 5:
            visiteur, methode, adresse, *reste = record.args
            record.args = (visiteur, methode, str(adresse).partition("?")[0], *reste)
        return True


class SansReleves(logging.Filter):
    """Écarte du journal les lectures réussies de « /api/etat ».

    La page de bienvenue en fait une toutes les cinq secondes : elles noieraient, dans le
    terminal, les demandes du développeur.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Dit si la ligne d'une demande doit s'écrire.

        Args:
            record: Ligne d'uvicorn. Ses arguments sont le visiteur, la méthode, l'adresse,
                la version de HTTP et le code rendu.

        Returns:
            Faux pour une lecture réussie de l'état, vrai pour tout le reste.
        """
        if isinstance(record.args, tuple) and len(record.args) == 5:
            _, _, adresse, _, code = record.args
            return (adresse, code) != ("/api/etat", 200)
        return True
