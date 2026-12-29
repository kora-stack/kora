"""Application entière devant un vrai PostgreSQL, et gestes que plusieurs tests font."""

import asyncio
from collections.abc import Callable, Coroutine, Generator, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid7
from weakref import WeakKeyDictionary

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import BaseModel
from pyotp.totp import TOTP
from sqlalchemy import select, update

from app.base.connexion import Base
from app.comptes import liens, motdepasse
from app.comptes.acces import connecte
from app.comptes.modeles import Compte
from app.courriel.message import Message
from app.courriel.poste import ENVOI, POSTE, Pli, Poste
from app.droits.modeles import MEMBRE
from app.module import Module, reunir
from app.principal import assembler, creer_api
from app.reglages import Reglages
from app.travaux.ouvriers import Ouvriers
from app.travaux.tables import Etat, LigneDeTravail
from app.travaux.travail import Travail
from tests.donnees import (
    SECRET,
    Adresses,
    Horloge,
    creer_client,
    creer_compte,
    navigateur,
    ouverte,
)

EMAIL = "awa@exemple.ci"
MOT_DE_PASSE = "le chat dort sur le toit"


_VISITES: WeakKeyDictionary[TestClient, tuple[Scene, UUID]] = WeakKeyDictionary()
"""La scène et le client de chaque navigateur ouvert par « Scene.ouvrir »."""


class Scene:
    """Application entière, avec deux clients : « acme » et « globex ».

    Attributes:
        acme: Identifiant du client des essais.
        globex: Identifiant de l'autre.
        reglages: Réglages de l'application.
        api: API de la dernière application lancée par « ouvrir ».
    """

    api: FastAPI

    def __init__(self, adresses: Adresses, front: Path, donnees: Path) -> None:
        """Prépare la scène.

        Args:
            adresses: Adresses d'une base à jour.
            front: Front compilé.
            donnees: Dossier où ranger les fichiers que les modules reçoivent.
        """
        self.adresses = adresses
        self._donnees = donnees
        self.acme, self.globex = (creer_client(adresses, nom) for nom in ("acme", "globex"))
        self.reglages = Reglages(
            hote="127.0.0.1",
            port=1,
            secret=SECRET,
            front=front,
            base=adresses.application,
            # Un poste ou la CI n'en a pas toujours un : ses tests en lancent un faux.
            antivirus="aucun",
            domaine="exemple.ci",
            resolution="sous-domaine",
            adresse="https://exemple.ci",
        )
        # Comme sous « kora dev » : aucun message ne quitte les tests, et ils se lisent.
        self._poste = Poste(replace(self.reglages, developpement=True))

    @contextmanager
    def ouvrir(
        self,
        client: str = "acme",
        *,
        modules: Sequence[Module] = (),
        abonnes: Sequence[Module] = (),
        ajouter: Callable[[FastAPI], None] | None = None,
        ouvriers: bool = False,
        **changements: Any,  # noqa: ANN401
    ) -> Generator[TestClient]:
        """Lance l'application et y ouvre un navigateur.

        Args:
            client: Client visité.
            modules: Modules à brancher. Aucun par défaut : les tests du socle passent
                ainsi dans tout projet. Ceux d'un module donnent MODULES
                (app/modules/registre.py), comme l'application livrée.
            abonnes: Modules qui écoutent les autres (app/base/evenements.py). Aucun par
                défaut : un élément ajouté par un test n'en crée pas un second dans un autre
                module. Le test d'un abonné donne MODULES.
            ajouter: Ajoute des routes à l'API.
            ouvriers: Vrai pour que les travaux de fond se fassent d'eux-mêmes, comme dans
                l'application livrée. Sinon, le test les fait par « faire_les_travaux ».
            **changements: Réglages à remplacer.

        Yields:
            Le navigateur.
        """
        reglages = self.reglages
        if modules and reglages.donnees is None:
            # L'application livrée en a toujours un. Les tests du socle, eux, le donnent s'ils
            # l'éprouvent : elle y garde aussi de quoi tenir sans la base.
            reglages = replace(reglages, donnees=self._donnees)
        reglages = replace(reglages, **changements)
        api = self.api = creer_api(reglages, modules=modules)
        cast("Base", api.state.base).abonnements = reunir(abonnes)
        cast("Ouvriers", api.state.ouvriers).a_la_demande = not ouvriers
        api.add_api_route("/api/essai", lambda: "ouvert", dependencies=[connecte()])
        if ajouter is not None:
            ajouter(api)
        with navigateur(assembler(api, reglages), f"{client}.exemple.ci", "https") as visite:
            _VISITES[visite] = (self, self.globex if client == "globex" else self.acme)
            yield visite

    def faire[T](self, travail: Callable[[Base], Coroutine[Any, Any, T]]) -> T:
        """Fait un travail dans la base, avec le compte de l'application. Aucun module n'écoute.

        Args:
            travail: Fonction asynchrone qui reçoit la base.

        Returns:
            Ce que le travail rend.
        """

        async def dedans() -> T:
            """Ouvre la base et fait le travail.

            Returns:
                Ce que le travail rend.
            """
            async with ouverte(self.adresses.application) as base:
                base.abonnements = ()
                base.apports = {POSTE: self._poste}
                return await travail(base)

        # À part : le vrai navigateur d'un parcours occupe déjà la boucle de ce fil.
        with ThreadPoolExecutor(1) as fil:
            return fil.submit(asyncio.run, dedans()).result()

    def faire_les_travaux(self) -> int:
        """Fait les travaux de fond qui attendent, ceux de l'application ouverte par « ouvrir ».

        Returns:
            Le nombre d'essais faits, e-mails compris : ils sont dans « messages ». Un travail qui
            échoue ne lève rien : il est dans la page « Travaux ». L'erreur est dans le journal que
            pytest montre avec un test raté.
        """
        connus = cast("Ouvriers", self.api.state.ouvriers).connus.values()
        return self.faire(lambda base: self._ouvriers(base, connus).tout_faire())

    def _ouvriers(self, base: Base, connus: Iterable[Travail[Any]]) -> Ouvriers:
        """Prépare des ouvriers qui n'envoient aucun e-mail, et gardent ceux qu'ils ont faits.

        Args:
            base: La base ouverte.
            connus: Les travaux qu'ils savent faire.

        Returns:
            Les ouvriers.
        """
        autres = (travail for travail in connus if travail.nom != ENVOI)
        return Ouvriers(base, [self._poste.travail, *autres], self.reglages.fuseau, garder=True)

    def messages(self, client: UUID | None = None) -> list[Message]:
        """Donne les e-mails que l'application a demandé d'envoyer, dans l'ordre.

        Args:
            client: Leur client, « acme » par défaut.

        Returns:
            Les messages, déjà partis ou non.

        Example:
            ::

                [message] = scene.messages()
                assert message.a == "awa@exemple.ci"
                assert "9 heures" in message.texte
        """
        chez = client or self.acme

        async def lire(base: Base) -> list[Message]:
            """Lit la file.

            Args:
                base: La base ouverte.

            Returns:
                Les messages.
            """
            async with base.session(chez) as session:
                plis = await session.scalars(
                    select(LigneDeTravail.donnees)
                    .where(LigneDeTravail.genre == ENVOI)
                    .order_by(LigneDeTravail.id)
                )
                return [self._poste.desceller(Pli.model_validate(pli), chez) for pli in plis if pli]

        return self.faire(lire)

    def travailler[Donnees: BaseModel](self, travail: Travail[Donnees], donnees: Donnees) -> None:
        """Lance un travail de fond chez « acme » et le fait tout de suite, même s'il est régulier.

        Args:
            travail: Le travail.
            donnees: Ce qu'il lui faut.

        Example:
            ::

                scene.travailler(RETARDS, ChaqueNuit())
        """

        async def faire(base: Base) -> None:
            """Le met dans la file, le fait, puis regarde comment il a fini.

            Args:
                base: La base ouverte.
            """
            async with base.session(self.acme) as session:
                id = await travail.lancer(session, donnees)
            await self._ouvriers(base, [travail]).tout_faire()
            async with base.session(self.acme) as session:
                ligne = await session.get_one(LigneDeTravail, (self.acme, id))
                assert ligne.etat == Etat.FINI, ligne.erreur

        self.faire(faire)

    def inscrire(
        self,
        email: str = EMAIL,
        *,
        role: str | list[str] = MEMBRE,
        nom: str | None = None,
        client: UUID | None = None,
        choisi: bool = True,
    ) -> Compte:
        """Ajoute un compte.

        Args:
            email: Son adresse.
            role: Son rôle, ou la liste de ses rôles.
            nom: Son nom. Par défaut, le début de l'adresse.
            client: Son client, « acme » par défaut.
            choisi: Faux s'il n'a pas encore de mot de passe.

        Returns:
            Le compte.
        """

        async def ajouter(base: Base) -> Compte:
            """Ajoute le compte.

            Args:
                base: La base ouverte.

            Returns:
                Le compte.
            """
            empreinte = await motdepasse.empreinte(MOT_DE_PASSE) if choisi else None
            return await creer_compte(
                base, client or self.acme, email, nom=nom, role=role, mot_de_passe=empreinte
            )

        return self.faire(ajouter)

    def lien(self, compte: Compte) -> str:
        """Crée un lien pour un compte.

        Args:
            compte: Le compte.

        Returns:
            Le jeton.
        """

        async def creer(base: Base) -> str:
            """Crée le lien.

            Args:
                base: La base ouverte.

            Returns:
                Le jeton.
            """
            async with base.session(compte.tenant_id) as session:
                return await liens.creer(session, compte.id)

        return self.faire(creer)


def connecter(visite: TestClient, email: str = EMAIL, mot_de_passe: str = MOT_DE_PASSE) -> Response:
    """Donne une adresse et un mot de passe.

    Args:
        visite: Le navigateur.
        email: Adresse saisie.
        mot_de_passe: Mot de passe saisi.

    Returns:
        La réponse.
    """
    return visite.post("/api/session", json={"email": email, "mot_de_passe": mot_de_passe})


def designer_une_personne(visite: TestClient, nom: str) -> str:
    """Donne une personne de ce nom aux tests d'un module qui la désigne.

    Elle est ajoutée s'il le faut.

    Args:
        visite: Navigateur d'un administrateur, ouvert par « Scene.ouvrir ».
        nom: Son nom.

    Returns:
        Son compte.
    """
    demande = {"recherche": nom, "nombre": 100}
    trouvees = visite.get("/api/personnes-a-choisir", params=demande).json()["elements"]
    pareilles = (personne["id"] for personne in trouvees if personne["nom"] == nom)
    if deja := next(pareilles, None):
        return deja
    scene, client = _VISITES[visite]
    # Sans mot de passe : elle ne se connecte pas, et son empreinte ralentirait chaque test.
    email = f"{uuid7()}@exemple.ci"
    return str(scene.inscrire(email, nom=nom, client=client, choisi=False).id)


def desactiver_une_personne(visite: TestClient, compte: str) -> None:
    """Désactive un compte, comme le fait la page « Utilisateurs ».

    Args:
        visite: Navigateur ouvert par « Scene.ouvrir », chez le client de cette personne.
        compte: Son compte.
    """
    scene, client = _VISITES[visite]

    async def agir(base: Base) -> None:
        """Le note dans la base.

        Args:
            base: La base ouverte.
        """
        async with base.session(client) as session:
            voulu = update(Compte).where(Compte.id == UUID(compte))
            await session.execute(voulu.values(actif=False))

    scene.faire(agir)


def proteger(visite: TestClient, horloge: Horloge) -> tuple[TOTP, list[str]]:
    """Active la double authentification d'une personne connectée.

    Args:
        visite: Son navigateur.
        horloge: L'heure du test, avancée ensuite : le code d'activation a servi.

    Returns:
        Le téléphone, et les codes de secours.
    """
    reglage = visite.post("/api/compte/double-authentification").json()
    telephone = TOTP(reglage["secret"])
    reponse = visite.post(
        "/api/compte/double-authentification/activation", json={"code": telephone.at(horloge.heure)}
    )
    assert reponse.status_code == 200, reponse.text
    horloge.avancer(timedelta(seconds=60))
    return telephone, reponse.json()["codes"]
