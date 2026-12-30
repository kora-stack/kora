"""Contrôle de ce qu'une personne a saisi, avant de l'enregistrer.

Le contrat dit la forme de chaque champ : un texte, 200 caractères au plus. Ce fichier
ajoute ce qu'il ne sait pas dire. Il ne connaît ni la base ni le web : le « metier.py »
d'un module s'en sert, et ses tests n'ont besoin de rien.
"""

import unicodedata
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import overload

from app import horloge
from app.contacts import (
    PAYS,
    CodePays,
    compter_les_chiffres,
    est_efface,
    lire_un_email,
    lire_un_lien,
    lire_un_telephone,
)
from app.formes import decrire_une_forme, exemple_de_forme, lire_une_forme

CHIFFRES = 14
"""Chiffres d'un nombre à virgule, décimales comprises : ceux que la base garde."""


def normaliser(texte: str) -> str:
    """Donne la même écriture à deux textes qui se lisent pareil.

    Une même lettre accentuée s'écrit de deux façons, et une recherche n'en trouverait
    qu'une : ce qui est enregistré et ce qui est cherché passent tous deux par ici.

    Args:
        texte: Ce qui a été saisi.

    Returns:
        Le texte, sans les espaces du début et de la fin.
    """
    return unicodedata.normalize("NFC", texte).strip()


class SaisieRefuseeError(Exception):
    """Des champs ne conviennent pas. L'API répond 422 et nomme chacun (app/erreurs.py).

    Attributes:
        refus: Ce qui ne va pas, par nom de champ, pour la personne qui a saisi.
        au_journal: La même chose, sans rien de ce qu'elle a saisi : une date de naissance n'a pas à
            rester dans le journal, ni à se montrer à quelqu'un d'autre.
    """

    def __init__(self, refus: dict[str, str], au_journal: dict[str, str] | None = None) -> None:
        """Prépare le refus.

        Args:
            refus: Ce qui ne va pas, par nom de champ.
            au_journal: Une autre phrase pour le journal, par nom de champ, là où celle de « refus »
                montre une valeur saisie.
        """
        super().__init__(", ".join(refus))
        self.refus = refus
        self.au_journal = refus | (au_journal or {})


class Controle:
    """Contrôle les champs d'une saisie un par un, puis les refuse tous à la fois.

    La personne voit ainsi toutes ses erreurs d'un coup.

    Example:
        Contrôler une facture::

            controle = Controle()
            numero = controle.texte("numero", saisie.numero)
            montant = controle.argent("montant", saisie.montant)
            if saisie.echeance < saisie.emise_le:
                controle.refuser("echeance", "Elle vient avant la date de la facture.")
            controle.finir()
    """

    def __init__(self) -> None:
        """Commence sans aucun refus."""
        self._refus: dict[str, str] = {}
        self._au_journal: dict[str, str] = {}

    def refuser(self, champ: str, raison: str, *, au_journal: str | None = None) -> None:
        """Refuse un champ. S'il l'est déjà, la première raison reste.

        Args:
            champ: Son nom dans le contrat.
            raison: Ce qui ne va pas, pour la personne.
            au_journal: La phrase du journal, si « raison » montre une valeur saisie : elle peut
                être réservée à certains, et le journal se lit par d'autres.
        """
        if champ in self._refus:
            return
        self._refus[champ] = raison
        if au_journal is not None:
            self._au_journal[champ] = au_journal

    def texte(self, champ: str, valeur: str) -> str:
        """Nettoie un texte obligatoire, sur une ligne.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            Le texte, sans les espaces du début et de la fin.
        """
        propre = self.texte_facultatif(champ, valeur)
        if propre is None:
            self.refuser(champ, "Ce champ est obligatoire.")
        return propre or ""

    def texte_facultatif(self, champ: str, valeur: str | None) -> str | None:
        """Nettoie un texte qui peut manquer, sur une ligne.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            Le texte, sans les espaces du début et de la fin, ou None s'il n'a rien de
            visible.
        """
        propre = normaliser(valeur or "")
        genres = {unicodedata.category(caractere) for caractere in propre}
        # « Cs » : un demi-caractère, que JSON accepte et qu'aucune réponse ne sait écrire.
        if genres & {"Cc", "Cs"}:
            self.refuser(champ, "Ce texte contient un caractère interdit.")
        # « Cf » : des caractères que rien ne montre, comme l'espace de largeur nulle.
        return propre if genres - {"Cf", "Zs"} else None

    def texte_long(self, champ: str, valeur: str) -> str:
        """Nettoie un texte obligatoire, sur plusieurs lignes.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            Le texte, sans les espaces du début et de la fin. Ses lignes sont gardées.
        """
        propre = self.texte_long_facultatif(champ, valeur)
        if propre is None:
            self.refuser(champ, "Ce champ est obligatoire.")
        return propre or ""

    def texte_long_facultatif(self, champ: str, valeur: str | None) -> str | None:
        """Nettoie un texte qui peut manquer, sur plusieurs lignes.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            Le texte, avec ses lignes, ou None s'il n'a rien de visible.
        """
        # Windows finit une ligne par deux caractères : l'écran et la base n'en veulent qu'un.
        lignes = normaliser(valeur or "").replace("\r\n", "\n").replace("\r", "\n")
        # La tabulation vient d'un texte collé. Le reste est contrôlé comme sur une ligne.
        une_ligne = self.texte_facultatif(champ, lignes.replace("\n", " ").replace("\t", " "))
        return None if une_ligne is None else lignes

    def telephone(self, champ: str, valeur: str, pays: CodePays | None = None) -> str:
        """Contrôle un numéro de téléphone obligatoire.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.
            pays: Pays du champ, comme « CI » : le nombre de chiffres est alors contrôlé, et le
                numéro n'a qu'une écriture. Sans lui, un numéro de n'importe quel pays passe.

        Returns:
            Le numéro, écrit comme la personne l'a écrit, ou avec son indicatif si le champ a un
            pays.
        """
        return self._obligatoire(champ, self.telephone_facultatif(champ, valeur, pays))

    def telephone_facultatif(
        self, champ: str, valeur: str | None, pays: CodePays | None = None
    ) -> str | None:
        """Contrôle un numéro de téléphone qui peut manquer.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.
            pays: Pays du champ, comme pour « telephone ».

        Returns:
            La même chose, ou None s'il n'y a rien de visible.
        """
        phrase = "Écrivez un numéro de téléphone, comme +225 07 00 00 00 00."
        if pays is not None:
            phrase = (
                f"Écrivez les {compter_les_chiffres(pays)} chiffres du numéro, "
                f"comme {PAYS[pays].exemple}, ou un numéro étranger avec son +."
            )
        return self._contact(champ, valeur, lambda texte: lire_un_telephone(texte, pays), phrase)

    def forme(self, champ: str, valeur: str, forme: str) -> str:
        """Contrôle un texte obligatoire qui suit une forme, comme une plaque.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.
            forme: La forme, comme « AA-000-AA » : « A » est une lettre, « 0 » un chiffre.

        Returns:
            Le texte, en majuscules et avec les séparateurs de la forme.
        """
        return self._obligatoire(champ, self.forme_facultative(champ, valeur, forme))

    def forme_facultative(self, champ: str, valeur: str | None, forme: str) -> str | None:
        """Contrôle un texte qui suit une forme, et qui peut manquer.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.
            forme: La forme, comme pour « forme ».

        Returns:
            La même chose, ou None s'il n'y a rien de visible.
        """
        phrase = f"Écrivez-le comme {exemple_de_forme(forme)} : {decrire_une_forme(forme)}."
        return self._contact(champ, valeur, lambda texte: lire_une_forme(texte, forme), phrase)

    def email(self, champ: str, valeur: str) -> str:
        """Contrôle une adresse e-mail obligatoire.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            L'adresse.
        """
        return self._obligatoire(champ, self.email_facultatif(champ, valeur))

    def email_facultatif(self, champ: str, valeur: str | None) -> str | None:
        """Contrôle une adresse e-mail qui peut manquer.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            La même chose, ou None s'il n'y a rien de visible.
        """
        return self._contact(
            champ, valeur, lire_un_email, "Écrivez une adresse e-mail, comme awa@exemple.ci."
        )

    def web(self, champ: str, valeur: str) -> str:
        """Contrôle l'adresse d'une page web obligatoire.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            L'adresse, avec « https:// » devant s'il manquait.
        """
        return self._obligatoire(champ, self.web_facultatif(champ, valeur))

    def web_facultatif(self, champ: str, valeur: str | None) -> str | None:
        """Contrôle l'adresse d'une page web qui peut manquer.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.

        Returns:
            La même chose, ou None s'il n'y a rien de visible.
        """
        return self._contact(
            champ, valeur, lire_un_lien, "Écrivez l'adresse d'une page, comme https://exemple.ci."
        )

    def plusieurs[Code: Enum](self, champ: str, valeur: list[Code]) -> list[Code]:
        """Contrôle plusieurs choix cochés, dont un au moins est obligatoire.

        Args:
            champ: Nom du champ.
            valeur: Les choix, dans l'ordre où ils ont été envoyés.

        Returns:
            Les mêmes, dans l'ordre du contrat et chacun une fois : les mêmes cases donnent ainsi
            toujours la même valeur, et le journal ne note pas un changement qui n'en est pas un.
        """
        ranges = self.plusieurs_facultatif(champ, valeur)
        if ranges is None:
            self.refuser(champ, "Cochez au moins un choix.")
        return ranges or []

    def plusieurs_facultatif[Code: Enum](
        self, champ: str, valeur: list[Code] | None
    ) -> list[Code] | None:
        """Range plusieurs choix cochés, comme les allergies d'un patient. Elle ne refuse rien.

        Args:
            champ: Nom du champ, comme pour les autres règles.
            valeur: Les choix, ou None si rien n'est coché.

        Returns:
            Les mêmes, dans l'ordre du contrat et chacun une fois. None si la liste est vide.
        """
        if not valeur:
            return None
        return [code for code in type(valeur[0]) if code in valeur]

    def _obligatoire(self, champ: str, valeur: str | None) -> str:
        """Refuse un champ resté vide.

        Args:
            champ: Nom du champ.
            valeur: Sa valeur, ou None s'il est vide.

        Returns:
            La valeur, ou un texte vide.
        """
        if valeur is None:
            self.refuser(champ, "Ce champ est obligatoire.")
        return valeur or ""

    def _contact(
        self, champ: str, valeur: str | None, lire: Callable[[str], str | None], phrase: str
    ) -> str | None:
        """Lit un téléphone, une adresse, un lien, ou un texte qui suit une forme.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi.
            lire: Sa règle (app/contacts.py ou app/formes.py), qui rend None pour ce qui ne
                convient pas.
            phrase: Ce qu'il faut écrire, pour la personne.

        Returns:
            Ce que la règle garde, None si rien n'est visible, ou un texte vide s'il est refusé.
            « Effacé » passe : c'est la valeur d'une personne effacée.
        """
        genres = {unicodedata.category(caractere) for caractere in valeur or ""}
        if not genres - {"Cc", "Cf", "Zs", "Zl", "Zp"}:
            return None
        lu = valeur if est_efface(valeur or "") else lire(valeur or "")
        if lu is None:
            self.refuser(champ, phrase)
        return lu or ""

    @overload
    def argent(self, champ: str, valeur: Decimal) -> Decimal: ...
    @overload
    def argent(self, champ: str, valeur: Decimal | None) -> Decimal | None: ...
    def argent(self, champ: str, valeur: Decimal | None) -> Decimal | None:
        """Contrôle une somme d'argent. Elle n'est jamais arrondie : trop précise, elle est refusée.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi, ou None si le champ est facultatif.

        Returns:
            La somme, avec deux chiffres après la virgule.
        """
        return self.nombre(champ, valeur, 2)

    @overload
    def nombre(self, champ: str, valeur: Decimal, decimales: int) -> Decimal: ...
    @overload
    def nombre(self, champ: str, valeur: Decimal | None, decimales: int) -> Decimal | None: ...
    def nombre(self, champ: str, valeur: Decimal | None, decimales: int) -> Decimal | None:
        """Contrôle un nombre à virgule, comme un poids. Trop précis, il est refusé, jamais arrondi.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi, ou None si le champ est facultatif.
            decimales: Chiffres que la base garde après la virgule.

        Returns:
            Le nombre, avec autant de chiffres après la virgule.
        """
        if valeur is None:
            return None
        # « abs » calculerait, et échoue sur « 1e1000000 ».
        if valeur.copy_abs() >= Decimal(10) ** (CHIFFRES - decimales):
            self.refuser(champ, "Ce nombre est trop grand.")
            return valeur
        # Ajouter zéro change « -0 » en « 0 ».
        arrondie = valeur.quantize(Decimal(1).scaleb(-decimales)) + 0
        if arrondie != valeur:
            chiffres = "1 chiffre" if decimales == 1 else f"{decimales} chiffres"
            self.refuser(champ, f"{chiffres} au plus après la virgule.")
        return arrondie

    def borner(
        self,
        champ: str,
        valeur: Decimal | int | None,
        *,
        minimum: int | str | None = None,
        maximum: int | str | None = None,
    ) -> None:
        """Refuse un nombre trop petit ou trop grand, comme une remise de 60 %.

        Args:
            champ: Nom du champ.
            valeur: Le nombre, ou None si le champ est facultatif et vide : il convient alors.
            minimum: Le plus petit admis. Un nombre à virgule s'écrit en texte, « "36.5" » : Python
                en ferait un nombre inexact. None : pas de minimum.
            maximum: Le plus grand admis, écrit pareil. None : pas de maximum.

        Example:
            Une remise va de 0 à 50 %::

                controle.borner("remise", propre.remise, minimum=0, maximum=50)
        """
        if valeur is None:
            return
        trop_petit = minimum is not None and valeur < Decimal(minimum)
        if not trop_petit and (maximum is None or valeur <= Decimal(maximum)):
            return
        if maximum is None:
            phrase = f"{_lisible(minimum)} au moins."
        elif minimum is None:
            phrase = f"{_lisible(maximum)} au plus."
        else:
            phrase = f"Entre {_lisible(minimum)} et {_lisible(maximum)}."
        self.refuser(champ, phrase)

    @overload
    def date_heure(self, champ: str, valeur: datetime) -> datetime: ...
    @overload
    def date_heure(self, champ: str, valeur: datetime | None) -> datetime | None: ...
    def date_heure(self, champ: str, valeur: datetime | None) -> datetime | None:
        """Contrôle une date avec son heure : une horloge du lieu doit pouvoir la montrer.

        Là où l'heure change au printemps, une heure manque cette nuit-là. Le premier et le
        dernier jour du calendrier, en l'an 1 et en 9999, sont refusés : rien ne se calcule à partir
        d'eux.

        Args:
            champ: Nom du champ.
            valeur: Ce qui a été saisi, sans fuseau, ou None si le champ est facultatif.

        Returns:
            La même valeur.
        """
        if valeur is not None and valeur.date() in (date.min, date.max):
            # Une addition ou un changement de fuseau sortirait du calendrier, et la base écrit le
            # tout premier instant « -infinity ».
            self.refuser(champ, "Cette date est trop loin : vérifiez l'année.")
        elif valeur is not None and not horloge.existe_au_lieu(valeur):
            self.refuser(champ, "Cette heure n'existe pas : cette nuit-là, les horloges avancent.")
        return valeur

    def suivre[Jour: (date, datetime)](
        self,
        champ: str,
        valeur: Jour | None,
        autre: Jour | None,
        libelle: str,
        *,
        meme_jour: bool = False,
    ) -> None:
        """Refuse une date qui vient avant une autre du même élément : un départ avant l'arrivée.

        À n'appeler que si la personne a saisi les deux : la phrase montre l'autre date, peut-être
        réservée. La base tient la règle dans tous les cas (app/base/suites.py).

        Args:
            champ: Nom du champ.
            valeur: La date, ou None si le champ est vide : il convient alors.
            autre: Celle qu'elle suit, ou None si elle n'est pas encore connue : la règle attend.
            libelle: Nom de l'autre champ à l'écran.
            meme_jour: Vrai si les deux peuvent être égales, comme un livre rendu l'après-midi même.

        Example:
            On quitte l'hôtel au moins un jour après y être arrivé::

                controle.suivre("depart", propre.depart, propre.arrivee, "Arrivée")
        """
        if valeur is None or autre is None or valeur > autre or (meme_jour and valeur == autre):
            return
        # Celle du journal ne montre pas la date : ce peut être une naissance.
        jour, egales = f"{autre:%d/%m/%Y}", "le même jour"
        if isinstance(autre, datetime):
            jour, egales = f"{jour} à {horloge.ecrire_l_heure(autre)}", "au même moment"
        if meme_jour:
            phrase = f"Donnez une date à partir de « {libelle} » ({jour}) : {egales} ou plus tard."
        else:
            phrase = f"Donnez une date après « {libelle} » ({jour})."
        self.refuser(champ, phrase, au_journal=f"Cette date vient trop tôt après « {libelle} ».")

    def finir(self) -> None:
        """Termine le contrôle.

        Raises:
            SaisieRefuseeError: Au moins un champ a été refusé.
        """
        if self._refus:
            raise SaisieRefuseeError(self._refus, self._au_journal)


def _lisible(nombre: int | str | None) -> str:
    """Écrit un nombre comme la page le montre.

    Args:
        nombre: Le nombre, tel que « borner » le reçoit.

    Returns:
        Par exemple « 1 250,50 », avec une espace qui ne passe pas à la ligne.
    """
    entier, _, decimales = str(nombre).partition(".")
    # Le signe se garde à part : « -0 », lu comme un nombre, le perdrait.
    signe = "-" * entier.startswith("-")
    groupe = signe + f"{abs(int(entier)):,}".replace(",", "\u202f")
    return f"{groupe},{decimales}" if decimales else groupe
