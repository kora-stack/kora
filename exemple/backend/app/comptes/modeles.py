"""Tables des comptes, vues par le code. Les migrations 0002 à 0004, 0006 et 0021 les créent."""

import uuid
from datetime import datetime
from typing import cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import (
    Mapped,
    column_property,
    mapped_column,
    query_expression,
    relationship,
)

from app.base.modeles import DuClient, Modele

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


class RoleDuCompte(DuClient, Modele):
    """Un rôle d'une personne. Elle en a au moins un ; leurs droits s'ajoutent.

    « gestion.donner_les_roles » les change ; « Compte.roles » les donne.

    Attributes:
        compte_id: La personne.
        role: Clé d'un rôle fourni (« app.droits.modeles.ROLES »), ou None.
        role_id: Rôle créé par le client, ou None. Toujours l'un des deux, et un seul.
        cle: Clé du rôle, fourni ou créé, telle que « app.droits » l'emploie. PostgreSQL l'écrit.
    """

    __tablename__ = "roles_des_comptes"

    compte_id: Mapped[uuid.UUID]
    role: Mapped[str | None]
    role_id: Mapped[uuid.UUID | None]
    cle: Mapped[str] = mapped_column(sa.Computed("coalesce(role, role_id::text)"))


class Compte(DuClient, Modele):
    """Une personne qui peut se connecter chez un client.

    Un compte se désactive et ne s'efface pas : l'historique garde ainsi un nom.

    Attributes:
        email: Adresse, telle que « normaliser_email » la rend. Unique chez le client.
        nom: Nom de la personne. Vide tant qu'elle n'a pas employé son lien.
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
        roles: Clés de ses rôles, dans l'ordre où il les a reçus, telles que
            « app.droits.politique » les attend. Lues avec le compte ; les changer ici ne
            change rien dans la base.
    """

    __tablename__ = "comptes"

    # Répété de « DuClient » : « roles » s'en sert plus bas.
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7, sort_order=-1)
    email: Mapped[str]
    nom: Mapped[str] = mapped_column(default="")
    mot_de_passe: Mapped[str | None]
    secret_du_code: Mapped[bytes | None]
    secret_propose: Mapped[bytes | None]
    dernier_pas: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    actif: Mapped[bool] = mapped_column(default=True)
    cree_le: Mapped[datetime] = mapped_column(_Heure)
    # Dans la même requête que le compte : chaque demande d'une page en a besoin.
    roles: Mapped[list[str]] = column_property(
        # « ARRAY » annonce une suite, et rend une liste.
        cast(
            "sa.ColumnElement[list[str]]",
            sa.func.array(
                sa.select(RoleDuCompte.cle)
                .where(RoleDuCompte.compte_id == id)
                .correlate_except(RoleDuCompte)
                .order_by(RoleDuCompte.id)
                .scalar_subquery(),
                type_=ARRAY(sa.Text),
            ),
        ),
        expire_on_flush=False,
    )

    @hybrid_property
    def appellation(self) -> str:
        """Nomme la personne, là où un nom doit se montrer.

        À lire au lieu de « nom », vide pour une personne invitée qui n'est pas encore venue. Dans
        une requête, « Compte.appellation » donne la même chose : à choisir, à trier ou à grouper.
        Les pages suivent la même règle, avec « nomDe » (frontend/src/lib/personnes.ts).

        Returns:
            Son nom, sinon ce qui l'identifie : son adresse. Jamais vide.

        Example:
            Les noms de comptes, dans l'ordre alphabétique::

                sa.select(Compte.appellation).order_by(sa.func.lower(Compte.appellation))
        """
        return self.nom or self.email

    @appellation.inplace.expression
    @classmethod
    def _appellation_en_sql(cls) -> sa.ColumnElement[str]:
        """Écrit la même règle pour PostgreSQL.

        Returns:
            L'expression. Nulle pour un compte absent d'une jointure externe.
        """
        # '' écrit en toutes lettres : un paramètre serait neuf à chaque lecture, et PostgreSQL ne
        # verrait plus la même expression dans « select » et dans « group by ».
        return sa.func.coalesce(sa.func.nullif(cls.nom, sa.literal_column("''")), cls.email)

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


class Cle(DuClient, Modele):
    """Une clé d'accès, qui remplace le mot de passe et le code du téléphone.

    L'appareil garde le secret ; rien ici ne permet de se connecter à sa place.

    Attributes:
        compte_id: Compte à qui elle sert.
        identifiant: Numéro que l'appareil lui a donné. Unique chez le client.
        publique: Moitié publique de la clé, avec le modèle de l'appareil et ce numéro, telle que
            la norme WebAuthn l'écrit.
        compteur: Dernier nombre annoncé par l'appareil, qui avance à chaque signature. Toujours
            zéro pour une clé partagée entre plusieurs appareils.
        dernier_defi: Date du dernier défi accepté, en microsecondes. Un défi de cette date ou
            d'avant est refusé : chacun ne sert qu'une fois.
        nom: Nom donné par la personne.
        domaine: Nom du serveur où elle a été créée. Elle ne marche pas à une autre adresse.
        cree_le: Date de création.
        employee_le: Date de la dernière utilisation, ou None.
    """

    __tablename__ = "cles_d_acces"

    compte_id: Mapped[uuid.UUID]
    identifiant: Mapped[bytes]
    publique: Mapped[bytes]
    compteur: Mapped[int] = mapped_column(sa.BigInteger)
    dernier_defi: Mapped[int] = mapped_column(sa.BigInteger)
    nom: Mapped[str]
    domaine: Mapped[str]
    cree_le: Mapped[datetime] = mapped_column(_Heure)
    employee_le: Mapped[datetime | None] = mapped_column(_Heure)


class Echecs(DuClient, Modele):
    """Essais de connexion ratés, comptés par « limites ».

    Attributes:
        sorte: « compte », « paire » (compte et adresse ensemble) ou « adresse ». « oubli »,
            « oubli_adresse » et « oubli_jour » comptent les liens demandés par « Mot de passe
            oublié ? ».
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
