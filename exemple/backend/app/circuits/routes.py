"""Routes des circuits de validation, décrites dans contrats/validation.yaml.

Elles servent à tous les modules qui suivent un circuit. Un élément qu'une personne ne peut pas voir
n'existe pas pour elle, et ses demandes non plus.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Annotated, cast
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, FastAPI, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.client import SessionDuClient
from app.base.listes import PAR_PAGE, Nombre, Page, compter_les_pages, lire_page
from app.base.modeles import Jetable
from app.base.portees import EQUIPE, SIENNES, Portee, dans_la_portee
from app.base.recherche import contient, sans_accent
from app.base.verrous import A_VALIDER, EN_PLACE
from app.circuits import attente, blocages, demandes, essai, remplacants
from app.circuits.circuit import Circuit, Circuits, reunir_les_circuits
from app.circuits.departs import comparer_le_circuit
from app.circuits.modeles import Decision, Demande, Remplacement, VersionDuCircuit
from app.circuits.regles import Etape, Regles, Tranche, ecrire, lire, lire_les_etapes
from app.comptes.acces import DroitManquantError, LesDroits, Moi, Peut, connecte
from app.comptes.connexion import exiger_du_texte
from app.comptes.droits import GERER_LES_COMPTES, GERER_LES_EQUIPES, GERER_LES_ROLES
from app.comptes.modeles import Compte
from app.comptes.suivi import lire_le_suivi
from app.contrats import validation as contrat
from app.droits.catalogue import catalogue_de
from app.droits.politique import Politique
from app.erreurs import ProblemeError
from app.module import Module
from app.saisie import normaliser

VERSIONS = 50
"""Versions d'un circuit montrées, les plus récentes."""

DEMANDES = 20
"""Demandes d'un même élément montrées, les plus récentes."""

BLOQUEES = 20
"""Demandes bloquées montrées, les plus anciennes. Le nombre dit le reste."""

NOMS = 5
"""Noms donnés de ceux qui peuvent décider. Le nombre dit le reste."""

routeur = APIRouter(prefix="/api/validation")


def installer(api: FastAPI, modules: Iterable[Module]) -> Circuits:
    """Ajoute les circuits de validation à l'API. « creer_api » s'en charge.

    Args:
        api: L'API, dont les droits sont déjà déclarés.
        modules: Les modules branchés.

    Returns:
        Les circuits, par table de module.

    Raises:
        DroitMalDeclareError: Un module déclare mal le sien.
    """
    circuits = reunir_les_circuits(modules, catalogue_de(api))
    api.state.circuits = circuits
    api.include_router(routeur)
    return circuits


def _circuits(requete: Request) -> Circuits:
    """Donne à une route les circuits de l'application.

    Args:
        requete: La demande reçue.

    Returns:
        Les circuits, par table de module.
    """
    return cast("Circuits", requete.app.state.circuits)


LesCircuits = Annotated[Circuits, Depends(_circuits)]


def _de_depart(requete: Request) -> Mapping[str, Regles]:
    """Donne à une route les circuits que l'application règle au départ.

    Args:
        requete: La demande reçue.

    Returns:
        Les règles de chacun, par table de module. Les rôles y sont par leur nom.
    """
    return cast("Mapping[str, Regles]", requete.app.state.circuits_de_depart)


DeDepart = Annotated[Mapping[str, Regles], Depends(_de_depart)]


def _circuit(circuits: LesCircuits, module: str) -> Circuit:
    """Trouve le circuit que l'adresse désigne.

    Args:
        circuits: Les circuits de l'application.
        module: Table du module.

    Returns:
        Le circuit.

    Raises:
        ProblemeError: Ce module n'en suit pas.
    """
    if module not in circuits:
        raise ProblemeError(404, "Ce module ne suit aucun circuit de validation.")
    return circuits[module]


LeCircuit = Annotated[Circuit, Depends(_circuit)]


def _a_regler(circuit: LeCircuit, moi: Moi, droits: LesDroits) -> Circuit:
    """Trouve un circuit que la personne a le droit de régler.

    Le droit dépend du module : la route ne peut pas le nommer dans « dependencies ».

    Args:
        circuit: Le circuit.
        moi: Session de la personne.
        droits: Droits des rôles du client.

    Returns:
        Le circuit.

    Raises:
        DroitManquantError: Aucun de ses rôles ne le permet.
    """
    if not droits.permet(moi.compte.roles, circuit.regler):
        raise DroitManquantError(droits, circuit.regler)
    return circuit


ARegler = Annotated[Circuit, Depends(_a_regler)]


@routeur.get("/circuits", operation_id="listerLesCircuits", dependencies=[connecte()])
async def lister_circuits(
    session: SessionDuClient,
    circuits: LesCircuits,
    droits: LesDroits,
    peut: Peut,
    de_depart: DeDepart,
) -> contrat.Circuits:
    """Donne les circuits que la personne a le droit de régler.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        peut: Dit si la personne a un droit.
        de_depart: Les circuits que l'application règle au départ.

    Returns:
        Les circuits, réglés ou non, et les rôles à y choisir.
    """
    siens = [circuit for circuit in circuits.values() if peut(circuit.regler)]
    return contrat.Circuits(
        circuits=[
            await _decrire_le_circuit(session, circuit, droits, de_depart) for circuit in siens
        ],
        roles=[contrat.Decideur(id=cle, nom=droits.nom(cle)) for cle in droits.cles() if siens],
    )


@routeur.get("/decideurs", operation_id="chercherDecideurs", dependencies=[connecte()])
async def chercher_decideurs(
    session: SessionDuClient,
    circuits: LesCircuits,
    peut: Peut,
    moi: Moi,
    recherche: Annotated[str, Query(max_length=200)] = "",
    page: Page = 1,
    nombre: Nombre = PAR_PAGE,
) -> contrat.Personnes:
    """Cherche des personnes, pour les choisir dans une étape ou comme remplaçant.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        peut: Dit si la personne a un droit.
        moi: Session de la personne.
        recherche: Mots du nom ou de l'adresse, avec ou sans accents.
        page: Numéro de la page.
        nombre: Nombre de personnes d'une page.

    Returns:
        La page des personnes trouvées. Jamais un compte désactivé.

    Raises:
        ProblemeError: La personne ne règle aucun circuit, et n'y décide pas : la liste des comptes
            ne la regarde pas.
    """
    if not any(peut(circuit.regler) for circuit in circuits.values()) and not (
        await remplacants.decide(session, circuits, moi.compte)
    ):
        raise ProblemeError(403, "Vous ne réglez aucun circuit, et vous n'y décidez pas.")
    exiger_du_texte("recherche", recherche, place="query")
    voulues = (
        sa.select(Compte)
        .where(
            Compte.actif.is_(True),
            contient(normaliser(recherche), sans_accent(Compte.nom, Compte.email)),
        )
        .order_by(sa.func.lower(Compte.appellation))
        .order_by(Compte.email)
    )
    total, comptes = await lire_page(session, voulues, nombre, page)
    return contrat.Personnes(
        total=total,
        pages=compter_les_pages(total, nombre),
        elements=[
            contrat.Personne(id=compte.id, nom=compte.nom, email=compte.email) for compte in comptes
        ],
    )


@routeur.get("/remplacements", operation_id="listerLesRemplacements", dependencies=[connecte()])
async def lister_les_remplacements(
    session: SessionDuClient, circuits: LesCircuits, droits: LesDroits, peut: Peut, moi: Moi
) -> contrat.Remplacements:
    """Donne les remplacements en cours et à venir.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        peut: Dit si la personne a un droit.
        moi: Session de la personne.

    Returns:
        Ceux qui la concernent, ou tous si elle peut faire remplacer n'importe qui.
    """
    tous = _regle_tout(circuits, peut)
    lus = await remplacants.lister(session, pour=None if tous else moi.compte.id)
    return contrat.Remplacements(
        peut_decider=await remplacants.decide(session, circuits, moi.compte),
        tous=tous,
        elements=await _decrire_les_remplacements(session, circuits, droits, moi.compte.id, lus),
    )


@routeur.post(
    "/remplacements",
    operation_id="choisirUnRemplacant",
    status_code=201,
    dependencies=[connecte(preuve=True)],
)
async def choisir_un_remplacant(
    session: SessionDuClient,
    circuits: LesCircuits,
    droits: LesDroits,
    peut: Peut,
    moi: Moi,
    recu: contrat.RemplacementSaisi,
) -> contrat.Remplacement:
    """Fait décider une personne à la place d'une autre, pendant une absence.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        peut: Dit si la personne a un droit.
        moi: Session de la personne.
        recu: Qui, et quand.

    Returns:
        Le remplacement.

    Raises:
        ProblemeError: Elle le demande pour une autre sans régler tous les circuits. Un
            remplacement vaut pour tous : il changerait qui valide dans un module qui n'est pas à
            elle.
    """
    absent = recu.absent or moi.compte.id
    if absent != moi.compte.id and not _regle_tout(circuits, peut):
        raise ProblemeError(
            403,
            "Pour faire remplacer une autre personne, il faut pouvoir régler tous les circuits.",
        )
    choisi = await remplacants.choisir(session, absent, recu.remplacant, recu.du, recu.jusqu_a)
    return (await _decrire_les_remplacements(session, circuits, droits, moi.compte.id, [choisi]))[0]


@routeur.delete(
    "/remplacements/{id}",
    operation_id="retirerUnRemplacant",
    status_code=204,
    dependencies=[connecte()],
)
async def retirer_un_remplacant(
    session: SessionDuClient, circuits: LesCircuits, peut: Peut, moi: Moi, id: UUID
) -> None:
    """Arrête un remplacement. Ce qui a été décidé reste décidé.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        peut: Dit si la personne a un droit.
        moi: Session de la personne.
        id: Le remplacement.

    Raises:
        ProblemeError: Il n'existe pas pour elle (404), ou c'est elle qui remplace (403).
    """
    tous = _regle_tout(circuits, peut)
    lu = await session.scalar(sa.select(Remplacement).where(Remplacement.id == id))
    if lu is None or not (tous or moi.compte.id in (lu.absent_id, lu.remplacant_id)):
        raise ProblemeError(404, "Ce remplacement n'existe pas, ou plus.")
    if not tous and lu.absent_id != moi.compte.id:
        raise ProblemeError(403, "Seule la personne que vous remplacez peut l'arrêter.")
    await session.delete(lu)


@routeur.put(
    "/circuits/{module}", operation_id="reglerCircuit", dependencies=[connecte(preuve=True)]
)
async def regler_circuit(
    session: SessionDuClient,
    circuit: ARegler,
    droits: LesDroits,
    de_depart: DeDepart,
    recu: contrat.CircuitSaisi,
) -> contrat.CircuitDuModule:
    """Règle un circuit.

    Args:
        session: Session de la base.
        circuit: Le circuit.
        droits: Droits des rôles du client.
        de_depart: Les circuits que l'application règle au départ.
        recu: Ses étapes, et la version que la page montrait.

    Returns:
        Le circuit, tel qu'il vaut maintenant.
    """
    await demandes.regler(session, circuit, _lire(recu.tranches), depuis=recu.version)
    return await _decrire_le_circuit(session, circuit, droits, de_depart)


@routeur.post("/circuits/{module}/essai", operation_id="essayerCircuit", dependencies=[connecte()])
async def essayer_circuit(
    session: SessionDuClient,
    circuit: ARegler,
    droits: LesDroits,
    moi: Moi,
    recu: contrat.EssaiSaisi,
) -> list[contrat.EtapeEssayee]:
    """Dit par qui passerait un élément.

    Args:
        session: Session de la base.
        circuit: Le circuit.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        recu: Les étapes à essayer, et l'élément imaginé.

    Returns:
        Les étapes, dans l'ordre.
    """
    exiger_du_texte("valeur", recu.valeur)
    etapes = await essai.essayer(
        session,
        circuit,
        droits,
        _lire(recu.tranches),
        recu.valeur,
        recu.compte or moi.compte.id,
        recu.montant,
    )
    noms = await _nommer(session, {compte for _, comptes in etapes for compte in comptes[:NOMS]})
    return [
        contrat.EtapeEssayee(
            nom=nom, personnes=[noms[compte] for compte in comptes[:NOMS]], nombre=len(comptes)
        )
        for nom, comptes in etapes
    ]


@routeur.get(
    "/circuits/{module}/versions",
    operation_id="listerLesVersionsDuCircuit",
    dependencies=[connecte()],
)
async def lister_versions(
    session: SessionDuClient, circuit: ARegler, droits: LesDroits
) -> list[contrat.VersionDuCircuit]:
    """Donne les dernières versions d'un circuit.

    Args:
        session: Session de la base.
        circuit: Le circuit.
        droits: Droits des rôles du client.

    Returns:
        Les versions, la plus récente d'abord.
    """
    lues = (
        await session.scalars(
            sa.select(VersionDuCircuit)
            .where(VersionDuCircuit.module == circuit.table)
            .order_by(VersionDuCircuit.numero.desc())
            .limit(VERSIONS)
        )
    ).all()
    suivis = await lire_le_suivi(session, lues)
    toutes = [lire(version.regles) for version in lues]
    comptes = await _nommer(session, {compte for regles in toutes for compte in _cites(regles)})
    return [
        contrat.VersionDuCircuit(
            numero=version.numero,
            tranches=_montrer(regles),
            noms=_nommer_les_decideurs(regles, droits, comptes),
            suivi=suivi,
        )
        for version, regles, suivi in zip(lues, toutes, suivis, strict=True)
    ]


@routeur.get(
    "/elements/{module}/{element}",
    operation_id="lireLeCircuitDeLElement",
    dependencies=[connecte()],
)
async def lire_le_circuit_de_l_element(
    session: SessionDuClient,
    circuit: LeCircuit,
    droits: LesDroits,
    moi: Moi,
    element: UUID,
) -> contrat.ElementDansSonCircuit:
    """Dit où en est un élément, et tout ce qui a été décidé sur lui.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        element: L'élément.

    Returns:
        Son état, et ses demandes, la plus récente d'abord.
    """
    ligne = await _voir(session, circuit, droits, moi.compte, element)
    lues = (
        await session.scalars(
            sa.select(Demande)
            .where(Demande.module == circuit.table, Demande.element_id == element)
            .order_by(Demande.envoyee_le.desc(), Demande.id.desc())
            .limit(DEMANDES)
        )
    ).all()
    en_place = next((demande.etat for demande in lues if demande.etat in EN_PLACE), None)
    brute = getattr(ligne, circuit.champ)
    valeur, choix = (
        (None, not circuit.montant) if brute is None else _montrer_la_valeur(circuit, str(brute))
    )
    manquants = {} if en_place else await demandes.dire_ce_qui_manque(session, circuit, ligne)
    return contrat.ElementDansSonCircuit(
        etat=contrat.EtatDeLElement(en_place or demandes.EN_PREPARATION),
        version=ligne.version,
        champ=circuit.libelle,
        valeur=valeur,
        choix=choix,
        somme=_montrer_la_somme(circuit, getattr(ligne, circuit.somme) if circuit.somme else None),
        somme_a_remplir=en_place is None
        and await demandes.attend_la_somme(session, circuit, ligne),
        manquants=[
            contrat.DocumentManquant(nom=circuit.documents[document], etape=etape)
            for document, etape in manquants.items()
        ],
        peut_envoyer=en_place is None
        and await _peut_envoyer(session, circuit, droits, moi.compte, ligne),
        demandes=await _decrire(session, circuit, droits, moi.compte, lues),
    )


@routeur.post(
    "/elements/{module}/{element}",
    operation_id="envoyerPourValidation",
    status_code=201,
    dependencies=[connecte()],
)
async def envoyer(
    session: SessionDuClient,
    circuit: LeCircuit,
    droits: LesDroits,
    moi: Moi,
    element: UUID,
    version: Annotated[int, Query(ge=1, le=2_147_483_647)],
) -> contrat.Demande:
    """Envoie un élément pour validation.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        element: L'élément.
        version: Version qu'elle a sous les yeux.

    Returns:
        La demande.

    Raises:
        ProblemeError: Elle ne peut ni modifier cet élément, ni dire qu'elle l'a ajouté.
    """
    ligne = await _voir(session, circuit, droits, moi.compte, element)
    if not await _peut_envoyer(session, circuit, droits, moi.compte, ligne):
        raise ProblemeError(
            403, "Seule une personne qui a ajouté cet élément, ou peut le modifier, l'envoie."
        )
    demande = await demandes.envoyer(session, circuit, ligne, version=version)
    return (await _decrire(session, circuit, droits, moi.compte, [demande]))[0]


@routeur.get("/demandes", operation_id="lireCeQuiAttend", dependencies=[connecte()])
async def lister_ce_qui_attend(
    session: SessionDuClient,
    circuits: LesCircuits,
    droits: LesDroits,
    moi: Moi,
    page: Page = 1,
    nombre: Nombre = PAR_PAGE,
) -> contrat.DemandesListe:
    """Donne ce qui attend la décision de la personne.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        page: Numéro de la page.
        nombre: Nombre de demandes d'une page.

    Returns:
        La page, la plus ancienne demande d'abord.
    """
    toutes = await attente.lister(session, circuits, droits, moi.compte)
    montrees = toutes[(page - 1) * nombre : page * nombre]
    noms = await _nommer(
        session, {qui for a in montrees for qui in (a.demande.envoyee_par, a.remplace)}
    )
    return contrat.DemandesListe(
        total=len(toutes),
        pages=compter_les_pages(len(toutes), nombre),
        elements=[
            _resumer(circuits[a.demande.module], a.demande, noms, remplace=a.remplace)
            for a in montrees
        ],
    )


def _resumer(
    circuit: Circuit,
    demande: Demande,
    noms: Mapping[UUID | None, str],
    *,
    remplace: UUID | None = None,
) -> contrat.DemandeEnAttente:
    """Met une demande dans la forme que montrent les listes.

    Args:
        circuit: Le circuit de son module.
        demande: La demande, à valider.
        noms: Au moins le nom de qui l'a envoyée, et de la personne absente.
        remplace: Personne absente à la place de qui la décision serait prise.

    Returns:
        Son résumé.
    """
    champ, valeur, choix, somme = _montrer_ce_qui_choisit(circuit, demande)
    return contrat.DemandeEnAttente(
        id=demande.id,
        titre=circuit.titre,
        adresse=circuit.adresse,
        element=demande.element_id,
        nom=demande.nom,
        champ=champ,
        valeur=valeur,
        choix=choix,
        somme=somme,
        etape=lire_les_etapes(demande.etapes)[demande.etape - 1].nom,
        envoyee_le=demande.envoyee_le,
        envoyee_par=noms.get(demande.envoyee_par),
        remplace=noms.get(remplace),
    )


@routeur.get("/blocages", operation_id="lireLesBlocages", dependencies=[connecte()])
async def lire_les_blocages(
    session: SessionDuClient, circuits: LesCircuits, droits: LesDroits, peut: Peut
) -> contrat.Blocages:
    """Dit où des demandes attendent, ou attendraient, une personne qui n'existe pas.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        peut: Dit si la personne a un droit.

    Returns:
        Les étapes sans personne pour décider, et les demandes déjà bloquées.

    Raises:
        ProblemeError: La personne ne règle aucun circuit, et ne gère ni les comptes, ni les rôles,
            ni les équipes : elle n'y pourrait rien.
    """
    gere = any(peut(droit) for droit in (GERER_LES_COMPTES, GERER_LES_ROLES, GERER_LES_EQUIPES))
    siens = [circuit for circuit in circuits.values() if gere or peut(circuit.regler)]
    if circuits and not siens:
        raise ProblemeError(403, "Vous ne réglez aucun circuit, et vous ne gérez pas les comptes.")
    etapes = [e for circuit in siens for e in await blocages.prevoir(session, circuit, droits)]
    bloquees = await blocages.trouver(session, siens, droits)
    lisibles = [circuit for circuit in siens if peut(circuit.lire)]
    montrees = (await blocages.garder_les_visibles(session, lisibles, bloquees))[:BLOQUEES]
    noms = await _nommer(
        session,
        {qui for e in etapes for qui in (*e.auteurs[:NOMS], *e.partis)}
        | {demande.envoyee_par for demande in montrees},
    )
    return contrat.Blocages(
        etapes=[
            contrat.EtapeBloquee(
                titre=e.circuit.titre,
                etape=e.etape,
                auteurs=[noms[compte] for compte in e.auteurs[:NOMS]],
                nombre=len(e.auteurs),
                partis=[noms[compte] for compte in e.partis if compte in noms],
            )
            for e in etapes
        ],
        demandes=[_resumer(circuits[demande.module], demande, noms) for demande in montrees],
        nombre=len(bloquees),
    )


async def _demande(
    session: SessionDuClient, circuits: LesCircuits, droits: LesDroits, moi: Moi, id: UUID
) -> tuple[Circuit, Demande]:
    """Trouve la demande que l'adresse désigne, si la personne voit son élément.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        id: La demande.

    Returns:
        Le circuit du module, et la demande.

    Raises:
        ProblemeError: Elle n'existe pas pour cette personne.
    """
    demande = await session.scalar(sa.select(Demande).where(Demande.id == id))
    if demande is None or demande.module not in circuits:
        raise ProblemeError(404, demandes.ABSENTE)
    circuit = circuits[demande.module]
    await _voir(session, circuit, droits, moi.compte, demande.element_id)
    return circuit, demande


# « function » : comme SessionDuClient, qui ne vit pas plus longtemps que la route.
LaDemande = Annotated[tuple[Circuit, Demande], Depends(_demande, scope="function")]


@routeur.get("/demandes/{id}", operation_id="lireLaDemande", dependencies=[connecte()])
async def lire_la_demande(
    session: SessionDuClient, trouvee: LaDemande, droits: LesDroits, moi: Moi
) -> contrat.Demande:
    """Lit une demande.

    Args:
        session: Session de la base.
        trouvee: Le circuit du module, et la demande.
        droits: Droits des rôles du client.
        moi: Session de la personne.

    Returns:
        La demande.
    """
    circuit, demande = trouvee
    return (await _decrire(session, circuit, droits, moi.compte, [demande]))[0]


@routeur.post("/demandes/{id}/decision", operation_id="decider", dependencies=[connecte()])
async def decider(
    session: SessionDuClient,
    trouvee: LaDemande,
    droits: LesDroits,
    moi: Moi,
    recu: contrat.DecisionSaisie,
) -> contrat.Demande:
    """Valide, renvoie pour correction, ou refuse.

    Args:
        session: Session de la base.
        trouvee: Le circuit du module, et la demande.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        recu: Sa décision, et l'étape qu'elle a sous les yeux.

    Returns:
        La demande, après la décision.
    """
    circuit, demande = trouvee
    decidee = await demandes.decider(
        session,
        circuit,
        droits,
        demande.id,
        recu.geste.value,
        etape=recu.etape,
        motif=recu.motif,
    )
    return (await _decrire(session, circuit, droits, moi.compte, [decidee]))[0]


@routeur.post(
    "/demandes/{id}/reprise", operation_id="reprendreLaDemande", dependencies=[connecte()]
)
async def reprendre(
    session: SessionDuClient, trouvee: LaDemande, droits: LesDroits, moi: Moi
) -> contrat.Demande:
    """Reprend sa propre demande.

    Args:
        session: Session de la base.
        trouvee: Le circuit du module, et la demande.
        droits: Droits des rôles du client.
        moi: Session de la personne.

    Returns:
        La demande, reprise.
    """
    circuit, demande = trouvee
    reprise = await demandes.reprendre(session, circuit, demande.id)
    return (await _decrire(session, circuit, droits, moi.compte, [reprise]))[0]


@routeur.post(
    "/demandes/{id}/reouverture", operation_id="rouvrirLaDemande", dependencies=[connecte()]
)
async def rouvrir(
    session: SessionDuClient,
    trouvee: LaDemande,
    droits: LesDroits,
    moi: Moi,
    recu: contrat.Reouverture,
) -> contrat.Demande:
    """Remet un élément en préparation.

    Args:
        session: Session de la base.
        trouvee: Le circuit du module, et la demande.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        recu: Pourquoi, et ce qu'elle avait sous les yeux.

    Returns:
        La demande, rouverte.

    Raises:
        DroitManquantError: Aucun de ses rôles ne permet de rouvrir.
    """
    circuit, demande = trouvee
    if not droits.permet(moi.compte.roles, circuit.rouvrir):
        raise DroitManquantError(droits, circuit.rouvrir)
    rouverte = await demandes.rouvrir(
        session, circuit, demande.id, etat=recu.etat, etape=recu.etape, motif=recu.motif
    )
    return (await _decrire(session, circuit, droits, moi.compte, [rouverte]))[0]


def _regle_tout(circuits: Circuits, peut: Peut) -> bool:
    """Dit si une personne règle tous les circuits, et choisit donc déjà qui valide partout.

    Args:
        circuits: Les circuits de l'application.
        peut: Dit si la personne a un droit.

    Returns:
        Vrai si c'est le cas. Faux si aucun module ne suit de circuit.
    """
    return bool(circuits) and all(peut(circuit.regler) for circuit in circuits.values())


async def _decrire_les_remplacements(
    session: AsyncSession,
    circuits: Circuits,
    droits: Politique,
    moi: UUID,
    lus: Sequence[Remplacement],
) -> list[contrat.Remplacement]:
    """Met des remplacements dans la forme du contrat.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        moi: Compte de la personne connectée.
        lus: Les remplacements.

    Returns:
        Les remplacements, dans le même ordre.
    """
    if not lus:
        return []
    noms = await _nommer(
        session, {qui for r in lus for qui in (r.absent_id, r.remplacant_id, r.ajoute_par)}
    )
    etapes = await remplacants.etapes_de(session, circuits, {r.absent_id for r in lus})
    voulus = sa.select(Compte.id, Compte.roles).where(Compte.id.in_({r.remplacant_id for r in lus}))
    roles = dict((await session.execute(voulus)).all())

    def lisibles_par(r: Remplacement, *portees: Portee | None) -> list[str]:
        """Cherche les modules dont le remplaçant voit les éléments d'une certaine façon.

        Args:
            r: Le remplacement.
            *portees: Ce que son droit de lire lui montre. None s'il ne l'a pas.

        Returns:
            Leurs titres, parmi ceux où la personne absente décide.
        """
        vues = droits.portees(roles[r.remplacant_id])
        return [
            circuits[table].titre
            for table in etapes[r.absent_id]
            if vues.get(circuits[table].lire) in portees
        ]

    return [
        contrat.Remplacement(
            id=r.id,
            absent=contrat.Decideur(id=str(r.absent_id), nom=noms[r.absent_id]),
            remplacant=contrat.Decideur(id=str(r.remplacant_id), nom=noms[r.remplacant_id]),
            moi=contrat.PlaceDansUnRemplacement(
                {r.absent_id: "absent", r.remplacant_id: "remplacant"}.get(moi, "aucun")
            ),
            du=r.du,
            jusqu_a=r.jusqu_a,
            choisi_par=noms.get(r.ajoute_par),
            # Qui ne voit que ses propres éléments n'y décide jamais : ce serait sa saisie.
            ne_voit_pas=lisibles_par(r, None, SIENNES),
            voit_son_equipe=lisibles_par(r, EQUIPE),
        )
        for r in lus
    ]


async def _voir(
    session: AsyncSession, circuit: Circuit, droits: Politique, moi: Compte, element: UUID
) -> Jetable:
    """Lit un élément, si la personne peut le voir.

    Args:
        session: Session de la base. PostgreSQL y applique la portée du droit de lire.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        moi: Son compte.
        element: L'élément.

    Returns:
        L'élément.

    Raises:
        ProblemeError: Il n'existe pas pour elle.
    """
    ligne = None
    if droits.permet(moi.roles, circuit.lire):
        ligne = await session.scalar(sa.select(circuit.modele).where(circuit.modele.id == element))
    if ligne is None:
        raise ProblemeError(404, demandes.ABSENT)
    return ligne


async def _peut_envoyer(
    session: AsyncSession, circuit: Circuit, droits: Politique, moi: Compte, ligne: Jetable
) -> bool:
    """Dit si une personne peut envoyer un élément.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        moi: Son compte.
        ligne: L'élément.

    Returns:
        Vrai si elle l'a ajouté : un rôle peut ajouter sans modifier, et sa saisie attendrait pour
        toujours. Vrai aussi si elle peut le modifier.
    """
    return ligne.ajoute_par == moi.id or (
        droits.permet(moi.roles, circuit.modifier)
        and await dans_la_portee(session, circuit.modifier, ligne.ajoute_par)
    )


async def _decrire_le_circuit(
    session: AsyncSession, circuit: Circuit, droits: Politique, de_depart: Mapping[str, Regles]
) -> contrat.CircuitDuModule:
    """Met un circuit dans la forme du contrat.

    Args:
        session: Session de la base.
        circuit: Le circuit.
        droits: Droits des rôles du client.
        de_depart: Les circuits que l'application règle au départ.

    Returns:
        Ses règles en vigueur.
    """
    version = await demandes.en_vigueur(session, circuit.table)
    regles = lire(version.regles) if version else ()
    return contrat.CircuitDuModule(
        module=circuit.table,
        titre=circuit.titre,
        champ=circuit.libelle,
        choix=None
        if circuit.montant
        else [contrat.Choix(valeur=valeur, nom=nom) for valeur, nom in circuit.choix.items()],
        somme=circuit.libelle_somme or None,
        documents=[
            contrat.Choix(valeur=champ, nom=nom) for champ, nom in circuit.documents.items()
        ],
        version=version.numero if version else 0,
        tranches=_montrer(regles),
        noms=_nommer_les_decideurs(regles, droits, await _nommer(session, _cites(regles))),
        propose=await _decrire_ce_qui_est_propose(session, circuit, droits, de_depart),
    )


async def _decrire_ce_qui_est_propose(
    session: AsyncSession, circuit: Circuit, droits: Politique, de_depart: Mapping[str, Regles]
) -> contrat.CircuitPropose | None:
    """Met dans la forme du contrat les étapes que l'application propose pour un circuit.

    Args:
        session: Session de la base.
        circuit: Le circuit.
        droits: Droits des rôles du client.
        de_depart: Les circuits que l'application règle au départ.

    Returns:
        Ces étapes, ou None si le circuit les suit déjà, ou si l'application ne propose rien.
    """
    voulues = de_depart.get(circuit.table)
    if voulues is None:
        return None
    propose = await comparer_le_circuit(session, circuit.table, voulues)
    if propose is None:
        return None
    return contrat.CircuitPropose(
        tranches=_montrer(propose.regles),
        noms=_nommer_les_decideurs(propose.regles, droits, {}),
        nouveau=propose.nouveau,
        absents=[*propose.absents],
    )


def _cites(regles: Regles) -> list[UUID]:
    """Liste les personnes que des règles nomment.

    Args:
        regles: Les règles.

    Returns:
        Leurs comptes, chacun une fois, dans l'ordre des étapes.
    """
    etapes = [etape for tranche in regles for etape in tranche.etapes]
    return [*dict.fromkeys(compte for etape in etapes for compte in etape.comptes)]


def _nommer_les_decideurs(
    regles: Regles, droits: Politique, comptes: Mapping[UUID | None, str]
) -> list[contrat.Decideur]:
    """Donne le nom de chaque rôle et de chaque personne que des règles citent.

    Args:
        regles: Les règles.
        droits: Droits des rôles du client.
        comptes: Nom des personnes, par compte. Au moins celles de ces règles.

    Returns:
        Les rôles, puis les personnes.
    """
    etapes = [etape for tranche in regles for etape in tranche.etapes]
    connus = {*droits.cles()}
    return [
        contrat.Decideur(id=cle, nom=droits.nom(cle) if cle in connus else "Rôle supprimé")
        for cle in dict.fromkeys(role for etape in etapes for role in etape.roles)
    ] + [
        contrat.Decideur(id=str(compte), nom=comptes[compte])
        for compte in _cites(regles)
        if compte in comptes
    ]


async def _nommer(
    session: AsyncSession, comptes: Collection[UUID | None]
) -> dict[UUID | None, str]:
    """Donne le nom de plusieurs personnes.

    Args:
        session: Session de la base.
        comptes: Leurs comptes. None est ignoré.

    Returns:
        Leur nom, par compte. L'adresse d'une personne invitée qui n'en a pas encore.
    """
    voulus = {compte for compte in comptes if compte is not None}
    if not voulus:
        return {}
    lus = await session.execute(
        sa.select(Compte.id, Compte.appellation).where(Compte.id.in_(voulus))
    )
    return dict(lus.all())


async def _decrire(
    session: AsyncSession,
    circuit: Circuit,
    droits: Politique,
    moi: Compte,
    lues: Sequence[Demande],
) -> list[contrat.Demande]:
    """Met les demandes d'un module dans la forme du contrat.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        moi: Compte de la personne, dont dépendent les gestes proposés.
        lues: Les demandes.

    Returns:
        Les demandes, dans le même ordre.
    """
    decisions: dict[UUID, list[Decision]] = {demande.id: [] for demande in lues}
    for decision in await session.scalars(
        sa.select(Decision)
        .where(Decision.demande_id.in_(decisions))
        .order_by(Decision.le, Decision.id)
    ):
        decisions[decision.demande_id].append(decision)
    a_valider = [demande for demande in lues if demande.etat == A_VALIDER]
    examens = dict(
        zip(
            (demande.id for demande in a_valider),
            await demandes.examiner_ensemble(session, circuit, droits, a_valider),
            strict=True,
        )
    )
    attendus = {demande: examen.decideurs() for demande, examen in examens.items()}
    noms = await _nommer(
        session,
        {demande.envoyee_par for demande in lues}
        | {
            qui
            for prises in decisions.values()
            for decision in prises
            for qui in (decision.par, decision.a_la_place_de)
        }
        | {qui for examen in examens.values() for qui in examen.remplaces.values()}
        | {compte for comptes in attendus.values() for compte in comptes[:NOMS]},
    )
    peut_rouvrir = droits.permet(moi.roles, circuit.rouvrir)
    rendues: list[contrat.Demande] = []
    for demande in lues:
        champ, valeur, choix, somme = _montrer_ce_qui_choisit(circuit, demande)
        examen = examens.get(demande.id)
        refus = examen.refus(moi.id) if examen else None
        gestes: list[contrat.Geste] = []
        if examen and refus is None:
            gestes += [contrat.Geste.valide, contrat.Geste.renvoie, contrat.Geste.refuse]
        if examen and demande.envoyee_par == moi.id and demande.etape == 1:
            gestes.append(contrat.Geste.reprend)
        if peut_rouvrir and demande.etat in EN_PLACE:
            gestes.append(contrat.Geste.rouvre)
        attendent = attendus.get(demande.id, [])
        rendues.append(
            contrat.Demande(
                id=demande.id,
                titre=circuit.titre,
                adresse=circuit.adresse,
                element=demande.element_id,
                nom=demande.nom,
                champ=champ,
                valeur=valeur,
                choix=choix,
                somme=somme,
                etat=contrat.Etat(demande.etat),
                etape=demande.etape,
                etapes=[etape.nom for etape in lire_les_etapes(demande.etapes)],
                attend=[
                    f"{noms[compte]} (pour {noms[examen.remplaces[compte]]})"
                    if examen and compte in examen.remplaces
                    else noms[compte]
                    for compte in attendent[:NOMS]
                ],
                nombre=len(attendent),
                envoyee_le=demande.envoyee_le,
                envoyee_par=noms.get(demande.envoyee_par),
                decisions=[
                    contrat.Decision(
                        etape=decision.etape,
                        geste=contrat.Geste(decision.geste),
                        motif=decision.motif,
                        le=decision.le,
                        par=noms.get(decision.par),
                        a_la_place_de=noms.get(decision.a_la_place_de),
                    )
                    for decision in decisions[demande.id]
                ],
                gestes=gestes,
                refus=refus,
                remplace=noms.get(examen.remplaces.get(moi.id)) if examen else None,
            )
        )
    return rendues


def _montrer_ce_qui_choisit(
    circuit: Circuit, demande: Demande
) -> tuple[str, str, bool, contrat.Somme | None]:
    """Met en clair ce qui a choisi les étapes d'une demande.

    Args:
        circuit: Le circuit du module, tel qu'il est maintenant.
        demande: La demande, peut-être partie avant qu'il suive aussi une liste.

    Returns:
        Le nom du champ, sa valeur, vrai si c'est un choix, puis la somme qui compte en plus.
    """
    valeur, choix = _montrer_la_valeur(circuit, demande.valeur)
    if circuit.somme and not choix:
        # Partie selon son seul montant : c'est lui qu'il faut montrer, et aucune liste.
        return circuit.libelle_somme, valeur, False, None
    return circuit.libelle, valeur, choix, _montrer_la_somme(circuit, demande.montant)


def _montrer_la_valeur(circuit: Circuit, gardee: str) -> tuple[str, bool]:
    """Met en clair ce qui choisit les étapes d'un élément.

    Args:
        circuit: Le circuit du module.
        gardee: Le montant ou le choix, tel qu'une demande le garde.

    Returns:
        Le montant ou le nom du choix, puis vrai si c'est un choix. Une demande d'avant que le
        module suive un montant garde le sien.
    """
    valeur = demandes.relire_la_valeur(circuit, gardee)
    if isinstance(valeur, str):
        return circuit.choix.get(valeur, valeur), True
    return gardee, False


def _montrer_la_somme(circuit: Circuit, montant: Decimal | None) -> contrat.Somme | None:
    """Met en clair la somme qui compte en plus d'un choix.

    Args:
        circuit: Le circuit du module.
        montant: Celle de l'élément, ou celle qu'une demande garde.

    Returns:
        Son nom et sa valeur, ou None si le circuit n'en suit pas et que la demande n'en garde pas.
    """
    if not circuit.somme and montant is None:
        return None
    return contrat.Somme(champ=circuit.libelle_somme or "Montant", valeur=montant)


def _lire(tranches: Sequence[contrat.Tranche]) -> Regles:
    """Lit des règles dans la forme du contrat.

    Args:
        tranches: Ce que la page a envoyé.

    Returns:
        Les règles, pas encore contrôlées. Un nom y est sans espace au début ni à la fin.
    """
    return tuple(
        Tranche(
            tuple(
                Etape(
                    normaliser(etape.nom),
                    tuple(dict.fromkeys(etape.roles)),
                    tuple(dict.fromkeys(etape.comptes)),
                    etape.meme_equipe,
                    etape.sa_saisie.value,
                    etape.plafond,
                    etape.document,
                )
                for etape in tranche.etapes
            ),
            tranche.jusqu_a,
            tranche.valeur,
        )
        for tranche in tranches
    )


def _montrer(regles: Regles) -> list[contrat.Tranche]:
    """Met des règles dans la forme du contrat.

    Args:
        regles: Les règles.

    Returns:
        Ses tranches.
    """
    return [contrat.Tranche.model_validate(tranche) for tranche in ecrire(regles)]
