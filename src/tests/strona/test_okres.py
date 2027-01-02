"""Miesiąc i rok ramy, ekran wyboru miesiąca i odsyłacze: przykłady 2.1 do 2.17 z opisu N12-1-2.

Kontekst, rejestr i ekrany są atrapami, bo rok obrotowy i początek działalności czyta się z bazy, a tu liczy
się reguła wyboru. Dane są fikcyjne.
"""

from dataclasses import dataclass
from datetime import date, datetime
from types import SimpleNamespace
from typing import cast
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi import Request
from starlette.datastructures import QueryParams

from eliczydlo.moduly.ksiegi import usluga as usluga_ksiegi
from eliczydlo.moduly.rdzen import usluga_firma
from eliczydlo.operacje.deklaracja import Menu, Skutek
from eliczydlo.operacje.rejestr import OperacjaRejestru, Rejestr
from eliczydlo.operacje.wejscie_danych import tekst_pola
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.strona import daty, okres
from eliczydlo.strona.ekrany import Ekran, StanEkranu, WidokEkranu
from eliczydlo.strona.ekrany import okres as ekran_okres
from eliczydlo.strona.operacje import _parametry, _Strona, _uzupelnij_okres
from eliczydlo.strona.widok import Komorka

ZEGAR = Zegar(staly=datetime(2026, 12, 14, 9, 0, tzinfo=WARSZAWA))


@dataclass(frozen=True, slots=True)
class _Odczyt:
    rok: int


@dataclass(frozen=True, slots=True)
class _OdczytOkresu:
    rok: Okres


@dataclass(frozen=True, slots=True)
class _Zapis:
    rok: int


def _nie_wolano(k: Kontekst, s: StanEkranu) -> WidokEkranu:
    raise AssertionError("widok ekranu nie jest rysowany w tym teście")


EKRANY = (
    Ekran("/zakupy", "Zakupy", (), _nie_wolano),
    ekran_okres.EKRAN,
)
REJESTR = cast(Rejestr, SimpleNamespace(wszystkie=lambda: (SimpleNamespace(klucz="kpir.ksiega"),)))


def _k(zegar: Zegar = ZEGAR, ksiega: Ksiega = Ksiega.KPIR) -> Kontekst:
    firma = SimpleNamespace(na_dzien=lambda dzien: SimpleNamespace(ksiega=ksiega))
    return cast(Kontekst, SimpleNamespace(zegar=zegar, firma=firma))


def _ustaw_poczatek(monkeypatch: pytest.MonkeyPatch, dzien: date) -> None:
    monkeypatch.setattr(usluga_firma, "poczatek_dzialalnosci", lambda k: dzien)


def _ustaw_odmowe_poczatku(monkeypatch: pytest.MonkeyPatch) -> None:
    def odmowa(k: object) -> date:
        raise Odmowa("rdzen.brak_poczatku", "Brak początku działalności.", "Uzupełnij dane firmy.")

    monkeypatch.setattr(usluga_firma, "poczatek_dzialalnosci", odmowa)


def _przejscia(adres: str, miesiac: Okres, *, bez_wyboru: bool = False) -> okres.Przejscia:
    return okres.przejscia(adres, miesiac, REJESTR, EKRANY, bez_wyboru=bez_wyboru)


def _miesiac_z_adresu_wyniku(adres: str) -> str:
    return dict(parse_qsl(urlsplit(adres).query))["miesiac"]


def _stan(miesiac: Okres, parametry: tuple[tuple[str, str], ...] = (), komunikat: object = None) -> StanEkranu:
    return cast(StanEkranu, SimpleNamespace(miesiac=miesiac, parametry=parametry, komunikat=komunikat))


def _grupy(miesiac: Okres, k: Kontekst | None = None) -> ekran_okres.DaneOkresu:
    widok = ekran_okres.widok(k or _k(), _stan(miesiac))
    return cast(ekran_okres.DaneOkresu, widok.dane)


def _op(skutek: Skutek, polecenie: type) -> OperacjaRejestru:
    pola = (SimpleNamespace(nazwa="rok"),)
    return cast(OperacjaRejestru, SimpleNamespace(skutek=skutek, pola=pola, polecenie=polecenie))


# 2.1 do 2.3: domyślny miesiąc ramy

def test_2_1_brak_miesiaca_firma_od_2024_pokazuje_listopad(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_poczatek(monkeypatch, date(2024, 1, 15))
    miesiac = okres.miesiac_strony(_k(), ())
    assert miesiac == Okres.miesiac(2026, 11)
    assert daty.nazwa_miesiaca(miesiac) == "Listopad 2026"


def test_2_2_firma_od_3_12_2026_pokazuje_grudzien(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_poczatek(monkeypatch, date(2026, 12, 3))
    miesiac = okres.miesiac_strony(_k(), ())
    assert daty.nazwa_miesiaca(miesiac) == "Grudzień 2026"


def test_2_3_po_nowym_roku_pokazuje_grudzien_poprzedniego_roku(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_poczatek(monkeypatch, date(2024, 1, 15))
    miesiac = okres.miesiac_strony(_k(Zegar(staly=datetime(2027, 1, 5, 9, 0, tzinfo=WARSZAWA))), ())
    assert daty.nazwa_miesiaca(miesiac) == "Grudzień 2026"


def test_bez_podmiotu_miesiac_przed_zegarem() -> None:
    assert okres.miesiac_z_adresu("", date(2026, 12, 14)) == Okres.miesiac(2026, 11)


# 2.4 do 2.8: adres miesiąca i granice 2000 i 2100

def test_2_4_najstarszy_miesiac_ma_poprzedni_w_2024(monkeypatch: pytest.MonkeyPatch) -> None:
    miesiac = okres.miesiac_z_adresu("2025-01", ZEGAR.dzis())
    assert daty.nazwa_miesiaca(miesiac) == "Styczeń 2025"
    assert _miesiac_z_adresu_wyniku(_przejscia("/zakupy?miesiac=2025-01", miesiac).poprzedni) == "2024-12"


def test_2_5_nastepny_miesiac_po_2026_12_to_2027_01() -> None:
    przejscie = _przejscia("/zakupy?miesiac=2026-12", Okres.miesiac(2026, 12))
    assert _miesiac_z_adresu_wyniku(przejscie.nastepny) == "2027-01"


def test_2_6_granica_2000_01_dziala_bez_strzalki_wstecz_a_1999_12_to_odmowa() -> None:
    miesiac = okres.miesiac_z_adresu("2000-01", ZEGAR.dzis())
    assert _przejscia("/zakupy?miesiac=2000-01", miesiac).poprzedni == ""
    with pytest.raises(Odmowa) as blad:
        okres.miesiac_z_adresu("1999-12", ZEGAR.dzis())
    assert blad.value.kod == "strona.zly_miesiac"


def test_2_7_granica_2100_12_dziala_bez_strzalki_dalej_a_2101_01_to_odmowa() -> None:
    miesiac = okres.miesiac_z_adresu("2100-12", ZEGAR.dzis())
    assert _przejscia("/zakupy?miesiac=2100-12", miesiac).nastepny == ""
    with pytest.raises(Odmowa) as blad:
        okres.miesiac_z_adresu("2101-01", ZEGAR.dzis())
    assert blad.value.kod == "strona.zly_miesiac"


@pytest.mark.parametrize("tekst", ["2026-13", "2026-00", "grudzie\u0144"])
def test_2_8_zly_zapis_miesiaca_to_odmowa(tekst: str) -> None:
    with pytest.raises(Odmowa) as blad:
        okres.miesiac_z_adresu(tekst, ZEGAR.dzis())
    assert blad.value.kod == "strona.zly_miesiac"


# 2.9: wiersz z innego miesiąca wypada, szukanie zostaje

def test_2_9_nastepny_usuwa_wybrany_i_zostawia_szukaj() -> None:
    przejscie = _przejscia("/zakupy?miesiac=2026-11&wybrany=15&szukaj=test", Okres.miesiac(2026, 11))
    assert przejscie.nastepny == "/zakupy?miesiac=2026-12&szukaj=test"


# 2.10: powrót tylko do miejsca w programie

@pytest.mark.parametrize("powrot", ["https://zly.example", "//zly.example"])
def test_2_10_powrot_poza_programem_to_odmowa(powrot: str) -> None:
    s = SimpleNamespace(sr=SimpleNamespace(rejestr=REJESTR, zegar=ZEGAR), ekrany=EKRANY)
    request = SimpleNamespace(query_params=QueryParams([("powrot", powrot)]))
    with pytest.raises(Odmowa) as blad:
        _parametry(cast(_Strona, s), cast(Request, request))
    assert blad.value.kod == "strona.zly_powrot"


def test_powrot_na_ekran_i_operacje_zostaje_dozwolony() -> None:
    assert okres.dozwolony_powrot("/zakupy?miesiac=2026-11", REJESTR, EKRANY)
    assert okres.dozwolony_powrot("/op/kpir/ksiega?miesiac=2026-11", REJESTR, EKRANY)
    assert okres.dozwolony_powrot("/", REJESTR, EKRANY)
    assert not okres.dozwolony_powrot("/wykonania/0123", REJESTR, EKRANY)
    assert not okres.dozwolony_powrot("/\\zly.example", REJESTR, EKRANY)


# 2.11: strona bez miejsca w rejestrze

def test_2_11_wykonanie_ma_odsyłacz_do_okresu_z_powrotem_na_glowna_bez_strzalek() -> None:
    przejscie = _przejscia("/wykonania/0123", Okres.miesiac(2026, 11))
    assert przejscie.powrot == "/"
    assert przejscie.poprzedni == ""
    assert przejscie.nastepny == ""
    assert urlsplit(przejscie.adres_okresow).path == "/okres"
    assert dict(parse_qsl(urlsplit(przejscie.adres_okresow).query)) == {"miesiac": "2026-11", "powrot": "/"}


# 2.12: adres formularza niesie miesiąc także po odmowie

def test_2_12_miesiac_z_adresu_zostaje_po_odmowie(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_poczatek(monkeypatch, date(2024, 1, 15))
    miesiac = okres.miesiac_strony(_k(), (("miesiac", "2026-10"),))
    assert daty.nazwa_miesiaca(miesiac) == "Październik 2026"


# 2.13 do 2.15: ekran wyboru miesiąca

def test_2_13_grupy_od_najnowszego_po_12_miesiecy_otwarta_rama(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_poczatek(monkeypatch, date(2024, 3, 15))
    dane = _grupy(Okres.miesiac(2026, 11))
    tabela = dane.miesiace
    assert [grupa.klucz for grupa in tabela.grupy] == ["2026", "2025", "2024"]
    assert all(grupa.liczba == 12 for grupa in tabela.grupy)
    assert {grupa.klucz: grupa.zwinieta for grupa in tabela.grupy} == {"2026": False, "2025": True, "2024": True}
    assert len(tabela.wiersze) == 36
    assert [wiersz.id for wiersz in tabela.wiersze if wiersz.wybrany] == ["2026-11"]
    biezace = [wiersz.id for wiersz in tabela.wiersze if wiersz.komorki[1] == Komorka(tekst="bieżący")]
    assert biezace == ["2026-12"]
    assert dane.zdanie == "Wybrany miesiąc: Listopad 2026."


def test_2_14_rok_z_ramy_spoza_zakresu_dochodzi_otwarty(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_poczatek(monkeypatch, date(2024, 3, 15))
    tabela = _grupy(Okres.miesiac(2023, 5)).miesiace
    assert [grupa.klucz for grupa in tabela.grupy] == ["2026", "2025", "2024", "2023"]
    assert {grupa.klucz: grupa.zwinieta for grupa in tabela.grupy}["2023"] is False


def test_2_15_odmowa_poczatku_daje_poprzedni_miesiac_i_komunikat(monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_odmowe_poczatku(monkeypatch)
    miesiac = okres.miesiac_strony(_k(), ())
    assert miesiac == Okres.miesiac(2026, 11)
    dane = _grupy(miesiac)
    assert [grupa.klucz for grupa in dane.miesiace.grupy] == ["2026"]
    assert dane.komunikat is not None
    assert dane.komunikat.co_sie_stalo == "Brak początku działalności."


# 2.16 do 2.17: rok rozliczany i pole roku w odczycie

def test_2_16_spolka_z_rokiem_obrotowym_od_1_07_2026(monkeypatch: pytest.MonkeyPatch) -> None:
    rok_obrotowy = Okres(date(2026, 7, 1), date(2027, 6, 30))
    monkeypatch.setattr(usluga_ksiegi, "okres_obrotowy_na_dzien", lambda k, dzien: SimpleNamespace(okres=rok_obrotowy))
    k = _k(ksiega=Ksiega.KSIEGI_RACHUNKOWE)
    assert okres.rok_rozliczany(k, Okres.miesiac(2027, 3)) == rok_obrotowy
    teksty, odmowy = _uzupelnij_okres(_op(Skutek.ODCZYT, _Odczyt), {}, k, Okres.miesiac(2027, 3), puste_tez=True)
    assert teksty == {"rok": "2027"}
    assert odmowy == ()


def test_2_17_jdg_na_kpir_rok_kalendarzowy_a_spolka_bez_okresu_to_komunikat(monkeypatch: pytest.MonkeyPatch) -> None:
    teksty, odmowy = _uzupelnij_okres(_op(Skutek.ODCZYT, _Odczyt), {}, _k(), Okres.miesiac(2027, 3), puste_tez=True)
    assert teksty == {"rok": "2027"}

    def brak(k: object, dzien: date) -> object:
        raise Odmowa("ksiegi.brak_okresu_obrotowego", "Nie ma roku obrotowego obejmującego 31.03.2027.", "Otwórz rok obrotowy w księgach.")

    monkeypatch.setattr(usluga_ksiegi, "okres_obrotowy_na_dzien", brak)
    k = _k(ksiega=Ksiega.KSIEGI_RACHUNKOWE)
    teksty, odmowy = _uzupelnij_okres(_op(Skutek.ODCZYT, _Odczyt), {}, k, Okres.miesiac(2027, 3), puste_tez=True)
    assert "rok" not in teksty
    assert [opis.kod for opis in odmowy] == ["ksiegi.brak_okresu_obrotowego"]


# Pozostałe zasady z opisu

def test_pole_roku_typu_okres_dostaje_caly_rok_a_zapis_nie_przejmuje() -> None:
    teksty, _ = _uzupelnij_okres(_op(Skutek.ODCZYT, _OdczytOkresu), {}, _k(), Okres.miesiac(2027, 3), puste_tez=True)
    assert teksty == {"rok": tekst_pola(Okres.rok(2027))}
    teksty, odmowy = _uzupelnij_okres(_op(Skutek.ZAPIS, _Zapis), {}, _k(), Okres.miesiac(2027, 3), puste_tez=True)
    assert teksty == {}
    assert odmowy == ()


def test_wpisany_rok_nie_jest_nadpisywany() -> None:
    teksty, _ = _uzupelnij_okres(_op(Skutek.ODCZYT, _Odczyt), {"rok": "2025"}, _k(), Okres.miesiac(2027, 3), puste_tez=True)
    assert teksty == {"rok": "2025"}


def test_na_dzis_nie_ma_wyboru_miesiaca() -> None:
    przejscie = _przejscia("/", Okres.miesiac(2026, 11), bez_wyboru=True)
    assert (przejscie.adres_okresow, przejscie.poprzedni, przejscie.nastepny) == ("", "", "")


def test_wiersz_wyboru_prowadzi_do_powrotu_z_nowym_miesiacem() -> None:
    dane = _grupy(Okres.miesiac(2026, 11))
    stan = _stan(Okres.miesiac(2026, 11), parametry=(("powrot", "/zakupy?miesiac=2026-11&szukaj=x"),))
    widok = ekran_okres.widok(_k(), stan)
    wiersz = next(w for w in cast(ekran_okres.DaneOkresu, widok.dane).miesiace.wiersze if w.id == "2026-12")
    assert wiersz.adres == "/zakupy?miesiac=2026-12&szukaj=x"
    assert dane.miesiace.grupy[0].klucz == "2026"


def test_ekran_z_menu_bez_operacji_to_blad() -> None:
    with pytest.raises(ValueError):
        Ekran("/x", "X", (), _nie_wolano, Menu("Zakupy", 20))


def test_formaty_dat_na_stronie() -> None:
    assert daty.data_krotka(date(2026, 11, 16)) == "16.11.2026"
    assert daty.data_w_zdaniu(date(2026, 11, 16)) == "16 listopada 2026"
    assert daty.nazwa_miesiaca(Okres.miesiac(2026, 11)) == "Listopad 2026"
