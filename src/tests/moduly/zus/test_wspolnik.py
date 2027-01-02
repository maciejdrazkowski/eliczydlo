"""Kartoteka wspólnika: poprawa okresu, decyzje, wycofanie i odczyty (N07-1-9) na bazie z migracjami.

Oczekiwane wartości są z opisu kroku i z przykładów V-01 do V-08, a nie z funkcji testowanych.
Zegar stoi na 2.01.2027. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.zus import (
    baza,
    operacje_wspolnik,
    usluga_kartoteka,
    usluga_wspolnik_odczyt,
    usluga_wycofanie,
    usluga_zaplata,
)
from eliczydlo.moduly.zus.dane_kartoteka import (
    PodstawaZdrowotnej,
    RodzajWspolnika,
    Skladka,
    TytulSkladek,
    WybierzTytul,
    ZapiszOkres,
    ZapiszOkresWspolnika,
    ZmienChorobowa,
    ZmianaPodstawy,
)
from eliczydlo.moduly.zus.dane_wspolnik import (
    CofnijDecyzjeWspolnika,
    DecyzjaWspolnika,
    PokazOkresyWspolnika,
    TabelaOkna,
    WycofajOkno,
    WynikTytulu,
    nazwa_tytulu,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.strona.ekrany.zus_wspolnik import EKRAN, OPERACJA_OKRESY
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
OD = date(2026, 1, 1)
ZAKRES_SPOLECZNY = (Skladka.EMERYTALNE, Skladka.RENTOWE)
WSZYSTKIE_LATA = Okres(date(1, 1, 1), date(9999, 12, 31))


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "wspolnik.sqlite")
    # Usługi zus czytają datę rozpoczęcia z wiersza podmiotu, więc firma bez niego to błąd programu.
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2000-01-01', '')",
    )
    conn.commit()
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    kontekst = replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    yield kontekst
    conn.close()


def _w_firmie(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _osoba_bez_kontroli(conn: sqlite3.Connection, imie: str) -> int:
    # Osoba wchodzi wprost do tabeli, bo zapis osoby pilnuje jednego właściciela w JDG.
    kursor = conn.execute(
        "INSERT INTO osoba (imie, nazwisko, rola, data_urodzenia, kobieta, utworzono) "
        "VALUES (?, 'Testowa', 'wlasciciel', '1980-05-01', 0, '2026-01-01T00:00:00.000Z')",
        (imie,),
    )
    return int(kursor.lastrowid or 0)


def _wspolnik(conn: sqlite3.Connection, osoba_id: int, nazwa: str, od: date) -> int:
    # Okno wspólnika wstawia się wprost, bo zapis okna nie ma funkcji usługi w tym kroku. Zwraca id wiersza.
    kursor = conn.execute(
        'INSERT INTO wspolnik (nazwa, udzial_licznik, udzial_mianownik, forma, od, "do", utworzono, osoba_id) '
        "VALUES (?, 1, 2, 'SKALA', ?, NULL, '2026-01-01T00:00:00.000Z', ?)",
        (nazwa, od.isoformat(), osoba_id),
    )
    return int(kursor.lastrowid or 0)


def _reczna(conn: sqlite3.Connection, *, osoba_id: int | None, wspolnik_id: int | None, miesiac: str, kwota_gr: int) -> None:
    # Kwota ręczna wpisuje się wprost, bo jej zapis należy do innego kroku.
    conn.execute(
        "INSERT INTO skladka_reczna (osoba_id, wspolnik_id, miesiac, rodzaj, kwota_gr, utworzono) "
        "VALUES (?, ?, ?, 'spoleczne', ?, '2026-01-01T00:00:00.000Z')",
        (osoba_id, wspolnik_id, miesiac, kwota_gr),
    )


def _spolka(k: Kontekst) -> tuple[Kontekst, int, int]:
    k = _w_firmie(k, SPOLKA_CYWILNA)
    anna = _osoba_bez_kontroli(k.conn, "Anna")
    bartosz = _osoba_bez_kontroli(k.conn, "Bartosz")
    _wspolnik(k.conn, anna, "Anna", OD)
    _wspolnik(k.conn, bartosz, "Bartosz", OD)
    return k, anna, bartosz


def _okres_wspolnika(k: Kontekst, osoba_id: int, *, od: date = OD) -> int:
    p = ZapiszOkresWspolnika(
        id=None,
        osoba_id=osoba_id,
        rodzaj=RodzajWspolnika.SPOLKA_OSOBOWA,
        kod_tytulu="0510",
        od=od,
        do=None,
        trwa=True,
        zgloszono=None,
        chorobowa=None,
        wniosek_er=None,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, p)
    return usluga_kartoteka.zapisz_okres_wspolnika(_potwierdzony(k, podglad), p).id


def _zmien_tytul(k: Kontekst, p: WybierzTytul) -> WynikTytulu:
    podglad = usluga_wycofanie.podglad_wybierz_tytul_wspolnika(k, p)
    return usluga_wycofanie.wybierz_tytul_wspolnika(_potwierdzony(k, podglad), p)


def _nowy_okres(osoba_id: int, od: date, do: date | None) -> ZapiszOkres:
    return ZapiszOkres(
        id=None,
        osoba_id=osoba_id,
        kod_tytulu="0510",
        od=od,
        do=do,
        zgloszono=None,
        zakres=ZAKRES_SPOLECZNY,
        podstawa_zdrowotnej=PodstawaZdrowotnej.DOCHOD,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
        rezygnacja_z_ulgi=False,
        wspolpracuje_z=None,
    )


# V-01: okres wspólnika bez `do` i bez `trwa`, a także z oboma, odmawia i nic nie zapisuje.
@pytest.mark.parametrize(("trwa", "do"), [(False, None), (True, date(2026, 12, 31))])
def test_v01_koniec_okresu_wspolnika_wymaga_jednego_wyboru(k: Kontekst, trwa: bool, do: date | None) -> None:
    k, anna, _ = _spolka(k)
    p = ZapiszOkresWspolnika(
        id=None,
        osoba_id=anna,
        rodzaj=RodzajWspolnika.SPOLKA_OSOBOWA,
        kod_tytulu="0510",
        od=OD,
        do=do,
        trwa=trwa,
        zgloszono=None,
        chorobowa=None,
        wniosek_er=None,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, p)
    assert blad.value.kod == "zus.wspolnik_koniec_okresu"
    assert usluga_kartoteka.okresy_wspolnika(k, anna, WSZYSTKIE_LATA) == ()


# V-02: poprawka początku z 16.04.2026 na 17.04.2026 pokazuje przed i po oraz kwiecień do korekty.
def test_v02_poprawka_poczatku_pokazuje_kwiecien_do_korekty(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    k, anna, _ = _spolka(k)
    okres_id = _okres_wspolnika(k, anna, od=date(2026, 4, 16))
    # Kwiecień jest rozliczony (wpłata albo DRA), reszta miesięcy nie.
    monkeypatch.setattr(usluga_zaplata, "_rozliczony", lambda _k, _osoba, miesiac: miesiac.od == date(2026, 4, 1))
    p = ZapiszOkresWspolnika(
        id=okres_id,
        osoba_id=anna,
        rodzaj=RodzajWspolnika.SPOLKA_OSOBOWA,
        kod_tytulu="0510",
        od=date(2026, 4, 17),
        do=None,
        trwa=True,
        zgloszono=None,
        chorobowa=None,
        wniosek_er=None,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, p)
    assert "16.04.2026" in podglad.przed
    assert "17.04.2026" in podglad.po
    assert [miesiac.od for miesiac in podglad.do_korekty] == [date(2026, 4, 1)]


# V-03: druga zmiana tytułu od pierwszego miesiąca okresu jest przyjęta, a komunikat mówi „od 04.2026”.
def test_v03_druga_zmiana_tytulu_od_pierwszego_miesiaca(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    okres_id = _okres_wspolnika(k, anna, od=date(2026, 4, 16))
    _zmien_tytul(k, WybierzTytul(okres_wspolnika_id=okres_id, od=date(2026, 4, 1), tytul=TytulSkladek.JDG))
    wynik = _zmien_tytul(
        k, WybierzTytul(okres_wspolnika_id=okres_id, od=date(2026, 4, 1), tytul=TytulSkladek.WSPOLNIK)
    )
    assert wynik.tytul is TytulSkladek.WSPOLNIK
    assert wynik.od == date(2026, 4, 1)
    assert operacje_wspolnik.zdanie_tytulu(wynik) == "Składki z tytułu wspólnika od 04.2026."


# V-04: tytuł od miesiąca sprzed okresu odmawia kodem zus.tytul_poza_okresem.
def test_v04_tytul_od_miesiaca_sprzed_okresu_odmawia(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    okres_id = _okres_wspolnika(k, anna, od=date(2026, 4, 16))
    p = WybierzTytul(okres_wspolnika_id=okres_id, od=date(2026, 3, 1), tytul=TytulSkladek.JDG)
    with pytest.raises(Odmowa) as blad:
        usluga_wycofanie.podglad_wybierz_tytul_wspolnika(k, p)
    assert blad.value.kod == "zus.tytul_poza_okresem"


# V-05: po wycofaniu okresu nowy zapis na te same dni jest przyjęty, a ulgi starego okresu są wycofane.
def test_v05_wycofany_okres_nie_blokuje_nowego_i_cofa_ulgi(k: Kontekst) -> None:
    wlasciciel = _osoba_bez_kontroli(k.conn, "Jan")
    okres_id = k.conn.execute(
        'INSERT INTO okres_ubezpieczenia (osoba_id, kod_tytulu, od, "do", podstawa_zdrowotnej, utworzono) '
        "VALUES (?, '0510', '2026-04-16', NULL, 'dochod', '2026-01-01T00:00:00.000Z')",
        (wlasciciel,),
    ).lastrowid
    ulga_id = k.conn.execute(
        "INSERT INTO ulga_skladkowa (okres_ubezpieczenia_id, rodzaj, od, podstawa_prawna, utworzono) "
        "VALUES (?, 'preferencyjne_skladki', '2026-04-16', 'art. 18a ust. 1', '2026-01-01T00:00:00.000Z')",
        (okres_id,),
    ).lastrowid
    p = WycofajOkno(tabela=TabelaOkna.OKRES, wiersz_id=okres_id or 0, powod="Pomyłka w dacie.")
    wynik = usluga_wycofanie.wycofaj_okno(_potwierdzony(k, usluga_wycofanie.podglad_wycofaj_okno(k, p)), p)
    assert wynik.id == okres_id
    wycofany = baza.wiersz_okna(k.conn, "okres_ubezpieczenia", okres_id or 0)
    assert wycofany is not None and wycofany[3] is True
    ulga = k.conn.execute("SELECT wycofano FROM ulga_skladkowa WHERE id = ?", (ulga_id,)).fetchone()
    assert ulga[0] is not None
    nowy = _nowy_okres(wlasciciel, date(2026, 4, 16), None)
    nowy_id = usluga_kartoteka.zapisz_okres(
        _potwierdzony(k, usluga_kartoteka.podglad_zapisz_okres(k, nowy)), nowy
    ).id
    assert nowy_id != okres_id


# V-06: wycofanie bez powodu odmawia, a drugie wycofanie tego samego wpisu mówi, że już wycofany.
def test_v06_wycofanie_bez_powodu_i_drugi_raz(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    okres_id = _okres_wspolnika(k, anna)
    bez_powodu = WycofajOkno(tabela=TabelaOkna.OKRES_WSPOLNIKA, wiersz_id=okres_id, powod="   ")
    with pytest.raises(Odmowa) as blad:
        usluga_wycofanie.podglad_wycofaj_okno(k, bez_powodu)
    assert blad.value.kod == "zus.brak_powodu"
    p = WycofajOkno(tabela=TabelaOkna.OKRES_WSPOLNIKA, wiersz_id=okres_id, powod="Wykreślenie ze spółki.")
    usluga_wycofanie.wycofaj_okno(_potwierdzony(k, usluga_wycofanie.podglad_wycofaj_okno(k, p)), p)
    with pytest.raises(Odmowa) as drugi:
        usluga_wycofanie.podglad_wycofaj_okno(k, p)
    assert drugi.value.kod == "zus.juz_wycofany"


# V-07: wycofanie zapisów osoby z wpisami za trzy miesiące i dwoma oknami wspólnika oddaje 3, a odczyt jest pusty.
def test_v07_wycofanie_zapisow_osoby_oddaje_liczbe_miesiecy(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    drugie_okno = _wspolnik(k.conn, anna, "Anna druga", OD)
    pierwsze_okno = k.conn.execute("SELECT id FROM wspolnik WHERE nazwa = 'Anna'").fetchone()[0]
    _reczna(k.conn, osoba_id=None, wspolnik_id=pierwsze_okno, miesiac="2026-01", kwota_gr=100000)
    _reczna(k.conn, osoba_id=None, wspolnik_id=pierwsze_okno, miesiac="2026-02", kwota_gr=100000)
    _reczna(k.conn, osoba_id=None, wspolnik_id=drugie_okno, miesiac="2026-03", kwota_gr=100000)
    assert len(usluga_wspolnik_odczyt.skladki_miesiecy(k, anna, None)) == 3
    assert usluga_wspolnik_odczyt.wycofaj_zapisy_osoby(k, anna, "Wykreślenie ze spółki.") == 3
    assert usluga_wspolnik_odczyt.skladki_miesiecy(k, anna, None) == ()


# V-08: osoba współpracująca z tym wspólnikiem blokuje wycofanie, a nic się nie cofa.
def test_v08_osoba_wspolpracujaca_blokuje_wycofanie(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    _reczna(k.conn, osoba_id=anna, wspolnik_id=None, miesiac="2026-01", kwota_gr=100000)
    celina = _osoba_bez_kontroli(k.conn, "Celina")
    k.conn.execute(
        'INSERT INTO okres_ubezpieczenia (osoba_id, kod_tytulu, od, "do", podstawa_zdrowotnej, '
        "wspolpracuje_z_osoba_id, utworzono) "
        "VALUES (?, '0510', '2026-01-01', NULL, 'dochod', ?, '2026-01-01T00:00:00.000Z')",
        (celina, anna),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_wspolnik_odczyt.wycofaj_zapisy_osoby(k, anna, "Wykreślenie ze spółki.")
    assert blad.value.kod == "zus.ma_wspolpracujacych"
    assert len(baza.czynne_skladki_osoby(k.conn, anna)) == 1


def test_skladki_miesiecy_sortuje_i_brak_wpisu_to_none(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    _reczna(k.conn, osoba_id=anna, wspolnik_id=None, miesiac="2026-02", kwota_gr=200000)
    _reczna(k.conn, osoba_id=anna, wspolnik_id=None, miesiac="2026-01", kwota_gr=100000)
    wynik = usluga_wspolnik_odczyt.skladki_miesiecy(k, anna, None)
    assert [w.miesiac.od for w in wynik] == [date(2026, 1, 1), date(2026, 2, 1)]
    assert wynik[0].spoleczne == Decimal("1000.00")
    assert wynik[0].zdrowotna is None
    jeden_miesiac = usluga_wspolnik_odczyt.skladki_miesiecy(k, anna, Okres.miesiac(2026, 2))
    assert [w.spoleczne for w in jeden_miesiac] == [Decimal("2000.00")]


def test_lista_okresow_pokazuje_tytul_i_brak_tytulu(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    okres_id = _okres_wspolnika(k, anna, od=date(2026, 4, 16))
    lista = usluga_wspolnik_odczyt.lista_okresow_wspolnika(k, PokazOkresyWspolnika(osoba_id=anna))
    assert lista.wiersze[0].tytul is None
    assert lista.uwagi == ("Okres od 16.04.2026 nie ma wpisanego tytułu.",)
    _zmien_tytul(k, WybierzTytul(okres_wspolnika_id=okres_id, od=date(2026, 4, 1), tytul=TytulSkladek.WSPOLNIK))
    lista = usluga_wspolnik_odczyt.lista_okresow_wspolnika(k, PokazOkresyWspolnika(osoba_id=anna))
    assert lista.wiersze[0].tytul is TytulSkladek.WSPOLNIK
    assert lista.wiersze[0].tytul_od == date(2026, 4, 1)
    assert lista.uwagi == ()


def test_cofniecie_decyzji_przywraca_poprzednia(k: Kontekst) -> None:
    k, anna, _ = _spolka(k)
    okres_id = _okres_wspolnika(k, anna)
    zmiana = ZmienChorobowa(okres_wspolnika_id=okres_id, od=date(2026, 6, 1), chorobowa=True)
    zmiana_id = usluga_kartoteka.zmien_chorobowa(
        _potwierdzony(k, usluga_kartoteka.podglad_zmien_chorobowa(k, zmiana)), zmiana
    ).id
    assert usluga_kartoteka.chorobowa_wspolnika(k, okres_id, date(2026, 6, 15)) is True
    cofniecie = CofnijDecyzjeWspolnika(tabela=DecyzjaWspolnika.CHOROBOWA, wiersz_id=zmiana_id, powod="Pomyłka.")
    usluga_wycofanie.cofnij_decyzje(
        _potwierdzony(k, usluga_wycofanie.podglad_cofnij_decyzje(k, cofniecie)), cofniecie
    )
    assert usluga_kartoteka.chorobowa_wspolnika(k, okres_id, date(2026, 6, 15)) is None


def test_ma_spolke_tylko_w_spolce(k: Kontekst) -> None:
    assert operacje_wspolnik.ma_spolke(k) is False
    assert operacje_wspolnik.ma_spolke(_w_firmie(k, SPOLKA_CYWILNA)) is True


def test_ekran_okresow_wskazuje_operacje_ze_spisu() -> None:
    assert EKRAN.operacje == (OPERACJA_OKRESY,)
    assert OPERACJA_OKRESY in {op.klucz for op in operacje_wspolnik.OPERACJE}


def test_nazwa_tytulu_w_komunikacie() -> None:
    assert nazwa_tytulu(TytulSkladek.JDG) == "działalności"
    assert nazwa_tytulu(TytulSkladek.WSPOLNIK) == "wspólnika"
