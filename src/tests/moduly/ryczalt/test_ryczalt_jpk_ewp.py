"""Plik JPK_EWP za rok (N02-2-8): przykłady J1 do J26 z opisu kroku.

Oczekiwane wartości są przepisane z tabeli przykładów i z odmów w opisie kroku, a nie z kodu. Wydanie pliku idzie przez
atrapę rejestru deklaracji, a zgodność XML ze schematem 1-0 sprawdza walidator z katalogu schematów modułu.
Dane są fikcyjne. NIP i numer KSeF przechodzą wzorce z XSD, nie są numerami prawdziwych podmiotów.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.moduly.rdzen.dane_firma import DanePodatnika
from eliczydlo.moduly.rdzen.dane_zlozenia import Deklaracja, WydanieDeklaracji
from eliczydlo.moduly.ryczalt import usluga_jpk_ewp
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu, RodzajZapisu
from eliczydlo.moduly.ryczalt.dane_jpk_ewp import CelJpk, DaneJpkEwp, MiejsceUrzedu, PrzygotujJpkEwp
from eliczydlo.moduly.ryczalt.dane_odczyt import CzescWiersza, Ewidencja, WierszEwidencji
from eliczydlo.moduly.ryczalt.reguly_jpk_ewp import JPK_EWP
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PO_ROKU = datetime(2027, 3, 10, 10, 0, tzinfo=UTC)
NIP_FIKCYJNY = "5260250274"
KSEF_FIKCYJNY = "5260250274-20260315-A1B2C3-D4E5F6-0A"
KOD_URZEDU = "0202"
JDG_EWIDENCJA = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_EWIDENCJA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
ROK_2026 = Okres.rok(2026)
ROK_2027 = Okres.rok(2027)
PODATNIK_JDG = DanePodatnika(
    nip=NIP_FIKCYJNY,
    nazwa="Jan Fikcyjny",
    osoba_fizyczna=True,
    imie="Jan",
    nazwisko="Fikcyjny",
    data_urodzenia=date(1980, 1, 1),
    email=None,
    telefon=None,
    adres=None,
)
PODATNIK_SPOLKA = DanePodatnika(
    nip=NIP_FIKCYJNY,
    nazwa="Spółka Fikcyjna",
    osoba_fizyczna=False,
    imie=None,
    nazwisko=None,
    data_urodzenia=None,
    email=None,
    telefon=None,
    adres=None,
)


class _Rejestr:
    """Atrapa deklaracji: pamięta wersje i wydania, nie zapisuje nic na dysku."""

    def __init__(self, wersje: tuple[Deklaracja, ...] = ()) -> None:
        self.wersje = list(wersje)
        self.wydania: list[WydanieDeklaracji] = []

    def deklaracje(self, k: Kontekst, rodzaj: str, okres: Okres, osoba_id: int | None) -> tuple[Deklaracja, ...]:
        return tuple(self.wersje)

    def wydaj(self, k: Kontekst, w: WydanieDeklaracji, pozycje: object = None) -> int:
        self.wydania.append(w)
        id_ = len(self.wersje) + 1
        self.wersje.append(_deklaracja(id_))
        return id_


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "jpk_ewp.sqlite")
    yield baza
    baza.close()


def _regula(cechy: Cechy, d: DaneJpkEwp) -> Obliczenie:
    return policz(JPK_EWP, d, cechy=cechy, na_dzien=d.rok.do, przepisy=PRZEPISY)


def _deklaracja(id_: int, zlozono: date | None = None) -> Deklaracja:
    return Deklaracja(
        id=id_,
        rodzaj="JPK_EWP",
        okres=ROK_2026,
        osoba_id=None,
        numer_korekty=id_ - 1,
        koryguje_id=None,
        powod_korekty=powod,
        schemat="JPK_EWP (4) 1-0",
        obliczenie_id=None,
        plik_id=id_ * 10,
        zatwierdzono=None,
        zlozono=zlozono,
    )


def _wpis(
    numer: str = "FV/1/2026",
    kwota: str = "1000",
    czesci: tuple[tuple[str, str], ...] = (("0.085", "1000"),),
    *,
    lp: int | None = 1,
    punkt: Punkt = Punkt.P5,
    zrodlo: ZrodloPrzychodu = ZrodloPrzychodu.DZIALALNOSC,
    zapis: RodzajZapisu = RodzajZapisu.PIERWOTNY,
    nr_ksef: str | None = None,
    uwagi: str | None = None,
) -> WierszEwidencji:
    data = date(2026, 3, 1)
    return WierszEwidencji(
        id=1,
        lp=lp,
        data_wpisu=data,
        data_uzyskania=data,
        nr_ksef=nr_ksef,
        numer_dowodu=numer,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        bez_kontrahenta=None,
        zrodlo=zrodlo,
        punkt=punkt,
        rodzaj_wpisu=RodzajWpisu.PRZYCHOD,
        rodzaj_zapisu=zapis,
        kwota=Decimal(kwota),
        czesci=tuple(CzescWiersza(stawka=Decimal(stawka), kwota=Decimal(czesc)) for stawka, czesc in czesci),
        nabywca=None,
        stawki=None,
        wycofany=False,
        data_otrzymania=None,
        uwagi=uwagi,
    )


def _ewidencja(*wiersze: WierszEwidencji, uwagi: tuple[str, ...] = ()) -> Ewidencja:
    # Suma obejmuje tylko działalność, bo najem prywatny ma `lp` równe `None`.
    suma = sum((w.kwota for w in wiersze if w.lp is not None), Decimal(0))
    return Ewidencja(wiersze=tuple(wiersze), suma=suma, suma_najmu=Decimal(0), uwagi=uwagi)


def _kontekst(conn: sqlite3.Connection, cechy: Cechy, teraz: datetime = DZIEN_PO_ROKU) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(date(2020, 1, 1), None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(teraz))


def _ustaw(
    monkeypatch: pytest.MonkeyPatch,
    ew: Ewidencja,
    rejestr: _Rejestr | None = None,
    *,
    vat: bool = True,
    otwarte: tuple[Okres, ...] = (),
    podatnik: DanePodatnika = PODATNIK_JDG,
) -> _Rejestr:
    rejestr = rejestr if rejestr is not None else _Rejestr()
    monkeypatch.setattr(usluga_jpk_ewp, "ewidencja", lambda k, p: ew)
    monkeypatch.setattr(usluga_jpk_ewp, "jpk_v7m_w_roku", lambda k, rok: vat)
    monkeypatch.setattr(usluga_jpk_ewp, "miesiace_otwarte", lambda k, rok: otwarte)
    monkeypatch.setattr(usluga_jpk_ewp, "dane_podatnika", lambda k, dzien: podatnik)
    monkeypatch.setattr(usluga_jpk_ewp, "deklaracje", rejestr.deklaracje)
    monkeypatch.setattr(usluga_jpk_ewp, "wydaj_deklaracje", rejestr.wydaj)
    return rejestr


def _przygotuj(
    cel: CelJpk = CelJpk.PIERWSZE,
    *,
    kasowy_pit: bool = False,
    powod_korekty: str | None = None,
    miejsca: int | None = None,
    miejsce_ustalone: bool | None = None,
) -> PrzygotujJpkEwp:
    return PrzygotujJpkEwp(
        okres=ROK_2026,
        cel=cel,
        kasowy_pit=kasowy_pit,
        kod_urzedu=KOD_URZEDU,
        email=None,
        miejsca=miejsca,
        miejsce_ustalone=miejsce_ustalone,
        powod_korekty=powod_korekty,
    )


def _xml(rejestr: _Rejestr) -> bytes:
    return rejestr.wydania[-1].tresc


# J1 do J10: obowiązek, urząd, termin i wykaz liczy reguła na cechach firmy i danych roku.


def test_j1_jdg_z_vat_miesiecznym_2026_obowiazek_tak_termin_30_04_2027_wykaz_zwolniony() -> None:
    o = _regula(JDG_EWIDENCJA, DaneJpkEwp(ROK_2026, True, None, None))
    assert o.ustalenie("obowiazek").wartosc is True
    assert o.termin("ryczalt.termin_jpk_ewp").dzien == date(2027, 4, 30)
    assert o.ustalenie("wykaz_st_zwolniony").wartosc is True


def test_j2_jdg_bez_vat_miesiecznego_2026_obowiazku_nie() -> None:
    o = _regula(JDG_EWIDENCJA, DaneJpkEwp(ROK_2026, False, None, None))
    assert o.ustalenie("obowiazek").wartosc is False


def test_j3_jdg_bez_vat_miesiecznego_2027_termin_2_05_2028_bo_1_maja_wolny() -> None:
    o = _regula(JDG_EWIDENCJA, DaneJpkEwp(ROK_2027, False, None, None))
    assert o.ustalenie("obowiazek").wartosc is True
    assert o.termin("ryczalt.termin_jpk_ewp").dzien == date(2028, 5, 2)


def test_j4_spolka_jedno_miejsce_daje_miejsce_prowadzenia() -> None:
    o = _regula(SPOLKA_EWIDENCJA, DaneJpkEwp(ROK_2027, False, 1, True))
    assert o.ustalenie("urzad_jpk").wartosc == MiejsceUrzedu.MIEJSCE_PROWADZENIA.name


def test_j5_spolka_dwa_miejsca_daje_siedzibe() -> None:
    o = _regula(SPOLKA_EWIDENCJA, DaneJpkEwp(ROK_2027, False, 2, True))
    assert o.ustalenie("urzad_jpk").wartosc == MiejsceUrzedu.SIEDZIBA.name


def test_j6_spolka_bez_ustalenia_daje_zamieszkanie_wspolnika() -> None:
    o = _regula(SPOLKA_EWIDENCJA, DaneJpkEwp(ROK_2027, False, None, False))
    assert o.ustalenie("urzad_jpk").wartosc == MiejsceUrzedu.ZAMIESZKANIE_WSPOLNIKA.name


def test_j7_jdg_z_miejscami_w_brak_daje_zamieszkanie() -> None:
    o = _regula(JDG_EWIDENCJA, DaneJpkEwp(ROK_2027, False, None, None))
    assert o.ustalenie("urzad_jpk").wartosc == MiejsceUrzedu.ZAMIESZKANIE.name


def test_j8_wykaz_zwolniony_w_2028_a_w_2029_nie() -> None:
    w_2028 = _regula(JDG_EWIDENCJA, DaneJpkEwp(Okres.rok(2028), False, None, None))
    w_2029 = _regula(JDG_EWIDENCJA, DaneJpkEwp(Okres.rok(2029), False, None, None))
    assert w_2028.ustalenie("wykaz_st_zwolniony").wartosc is True
    assert w_2029.ustalenie("wykaz_st_zwolniony").wartosc is False


def test_j9_jdg_na_kpir_daje_odmowe_inna_forma() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(JDG_KPIR, DaneJpkEwp(ROK_2026, True, None, None))
    assert blad.value.kod == "ryczalt.inna_forma"


def test_j10_spolka_zoo_daje_odmowe_spolka_zoo() -> None:
    with pytest.raises(Odmowa) as blad:
        _regula(SPOLKA_ZOO, DaneJpkEwp(ROK_2026, True, None, None))
    assert blad.value.kod == "ryczalt.spolka_zoo"


# J11 do J26: wiersze pliku, odmowy programu i wydanie pliku.


def test_j11_jdg_z_rabatem_daje_wiersze_1000_i_minus_100_suma_900_i_plik_przechodzi_xsd(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    rejestr = _ustaw(
        monkeypatch,
        _ewidencja(
            _wpis("FV/1", "1000", (("0.03", "1000"),), nr_ksef=KSEF_FIKCYJNY),
            _wpis("FV/1/R", "-100", (("0.03", "-100"),), lp=2),
        ),
    )
    podglad = usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj(kasowy_pit=True))
    assert podglad.wiersze == 2
    assert podglad.suma == Decimal("900")
    usluga_jpk_ewp.jpk_ewp_przygotuj(k, _przygotuj(kasowy_pit=True))
    xml = _xml(rejestr)
    assert b"<Kasowy_PIT>1</Kasowy_PIT>" in xml
    assert b"<K_5>" + KSEF_FIKCYJNY.encode() + b"</K_5>" in xml
    assert WalidatorXSD(usluga_jpk_ewp.SCHEMAT).waliduj(xml).ok


def test_j12_plik_spolki_ma_osobe_niefizyczna_i_uwage_w_wyniku(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, SPOLKA_EWIDENCJA)
    uwaga = "Limit punktu 4 ustala się u wspólnika."
    rejestr = _ustaw(
        monkeypatch,
        _ewidencja(_wpis("FV/1", "1000", (("0.085", "1000"),), punkt=Punkt.P4, uwagi=uwaga), uwagi=(uwaga,)),
        podatnik=PODATNIK_SPOLKA,
    )
    wynik = usluga_jpk_ewp.jpk_ewp_przygotuj(k, _przygotuj(miejsca=1, miejsce_ustalone=True))
    assert wynik.uwagi == (uwaga,)
    xml = _xml(rejestr)
    assert b"<OsobaNiefizyczna>" in xml
    assert b"<K_9>8.5</K_9>" in xml
    assert WalidatorXSD(usluga_jpk_ewp.SCHEMAT).waliduj(xml).ok


def test_j13_dwie_czesci_punktu_4_daja_dwa_wiersze_z_tym_samym_k_4(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    rejestr = _ustaw(
        monkeypatch,
        _ewidencja(_wpis("FV/4", "20000", (("0.085", "10000"), ("0.125", "10000")), punkt=Punkt.P4)),
    )
    usluga_jpk_ewp.jpk_ewp_przygotuj(k, _przygotuj())
    xml = _xml(rejestr).decode("utf-8")
    assert xml.count("<K_4>FV/4</K_4>") == 2
    assert "<K_1>1</K_1>" in xml and "<K_1>2</K_1>" in xml
    assert "<K_9>8.5</K_9>" in xml and "<K_9>12.5</K_9>" in xml


def test_j14_najem_prywatny_nie_wchodzi_do_pliku(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(
        monkeypatch,
        _ewidencja(
            _wpis("FV/1", "1000"),
            _wpis("NAJEM/1", "500", (("0.085", "500"),), lp=None, zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY),
        ),
    )
    podglad = usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert podglad.wiersze == 1
    assert podglad.suma == Decimal("1000")


def test_j15_numer_dowodu_256_znakow_przechodzi(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis("N" * 256, "1000")))
    assert usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj()).wiersze == 1


def test_j15_numer_dowodu_257_znakow_daje_odmowe(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis("N" * 257, "1000")))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_numer_dowodu"


def test_j16_kwota_9999999999999999_99_przechodzi(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    kwota = "9999999999999999.99"
    _ustaw(monkeypatch, _ewidencja(_wpis("FV/1", kwota, (("0.085", kwota),))))
    assert usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj()).wiersze == 1


def test_j16_kwota_o_grosz_wieksza_daje_odmowe_kwota(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    kwota = "10000000000000000.00"
    _ustaw(monkeypatch, _ewidencja(_wpis("FV/1", kwota, (("0.085", kwota),))))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_kwota"


def test_j17_stawka_2_procent_daje_odmowe_stawki(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis("FV/1", "1000", (("0.02", "1000"),))))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_stawka"


def test_j18_wpis_bez_czesci_daje_odmowe_brak_stawki_z_uwaga(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis("FV/7", "1000", (), uwagi="Brak stawki w dokumencie")))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_brak_stawki"
    assert blad.value.komunikat == "Wpis FV/7 nie ma ustalonej stawki: Brak stawki w dokumencie"


def test_j19_okres_bez_wpisow_daje_odmowe_brak_wpisow(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis("NAJEM/1", "500", (("0.085", "500"),), lp=None, zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY)))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_brak_wpisow"


def test_j20_cel_1_za_rok_ktory_trwa_daje_odmowe_rok_trwa(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA, datetime(2026, 6, 1, 10, 0, tzinfo=UTC))
    _ustaw(monkeypatch, _ewidencja(_wpis()))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_rok_trwa"


def test_j21_cel_1_przy_braku_obowiazku_daje_odmowe_bez_obowiazku(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis()), vat=False)
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_bez_obowiazku"


def test_j22_cel_2_bez_zlozonego_pliku_daje_odmowe_brak_pierwszego(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis()))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj(CelJpk.KOREKTA, powod_korekty="Zmiana"))
    assert blad.value.kod == "ryczalt.jpk_brak_pierwszego"


def test_j23_cel_2_bez_powodu_daje_odmowe_powod_korekty(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis()), _Rejestr((_deklaracja(1, zlozono=date(2027, 2, 1)),)))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj(CelJpk.KOREKTA))
    assert blad.value.kod == "ryczalt.jpk_powod_korekty"


def test_j23_korekta_po_zlozeniu_wskazuje_wersje_i_powod(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    rejestr = _ustaw(monkeypatch, _ewidencja(_wpis()), _Rejestr((_deklaracja(1, zlozono=date(2027, 2, 1)),)))
    usluga_jpk_ewp.jpk_ewp_przygotuj(k, _przygotuj(CelJpk.KOREKTA, powod_korekty="Poprawiona kwota"))
    wydanie = rejestr.wydania[-1]
    assert wydanie.koryguje_id == 1
    assert wydanie.powod_korekty == "Poprawiona kwota"
    assert b"<CelZlozenia>2</CelZlozenia>" in _xml(rejestr)


def test_niezlozona_wersja_zastepowana_nowym_wydaniem_z_celem_1(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    rejestr = _ustaw(monkeypatch, _ewidencja(_wpis()), _Rejestr((_deklaracja(1),)))
    usluga_jpk_ewp.jpk_ewp_przygotuj(k, _przygotuj(CelJpk.PIERWSZE))
    wydanie = rejestr.wydania[-1]
    assert wydanie.koryguje_id == 1
    assert wydanie.powod_korekty == "Nowe wydanie przed złożeniem"
    assert b"<CelZlozenia>1</CelZlozenia>" in _xml(rejestr)


def test_j24_otwarty_grudzien_daje_odmowe_miesiace_otwarte(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(monkeypatch, _ewidencja(_wpis()), otwarte=(Okres.miesiac(2026, 12),))
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.miesiace_otwarte"


def test_j25_uszkodzony_schemat_daje_odmowe_niezgodny_bez_pliku(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    uszkodzony = tmp_path / "uszkodzony.xsd"
    uszkodzony.write_text(
        '<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema">'
        '<xsd:element name="JPK" type="xsd:nieistnieje"/></xsd:schema>',
        encoding="utf-8",
    )
    rejestr = _ustaw(monkeypatch, _ewidencja(_wpis()))
    monkeypatch.setattr(usluga_jpk_ewp, "SCHEMAT", uszkodzony)
    with pytest.raises(Odmowa) as blad:
        usluga_jpk_ewp.jpk_ewp_przygotuj(k, _przygotuj())
    assert blad.value.kod == "ryczalt.jpk_niezgodny"
    assert rejestr.wydania == []


def test_j26_wpis_i_jego_storno_daja_wiersze_1000_i_minus_1000_suma_0(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _kontekst(conn, JDG_EWIDENCJA)
    _ustaw(
        monkeypatch,
        _ewidencja(
            _wpis("FV/1", "1000", (("0.085", "1000"),)),
            _wpis("FV/1/S", "-1000", (("0.085", "-1000"),), lp=2, zapis=RodzajZapisu.STORNO),
        ),
    )
    podglad = usluga_jpk_ewp.podglad_jpk_ewp_przygotuj(k, _przygotuj())
    assert podglad.wiersze == 2
    assert podglad.suma == Decimal("0")


def test_stawka_10_procent_zapisuje_sie_kodem_10(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    # Kod 10 z ułamka 0,10 nie może wyjść jako 1E+1, bo tabela kodów go nie zna.
    k = _kontekst(conn, JDG_EWIDENCJA)
    rejestr = _ustaw(monkeypatch, _ewidencja(_wpis("FV/10", "100", (("0.10", "100"),))))
    usluga_jpk_ewp.jpk_ewp_przygotuj(k, _przygotuj())
    xml = _xml(rejestr)
    assert b"<K_9>10</K_9>" in xml
    assert WalidatorXSD(usluga_jpk_ewp.SCHEMAT).waliduj(xml).ok
