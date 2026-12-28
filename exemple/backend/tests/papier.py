"""Lecture d'un document imprimé, pour les tests."""

import io

from pypdf import PdfReader


def lire_les_pages(pdf: bytes) -> list[str]:
    """Lit le texte d'un PDF.

    Args:
        pdf: Le document.

    Returns:
        Le texte de chaque page. Les espaces insécables et les retours à la ligne y sont des espaces
        ordinaires.
    """
    pages = PdfReader(io.BytesIO(pdf)).pages
    return [" ".join(page.extract_text().split()) for page in pages]
