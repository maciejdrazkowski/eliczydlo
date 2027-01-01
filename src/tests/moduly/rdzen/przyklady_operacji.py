"""Przykłady operacji modułu rdzen dla wspólnego testu wejść.

Przykład z wynikiem albo z odmową, której kod test sprawdza. Operacje kopii i aktualizacji
czytają config firmy, więc ich przykłady oznaczają `bez_firmy`, a wejścia dostają config, którego nie ma,
i dostają odmowę o braku configu. Kopia bazy oddaje plik, którego przykład sprawdza nazwę i typ.
"""

from __future__ import annotations

import tomllib
from datetime import date

from eliczydlo.moduly.rdzen.dane import Motyw, WynikMotywu, WynikSkrotow, ZalozonaFirma
from eliczydlo.moduly.rdzen.przepisy import BrakPrzepisu, WynikBrakow
from eliczydlo.moduly.rdzen.dane_zapisy import ListaWpisow
from eliczydlo.przepisy.zbior import AKTY_PLIK
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.pliki import Plik
from tests.operacje.przyklad import PrzykladOperacji

NIP = "1234563218"

# Fikcyjny zbiór: jeden fakt obowiązuje od 2027 r., więc za 2026 r. brakuje wartości. Dzień stanu prawnego
# bierze się z akty.toml, bo tak czyta go każdy zbiór.
FAKT_PRZEPISOW = """
[[fakt]]
klucz = "rdzen.minimalne_wynagrodzenie"
nazwa = "Minimalne wynagrodzenie za pracę"
jednostka = "ZL"
czytaj_na = "dzien_zdarzenia"
odnawiane = "rok_kalendarzowy"
gdzie_szukac = "rozporządzenie testowe"

[[fakt.wersja]]
od = 2027-01-01
do = 2027-12-31
koniec = "nastepna_wartosc"
od_rodzaj = "przepis"
od_podstawa = { eli = "DU/1991/350", jednostka = "§ 2" }
wartosc = "5000"
podstawy = [{ eli = "DU/1991/350", jednostka = "§ 2" }]
"""

with AKTY_PLIK.open("rb") as _plik_akty:
    STAN_PRAWNY: date = tomllib.load(_plik_akty)["stan_prawny"]


def _bez_stanu(k: Kontekst) -> None:
    """Zakładanie firmy tworzy ją samo, więc przykład nie przygotowuje stanu."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="rdzen.firma_zaloz",
        opis="JDG na skali, VAT zwolniony, dzień rozpoczęcia 1 stycznia 2027.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nip", NIP),
            ("nazwa", "Firma przykładowa"),
            ("forma", "JDG"),
            ("opodatkowanie", "SKALA"),
            ("vat", "ZWOLNIONY"),
            ("data_rozpoczecia", "2027-01-01"),
            ("katalog", "firma-przykladowa"),
        ),
        wynik=ZalozonaFirma(nip=NIP, config="firma-przykladowa/config.toml"),
    ),
    PrzykladOperacji(
        klucz="rdzen.firma_zaloz",
        opis="Karta podatkowa jest odrzucana przy polu opodatkowanie.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nip", NIP),
            ("nazwa", "Firma przykładowa"),
            ("forma", "JDG"),
            ("opodatkowanie", "KARTA"),
            ("vat", "ZWOLNIONY"),
            ("data_rozpoczecia", "2027-01-01"),
            ("katalog", "firma-przykladowa"),
        ),
        wynik=None,
        kod_odmowy="rdzen.karta_podatkowa",
    ),
    PrzykladOperacji(
        klucz="rdzen.baza_aktualizuj",
        opis="Config firmy nie istnieje, więc aktualizacja odmawia przed kopią.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia_zrob",
        opis="Config firmy nie istnieje, więc kopia odmawia przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(("raz_dziennie", "tak"),),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia_wyslij",
        opis="Config firmy nie istnieje, więc wysyłka odmawia przed kopią i przed portem.",
        przygotuj=_bez_stanu,
        teksty=(("raz_dziennie", "tak"),),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="rdzen.wpisy",
        opis="Firma bez wpisów: lista oświadczeń na 2027-01 jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(("tabela", "OSWIADCZENIE"), ("okres", "2027-01")),
        wynik=ListaWpisow(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="rdzen.wpis_cofnij",
        opis="Nie ma czynnego oświadczenia o numerze 999, więc cofnięcie odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("tabela", "OSWIADCZENIE"), ("wpis_id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="rdzen.wpisu_nie_ma",
    ),
    PrzykladOperacji(
        klucz="rdzen.skroty_ustaw",
        opis="Skróty wyłączone: zapis do okno.toml i wynik mówi, że są wyłączone.",
        przygotuj=_bez_stanu,
        teksty=(("wlaczone", "nie"),),
        wynik=WynikSkrotow(wlaczone=False),
    ),
    PrzykladOperacji(
        klucz="rdzen.motyw_ustaw",
        opis="Motyw jasny: zapis do okno.toml i wynik mówi, że motyw jest jasny.",
        przygotuj=_bez_stanu,
        teksty=(("motyw", "JASNY"),),
        wynik=WynikMotywu(motyw=Motyw.JASNY),
    ),
    PrzykladOperacji(
        klucz="rdzen.kopia",
        opis="Firma z bazą: kopia oddaje plik sqlite o nazwie firmy, do odczytu.",
        przygotuj=_bez_stanu,
        teksty=(),
        # Nazwa niesie NIP firmy, tak jak oczekuje strona przy pobraniu kopii z serwera
        wynik=Plik(nazwa=f"eliczydlo-kopia-{NIP}.sqlite", typ_mime="application/vnd.sqlite3", tresc=b""),
    ),
    PrzykladOperacji(
        klucz="rdzen.przepisy_braki",
        opis="Fakt obowiązuje od 2027 r., więc za 2026 r. brakuje wartości i odmowa wskazuje, gdzie szukać.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026"),),
        wynik=WynikBrakow(
            rok=2026,
            braki=(
                BrakPrzepisu(
                    klucz="rdzen.minimalne_wynagrodzenie",
                    nazwa="Minimalne wynagrodzenie za pracę",
                    od=date(2026, 1, 1),
                    dotyczy="",
                    gdzie_szukac="rozporządzenie testowe",
                ),
            ),
            stan_prawny=STAN_PRAWNY,
        ),
        przepisy=(("rdzen.toml", FAKT_PRZEPISOW),),
    ),
    PrzykladOperacji(
        klucz="rdzen.przepis_pokaz",
        opis="Bez klucza i bez pary ELI z jednostką przepis nie jest wskazany, więc pokaz odmawia.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2026-12-31"),),
        wynik=None,
        kod_odmowy="rdzen.przepis_wejscie",
    ),
)
