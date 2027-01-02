"""Testy uruchamiania przykładów na trzech regułach testowych: ZUS, progu i terminu."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import Enum, auto

import pytest

from eliczydlo.moduly.pcc.dane import DaneZbiorczej
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import WierszTabeli
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor
from przyklady.format import (
    KrokRachunku,
    OdmowaPrzykladu,
    Oczekiwane,
    PodstawaPrzykladu,
    Przyklad,
    plik_przykladu,
    wczytaj,
)
from przyklady.kontrola import braki_wrazliwosci
from przyklady.uruchom import PrzepisyZmienione, PrzepisySledzone, sprawdz, typ_danych, wybor_katalogu, zbuduj_dane
from reguly_testowe import (
    PROG_ZALICZKI,
    TERMIN_ZALICZKI,
    ZUS_PODSTAWA,
    DaneProg,
    DaneZus,
    zus_podstawa_regula,
)


def _przyklad(modul: str, regula: str, nr: str) -> Przyklad:
    return wczytaj(plik_przykladu(f"{modul}/{regula}/{nr}"))


def _wybor_zus(regula: Callable[[Rachunek, DaneZus], Obliczenie]) -> Wybor[DaneZus]:
    """Wybór ZUS z podaną regułą, żeby podmienić ją na wariant błędny."""
    return Wybor(
        klucz="zus.podstawa_preferencyjna",
        od=date(2026, 1, 1),
        wiersze=(Wiersz(gdy=Gdy(), regula=regula, okno=Okno(od=date(2026, 1, 1), do=None)),),
    )


@pytest.mark.parametrize("nr", ["001", "002", "003", "004", "005"])
def test_zus_przyklady_przechodza(nr: str) -> None:
    p = _przyklad("zus", "podstawa_preferencyjna", nr)
    assert sprawdz(p, ZUS_PODSTAWA, zbior.wczytaj()) == ()


def test_zamiana_relacji_na_nie_wieksze_wywraca_001() -> None:
    p = _przyklad("zus", "podstawa_preferencyjna", "001")
    wybor = _wybor_zus(zus_podstawa_regula(relacja=Relacja.NIE_WIEKSZE))
    bledy = sprawdz(p, wybor, zbior.wczytaj())
    assert any("zus.podstawa_ponizej_minimum" in blad for blad in bledy)


def test_udzial_031_daje_1534_50_i_wywraca_001() -> None:
    p = _przyklad("zus", "podstawa_preferencyjna", "001")
    wybor = _wybor_zus(zus_podstawa_regula(udzial=Decimal("0.31")))
    bledy = sprawdz(p, wybor, zbior.wczytaj())
    assert any("1534.50" in blad for blad in bledy)


def test_pominiecie_ulgi_na_start_wywraca_003() -> None:
    p = _przyklad("zus", "podstawa_preferencyjna", "003")
    wybor = _wybor_zus(zus_podstawa_regula(uwzglednij_ulge=False))
    bledy = sprawdz(p, wybor, zbior.wczytaj())
    assert any("dzien_zgloszenia_do_ubezpieczen" in blad for blad in bledy)


@pytest.mark.parametrize("nr", ["001", "002", "003"])
def test_prog_przyklady_przechodza(nr: str) -> None:
    p = _przyklad("pit", "prog_zaliczki", nr)
    assert sprawdz(p, PROG_ZALICZKI, zbior.wczytaj()) == ()


def test_zmieniony_fakt_wartosci_wywraca_przyklad_progu() -> None:
    p = _przyklad("pit", "prog_zaliczki", "001")
    p = replace(
        p,
        fakty=tuple(
            replace(fakt, wartosc=Decimal("3601")) if fakt.klucz == "pit.skala/1/zmniejszenie" else fakt
            for fakt in p.fakty
        ),
    )
    assert sprawdz(p, PROG_ZALICZKI, zbior.wczytaj()) != ()


@pytest.mark.parametrize("nr", ["001", "002"])
def test_termin_przyklady_przechodza(nr: str) -> None:
    p = _przyklad("pit", "termin_zaliczki_miesiecznej", nr)
    assert sprawdz(p, TERMIN_ZALICZKI, zbior.wczytaj()) == ()


def test_typ_danych_wyboru_to_dane_reguly() -> None:
    assert typ_danych(ZUS_PODSTAWA) is DaneZus


def test_zbuduj_dane_brak_daje_none() -> None:
    p = _przyklad("zus", "podstawa_preferencyjna", "003")
    dane = zbuduj_dane(DaneZus, p.dane, p.brak)
    assert dane.podstawa_zadeklarowana is None
    assert dane.objecie_ubezpieczeniami_od is None


def test_zbuduj_dane_pole_nieopcjonalne_bez_wpisu_to_blad() -> None:
    with pytest.raises(ValueError, match="pozycje"):
        zbuduj_dane(_Dane, {"kolor": "CZERWONY"}, ())


def test_zbuduj_dane_odrzuca_float() -> None:
    with pytest.raises(ValueError):
        zbuduj_dane(DaneProg, {"dochod_od_poczatku_roku": 30000.0}, ())


def test_przepisy_sledzone_zapisuja_odczyty() -> None:
    sledzone = PrzepisySledzone(zbior.wczytaj())
    sledzone.wartosc("rdzen.minimalne_wynagrodzenie", date(2027, 1, 31))
    assert sledzone.odczyty == [("rdzen.minimalne_wynagrodzenie", date(2027, 1, 31))]


class _Kolor(Enum):
    CZERWONY = auto()
    ZIELONY = auto()


@dataclass(frozen=True, slots=True)
class _Pozycja:
    kod: int
    dzien: date


@dataclass(frozen=True, slots=True)
class _Dane:
    kolor: _Kolor
    pozycje: tuple[_Pozycja, ...]
    opcjonalny: _Kolor | None


def test_zbuduj_dane_zamienia_napis_na_enum() -> None:
    dane = zbuduj_dane(_Dane, {"kolor": "ZIELONY", "pozycje": ()}, ("opcjonalny",))
    assert dane.kolor is _Kolor.ZIELONY


def test_zbuduj_dane_nieznany_czlonek_enum_to_blad() -> None:
    with pytest.raises(ValueError, match="kolor"):
        zbuduj_dane(_Dane, {"kolor": "NIEBIESKI", "pozycje": ()}, ("opcjonalny",))


def test_zbuduj_dane_zamienia_liste_tabel_na_krotke_dataclass() -> None:
    wpis = {"kod": Decimal("7"), "dzien": date(2027, 3, 1)}
    dane = zbuduj_dane(_Dane, {"kolor": "CZERWONY", "pozycje": (wpis,)}, ("opcjonalny",))
    assert dane.pozycje == (_Pozycja(kod=7, dzien=date(2027, 3, 1)),)
    assert type(dane.pozycje[0].kod) is int


def test_zbuduj_dane_nieznane_pole_w_tabeli_to_blad() -> None:
    wpis = {"kod": Decimal("7"), "dzien": date(2027, 3, 1), "zle": Decimal("1")}
    with pytest.raises(ValueError, match="zle"):
        zbuduj_dane(_Dane, {"kolor": "CZERWONY", "pozycje": (wpis,)}, ("opcjonalny",))


def test_zbuduj_dane_pole_spoza_opisu_dostaje_none() -> None:
    # Pole, którego nie ma w opis.toml reguły, nie dotyczy jej, więc bez wpisu dostaje None.
    dane = zbuduj_dane(_Dane, {"kolor": "CZERWONY", "pozycje": ()}, ())
    assert dane.opcjonalny is None


def test_zbuduj_dane_pole_opcjonalne_w_brak_daje_none() -> None:
    dane = zbuduj_dane(_Dane, {"kolor": "CZERWONY", "pozycje": ()}, ("opcjonalny",))
    assert dane.opcjonalny is None


def test_zbuduj_dane_pole_opcjonalne_z_wartoscia() -> None:
    dane = zbuduj_dane(_Dane, {"kolor": "CZERWONY", "pozycje": (), "opcjonalny": "ZIELONY"})
    assert dane.opcjonalny is _Kolor.ZIELONY


def test_zbuduj_dane_zbiorcza_z_wierszy_daje_trzy_czynnosci() -> None:
    # Wiersze w kształcie, w jakim `wczytaj` podaje tabelę z pliku: liczby jako Decimal, daty jako date.
    wiersze = (
        {"czynnosc_id": Decimal("1"), "dzien": date(2027, 3, 1), "podatek": Decimal("80.00")},
        {"czynnosc_id": Decimal("2"), "dzien": date(2027, 3, 5), "podatek": Decimal("100.00")},
        {"czynnosc_id": Decimal("3"), "dzien": date(2027, 3, 10), "podatek": Decimal("120.00")},
    )
    dane = zbuduj_dane(DaneZbiorczej, {"czynnosci": wiersze}, ())
    assert [c.czynnosc_id for c in dane.czynnosci] == [1, 2, 3]


def test_wybor_katalogu_bez_reguly_nazywa_katalog() -> None:
    with pytest.raises(ValueError, match="nieistniejacy_katalog"):
        wybor_katalogu("nieistniejacy_katalog", [ZUS_PODSTAWA])


def test_wybor_katalogu_pasuje_do_dwoch_wyborow_to_blad() -> None:
    kopia = replace(ZUS_PODSTAWA, klucz="zus.kopia")
    nazwa = ZUS_PODSTAWA.wiersze[0].regula.__name__
    with pytest.raises(ValueError, match="zus.podstawa_preferencyjna.*zus.kopia"):
        wybor_katalogu(nazwa, [ZUS_PODSTAWA, kopia])


def test_wybor_katalogu_wiersz_brak_nazywa_sie_jak_wybor() -> None:
    brak = Brak(
        gdy=Gdy(),
        stan=Stan.NIE_DOTYCZY,
        kod="x.odmowa",
        komunikat="Nie dotyczy.",
        co_dalej="Wybierz inną czynność.",
        okno=Okno(od=date(2026, 1, 1), do=None),
    )
    wybor: Wybor[DaneZus] = Wybor(klucz="x.umowa", od=date(2026, 1, 1), wiersze=(brak,))
    assert wybor_katalogu("umowa", [wybor]) is wybor


def test_wybor_katalogu_o_nazwie_wyboru_obejmuje_wszystkie_jego_reguly() -> None:
    wybor = replace(ZUS_PODSTAWA, klucz="zus.wspolne_przyklady")
    assert wybor_katalogu("wspolne_przyklady", [wybor]) is wybor


def _komorki(wiersz: WierszTabeli) -> dict[str, Decimal]:
    return {w.klucz.rpartition("/")[2]: w.wartosc for w in wiersz.wartosci}


@pytest.mark.parametrize("kierunek", [1, -1])
def test_przesuniecie_komorki_tabeli_zmienia_tylko_te_komorke(kierunek: int) -> None:
    bazowe = zbior.wczytaj()
    dzien = date(2027, 3, 31)
    przed = bazowe.tabela("pit.skala", dzien)
    po = PrzepisyZmienione(bazowe, "pit.skala/1/stawka", kierunek).tabela("pit.skala", dzien)
    # Progi zostają, więc ich kolejność też.
    for wiersz_przed, wiersz_po in zip(przed.wiersze, po.wiersze, strict=True):
        assert (wiersz_po.ponad, wiersz_po.do) == (wiersz_przed.ponad, wiersz_przed.do)
    stawka_przed = _komorki(przed.dla_kodu("1"))["stawka"]
    assert _komorki(po.dla_kodu("1"))["stawka"] == stawka_przed + kierunek * Decimal("0.01")
    assert _komorki(po.dla_kodu("1"))["zmniejszenie"] == _komorki(przed.dla_kodu("1"))["zmniejszenie"]
    assert _komorki(po.dla_kodu("2")) == _komorki(przed.dla_kodu("2"))


@pytest.mark.parametrize("klucz", ["pit.skala/1/do", "pit.skala/2/ponad"])
@pytest.mark.parametrize("kierunek", [1, -1])
def test_przesuniecie_progu_zmienia_granice_obu_wierszy(klucz: str, kierunek: int) -> None:
    bazowe = zbior.wczytaj()
    dzien = date(2027, 3, 31)
    po = PrzepisyZmienione(bazowe, klucz, kierunek).tabela("pit.skala", dzien)
    granica = Decimal(120_000) + kierunek
    assert (po.dla_kodu("1").do, po.dla_kodu("2").ponad) == (granica, granica)
    assert [_komorki(w)["stawka"] for w in po.wiersze] == [Decimal("0.12"), Decimal("0.32")]


@pytest.mark.parametrize("klucz", ["pit.skala/1/stawka", "pit.skala/1/zmniejszenie"])
@pytest.mark.parametrize("kierunek", [1, -1])
def test_zmiana_komorki_skali_wywraca_przyklad_progu(klucz: str, kierunek: int) -> None:
    p = _przyklad("pit", "prog_zaliczki", "001")
    assert sprawdz(p, PROG_ZALICZKI, PrzepisyZmienione(zbior.wczytaj(), klucz, kierunek)) != ()


def test_prog_pit_jest_wrazliwy_na_komorki_skali() -> None:
    przyklady = tuple(_przyklad("pit", "prog_zaliczki", nr) for nr in ("001", "002", "003"))
    assert braki_wrazliwosci(PROG_ZALICZKI, przyklady, zbior.wczytaj()) == ()


def test_krok_spoza_sladu_nie_jest_bledem() -> None:
    p = _przyklad("zus", "podstawa_preferencyjna", "001")
    krok = KrokRachunku(krok="nie_ma_takiego_kroku", dzialanie="zero", z=(), wynik=Decimal("0"), podstawy=(1,))
    p = replace(p, rachunek=(*p.rachunek, krok))
    assert sprawdz(p, ZUS_PODSTAWA, zbior.wczytaj()) == ()


def test_krok_o_tej_samej_nazwie_i_innej_wartosci_wywraca_przyklad() -> None:
    p = _przyklad("zus", "podstawa_preferencyjna", "001")
    krok = KrokRachunku(krok="minimum", dzialanie="przyjmij", z=(), wynik=Decimal("1486.00"), podstawy=(1,))
    p = replace(p, rachunek=(*p.rachunek, krok))
    bledy = sprawdz(p, ZUS_PODSTAWA, zbior.wczytaj())
    assert any("krok minimum daje 1485.00, zapis 1486.00" in blad for blad in bledy), bledy


def test_podstawa_spoza_calego_sladu_wywraca_przyklad() -> None:
    # Podstawa, której żaden krok, wartość, termin ani odczyt nie wnoszą do śladu, nadal jest błędem.
    p = _przyklad("zus", "podstawa_preferencyjna", "001")
    nowa = PodstawaPrzykladu(eli="DU/1999/1", jednostka="art. 1", cytat="cytat fikcyjny", tekst=None)
    numer = len(p.podstawy) + 1
    krok = KrokRachunku(krok="nie_ma_takiego_kroku", dzialanie="zero", z=(), wynik=Decimal("0"), podstawy=(numer,))
    p = replace(p, podstawy=(*p.podstawy, nowa), rachunek=(*p.rachunek, krok))
    bledy = sprawdz(p, ZUS_PODSTAWA, zbior.wczytaj())
    assert any("podstawy rachunku nie ma w śladzie" in blad and "DU/1999/1" in blad for blad in bledy), bledy


def test_zla_czesc_terminu_wywraca_przyklad() -> None:
    p = _przyklad("pit", "termin_zaliczki_miesiecznej", "001")
    p = replace(
        p,
        fakty=tuple(replace(fakt, wartosc=Decimal("8")) if fakt.czesc == "dzien" else fakt for fakt in p.fakty),
    )
    bledy = sprawdz(p, TERMIN_ZALICZKI, zbior.wczytaj())
    assert any("część dzien ma 8" in blad for blad in bledy), bledy


def _regula_odmowy(kod: str) -> Callable[[Rachunek, DaneZus], Obliczenie]:
    """Reguła, która zawsze odmawia z podanym kodem i bez podstaw, jak odmowa z silnika."""

    def regula(r: Rachunek, d: DaneZus) -> Obliczenie:
        raise Odmowa(kod=kod, komunikat="Odmowa testowa.", co_dalej="Bez zmian.")

    return regula


def _przyklad_z_odmowa(kod: str) -> Przyklad:
    # Przykład ZUS 001 z oczekiwaną odmową o podanym kodzie i jedną podstawą, której reguła nie podaje.
    p = _przyklad("zus", "podstawa_preferencyjna", "001")
    return replace(p, oczekiwane=Oczekiwane(kwoty=(), ustalenia=(), odmowa=OdmowaPrzykladu(kod=kod, pole=None, z=(), podstawy=(1,))))


def test_odmowa_brak_reguly_nie_wymaga_podstaw() -> None:
    # Decyzja 124: na dany dzień nie ma przeczytanego tekstu, więc odmowa `przepisy.brak_reguly` nie niesie podstaw.
    p = _przyklad_z_odmowa("przepisy.brak_reguly")
    assert sprawdz(p, _wybor_zus(_regula_odmowy("przepisy.brak_reguly")), zbior.wczytaj()) == ()


def test_odmowa_innym_kodem_bez_podstawy_wywraca_przyklad() -> None:
    # Ten sam brak podstawy przy innym kodzie nadal wywraca przykład, bo wyjątek dotyczy tylko `przepisy.brak_reguly`.
    p = _przyklad_z_odmowa("zus.brak_odpowiedzi")
    bledy = sprawdz(p, _wybor_zus(_regula_odmowy("zus.brak_odpowiedzi")), zbior.wczytaj())
    assert any("odmowa nie ma podstaw" in blad for blad in bledy), bledy


_USTAWA_DNI_WOLNE = "DU/1951/28"


def _przyklad_z_ustawa_o_dniach_wolnych(dni_wolne: tuple[date, ...]) -> Przyklad:
    # Krok cytuje ustawę o dniach wolnych, której reguła nie podaje w śladzie, bo święta zna kalendarz.
    p = _przyklad("zus", "podstawa_preferencyjna", "001")
    ustawa = PodstawaPrzykladu(eli=_USTAWA_DNI_WOLNE, jednostka="art. 1 pkt 1", cytat="cytat fikcyjny", tekst=None)
    numer = len(p.podstawy) + 1
    krok = KrokRachunku(krok="nie_ma_takiego_kroku", dzialanie="zero", z=(), wynik=Decimal("0"), podstawy=(numer,))
    return replace(p, podstawy=(*p.podstawy, ustawa), rachunek=(*p.rachunek, krok), dni_wolne=dni_wolne)


def test_zgodne_dni_wolne_przechodza_bez_podstawy_o_dniach_wolnych() -> None:
    # 1 stycznia 2027 jest świętem z kalendarza, więc ustawa o dniach wolnych nie musi być w śladzie.
    p = _przyklad_z_ustawa_o_dniach_wolnych((date(2027, 1, 1),))
    assert sprawdz(p, ZUS_PODSTAWA, zbior.wczytaj()) == ()


def test_dzien_nie_bedacy_swietem_daje_blad_i_nie_zwalnia_podstawy() -> None:
    # 4 stycznia 2027 to zwykły poniedziałek. Błąd z kalendarza zostaje, a wyjątek nie działa, więc błąd podstawy też.
    p = _przyklad_z_ustawa_o_dniach_wolnych((date(2027, 1, 4),))
    bledy = sprawdz(p, ZUS_PODSTAWA, zbior.wczytaj())
    assert any("2027-01-04 nie jest świętem" in blad for blad in bledy), bledy
    assert any("podstawy rachunku nie ma w śladzie" in blad and _USTAWA_DNI_WOLNE in blad for blad in bledy), bledy


def test_podstawa_o_dniach_wolnych_bez_dni_wolnych_w_przykladzie_jest_bledem() -> None:
    p = _przyklad_z_ustawa_o_dniach_wolnych(())
    bledy = sprawdz(p, ZUS_PODSTAWA, zbior.wczytaj())
    assert any("podstawy rachunku nie ma w śladzie" in blad and _USTAWA_DNI_WOLNE in blad for blad in bledy), bledy
