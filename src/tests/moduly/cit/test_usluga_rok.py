"""Usługa roku podatkowego CIT na małej bazie: odpowiedzi o roku, lata w przyszłości, ustawienia CIT i operacje."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.cit import usluga_rok as usluga
from eliczydlo.moduly.cit.dane import (
    OpiszRok,
    PoprawProfil,
    RodzajPodatnika,
    RodzajRoku,
    SposobZaliczek,
    StatusCit,
    ZapiszProfil,
)
from eliczydlo.moduly.cit.operacje_rok import OPERACJE_ROK
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, PodstawaZamkniecia, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "rok.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    return replace(kontekst_testowy(conn), firma=firma, przepisy=wczytaj_przepisy())


def _otworz(k: Kontekst, nazwa: str, od: date, do: date) -> None:
    ksiegi_usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, RodzajOkresu.ZWYKLY, None, None))


def _opisz(k: Kontekst, rok: date, rodzaj: RodzajRoku = RodzajRoku.ZWYKLY, numer: int = 1) -> None:
    usluga.opisz_rok(
        k,
        OpiszRok(
            rok=rok,
            rodzaj_roku=rodzaj,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=numer,
        ),
    )


def _profil(k: Kontekst, od: date, status: StatusCit, zaliczki: SposobZaliczek = SposobZaliczek.MIESIECZNA) -> None:
    usluga.zapisz_profil(k, ZapiszProfil(od=od, status=status, zaliczki=zaliczki, podstawa="Stan z ksiąg"))


def test_rok_bez_odpowiedzi_to_odmowa_z_nazwa_pola(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    with pytest.raises(Odmowa) as blad:
        usluga.rok_podatkowy(k, date(2027, 6, 1))
    assert blad.value.kod == "cit.brak_odpowiedzi"
    assert blad.value.pole == "rodzaj_roku"


def test_rok_po_odpowiedziach_to_okres_obrotowy(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _opisz(k, date(2027, 6, 1))
    assert usluga.rok_podatkowy(k, date(2027, 6, 1)) == Okres(date(2027, 1, 1), date(2027, 12, 31))


def test_nowa_odpowiedz_zastepuje_stara(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _opisz(k, date(2027, 6, 1), numer=1)
    _opisz(k, date(2027, 6, 1), numer=2)
    assert usluga.odpowiedzi_roku(k, Okres(date(2027, 1, 1), date(2027, 12, 31))).numer_roku == 2


def test_dzien_miniony_bez_okresu_to_brak_roku(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.rok_podatkowy(k, date(2015, 6, 1))
    assert blad.value.kod == "cit.brak_roku_podatkowego"
    assert blad.value.pole == "dzien"


def test_rok_w_przyszlosci_powstaje_z_kolejnych_lat(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    # Dzień 2029 roku nie ma okresu obrotowego, więc usługa dokłada lata po ostatnim okresie, a odpowiedź zapisuje rok.
    _opisz(k, date(2029, 6, 1))
    assert usluga.rok_podatkowy(k, date(2029, 6, 1)) == Okres(date(2029, 1, 1), date(2029, 12, 31))


def test_rok_numer_idzie_w_tyl_przez_dzien_przed_poczatkiem(k: Kontekst) -> None:
    _otworz(k, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    _opisz(k, date(2026, 6, 1))
    _opisz(k, date(2027, 6, 1))
    rok_2027 = Okres(date(2027, 1, 1), date(2027, 12, 31))
    assert usluga.rok_numer(k, rok_2027, -1) == Okres(date(2026, 1, 1), date(2026, 12, 31))
    assert usluga.rok_numer(k, rok_2027, 0) == rok_2027


def test_profil_brak_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.profil(k, date(2027, 1, 1))
    assert blad.value.kod == "cit.brak_profilu"


def test_zaliczki_kwartalne_tylko_dla_malego_i_rozpoczynajacego(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_profil(
            k,
            ZapiszProfil(
                od=date(2026, 1, 1),
                status=StatusCit.POZOSTALY,
                zaliczki=SposobZaliczek.KWARTALNA,
                podstawa="Stan z ksiąg",
            ),
        )
    assert blad.value.kod == "cit.zaliczki_kwartalne_niedozwolone"
    assert blad.value.pole == "zaliczki"
    _profil(k, date(2026, 1, 1), StatusCit.MALY, SposobZaliczek.KWARTALNA)
    assert usluga.profil(k, date(2026, 6, 1)).zaliczki is SposobZaliczek.KWARTALNA


def test_pusta_podstawa_profilu_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_profil(
            k,
            ZapiszProfil(od=date(2026, 1, 1), status=StatusCit.MALY, zaliczki=SposobZaliczek.MIESIECZNA, podstawa=" "),
        )
    assert blad.value.kod == "cit.profil_podstawa_pusta"


def test_popraw_profil_zmienia_istniejacy_wiersz(k: Kontekst) -> None:
    wynik = usluga.zapisz_profil(
        k,
        ZapiszProfil(od=date(2026, 1, 1), status=StatusCit.POZOSTALY, zaliczki=SposobZaliczek.MIESIECZNA, podstawa="Z ksiąg"),
    )
    usluga.popraw_profil(
        k,
        PoprawProfil(
            profil_id=wynik.id,
            od=date(2026, 1, 1),
            status=StatusCit.ROZPOCZYNAJACY,
            zaliczki=SposobZaliczek.KWARTALNA,
            podstawa="Z ksiąg",
        ),
    )
    profil = usluga.profil(k, date(2026, 6, 1))
    assert profil.status is StatusCit.ROZPOCZYNAJACY
    assert profil.zaliczki is SposobZaliczek.KWARTALNA


def test_zmiana_od_przesuwa_koniec_poprzedniego_profilu_w_przod(k: Kontekst) -> None:
    _profil(k, date(2026, 1, 1), StatusCit.MALY)
    wynik = usluga.zapisz_profil(
        k,
        ZapiszProfil(od=date(2027, 1, 1), status=StatusCit.POZOSTALY, zaliczki=SposobZaliczek.MIESIECZNA, podstawa="Z ksiąg"),
    )
    usluga.popraw_profil(
        k,
        PoprawProfil(
            profil_id=wynik.id,
            od=date(2027, 4, 1),
            status=StatusCit.POZOSTALY,
            zaliczki=SposobZaliczek.MIESIECZNA,
            podstawa="Z ksiąg",
        ),
    )
    # Dni od 1.01 do 31.03.2027 zostają przy poprzednim ustawieniu, a nie wypadają bez profilu.
    assert usluga.profil(k, date(2027, 3, 31)).status is StatusCit.MALY
    assert usluga.profil(k, date(2027, 4, 1)).status is StatusCit.POZOSTALY


def test_zmiana_od_cofa_poczatek_przy_dwoch_oknach_bez_odmowy_bazy(k: Kontekst) -> None:
    # Pomyłka: ustawienia od 1.01.2028 zamiast 1.01.2027. Poprawka cofa początek, a poprzednie okno dostaje nowy koniec.
    _profil(k, date(2026, 1, 1), StatusCit.MALY)
    wynik = usluga.zapisz_profil(
        k,
        ZapiszProfil(od=date(2028, 1, 1), status=StatusCit.POZOSTALY, zaliczki=SposobZaliczek.MIESIECZNA, podstawa="Z ksiąg"),
    )
    usluga.popraw_profil(
        k,
        PoprawProfil(
            profil_id=wynik.id,
            od=date(2027, 1, 1),
            status=StatusCit.POZOSTALY,
            zaliczki=SposobZaliczek.MIESIECZNA,
            podstawa="Z ksiąg",
        ),
    )
    assert usluga.profil(k, date(2026, 12, 31)).status is StatusCit.MALY
    assert usluga.profil(k, date(2027, 1, 1)).status is StatusCit.POZOSTALY


def test_poczatek_poprawianego_profilu_przed_poprzednim_to_odmowa(k: Kontekst) -> None:
    _profil(k, date(2026, 1, 1), StatusCit.MALY)
    wynik = usluga.zapisz_profil(
        k,
        ZapiszProfil(od=date(2027, 1, 1), status=StatusCit.POZOSTALY, zaliczki=SposobZaliczek.MIESIECZNA, podstawa="Z ksiąg"),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.popraw_profil(
            k,
            PoprawProfil(
                profil_id=wynik.id,
                od=date(2026, 1, 1),
                status=StatusCit.POZOSTALY,
                zaliczki=SposobZaliczek.MIESIECZNA,
                podstawa="Z ksiąg",
            ),
        )
    assert blad.value.kod == "cit.profil_poczatek_przed_poprzednim"
    assert blad.value.pole == "od"
    assert usluga.profil(k, date(2026, 12, 31)).status is StatusCit.MALY


def test_bank_w_odpowiedziach_to_odmowa_przed_kwotami(k: Kontekst) -> None:
    _otworz(k, "2027", date(2027, 1, 1), date(2027, 12, 31))
    usluga.opisz_rok(
        k,
        OpiszRok(
            rok=date(2027, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.BANK,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.sprawdz_podatnika(k, Okres(date(2027, 1, 1), date(2027, 12, 31)))
    assert blad.value.kod == "cit.rodzaj_podatnika_nieobslugiwany"


def test_dwa_zeznania_tego_samego_formularza_w_jednym_roku_to_odmowa(k: Kontekst) -> None:
    # Rok zwykły trwa 12 miesięcy, więc dwa lata kończące się w 2026 r. to rok pierwszy od 1.07.2025 i rok zakończony 31.12.2026.
    k = replace(
        k,
        firma=Firma(
            id="spolka-testowa",
            nazwa="Spółka testowa",
            okresy=(OkresCech(okno=Okno(od=date(2025, 7, 1), do=None), cechy=SPOLKA_CIT),),
        ),
    )
    ksiegi_usluga.otworz_okres(
        k,
        OtworzOkres("2025/2026", date(2025, 7, 1), date(2026, 6, 30), RodzajOkresu.PIERWSZY, date(2025, 7, 1), None),
    )
    ksiegi_usluga.otworz_okres(
        k,
        OtworzOkres(
            "2026 II",
            date(2026, 7, 1),
            date(2026, 12, 31),
            RodzajOkresu.KONIEC_KSIAG,
            None,
            PodstawaZamkniecia.ZAKONCZENIE_DZIALALNOSCI,
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.sprawdz_jeden_rok_w_roku(k, 2026)
    assert blad.value.kod == "cit.dwa_lata_w_roku"


def test_operacje_roku_maja_wlasciwe_skutki() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE_ROK}
    assert skutki == {
        "cit.rok_pokaz": "ODCZYT",
        "cit.rok_opisz": "ZAPIS",
        "cit.profil_zapisz": "ZAPIS",
        "cit.profil_popraw": "ZAPIS",
    }
