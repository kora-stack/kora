"""Journal d'audit, et tables du socle dont il suit les changements."""

from app.base.audit import (
    creer_le_journal,
    ne_plus_tenir_le_journal,
    retirer_le_journal,
    sans_journal,
    tenir_le_journal,
)

revision = "0005"
down_revision = "0004"

# Elles ne changent ni une donnée ni un droit. Une personne malveillante qui essaie des mots de
# passe remplirait sinon le journal.
_SANS = {
    "sessions": "une ligne par connexion, changée à chaque demande",
    "liens": "liens de connexion à usage unique",
    "codes_de_secours": "codes à usage unique",
    "echecs_de_connexion": "essais refusés, écrits dans le journal technique",
    "envois": "copie d'une demande, contre les doublons",
    "versions_des_droits": "compteur, qui avance quand un droit change",
}


def upgrade() -> None:
    """Crée le journal, et le fait tenir pour les comptes, les rôles et leurs droits."""
    creer_le_journal()
    tenir_le_journal(
        "comptes",
        nom="nom",
        caches=("mot_de_passe", "secret_du_code"),
        ignores=("secret_propose", "dernier_pas", "cree_le"),
    )
    tenir_le_journal("roles", nom="nom")
    tenir_le_journal("droits_des_roles", nom="droit", element="role_id")
    for table, raison in _SANS.items():
        sans_journal(table, raison)


def downgrade() -> None:
    """Retire le journal et tout ce qu'il contient."""
    for table in ("comptes", "roles", "droits_des_roles"):
        ne_plus_tenir_le_journal(table)
    retirer_le_journal()
