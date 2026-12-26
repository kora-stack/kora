"""Ce que la copie de secours d'un client contient, et le temps qu'elle vaut.

Elle ne contient ni mot de passe, ni secret d'un téléphone, ni jeton : la lire ne
permet pas de se connecter. Elle est rangée et chiffrée par « fichiers ».
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from app import horloge
from app.droits.politique import RoleCree

ALERTE = timedelta(hours=24)
"""Âge à partir duquel l'administrateur est prévenu."""
LIMITE = timedelta(days=7)
"""Âge à partir duquel la copie ne sert plus : trop de droits ont pu changer. C'est
aussi la plus longue durée d'une session."""
_AVANCE = timedelta(minutes=5)
"""Écart admis si l'horloge du serveur a été reculée depuis l'écriture."""


class CopieRefuseeError(Exception):
    """Une copie ne peut pas servir : tout est alors refusé.

    Le message dit pourquoi, sans rien de son contenu ; il peut aller au journal.
    """


@dataclass(frozen=True, slots=True)
class SessionCopiee:
    """Une personne connectée, telle que la copie la garde.

    Attributes:
        id: Identifiant de la session dans la base.
        empreinte: Empreinte du jeton du navigateur, en hexadécimal.
        compte: Identifiant du compte.
        email: Adresse e-mail, pour dire à la personne qui elle est.
        nom: Son nom, pour la même raison.
        roles: Clés de ses rôles (« Compte.roles »).
        double_active: Vrai si la double authentification est en place.
        cree_le: Date de la connexion.
        vue_le: Date de la dernière demande.
        preuve_le: Date où le mot de passe a été donné pour la dernière fois.
    """

    id: UUID
    empreinte: str
    compte: UUID
    email: str
    nom: str
    roles: tuple[str, ...]
    double_active: bool
    cree_le: datetime
    vue_le: datetime
    preuve_le: datetime


@dataclass(frozen=True, slots=True)
class Copie:
    """Sessions et droits d'un client, à un moment donné.

    Attributes:
        client: Identifiant du client.
        nom: Son nom court, comme « acme » : il se lit dans l'adresse visitée.
        ecrite_le: Date de l'écriture.
        version: Numéro des droits (« Politique.version »).
        roles: Rôles créés par le client. Les rôles fournis sont dans le code.
        sessions: Personnes connectées. Celles qui attendent encore le code du
            téléphone n'y sont pas.
        fermees: Sessions fermées pendant une panne, à fermer aussi dans la base à son
            retour.
    """

    client: UUID
    nom: str
    ecrite_le: datetime
    version: int
    roles: tuple[RoleCree, ...]
    sessions: tuple[SessionCopiee, ...]
    fermees: tuple[UUID, ...] = ()

    @property
    def vieille(self) -> bool:
        """Dit si l'administrateur doit être prévenu.

        Returns:
            Vrai après plus de 24 heures. La copie sert encore, jusqu'à LIMITE.
        """
        return horloge.maintenant() - self.ecrite_le > ALERTE

    def garde_les_acces_de(self, ancienne: Copie) -> bool:
        """Dit si une copie plus ancienne peut encore servir à la place de celle-ci.

        Args:
            ancienne: Copie du même client.

        Returns:
            Faux si une session a été fermée, ou si un rôle ou un droit a changé depuis :
            l'ancienne ouvrirait ce qui ne doit plus l'être. Vrai s'il n'y a de nouveau que
            des connexions ou de l'activité.
        """
        return (
            (self.nom, self.version, self.roles) == (ancienne.nom, ancienne.version, ancienne.roles)
        ) and {_acces(session) for session in ancienne.sessions} <= {
            _acces(session) for session in self.sessions
        }

    def exiger_l_age(self) -> None:
        """Refuse une copie trop vieille. À appeler à chaque usage : elle vieillit.

        Raises:
            CopieRefuseeError: Elle a plus de 7 jours, ou sa date est dans le futur.
        """
        age = horloge.maintenant() - self.ecrite_le
        if age > LIMITE:
            raise CopieRefuseeError(f"la copie a plus de {LIMITE.days} jours")
        if age < -_AVANCE:
            raise CopieRefuseeError("la copie est datée du futur ; vérifiez l'heure du serveur")


def _acces(session: SessionCopiee) -> SessionCopiee:
    """Retire d'une session ce qui change sans rien ouvrir ni fermer.

    Args:
        session: La session.

    Returns:
        La même, sans son activité ni l'heure du dernier mot de passe.
    """
    return replace(session, vue_le=session.cree_le, preuve_le=session.cree_le)
