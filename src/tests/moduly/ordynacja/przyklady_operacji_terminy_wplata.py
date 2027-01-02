"""Przykłady operacji listy terminów i danych wpłaty na mikrorachunek dla wspólnego testu wejść.

Dane są fikcyjne. Lista terminów za okres sprzed początku firmy jest pusta, bo firma nie ma terminów przed swoim
początkiem. Karta wpłaty dla wspólnika, którego firma nie ma, daje odmowę, zanim dojdzie do numeru mikrorachunku.
Forma zapłaty z dnia sprzed założenia firmy daje odmowę o braku cech firmy, a przelew przy JDG na KPiR daje wynik
ze śladem z przepisu. Karta wpłaty firmy bez wspólnika ma numer mikrorachunku z NIP i sumy kontrolnej.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_terminy import WynikTerminow
from eliczydlo.moduly.ordynacja.dane_wplata import KartaWplaty, WplataDoUrzedu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.slad import Obliczenie, Ustalenie
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Lista i karta nic nie zapisują, więc przykład nie przygotowuje stanu."""


PRZYKLADY_TERMINY_WPLATA: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.terminy",
        opis="Okres 1999 r., przed początkiem firmy, bez zaległości: lista jest pusta, bez uwag.",
        przygotuj=_bez_stanu,
        teksty=(("okres", "1999-12"), ("zalegle", "nie")),
        wynik=WynikTerminow(wiersze=(), niesprawdzone=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="ordynacja.forma_zaplaty",
        opis="Zapłata 1 czerwca 1999 r., przed założeniem firmy: odmowa, firma nie ma cech na ten dzień.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "1999-06-01"),
            ("kanal", "PRZELEW"),
            ("mikroprzedsiebiorca", "nie"),
            ("oplata_skarbowa", "nie"),
            ("zwiazany_z_dzialalnoscia", "tak"),
        ),
        wynik=None,
        kod_odmowy="firma.brak_cech",
    ),
    PrzykladOperacji(
        klucz="ordynacja.forma_zaplaty",
        opis=(
            "Przelew 20 stycznia 2027 r. przy JDG na KPiR, podatek związany z działalnością: forma dozwolona "
            "(art. 61 § 1 pkt 1)."
        ),
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2027-01-20"),
            ("kanal", "PRZELEW"),
            ("mikroprzedsiebiorca", "nie"),
            ("oplata_skarbowa", "nie"),
            ("zwiazany_z_dzialalnoscia", "tak"),
        ),
        wynik=Obliczenie(
            regula="ordynacja.forma_zaplaty:forma_przy_ksiegach",
            dzien=date(2027, 1, 20),
            kwoty=(),
            ustalenia=(
                Ustalenie(
                    klucz="dozwolona",
                    nazwa="Forma zapłaty dozwolona",
                    wartosc=True,
                    opis="Przelew albo instrument płatniczy przez konto w e-Urzędzie Skarbowym.",
                    przepisy=(Podstawa("DU/1997/926", "art. 61 § 1"),),
                ),
            ),
            wyniki=(),
        ),
    ),
    PrzykladOperacji(
        klucz="ordynacja.wplata_dane",
        opis="Wpłata zaliczki PIT za 1 miesiąc 2027 r. za wspólnika 999, którego firma nie ma: odmowa, karta "
        "nie powstaje.",
        przygotuj=_bez_stanu,
        teksty=(
            ("tytul", "PIT_ZALICZKA_SKALA"),
            ("okres", "2027-01"),
            ("zaplata", "2027-01-20"),
            ("kwota", "1000.00"),
            ("wspolnik_id", "999"),
        ),
        wynik=None,
        kod_odmowy="firma.brak_wspolnika",
    ),
    PrzykladOperacji(
        klucz="ordynacja.wplata_dane",
        opis=(
            "Zaliczka PIT na skali za 1 miesiąc 2027 r., zapłata 20 stycznia 2027 r. przez JDG zarejestrowaną w VAT, "
            "bez wspólnika: numer z NIP firmy, kwota 10 000 zł, karta bez kodu QR."
        ),
        przygotuj=_bez_stanu,
        teksty=(
            ("tytul", "PIT_ZALICZKA_SKALA"),
            ("okres", "2027-01"),
            ("zaplata", "2027-01-20"),
            ("kwota", "10000.00"),
            ("wspolnik_id", ""),
        ),
        wynik=KartaWplaty(
            wplata=WplataDoUrzedu(
                numer="88101000712222123456321800",
                symbol="PIT",
                okres="27M01",
                typ_identyfikatora="N",
                identyfikator="1234563218",
                tytul="PIT 27M01 / NIP 1234563218",
            ),
            kwota=Decimal("10000.00"),
            tekst_qr=None,
            obraz_qr=None,
        ),
    ),
)
