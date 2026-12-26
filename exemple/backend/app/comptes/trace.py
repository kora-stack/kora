"""Ce qui arrive à un compte sans rien changer dans la base, écrit au journal d'audit."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.base.audit import noter, tables_suivies
from app.comptes.modeles import Compte


async def tracer(session: AsyncSession, compte: Compte, fait: str) -> None:
    """Écrit au journal d'audit une connexion, un lien créé ou un autre geste sur un compte.

    Un projet peut avoir choisi que les comptes ne tiennent pas de journal : rien n'est alors
    écrit, et chacun se connecte quand même.

    Args:
        session: Session de la base.
        compte: Le compte concerné.
        fait: Ce qui s'est passé, en quelques mots, sans adresse de visiteur ni secret.
    """
    if Compte.__tablename__ in await tables_suivies(session):
        await noter(session, fait, compte)
