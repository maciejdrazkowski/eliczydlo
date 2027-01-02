"""Przykłady operacji modułu bank dla wspólnego testu wejść.

Każdy przykład ma wynik albo kod odmowy. Wiersze wstępne dopisuje przygotowanie przykładu tą samą usługą, której
używa program, więc id rachunków idą w kolejności zapisu: pierwszy dopisany rachunek dostaje numer 1. Numery są
fikcyjne, a ich suma kontrolna MOD 97 jest poprawna.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.bank import usluga_rachunek
from eliczydlo.moduly.bank.dane_rachunek import (
    DodajRachunek,
    ListaRachunkow,
    Rachunek,
    RodzajRachunku,
    StanKartoteki,
    WycofajRachunek,
    Wlasciciel,
    ZapisanyRachunek,
    ZrodloRachunku,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import transakcja
from tests.operacje.przyklad import PrzykladOperacji

IBAN_FIRMY = "96123456780000000000000001"
IBAN_DRUGI = "62876543210000000000000002"
IBAN_KONTRAHENTA = "07111122223333000000000004"
IBAN_BLEDNY = "19123456781234567890123457"


def _bez_stanu(k: Kontekst) -> None:
    """Dodanie rachunku tworzy wiersz sam, więc przykład nie przygotowuje stanu."""


def _rachunek(iban: str, bank: str, domyslny: bool) -> DodajRachunek:
    return DodajRachunek(
        nazwa="Firma przykładowa",
        iban=iban,
        bank=bank,
        waluta="PLN",
        domyslny=domyslny,
        rodzaj=RodzajRachunku.ROZLICZENIOWY,
    )


def _jeden_rachunek(k: Kontekst) -> None:
    usluga_rachunek.dodaj_rachunek(k, _rachunek(IBAN_FIRMY, "Bank testowy", True))


def _dwa_rachunki(k: Kontekst) -> None:
    usluga_rachunek.dodaj_rachunek(k, _rachunek(IBAN_FIRMY, "Bank testowy", True))
    usluga_rachunek.dodaj_rachunek(k, _rachunek(IBAN_DRUGI, "Bank drugi", False))


def _wycofany_drugi(k: Kontekst) -> None:
    _dwa_rachunki(k)
    usluga_rachunek.wycofaj_rachunek(k, WycofajRachunek(rachunek_id=2, powod="Konto zamknięte w banku."))


def _kontrahent(k: Kontekst) -> None:
    # Rachunek kontrahenta nie jest własny, więc nie może być domyślny na fakturach. Wstawia go usługa zapisu
    # z kontrahentem, a ta wymaga otwartej transakcji.
    with transakcja(k.conn):
        usluga_rachunek.dopisz_rachunek_kontrahenta_w_transakcji(
            k,
            None,
            "Kontrahent przykładowy",
            IBAN_KONTRAHENTA,
            "PLN",
            ZrodloRachunku.RECZNIE,
            date(2026, 12, 31),
        )


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="bank.rachunki",
        opis="Dwa rachunki własne, pierwszy domyślny: lista pokazuje oba, bez uwag o wyciągu.",
        przygotuj=_dwa_rachunki,
        teksty=(),
        wynik=ListaRachunkow(
            wiersze=(
                Rachunek(
                    id=1,
                    czyj=Wlasciciel.WLASNY,
                    nazwa="Firma przykładowa",
                    iban=IBAN_FIRMY,
                    waluta="PLN",
                    rodzaj=RodzajRachunku.ROZLICZENIOWY,
                    domyslny=True,
                    bank="Bank testowy",
                    nip=None,
                    zrodlo=ZrodloRachunku.RECZNIE,
                    zrodlo_dzien=None,
                    stan=StanKartoteki.CZYNNY,
                    w_wykazie=None,
                    sprawdzono=None,
                ),
                Rachunek(
                    id=2,
                    czyj=Wlasciciel.WLASNY,
                    nazwa="Firma przykładowa",
                    iban=IBAN_DRUGI,
                    waluta="PLN",
                    rodzaj=RodzajRachunku.ROZLICZENIOWY,
                    domyslny=False,
                    bank="Bank drugi",
                    nip=None,
                    zrodlo=ZrodloRachunku.RECZNIE,
                    zrodlo_dzien=None,
                    stan=StanKartoteki.CZYNNY,
                    w_wykazie=None,
                    sprawdzono=None,
                ),
            ),
            uwagi=(),
        ),
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_dodaj",
        opis="Pierwszy rachunek firmy, ustawiony jako domyślny: zapis zostaje, a wynik podaje jego numer.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nazwa", "Firma przykładowa"),
            ("iban", IBAN_FIRMY),
            ("bank", "Bank testowy"),
            ("waluta", "PLN"),
            ("domyslny", "tak"),
            ("rodzaj", "ROZLICZENIOWY"),
        ),
        wynik=ZapisanyRachunek(id=1, iban=IBAN_FIRMY),
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_dodaj",
        opis="Numer z błędną sumą kontrolną MOD 97: odmowa, nic nie zostaje zapisane.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nazwa", "Firma przykładowa"),
            ("iban", IBAN_BLEDNY),
            ("bank", "Bank testowy"),
            ("waluta", "PLN"),
            ("domyslny", "nie"),
            ("rodzaj", "ROZLICZENIOWY"),
        ),
        wynik=None,
        kod_odmowy="bank.zly_numer",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_dodaj",
        opis="Rachunek o tym numerze jest już na liście: odmowa, pierwszy wpis zostaje.",
        przygotuj=_jeden_rachunek,
        teksty=(
            ("nazwa", "Firma przykładowa"),
            ("iban", IBAN_FIRMY),
            ("bank", "Bank testowy"),
            ("waluta", "PLN"),
            ("domyslny", "nie"),
            ("rodzaj", "ROZLICZENIOWY"),
        ),
        wynik=None,
        kod_odmowy="bank.rachunek_jest",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_dodaj",
        opis="Waluta zapisana małymi literami: odmowa, waluta to trzy wielkie litery.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nazwa", "Firma przykładowa"),
            ("iban", IBAN_DRUGI),
            ("bank", "Bank drugi"),
            ("waluta", "pln"),
            ("domyslny", "nie"),
            ("rodzaj", "ROZLICZENIOWY"),
        ),
        wynik=None,
        kod_odmowy="bank.zla_waluta",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_domyslny",
        opis="Drugi rachunek firmy ustawiony jako domyślny: zapis zostaje, a wynik podaje jego numer.",
        przygotuj=_dwa_rachunki,
        teksty=(("rachunek_id", "2"),),
        wynik=ZapisanyRachunek(id=2, iban=IBAN_DRUGI),
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_domyslny",
        opis="Rachunek kontrahenta jako domyślny na fakturach: odmowa, drukować wolno tylko rachunek firmy.",
        przygotuj=_kontrahent,
        teksty=(("rachunek_id", "1"),),
        wynik=None,
        kod_odmowy="bank.domyslny_tylko_wlasny",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_zmien",
        opis="Zmiana nazwy rachunku bez zmiany waluty: zapis zostaje, a wynik podaje numer rachunku.",
        przygotuj=_dwa_rachunki,
        teksty=(("rachunek_id", "1"), ("nazwa", "Konto główne"), ("waluta", "PLN")),
        wynik=ZapisanyRachunek(id=1, iban=IBAN_FIRMY),
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_zmien",
        opis="Waluta zapisana małymi literami: odmowa, nazwa i waluta rachunku zostają bez zmian.",
        przygotuj=_dwa_rachunki,
        teksty=(("rachunek_id", "1"), ("nazwa", "Konto główne"), ("waluta", "pl")),
        wynik=None,
        kod_odmowy="bank.zla_waluta",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_wycofaj",
        opis="Drugi rachunek wycofany z powodem: zapis zostaje, a wynik podaje jego numer.",
        przygotuj=_dwa_rachunki,
        teksty=(("rachunek_id", "2"), ("powod", "Konto zamknięte w banku.")),
        wynik=ZapisanyRachunek(id=2, iban=IBAN_DRUGI),
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_wycofaj",
        opis="Powód z samych spacji: odmowa przy budowaniu polecenia, pole powodu jest wymagane.",
        przygotuj=_dwa_rachunki,
        teksty=(("rachunek_id", "2"), ("powod", "   ")),
        wynik=None,
        kod_odmowy="operacje.brak_pola",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_wycofaj",
        opis="Rachunek drukowany na fakturach: odmowa, najpierw trzeba ustawić inny domyślny.",
        przygotuj=_dwa_rachunki,
        teksty=(("rachunek_id", "1"), ("powod", "Zamknięte konto.")),
        wynik=None,
        kod_odmowy="bank.rachunek_domyslny_wycofanie",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_przywroc",
        opis="Wycofany drugi rachunek wraca na listę: zapis zostaje, a wynik podaje jego numer.",
        przygotuj=_wycofany_drugi,
        teksty=(("rachunek_id", "2"),),
        wynik=ZapisanyRachunek(id=2, iban=IBAN_DRUGI),
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_przywroc",
        opis="Rachunek o numerze 999 nie istnieje: odmowa, nic nie zostaje przywrócone.",
        przygotuj=_bez_stanu,
        teksty=(("rachunek_id", "999"),),
        wynik=None,
        kod_odmowy="bank.brak_rachunku",
    ),
    PrzykladOperacji(
        klucz="bank.rachunek_zus_ustaw",
        opis="Numer rachunku składkowego z samym PL1: odmowa, numer nie ma wzoru IBAN.",
        przygotuj=_bez_stanu,
        teksty=(("numer", "PL1"), ("od", "2027-01-01")),
        wynik=None,
        kod_odmowy="bank.zly_numer",
    ),
)
