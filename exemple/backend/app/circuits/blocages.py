"""Blocages : une étape que personne ne pourrait valider, et les demandes qui y sont déjà.

« Seule Awa peut valider cette étape, et elle saisit aussi : ses demandes resteraient bloquées. »
Rien n'est interdit : l'application prévient, et la personne règle le circuit, un rôle ou un compte.

Example:
    ::

        for prevue in await prevoir(session, circuit, droits):
            print(prevue.etape, prevue.auteurs)  # « Direction », et personne ou ceux qui bloquent
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby
from operator import attrgetter
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.verrous import A_VALIDER
from app.circuits.attente import MAXIMUM, visible
from app.circuits.circuit import Circuit
from app.circuits.demandes import connaitre, en_vigueur, examiner_ensemble
from app.circuits.modeles import Demande
from app.circuits.regles import PLAFOND, Etape, Valeur, lire, trouver_les_bloques
from app.comptes.modeles import Compte, RoleDuCompte
from app.droits.politique import Politique


@dataclass(frozen=True, slots=True)
class EtapeBloquee:
    """Une étape où des demandes attendraient pour toujours.

    Attributes:
        circuit: Le circuit du module.
        etape: Son nom, comme « Direction ».
        auteurs: Personnes dont la saisie resterait bloquée. Vide : personne ne peut valider, qui
            que soit l'auteur.
        partis: Personnes que l'étape nomme, et qui ne peuvent pas se connecter.
    """

    circuit: Circuit
    etape: str
    auteurs: tuple[UUID, ...]
    partis: tuple[UUID, ...]


async def prevoir(session: AsyncSession, circuit: Circuit, droits: Politique) -> list[EtapeBloquee]:
    """Cherche les étapes du circuit en vigueur que personne ne pourrait valider.

    Un remplacement n'y change rien : il finit, et ne vaut pas pour la saisie de l'absent.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.

    Returns:
        Les étapes, dans l'ordre du circuit. La même étape dans deux limites n'y est qu'une fois.
    """
    version = await en_vigueur(session, circuit.table)
    if version is None:
        return []
    # Le pire montant de chaque limite : une règle « jusqu'à 50 000 » ne débloque pas au-delà.
    # La même étape dans deux limites ne s'examine deux fois que si le montant y change la réponse.
    etapes: dict[tuple[Etape, Valeur], None] = {
        (
            etape,
            tranche.jusqu_a or Decimal("Infinity") if etape.sa_saisie == PLAFOND else "",
        ): None
        for tranche in lire(version.regles)
        # Un choix que le module n'a plus ne sert à aucun envoi.
        if circuit.montant == (tranche.valeur is None)
        and (tranche.valeur is None or tranche.valeur in circuit.choix)
        for etape in tranche.etapes
    }
    # Qui ajoute peut envoyer ce qu'il a ajouté, même sans pouvoir le modifier.
    saisir = {circuit.modifier, circuit.ajouter or circuit.modifier}
    qui_saisit = {
        cle for cle in droits.cles() if any(droits.permet((cle,), droit) for droit in saisir)
    }
    cites = {role for etape, _ in etapes for role in etape.roles}
    nommes = {compte for etape, _ in etapes for compte in etape.comptes}
    presents = await session.scalars(
        sa.select(Compte.id).where(
            Compte.actif,
            Compte.mot_de_passe.is_not(None),
            sa.or_(
                Compte.id.in_(nommes),
                Compte.id.in_(
                    sa.select(RoleDuCompte.compte_id).where(
                        RoleDuCompte.cle.in_(qui_saisit | cites)
                    )
                ),
            ),
        )
    )
    personnes = (await connaitre(session, circuit, droits, {*presents})).values()
    auteurs = [personne for personne in personnes if not personne.roles.isdisjoint(qui_saisit)]
    connus = {personne.compte for personne in personnes}
    trouvees: list[EtapeBloquee] = []
    for etape, valeur in etapes:
        bloques = trouver_les_bloques(etape, valeur, personnes, auteurs)
        if bloques is None:
            continue
        partis = tuple(compte for compte in etape.comptes if compte not in connus)
        trouvee = EtapeBloquee(circuit, etape.nom, tuple(sorted(bloques)), partis)
        if trouvee not in trouvees:
            trouvees.append(trouvee)
    return trouvees


async def trouver(
    session: AsyncSession, circuits: Iterable[Circuit], droits: Politique
) -> list[Demande]:
    """Cherche les demandes en cours sur lesquelles personne ne peut décider aujourd'hui.

    Args:
        session: Session de la base.
        circuits: Les circuits où chercher.
        droits: Droits des rôles du client.

    Returns:
        Les demandes, la plus ancienne d'abord, parmi les « MAXIMUM » plus anciennes en cours. Qui
        les montre doit encore écarter celles que la personne ne voit pas : « garder_les_visibles ».
    """
    par_table = {circuit.table: circuit for circuit in circuits}
    lues = await session.scalars(
        sa.select(Demande)
        .where(Demande.etat == A_VALIDER, Demande.module.in_(par_table))
        .order_by(Demande.envoyee_le, Demande.id)
        .limit(MAXIMUM)
    )
    module = attrgetter("module")
    bloquees: list[Demande] = []
    for table, groupe in groupby(sorted(lues, key=module), key=module):
        demandes = [*groupe]
        examens = await examiner_ensemble(session, par_table[table], droits, demandes)
        bloquees += [
            demande
            for demande, examen in zip(demandes, examens, strict=True)
            if not examen.decideurs()
        ]
    return sorted(bloquees, key=lambda demande: (demande.envoyee_le, demande.id))


async def garder_les_visibles(
    session: AsyncSession, lisibles: Collection[Circuit], demandes: Collection[Demande]
) -> list[Demande]:
    """Ne garde que les demandes dont la personne voit l'élément.

    Args:
        session: Session de la base, avec les limites de la personne.
        lisibles: Circuits dont elle a le droit de lire les éléments.
        demandes: Les demandes.

    Returns:
        Celles qui restent, dans le même ordre.
    """
    if not lisibles or not demandes:
        return []
    vues = {
        *await session.scalars(
            sa.select(Demande.id).where(
                Demande.id.in_([demande.id for demande in demandes]),
                sa.or_(*(visible(circuit) for circuit in lisibles)),
            )
        )
    }
    return [demande for demande in demandes if demande.id in vues]
