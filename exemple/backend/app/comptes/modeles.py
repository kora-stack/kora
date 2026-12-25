"""Tables des comptes, vues par le code. Les migrations 0002 à 0004 les créent."""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship

from app.base.modeles import DuClient, Modele
from app.droits.modeles import ROLES

_Heure = sa.DateTime(timezone=True)


def normaliser_email(email: str) -> str:
    """Écrit une adresse e-mail comme la table des comptes la garde.

    Args:
        email: Adresse saisie.

    Returns:
        L'adresse sans espace autour, en minuscules : « Awa@Exemple.ci » et
        « awa@exemple.ci » sont le même compte.
    """
    return email.strip().lower()


class Compte(DuClient, Modele):
    """Une personne qui peut se connecter chez un client.

    Un compte se désactive et ne s'efface pas : l'historique garde ainsi un nom.

    Attributes:
        email: Adresse, telle que « normaliser_email » la rend. Unique chez le client.
        nom: Nom de la personne. Vide tant qu'elle n'a pas employé son lien.
        role: Clé d'un rôle fourni (« app.droits.modeles.ROLES »), ou None.
        role_id: Rôle créé par le client, ou None. Un compte a toujours l'un des deux, et
            un seul ; « donner_le_role » s'en occupe.
        mot_de_passe: Empreinte rendue par « motdepasse.empreinte ». None tant que la
            personne n'a pas choisi de mot de passe : elle ne peut pas se connecter.
        secret_du_code: Secret partagé avec le téléphone, chiffré. None si la double
            authentification n'est pas active.
        secret_propose: Secret d'un téléphone en cours de réglage, chiffré. Il remplace
            le précédent quand un premier code le confirme.
        dernier_pas: Période de 30 secondes du dernier code accepté. Un code de cette
            période ou d'avant est refusé : chacun ne sert qu'une fois.
        actif: Faux pour un compte désactivé.
        cree_le: Date de création.
    """

    __tablename__ = "comptes"

    email: Mapped[str]
    nom: Mapped[str] = mapped_column(default="")
    role: Mapped[str | None]
    role_id: Mapped[uuid.UUID | None]
    mot_de_passe: Mapped[str | None]
    secret_du_code: Mapped[bytes | None]
    secret_propose: Mapped[bytes | None]
    dernier_pas: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    actif: Mapped[bool] = mapped_column(default=True)
    cree_le: Mapped[datetime] = mapped_column(_Heure)

    # Vrai pour un compte lu dans une copie de secours, qui ne porte pas le secret. Sans
    # annotation : SQLAlchemy y verrait une colonne.
    double_sans_secret = False

    @property
    def double_active(self) -> bool:
        """Dit si la double authentification est en place.

        Returns:
            Vrai si le compte a un téléphone réglé, même quand la base manque.
        """
        return self.secret_du_code is not None or self.double_sans_secret

    @property
    def cle_du_role(self) -> str:
        """Désigne le rôle du compte, fourni ou créé par le client.

        Returns:
            La clé que « app.droits.politique » attend.
        """
        return self.role if self.role is not None else str(self.role_id)

    def donner_le_role(self, cle: str) -> None:
        """Change le rôle du compte.

        Args:
            cle: Clé d'un rôle qui existe chez le client.
        """
        fourni = cle in ROLES
        self.role = cle if fourni else None
        self.role_id = None if fourni else uuid.UUID(cle)


class SessionOuverte(DuClient, Modele):
    """Un navigateur où une personne s'est connectée.

    À ne pas confondre avec la session de SQLAlchemy, qui parle à la base.

    Attributes:
        compte_id: Compte connecté.
        jeton: Empreinte du jeton que le navigateur présente.
        complete: Faux si le mot de passe est bon et le code encore attendu.
        cree_le: Date de la connexion.
        vue_le: Date de la dernière demande, à une minute près.
        preuve_le: Date où le mot de passe a été donné pour la dernière fois.
        adresse: Adresse du visiteur à la connexion.
        navigateur: Navigateur annoncé à la connexion.
        compte: Le compte. « sessions.retrouver » le remplit ; ailleurs, le lire est
            une erreur.
        version_des_droits: Numéro des droits du client au moment de la lecture. Rempli
            par « sessions.retrouver » lui aussi, None ailleurs.
    """

    __tablename__ = "sessions"
    __table_args__ = (
        sa.ForeignKeyConstraint(["tenant_id", "compte_id"], ["comptes.tenant_id", "comptes.id"]),
    )

    compte_id: Mapped[uuid.UUID]
    jeton: Mapped[bytes]
    complete: Mapped[bool]
    cree_le: Mapped[datetime] = mapped_column(_Heure)
    vue_le: Mapped[datetime] = mapped_column(_Heure)
    preuve_le: Mapped[datetime] = mapped_column(_Heure)
    adresse: Mapped[str]
    navigateur: Mapped[str]

    compte: Mapped[Compte] = relationship(viewonly=True, lazy="raise")
    version_des_droits: Mapped[int | None] = query_expression()


class Lien(DuClient, Modele):
    """Un lien qui permet de choisir son mot de passe, une seule fois.

    Attributes:
        compte_id: Compte à qui le lien est destiné.
        jeton: Empreinte du jeton contenu dans le lien.
        expire_le: Fin de validité.
        employe_le: Date d'emploi, ou None. Un lien remplacé par un autre est effacé.
    """

    __tablename__ = "liens"

    compte_id: Mapped[uuid.UUID]
    jeton: Mapped[bytes]
    expire_le: Mapped[datetime] = mapped_column(_Heure)
    employe_le: Mapped[datetime | None] = mapped_column(_Heure)


class CodeDeSecours(DuClient, Modele):
    """Un code qui remplace celui du téléphone perdu, une seule fois.

    Attributes:
        compte_id: Compte à qui il sert.
        empreinte: Empreinte du code.
        employe_le: Date d'emploi, ou None.
    """

    __tablename__ = "codes_de_secours"

    compte_id: Mapped[uuid.UUID]
    empreinte: Mapped[bytes]
    employe_le: Mapped[datetime | None] = mapped_column(_Heure)


class Echecs(DuClient, Modele):
    """Essais de connexion ratés, comptés par « limites ».

    Attributes:
        sorte: « compte », « paire » (compte et adresse ensemble) ou « adresse ».
        cible: Empreinte de ce qui est compté. L'e-mail saisi n'y est pas lisible :
            c'est parfois un mot de passe tapé dans la mauvaise case.
        nombre: Essais ratés.
        depuis: Date du premier.
        dernier_le: Date du dernier.
        libre_le: Date du prochain essai permis, ou None s'il l'est déjà.
    """

    __tablename__ = "echecs_de_connexion"

    sorte: Mapped[str]
    cible: Mapped[bytes]
    nombre: Mapped[int]
    depuis: Mapped[datetime] = mapped_column(_Heure)
    dernier_le: Mapped[datetime] = mapped_column(_Heure)
    libre_le: Mapped[datetime | None] = mapped_column(_Heure)


class Envoi(DuClient, Modele):
    """Un envoi déjà fait par une page, avec sa réponse. « app.comptes.envois » s'en sert.

    Attributes:
        compte_id: Compte de la personne. Elle seule peut retrouver la réponse.
        cle: Numéro donné par la page.
        demande: Empreinte de ce qui était demandé.
        reponse: La réponse, en JSON.
        cree_le: Date de l'envoi. Il est effacé 24 heures plus tard.
    """

    __tablename__ = "envois"

    compte_id: Mapped[uuid.UUID]
    cle: Mapped[uuid.UUID]
    demande: Mapped[str]
    reponse: Mapped[str | None]
    cree_le: Mapped[datetime] = mapped_column(_Heure)
