"""Confier un message à la boîte d'envoi, par le protocole SMTP.

Tout ce qui est ici attend le réseau et se fait hors de la boucle d'événements : voir Poste.
Chaque refus devient une phrase à montrer, qui ne nomme personne et ne cite aucun secret.
"""

import base64
import contextlib
import json
import logging
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from typing import cast

from app.courriel.boite import TLS_DIRECT, AccesMicrosoft, Boite
from app.travaux.travail import TravailRefuseError

journal = logging.getLogger("app")

ATTENTE = 20
"""Secondes laissées au serveur pour chaque réponse, jusqu'à ce qu'il ouvre la boîte."""

ACCORD = 300
"""La même chose, une fois le message donné. Un serveur qui cherche un virus répond tard, alors
qu'il a déjà pris le message : ne pas l'attendre l'enverrait deux fois."""

MICROSOFT = "https://login.microsoftonline.com"
"""Où Microsoft échange une clé d'application contre un jeton."""

_PORTEE = "https://outlook.office365.com/.default"
"""Ce que le jeton ouvre : la boîte, et rien d'autre."""


class EntreeRefuseeError(TravailRefuseError):
    """La boîte ne s'ouvre pas : aucun autre message ne passerait non plus."""


@dataclass(frozen=True, slots=True)
class Jeton:
    """Droit d'entrer chez Microsoft 365, pour une heure environ.

    Attributes:
        texte: Le jeton. Il ouvre la boîte : ne l'écrire nulle part.
        duree: Secondes avant sa fin.
    """

    texte: str
    duree: int


def expedier(
    boite: Boite,
    courriel: EmailMessage,
    *,
    jeton: str | None = None,
    contexte: ssl.SSLContext | None = None,
) -> None:
    """Confie un message à la boîte. Rend la main quand le serveur l'a accepté.

    Accepté ne veut pas dire lu : le message peut encore finir dans les indésirables.

    Args:
        boite: La boîte d'envoi.
        courriel: Le message, rendu par « rediger ».
        jeton: Celui de Microsoft, si la boîte a une clé d'application.
        contexte: Autorités à qui se fier. Celles du système par défaut.

    Raises:
        EntreeRefuseeError: La boîte refuse son compte.
        TravailRefuseError: Le message n'est pas parti. La phrase dit pourquoi.
    """
    contexte = contexte or ssl.create_default_context()
    try:
        with contextlib.closing(_joindre(boite, contexte)) as serveur:
            _entrer(serveur, boite, jeton)
            _attendre(serveur, ACCORD)
            serveur.send_message(courriel)
            # Le message est pris. Ce que le serveur dit en partant ne doit pas le renvoyer.
            _attendre(serveur, 2)
            with contextlib.suppress(OSError):
                serveur.quit()
    except smtplib.SMTPRecipientsRefused as refus:
        codes = [code for code, _ in refus.recipients.values()]
        code = codes[0] if codes else 550
        raise TravailRefuseError(_refuser_l_adresse(code), definitif=code >= 500) from refus
    except smtplib.SMTPSenderRefused as refus:
        raise TravailRefuseError(
            "La boîte d'envoi refuse l'adresse de l'expéditeur : ce compte n'a sans doute pas le"
            f" droit de s'en servir (code {refus.smtp_code})."
        ) from refus
    except smtplib.SMTPNotSupportedError as refus:
        raise TravailRefuseError(
            "Le serveur d'e-mails n'accepte pas les adresses avec des accents. Rien n'est parti.",
            definitif=True,
        ) from refus
    except smtplib.SMTPResponseException as refus:
        raise TravailRefuseError(
            f"Le serveur d'e-mails a refusé le message (code {refus.smtp_code}). Un quota est"
            " peut-être atteint."
        ) from refus
    except ssl.SSLCertVerificationError as erreur:
        raise TravailRefuseError(
            "Le certificat du serveur d'e-mails n'est pas reconnu. Rien n'est parti."
        ) from erreur
    except ssl.SSLError as erreur:
        raise TravailRefuseError(
            "La connexion chiffrée n'aboutit pas. Rien n'est parti. Vérifiez le port : le"
            " chiffrement commence tout de suite sur 465, et plus tard sur 587."
        ) from erreur
    except (smtplib.SMTPException, OSError) as erreur:
        raise TravailRefuseError(
            "Le serveur d'e-mails ne répond pas, ou a coupé la connexion."
        ) from erreur


def montrer(boite: Boite, courriel: EmailMessage) -> bool:
    """Donne un message à Mailpit, s'il tourne sur le poste du développeur.

    Mailpit garde les e-mails et les montre dans une page, sans les livrer. Un autre programme peut
    écouter au même port, et livrer pour de vrai : il ne reçoit rien.

    Args:
        boite: Où Mailpit écoute.
        courriel: Le message, rendu par « rediger ».

    Returns:
        Vrai si Mailpit l'a gardé.
    """
    try:
        with smtplib.SMTP(timeout=2) as serveur:
            _, accueil = serveur.connect(boite.serveur, boite.port)
            if b"Mailpit" not in accueil:
                return False
            serveur.send_message(courriel)
    except smtplib.SMTPResponseException as refus:
        journal.warning("Mailpit a refusé un e-mail (code %s).", refus.smtp_code)
        return False
    except OSError:  # Il ne tourne pas. Les autres erreurs de smtplib en sont aussi.
        return False
    return True


def _joindre(boite: Boite, contexte: ssl.SSLContext) -> smtplib.SMTP:
    """Ouvre une connexion chiffrée.

    Args:
        boite: La boîte d'envoi.
        contexte: Autorités à qui se fier.

    Returns:
        La connexion, à fermer. Rien de secret n'y est encore passé.

    Raises:
        TravailRefuseError: Le serveur ne chiffre pas, et il n'est pas sur cette machine.
    """
    if boite.port == TLS_DIRECT:
        return smtplib.SMTP_SSL(boite.serveur, boite.port, timeout=ATTENTE, context=contexte)
    serveur = smtplib.SMTP(boite.serveur, boite.port, timeout=ATTENTE)
    try:
        serveur.ehlo()
        # Sur cette machine, un relais n'a souvent pas de certificat : rien ne passe par le réseau.
        if serveur.has_extn("starttls") and not boite.locale:
            serveur.starttls(context=contexte)
            serveur.ehlo()
        elif not boite.locale:
            raise TravailRefuseError(
                "Le serveur d'e-mails ne propose pas la connexion chiffrée. Rien n'est parti."
            )
    except BaseException:
        serveur.close()
        raise
    return serveur


def _attendre(serveur: smtplib.SMTP, secondes: float) -> None:
    """Change le temps laissé à chaque réponse.

    Args:
        serveur: La connexion.
        secondes: Le temps.
    """
    if serveur.sock is not None:
        serveur.sock.settimeout(secondes)


def _entrer(serveur: smtplib.SMTP, boite: Boite, jeton: str | None) -> None:
    """Ouvre la boîte avec son mot de passe, ou le jeton de Microsoft.

    Args:
        serveur: La connexion, chiffrée.
        boite: La boîte d'envoi.
        jeton: Le jeton, si la boîte a une clé d'application.

    Raises:
        SMTPServerDisconnected: Le serveur a coupé.
        EntreeRefuseeError: Le serveur refuse ce compte, ou n'en demande pas.
    """
    try:
        if jeton is not None:
            serveur.auth("XOAUTH2", _repondre(boite.compte, jeton))
        elif boite.compte and (boite.compte + boite.mot_de_passe).isascii():
            serveur.login(boite.compte, boite.mot_de_passe)
        elif boite.compte:
            _entrer_avec_accents(serveur, boite)
    except smtplib.SMTPAuthenticationError as refus:
        raise EntreeRefuseeError(_conseiller(refus, boite.serveur)) from refus
    except smtplib.SMTPNotSupportedError as refus:
        raise EntreeRefuseeError(
            "Ce serveur d'e-mails ne demande pas de compte sur ce port. Réglez la boîte sans"
            " compte, ou changez de port."
        ) from refus
    except smtplib.SMTPServerDisconnected:
        raise
    except smtplib.SMTPException as refus:
        raise EntreeRefuseeError(
            "Ce serveur d'e-mails n'accepte pas l'entrée par un mot de passe que Kora sait donner."
        ) from refus


def _entrer_avec_accents(serveur: smtplib.SMTP, boite: Boite) -> None:
    """Donne un compte ou un mot de passe avec un accent, que « smtplib » ne sait pas écrire.

    Args:
        serveur: La connexion, chiffrée.
        boite: La boîte d'envoi.

    Raises:
        SMTPAuthenticationError: Le serveur refuse ce compte.
        SMTPException: Il ne prend pas le mot de passe de cette façon.
    """
    serveur.ehlo_or_helo_if_needed()
    if "PLAIN" not in serveur.esmtp_features.get("auth", "").upper().split():
        raise smtplib.SMTPException("AUTH PLAIN")
    cle = base64.b64encode(f"\0{boite.compte}\0{boite.mot_de_passe}".encode()).decode()
    code, reponse = serveur.docmd("AUTH", f"PLAIN {cle}")
    if code != 235:
        raise smtplib.SMTPAuthenticationError(code, reponse)


def _repondre(compte: str, jeton: str) -> Callable[..., str]:
    """Prépare ce que « smtplib » dit à Microsoft.

    Args:
        compte: Compte de la boîte.
        jeton: Le jeton.

    Returns:
        Une fonction qui donne le jeton à la première question. Une seconde explique un refus : elle
        n'attend rien.
    """

    def repondre(question: bytes | None = None) -> str:
        """Répond à une question du serveur.

        Args:
            question: La question, ou None au début.

        Returns:
            La réponse.
        """
        return "" if question else f"user={compte}\x01auth=Bearer {jeton}\x01\x01"

    return repondre


def _conseiller(refus: smtplib.SMTPAuthenticationError, serveur: str) -> str:
    """Dit quoi faire quand la boîte refuse le compte.

    Args:
        refus: Réponse du serveur.
        serveur: Son nom.

    Returns:
        Une phrase à montrer.
    """
    texte = refus.smtp_error
    reponse = texte.decode(errors="replace") if isinstance(texte, bytes) else str(texte)
    if "5.7.139" in reponse:
        return (
            "Microsoft 365 refuse les mots de passe pour cette boîte. Réglez-la avec une clé"
            " d'application."
        )
    if refus.smtp_code < 500:
        return (
            f"La boîte d'envoi ne s'ouvre pas pour le moment (code {refus.smtp_code}). Il y a"
            " peut-être eu trop d'essais."
        )
    if serveur.lower().endswith((".gmail.com", ".google.com")):
        return (
            "La boîte d'envoi refuse ce mot de passe. Google demande un mot de passe"
            " d'application, pas celui du compte."
        )
    return "La boîte d'envoi refuse ce compte ou ce mot de passe."


def _refuser_l_adresse(code: int) -> str:
    """Dit que le serveur ne veut pas de l'adresse de la personne.

    Args:
        code: Sa réponse. À partir de 500, ce sera toujours non.

    Returns:
        Une phrase à montrer.
    """
    if code >= 500:
        return f"L'adresse de la personne est refusée : elle n'existe sans doute pas (code {code})."
    return f"Le serveur ne peut pas livrer à cette adresse maintenant (code {code})."


def demander_un_jeton(acces: AccesMicrosoft, *, adresse: str = MICROSOFT) -> Jeton:
    """Échange la clé d'application contre un jeton.

    Args:
        acces: La clé.
        adresse: Où la donner. Celle de Microsoft, sauf dans un test.

    Returns:
        Le jeton.

    Raises:
        EntreeRefuseeError: Microsoft refuse la clé.
        TravailRefuseError: Microsoft ne répond pas.
    """
    demande = urllib.request.Request(  # noqa: S310 : l'adresse n'est pas une saisie.
        f"{adresse}/{acces.locataire}/oauth2/v2.0/token",
        data=urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": acces.application,
                "client_secret": acces.secret,
                "scope": _PORTEE,
            }
        ).encode(),
    )
    try:
        with urllib.request.urlopen(demande, timeout=ATTENTE) as reponse:  # noqa: S310
            recu = cast("dict[str, object]", json.load(reponse))
            return Jeton(str(recu["access_token"]), int(str(recu["expires_in"])))
    except urllib.error.HTTPError as refus:
        with refus:
            raise EntreeRefuseeError(
                f"Microsoft refuse la clé d'application (code {refus.code}). Son secret a peut-être"
                " expiré."
            ) from refus
    except (OSError, ValueError, KeyError) as erreur:
        raise TravailRefuseError("Microsoft ne répond pas à la demande de connexion.") from erreur
