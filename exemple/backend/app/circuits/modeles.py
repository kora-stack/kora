"""Tables des circuits de validation, vues par le code. Les migrations 0012 et 0014 les créent."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.base.modeles import DuClient, Modele, Suivie

_Heure = sa.DateTime(timezone=True)


class VersionDuCircuit(Suivie, DuClient, Modele):
    """Un circuit, tel que l'administrateur l'a réglé un jour. La plus récente est en vigueur.

    Aucune ne se modifie ni ne s'efface : « ajoute_le » et « ajoute_par » disent qui l'a réglé.

    Attributes:
        module: Table du module, comme « depenses ».
        numero: 1 pour la première.
        regles: Ses tranches, écrites par « regles.ecrire ».
    """

    __tablename__ = "circuits_de_validation"

    module: Mapped[str]
    numero: Mapped[int]
    regles: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class Demande(DuClient, Modele):
    """Un élément envoyé pour validation, une fois. Renvoyé puis corrigé, il en a une seconde.

    PostgreSQL la fait avancer quand une décision s'ajoute. Le code ne la modifie jamais.

    Attributes:
        module: Table du module.
        element_id: L'élément.
        nom: Son nom à l'envoi.
        circuit_id: Version du circuit suivie.
        etapes: Ses étapes, recopiées à l'envoi : changer le circuit ne les change plus.
        valeur: Montant ou choix qui les a désignées, en texte.
        montant: Si un choix et une somme les ont désignées, cette somme. « valeur » est le choix.
            None aussi si l'élément n'en a pas et que ses étapes n'en dépendent pas.
        etat: « a_valider », « validee », « refusee », « renvoyee », « reprise » ou « rouverte ».
        etape: Numéro de l'étape en cours, ou de la dernière. 1 pour la première.
        ajoute_par: Qui a ajouté l'élément. None si c'est l'application.
        auteurs: Qui l'a ajouté, modifié ou envoyé. PostgreSQL le lit dans le journal d'audit.
        envoyee_le: Date de l'envoi.
        envoyee_par: Qui l'a envoyé.
    """

    __tablename__ = "demandes_de_validation"

    module: Mapped[str]
    element_id: Mapped[UUID]
    nom: Mapped[str]
    circuit_id: Mapped[UUID]
    etapes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    valeur: Mapped[str]
    montant: Mapped[Decimal | None] = mapped_column(sa.Numeric)
    etat: Mapped[str] = mapped_column(server_default=sa.FetchedValue())
    etape: Mapped[int] = mapped_column(server_default=sa.FetchedValue())
    ajoute_par: Mapped[UUID | None] = mapped_column(server_default=sa.FetchedValue())
    auteurs: Mapped[list[UUID]] = mapped_column(ARRAY(sa.Uuid), server_default=sa.FetchedValue())
    envoyee_le: Mapped[datetime] = mapped_column(_Heure, server_default=sa.FetchedValue())
    envoyee_par: Mapped[UUID | None] = mapped_column(server_default=sa.FetchedValue())


class Decision(DuClient, Modele):
    """Ce qu'une personne a décidé sur une demande. Rien ne la modifie ni ne l'efface.

    Attributes:
        demande_id: La demande.
        element_id: L'élément. PostgreSQL le recopie de la demande, comme « nom ».
        nom: Le nom de l'élément, pour le journal. L'identifiant de la demande, si ce nom est
            personnel : une décision ne s'efface pas.
        etape: L'étape où elle a décidé.
        geste: « valide », « renvoie », « refuse », « reprend » ou « rouvre ».
        motif: Pourquoi. Obligatoire pour renvoyer, refuser et rouvrir.
        candidats: Qui pouvait décider ce jour-là, quand elle a décidé sur sa propre saisie.
        le: Date de la décision.
        par: La personne. PostgreSQL l'écrit : on ne signe pas du nom d'un autre.
        a_la_place_de: Personne absente qu'elle remplaçait. None si l'étape la désigne elle-même.
    """

    __tablename__ = "decisions_de_validation"

    demande_id: Mapped[UUID]
    element_id: Mapped[UUID] = mapped_column(server_default=sa.FetchedValue())
    nom: Mapped[str] = mapped_column(server_default=sa.FetchedValue())
    etape: Mapped[int]
    geste: Mapped[str]
    motif: Mapped[str | None]
    candidats: Mapped[list[UUID] | None] = mapped_column(ARRAY(sa.Uuid))
    le: Mapped[datetime] = mapped_column(_Heure, server_default=sa.FetchedValue())
    par: Mapped[UUID | None]
    a_la_place_de: Mapped[UUID | None]


class Remplacement(Suivie, DuClient, Modele):
    """Une personne qui décide à la place d'une autre, pendant son absence.

    Aucun ne se modifie : on le retire, puis on en ajoute un autre.

    Attributes:
        absent_id: Personne absente.
        remplacant_id: Personne qui décide à sa place.
        du: Premier moment.
        jusqu_a: Moment où cela s'arrête, exclu.
    """

    __tablename__ = "remplacements"

    absent_id: Mapped[UUID]
    remplacant_id: Mapped[UUID]
    du: Mapped[datetime] = mapped_column(_Heure)
    jusqu_a: Mapped[datetime] = mapped_column(_Heure)
