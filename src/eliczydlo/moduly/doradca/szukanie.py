"""Uproszczenie tekstu do wyszukiwania: ten sam zapis dla liter z ogonkami i bez nich."""

from __future__ import annotations

import re
import unicodedata

# Znaki przestankowe i podkreślenie zamieniamy na spację, żeby „jpk-ewp” i „jpk ewp” szukały tak samo.
_PRZESTANKOWE = re.compile(r"[^\w\s]|_")


def uprosc(tekst: str) -> str:
    male = tekst.lower().replace("ł", "l")
    # Rozkład NFKD oddziela ogonki, a ich znaki łączące usuwamy, żeby „ą” dało „a”.
    bez_ogonkow = "".join(znak for znak in unicodedata.normalize("NFKD", male) if not unicodedata.combining(znak))
    return " ".join(_PRZESTANKOWE.sub(" ", bez_ogonkow).split())
