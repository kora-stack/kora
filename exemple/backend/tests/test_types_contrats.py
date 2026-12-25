"""Types issus des contrats."""

from pathlib import Path

import pytest

from outils import types_contrats


def test_les_types_sont_a_jour() -> None:
    assert types_contrats.ecarts() == []


def test_aucun_en_tete_d_outil() -> None:
    for contenu in types_contrats.fabriquer().values():
        assert "generated" not in contenu.lower()
        assert contenu.startswith("# Types issus de contrats/")


def test_signale_un_fichier_modifie_absent_ou_en_trop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Les vrais types ne sont pas touchés.
    monkeypatch.setattr(types_contrats, "SORTIE", tmp_path)
    types_contrats.ecrire()
    assert types_contrats.ecarts() == []

    (tmp_path / "systeme.py").write_text("# retouché\n", encoding="utf-8")
    (tmp_path / "commun.py").unlink()
    vieux = (tmp_path / "roles.py").read_text("utf-8")
    (tmp_path / "vieux.py").write_text(vieux, encoding="utf-8")
    # Ce fichier-là ne vient pas d'un contrat : il reste où il est.
    (tmp_path / "aide.py").write_text("AIDE = 1\n", encoding="utf-8")
    avant = (tmp_path / "roles.py").stat().st_mtime_ns

    assert types_contrats.ecarts() == ["commun.py", "systeme.py", "vieux.py"]
    types_contrats.ecrire()
    assert types_contrats.ecarts() == []
    assert not (tmp_path / "vieux.py").exists()
    assert (tmp_path / "aide.py").read_text("utf-8") == "AIDE = 1\n"
    # « kora dev » relancerait l'API pour un fichier réécrit à l'identique.
    assert (tmp_path / "roles.py").stat().st_mtime_ns == avant


@pytest.mark.parametrize(
    ("avant", "apres", "message"),
    [
        ("type: string", "type: chose: string", "contrats/essai.yaml, ligne 9 : le YAML"),
        ("schemas/Nom", "schemas/Non", "« $ref: #/components/schemas/Non » ne mène à rien"),
        ("schemas/Nom", "x/y/z", "« $ref: #/components/x/y/z » ne mène à rien"),
        ('"#/comp', '"./absent.yaml#/comp', "« $ref: ./absent.yaml#/components/schemas/Nom »"),
        ("schemas/Nom", "schemas/Fiche/oneOf/4", "schemas/Fiche/oneOf/4 » ne mène à rien"),
        ("title: Essai", "title: \a", "contrats/essai.yaml : un caractère n'y a pas sa place"),
    ],
)
def test_un_contrat_mal_ecrit_le_dit_en_une_ligne(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    avant: str,
    apres: str,
    message: str,
) -> None:
    contrat = """openapi: 3.1.0
info: { title: Essai, version: 0.1.0 }
paths: {}
components:
  schemas:
    Fiche:
      type: object
      properties: { nom: { $ref: "#/components/schemas/Nom" } }
    Nom: { type: string }
"""
    monkeypatch.setattr(types_contrats, "CONTRATS", tmp_path)
    (tmp_path / "essai.yaml").write_text(contrat, encoding="utf-8")
    types_contrats.controler()

    (tmp_path / "essai.yaml").write_text(contrat.replace(avant, apres), encoding="utf-8")

    for arguments in ([], ["--verifier"]):
        assert types_contrats.principal(arguments) == 1
        ecrit = capfd.readouterr()
        assert message in ecrit.err
        assert len(ecrit.err.splitlines()) == 1


@pytest.mark.parametrize(
    "renvoi",
    [
        "#/paths/~1api~1fiches~1{numero}/get/responses/200",
        "#/paths/~1api~1fiches~1%7Bnumero%7D/get/responses/200",
        "#/components/schemas/Choix/oneOf/1",
        "./voisin.yaml",
    ],
)
def test_un_renvoi_juste_est_accepte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, renvoi: str
) -> None:
    monkeypatch.setattr(types_contrats, "CONTRATS", tmp_path)
    (tmp_path / "voisin.yaml").write_text("type: string", encoding="utf-8")
    (tmp_path / "essai.yaml").write_text(
        f"""paths:
  /api/fiches/{{numero}}: {{ get: {{ responses: {{ 200: {{ description: La fiche }} }} }} }}
components:
  schemas:
    Choix: {{ oneOf: [{{ type: string }}, {{ type: integer }}] }}
    Copie: {{ $ref: "{renvoi}" }}
""",
        encoding="utf-8",
    )
    types_contrats.controler()


@pytest.mark.parametrize(
    ("nom", "contenu", "message"),
    [
        ("été.yaml", b"", "son nom"),
        ("bons-de-commande.yaml", b"", "son nom"),
        ("class.yaml", b"", "son nom"),
        ("ventes.yml", b"", ".yaml"),
        ("ventes/factures.yaml", b"", "directement dans contrats/"),
        ("ventes.yaml", "title: Été".encode("latin-1"), "UTF-8"),
    ],
)
def test_un_contrat_mal_range_est_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nom: str, contenu: bytes, message: str
) -> None:
    monkeypatch.setattr(types_contrats, "CONTRATS", tmp_path)
    (tmp_path / nom).parent.mkdir(exist_ok=True)
    (tmp_path / nom).write_bytes(contenu)
    with pytest.raises(types_contrats.ContratRefuseError, match=message) as refus:
        types_contrats.controler()
    assert f"contrats/{nom}" in str(refus.value)
