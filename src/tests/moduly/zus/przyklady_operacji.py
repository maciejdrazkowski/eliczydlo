"""Przykłady operacji modułu zus dla wspólnego testu wejść.

Operacje ZUS tylko liczą przepisy i zwracają ślad obliczenia, którego nie da się porównać z wynikiem w przykładzie.
Dlatego każdy przykład ma kod odmowy, a wynik sprawdza test reguły. Firma JDG z przykładów nie ma wiersza w bazie,
a żadna z tych operacji go nie czyta, więc przykłady nie przygotowują stanu.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Operacja liczy tylko z przepisów, więc przykład nie przygotowuje stanu firmy."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="zus.korekta_sprawdz",
        opis="Deklarowana podstawa obniżona za ten sam miesiąc: odmowa, korekty nie da się tak zrobić.",
        przygotuj=_bez_stanu,
        teksty=(
            ("przyczyna", "WLASNA"),
            ("dzien", "2026-12-31"),
            ("podstawa_deklarowana", "nie"),
            ("obnizenie_deklarowanej", "tak"),
            ("tylko_deklaracja", "nie"),
        ),
        wynik=None,
        kod_odmowy="zus.deklarowana_bez_korekty",
    ),
    PrzykladOperacji(
        klucz="zus.przedawnienie_pokaz",
        opis="Dwa zawieszenia biegu nachodzą na siebie w czerwcu: odmowa, okresy nie są łączone po cichu.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rodzaj", "SKLADKI"),
            ("dzien_odniesienia", "2026-02-20"),
            ("na_dzien", "2026-12-31"),
            ("zawieszenia.0.od", "2026-03-01"),
            ("zawieszenia.0.do", "2026-06-30"),
            ("zawieszenia.1.od", "2026-06-01"),
            ("zawieszenia.1.do", "2026-09-30"),
            ("zabezpieczona", "nie"),
        ),
        wynik=None,
        kod_odmowy="zus.zawieszenia_nakladaja_sie",
    ),
    PrzykladOperacji(
        klucz="zus.zwrot_pokaz",
        opis="Składki opłacone w maju 2024, a pytanie o 2030 rok: prawo do zwrotu już się przedawniło, więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("oplacono", "2024-05-10"),
            ("zawieszenia.0.od", "2024-01-01"),
            ("zawieszenia.0.do", "2024-02-29"),
            ("na_dzien", "2030-01-01"),
        ),
        wynik=None,
        kod_odmowy="zus.zwrot_przedawniony",
    ),
    PrzykladOperacji(
        klucz="zus.reczna_zapisz",
        opis="Kwota za miesiąc wpisana i dla osoby, i dla wspólnika: odmowa, wpis ma jednego adresata.",
        przygotuj=_bez_stanu,
        teksty=(
            ("osoba_id", "1"),
            ("wspolnik_id", "2"),
            ("miesiac", "2026-06"),
            ("rodzaj", "SPOLECZNE"),
            ("kwota", "100.00"),
        ),
        wynik=None,
        kod_odmowy="zus.reczna_czyja",
    ),
    PrzykladOperacji(
        klucz="zus.reczna_zapisz",
        opis="Fundusz Pracy i FGŚP wpisany ręcznie: odmowa, te składki nie wpisują się ręcznie.",
        przygotuj=_bez_stanu,
        teksty=(
            ("osoba_id", "1"),
            ("miesiac", "2026-06"),
            ("rodzaj", "FP_FS"),
            ("kwota", "100.00"),
        ),
        wynik=None,
        kod_odmowy="zus.reczna_fp_fs",
    ),
    PrzykladOperacji(
        klucz="zus.reczna_cofnij",
        opis="Cofnięcie wpisu bez powodu: odmowa, wpis zostaje w historii tylko z powodem.",
        przygotuj=_bez_stanu,
        teksty=(("id", "1"), ("powod", " ")),
        wynik=None,
        kod_odmowy="zus.reczna_powod_brak",
    ),
)
