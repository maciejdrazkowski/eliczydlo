"""Potwierdzenie podglądu: zapis idzie tylko dla tego, co użytkownik faktycznie zobaczył.

Skrót liczymy z kanonicznego JSON-a podglądu. Ten sam podgląd daje ten sam skrót, a
każda zmiana pola zmienia skrót.
"""

from __future__ import annotations

import hashlib

from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu
from eliczydlo.silnik.odmowa import Odmowa


def skrot(podglad: object) -> str:
    # Skrót podglądu ma 16 znaków, jak ten, który człowiek przepisuje przy potwierdzeniu
    return hashlib.sha256(do_json(podglad).encode("utf-8")).hexdigest()[:16]


def sprawdz(k: Kontekst | KontekstProgramu, podglad: object) -> None:
    if k.potwierdzony_podglad is None:
        raise Odmowa(
            kod="potwierdzenie.brak",
            komunikat="Podgląd nie został potwierdzony.",
            co_dalej="Pokaż podgląd i potwierdź go przed zapisem.",
        )
    if k.potwierdzony_podglad != skrot(podglad):
        raise Odmowa(
            kod="potwierdzenie.nieaktualne",
            komunikat="Dane zmieniły się po potwierdzeniu podglądu.",
            co_dalej="Pokaż nowy podgląd i potwierdź go ponownie.",
        )
