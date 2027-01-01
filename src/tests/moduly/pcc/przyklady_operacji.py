"""Przykłady operacji PCC dla wspólnego testu wejść (FB-7).

Każdy przykład ma wynik albo kod odmowy. Operacje PCC nie czytają configu firmy, więc przykłady nie oznaczają `bez_firmy`.
Zapis czynności z wynikiem zawiera cały ślad obliczenia, dlatego wynik sprawdzają testy usługi, a tu są odmowy i lista.
"""

from __future__ import annotations

from eliczydlo.moduly.pcc.dane import ListaCzynnosci
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis czynności tworzy wiersz sam, więc przykład nie przygotowuje stanu."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="pcc.czynnosc_zapisz",
        opis="JDG, pożyczka od wspólnika: jednoosobowa działalność nie ma wspólników, program odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "POZYCZKA_ZACIAGNIETA"),
            ("dzien", "2026-11-10"),
            ("wartosc", "5000.00"),
            ("pozyczkodawca", "WSPOLNIK"),
        ),
        wynik=None,
        kod_odmowy="pcc.jdg_bez_wspolnikow",
    ),
    PrzykladOperacji(
        klucz="pcc.czynnosc_zapisz",
        opis="Zakup od osoby z polem deklaracji PCC-3: to pole nie dotyczy zakupu, więc zapis odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "ZAKUP_OD_OSOBY_PRYWATNEJ"),
            ("dzien", "2026-11-10"),
            ("wartosc", "5000.00"),
            ("deklaracja", "DO_ZLOZENIA"),
        ),
        wynik=None,
        kod_odmowy="pcc.pole_nie_dotyczy",
    ),
    PrzykladOperacji(
        klucz="pcc.czynnosc_zapisz",
        opis="Pożyczka od osoby z I grupy bez podanej sumy wcześniejszych pożyczek: program pyta, zanim policzy.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "POZYCZKA_ZACIAGNIETA"),
            ("dzien", "2026-11-10"),
            ("wartosc", "50000.00"),
            ("pozyczkodawca", "I_GRUPA"),
        ),
        wynik=None,
        kod_odmowy="pcc.brak_wczesniejszych",
    ),
    PrzykladOperacji(
        klucz="pcc.czynnosc_wycofaj",
        opis="Nie ma czynności o numerze 999, więc wycofanie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("czynnosc_id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="pcc.nieznana_czynnosc",
    ),
    PrzykladOperacji(
        klucz="pcc.czynnosci",
        opis="Firma bez czynności: lista czynności PCC jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=ListaCzynnosci(czynnosci=()),
    ),
)
