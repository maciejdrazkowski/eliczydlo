"""Przykłady operacji VAT, które tylko odczytują stan, dla wspólnego testu wejść.

Dane są fikcyjne. Wynik tych operacji to ślad obliczenia z kwotami i ustaleniami, którego przykład nie przepisuje.
Każdy przykład pokazuje więc odmowę, którą zgłasza sama operacja, zanim policzy cokolwiek. Firma w przykładach jest
zwolniona z VAT i nie ma żadnej sprzedaży ani rozpoczęcia, więc odmowy wynikają z samego stanu firmy.
"""

from __future__ import annotations

from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odczyt bez zapisu, firma zostaje w stanie początkowym."""


PRZYKLADY_ODCZYT: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.import_sprawdz",
        opis="Import towarów 10 stycznia 2027 r. u firmy zwolnionej z VAT: odmowa, import nie rozlicza się w deklaracji.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dlug_celny", "2027-01-10"),
            ("zaswiadczenia", ""),
            ("oswiadczenie", "nie"),
            ("dokumenty_u_naczelnika", "nie"),
            ("przedstawiciel", "nie"),
            ("aeo_lub_uproszczenie", "nie"),
            ("przedstawiciel_uzupelnienie_lub_zamkniecie", "nie"),
        ),
        wynik=None,
        kod_odmowy="vat.import_zwolniony",
    ),
    PrzykladOperacji(
        klucz="vat.waluta_przelicz",
        opis="Kwota 1 000 EUR z kursem EBC bez wpisanego kursu: odmowa, program prosi o kurs EBC.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "1000.00"),
            ("waluta", "EUR"),
            ("zrodlo", "EBC"),
            ("dzien_odniesienia", "2026-12-20"),
            ("przeznaczenie", "PODSTAWA"),
            ("kurs_ebc", ""),
            ("dzien_kursu_ebc", ""),
        ),
        wynik=None,
        kod_odmowy="vat.brak_kursu_ebc_przeliczenia",
    ),
    PrzykladOperacji(
        klucz="vat.zmiana_danych",
        opis="Zgłoszona zmiana danych firmy bez odpowiedzi, czy zmieniły się tylko dane z NIP: odmowa, trzeba zaznaczyć.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-12-20"), ("tylko_dane_z_nip", ""), ("zmiana_urzedu", "")),
        wynik=None,
        kod_odmowy="vat.brak_odpowiedzi_o_zmianie",
    ),
    PrzykladOperacji(
        klucz="vat.limit",
        opis="Limit zwolnienia za 2027 r. bez wpisanego dnia pierwszej sprzedaży: odmowa, program go nie zna.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2027"),),
        wynik=None,
        kod_odmowy="vat.brak_pierwszej_czynnosci",
    ),
    PrzykladOperacji(
        klucz="vat.powrot",
        opis="Powrót do zwolnienia 30 czerwca 2027 r. dla firmy, która już jest zwolniona: odmowa.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2027-06-30"),),
        wynik=None,
        kod_odmowy="vat.powrot_zwolniony",
    ),
)
