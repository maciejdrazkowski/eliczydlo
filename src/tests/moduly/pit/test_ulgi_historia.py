"""Ulgi sprzed programu w bazie SQLite: wpis kwoty i odliczenia poza programem, odmowy i cofnięcie.

Wartości z odmów i z przyjęcia kroku N02-4-10. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import baza, usluga_ulgi, usluga_ulgi_historia
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import CofnijHistorie, WpiszHistorie
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import WydanieDeklaracji
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "historia.sqlite")
    # Osoby testowe nie mają wierszy w tabeli osoba, więc klucz obcy tylko zapisuje numer.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2020-01-01', '')")
    conn.commit()
    katalog = tmp_path / "pliki"
    katalog.mkdir()
    yield replace(kontekst_testowy(conn), katalog_plikow=katalog)
    conn.close()


def _zeznanie(k: Kontekst, rodzaj: str, rok: int) -> None:
    # Obliczenie bez śladu, jak po przeniesieniu: deklaracja wskazuje je numerem, a zeznanie zapisuje się przez usługę.
    kursor = k.conn.execute(
        'INSERT INTO obliczenie_zapisane (rodzaj, od, "do", osoba_id, wspolnik_id, pochodzenie, slad_json, utworzono) '
        "VALUES (?, ?, ?, NULL, NULL, 'przeniesione', NULL, '2026-12-31T22:30:00.000Z')",
        (rodzaj, f"{rok}-01-01", f"{rok}-12-31"),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    usluga_zlozenia.wydaj_deklaracje(
        k,
        WydanieDeklaracji(
            rodzaj=rodzaj,
            okres=Okres.rok(rok),
            osoba_id=None,
            schemat=f"{rodzaj} testowy",
            nazwa_pliku="zeznanie.xml",
            tresc=b"<zeznanie/>",
            obliczenie=None,
            koryguje_id=None,
            powod_korekty=None,
            obliczenie_id=kursor.lastrowid,
        ),
    )


def _jdg(k: Kontekst) -> Kontekst:
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _wpis(
    ulga: Ulga = Ulga.ZABYTKI,
    rok_powstania: int = 2025,
    rok_pierwszego_wydatku: int | None = None,
    kwota: str = "40000",
    odliczono: str = "0",
) -> WpiszHistorie:
    return WpiszHistorie(
        ulga=ulga,
        rok_powstania=rok_powstania,
        rok_pierwszego_wydatku=rok_pierwszego_wydatku,
        wspolnik_id=None,
        kwota=Decimal(kwota),
        odliczono=Decimal(odliczono),
    )


def test_wpis_bez_odliczenia_zapisuje_cala_kwote(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_historia.wpisz_historie(k, _wpis(kwota="40000"))
    wiersz = baza.wczytaj_kwote_ulgi(k.conn, wynik.ulga_kwota_id)
    assert wiersz is not None
    assert wiersz.kwota_gr == 4_000_000
    assert wiersz.rok_liczenia == 2025
    assert wynik.reszta == Decimal("40000")
    assert baza.czynne_odliczenia_ulgi_roku(k.conn, wynik.ulga_kwota_id, 2025) == ()


def test_wpis_z_odliczeniem_zostawia_reszte_i_odlicza_w_roku_powstania(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_historia.wpisz_historie(k, _wpis(kwota="40000", odliczono="15000"))
    assert wynik.reszta == Decimal("25000")
    odliczenia = baza.czynne_odliczenia_ulgi_roku(k.conn, wynik.ulga_kwota_id, 2025)
    assert len(odliczenia) == 1
    odliczenie = baza.wczytaj_odliczenie_ulgi(k.conn, odliczenia[0])
    assert odliczenie is not None
    assert odliczenie.rok == 2025
    assert odliczenie.sposob == "odliczenie"
    assert odliczenie.kwota_gr == 1_500_000


def test_termomodernizacja_z_dwoma_latami_pierwszego_wydatku_tworzy_dwie_kwoty(k: Kontekst) -> None:
    k = _jdg(k)
    pierwsza = usluga_ulgi_historia.wpisz_historie(
        k, _wpis(Ulga.TERMOMODERNIZACJA, rok_pierwszego_wydatku=2023, kwota="30000")
    )
    druga = usluga_ulgi_historia.wpisz_historie(
        k, _wpis(Ulga.TERMOMODERNIZACJA, rok_pierwszego_wydatku=2024, kwota="30000")
    )
    assert pierwsza.ulga_kwota_id != druga.ulga_kwota_id
    lata = [baza.wczytaj_kwote_ulgi(k.conn, id_).rok_liczenia for id_ in (pierwsza.ulga_kwota_id, druga.ulga_kwota_id)]
    assert lata == [2023, 2024]


def test_termomodernizacja_bez_roku_pierwszego_wydatku_odmawia(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.wpisz_historie(k, _wpis(Ulga.TERMOMODERNIZACJA, rok_pierwszego_wydatku=None))
    assert blad.value.kod == "pit.termo_brak_pierwszego_roku"
    assert blad.value.pole == "rok_pierwszego_wydatku"


def test_rok_biezacy_odmawia_ulga_historia_rok(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.wpisz_historie(k, _wpis(rok_powstania=2026))
    assert blad.value.kod == "pit.ulga_historia_rok"
    assert k.conn.execute("SELECT COUNT(*) FROM ulga_kwota").fetchone()[0] == 0


def test_rok_z_zeznaniem_z_programu_odmawia_ulga_historia_rok(k: Kontekst) -> None:
    k = _jdg(k)
    _zeznanie(k, "PIT-36", 2025)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.wpisz_historie(k, _wpis(rok_powstania=2025))
    assert blad.value.kod == "pit.ulga_historia_rok"


def test_ulga_badawcza_odmawia_ulga_historia_br(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.wpisz_historie(k, _wpis(Ulga.BR))
    assert blad.value.kod == "pit.ulga_historia_br"


def test_ujemne_odliczenie_odmawia_ulga_kwota_ujemna(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.wpisz_historie(k, _wpis(odliczono="-1"))
    assert blad.value.kod == "pit.ulga_kwota_ujemna"
    assert blad.value.pole == "odliczono"


def test_odliczenie_wieksze_niz_kwota_odmawia_ulga_za_duza(k: Kontekst) -> None:
    k = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.wpisz_historie(k, _wpis(kwota="40000", odliczono="50000"))
    assert blad.value.kod == "pit.ulga_za_duza"
    # Odmowa cofa cały wpis, także kwotę zapisaną przed odliczeniem.
    assert k.conn.execute("SELECT COUNT(*) FROM ulga_kwota").fetchone()[0] == 0


def test_cofniecie_zdejmuje_wpis_i_jego_odliczenie(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_historia.wpisz_historie(k, _wpis(kwota="40000", odliczono="15000"))
    cofniecie = usluga_ulgi_historia.cofnij_historie(k, CofnijHistorie(wynik.ulga_kwota_id, "Pomyłka w kwocie."))
    assert not baza.kwota_ulgi_czynna(k.conn, wynik.ulga_kwota_id)
    assert baza.czynne_odliczenia_ulgi_roku(k.conn, wynik.ulga_kwota_id, 2025) == ()
    assert cofniecie.reszta == Decimal(0)
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.cofnij_historie(k, CofnijHistorie(wynik.ulga_kwota_id, "Drugi raz."))
    assert blad.value.kod == "pit.ulga_brak_wpisu"


def test_odliczenie_z_programu_blokuje_cofniecie_i_zostawia_wpis(k: Kontekst) -> None:
    k = _jdg(k)
    wynik = usluga_ulgi_historia.wpisz_historie(k, _wpis(kwota="40000", odliczono="15000"))
    usluga_ulgi.zapisz_odliczenie_ulgi(k, wynik.ulga_kwota_id, 2026, Decimal("10000"))
    with pytest.raises(Odmowa) as blad:
        usluga_ulgi_historia.cofnij_historie(k, CofnijHistorie(wynik.ulga_kwota_id, "Za wcześnie."))
    assert blad.value.kod == "pit.ulga_uzyta"
    # Cofnięcie jest w jednej transakcji, więc odliczenie z roku powstania zostaje czynne.
    assert baza.kwota_ulgi_czynna(k.conn, wynik.ulga_kwota_id)
    assert len(baza.czynne_odliczenia_ulgi_roku(k.conn, wynik.ulga_kwota_id, 2025)) == 1
