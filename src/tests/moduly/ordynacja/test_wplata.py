"""Wpłata na mikrorachunek: wartości z przykładów 11-01 do 11-18 i odmowy reguły, bez zapisu i bez bazy."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest

from eliczydlo.moduly.ordynacja import usluga_wplata
from eliczydlo.moduly.ordynacja.dane_wplata import (
    DaneWplaty,
    DaneWplatyZSymbolem,
    PokazWplate,
    TytulWplaty,
    WplataDoUrzedu,
    ZapiszWspolnikVat,
)
from eliczydlo.moduly.ordynacja.operacje_wplata import OPERACJE_WPLATA
from eliczydlo.moduly.ordynacja.reguly_wplata import WYBOR_WPLATA, WYBOR_WPLATA_Z_SYMBOLEM
from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import Oswiadczenie
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)
WSPOLNIK_SKALA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY
)

ZAPLATA = date(2027, 1, 20)
NIP = "2134567890"
NIP_TESTOWY = "1111111111"
PESEL = "44051401359"


def _dane(
    tytul: TytulWplaty,
    okres: Okres,
    *,
    zaplata: date = ZAPLATA,
    osoba_fizyczna: bool = True,
    podatnik_vat: bool = False,
    kasa: bool = False,
    nip: str | None = NIP,
    pesel: str | None = PESEL,
) -> DaneWplaty:
    return DaneWplaty(
        tytul=tytul,
        okres=okres,
        zaplata=zaplata,
        osoba_fizyczna=osoba_fizyczna,
        podatnik_vat=podatnik_vat,
        nierejestrowana_z_kasa=kasa,
        nip=nip,
        pesel=pesel,
    )


def _wplata(dane: DaneWplaty, cechy: Cechy = JDG_SKALA) -> Obliczenie:
    return policz(WYBOR_WPLATA, dane, cechy=cechy, na_dzien=dane.zaplata, przepisy=PRZEPISY)


def _wartosci(o: Obliczenie) -> dict[str, str]:
    klucze = ("typ_identyfikatora", "identyfikator", "numer", "symbol", "okres", "tytul")
    return {klucz: str(o.ustalenie(klucz).wartosc) for klucz in klucze}


def _numer(grupy: str) -> str:
    # Przykłady piszą numer grupami po cztery cyfry, a program składa go bez spacji.
    return "".join(grupy.split())


def test_11_01_numer_z_nip_testowym_bez_kontroli_nip() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_LINIOWY, Okres.miesiac(2026, 12), podatnik_vat=True, nip=NIP_TESTOWY)
    assert _wartosci(_wplata(dane))["numer"] == _numer("74 1010 0071 2222 1111 1111 1100")


def test_11_02_numer_z_nip_2134567890() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_LINIOWY, Okres.miesiac(2026, 12), podatnik_vat=True, nip=NIP)
    assert _wartosci(_wplata(dane))["numer"] == _numer("77 1010 0071 2222 2134 5678 9000")


def test_11_03_zaliczka_liniowa_ppl_za_12_2026() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_LINIOWY, Okres.miesiac(2026, 12), podatnik_vat=True, nip=NIP)
    wynik = _wartosci(_wplata(dane))
    assert wynik["symbol"] == "PPL"
    assert wynik["okres"] == "26M12"
    assert wynik["typ_identyfikatora"] == "N"


def test_11_04_zaliczka_na_skali_za_pierwszy_kwartal_2027() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.kwartal(2027, 1), podatnik_vat=True, nip=NIP)
    wynik = _wartosci(_wplata(dane))
    assert wynik["symbol"] == "PIT"
    assert wynik["okres"] == "27K01"


def test_11_05_jdg_bez_vat_i_kasy_daje_pesel_z_litera_p() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1))
    wynik = _wartosci(_wplata(dane))
    assert wynik["numer"] == _numer("27 1010 0071 2221 4405 1401 3590")
    assert wynik["typ_identyfikatora"] == "P"
    assert wynik["identyfikator"] == PESEL


def test_11_06_jdg_z_kasa_bez_dzialalnosci_z_art_5_nadal_pesel() -> None:
    # Wiersz 11-06 ma ten sam numer co 11-05. Sama kasa nie przenosi na NIP, przenosi dopiero działalność z art. 5 ust. 1 (11-06b).
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), kasa=False)
    assert _wartosci(_wplata(dane))["numer"] == _numer("27 1010 0071 2221 4405 1401 3590")


def test_11_06b_dzialalnosc_nierejestrowana_z_kasa_daje_nip() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), kasa=True, nip=NIP)
    wynik = _wartosci(_wplata(dane))
    assert wynik["typ_identyfikatora"] == "N"
    assert wynik["identyfikator"] == NIP


def test_11_06c_jdg_zarejestrowana_vat_zwolniony_daje_nip() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), podatnik_vat=True, nip=NIP)
    wynik = _wartosci(_wplata(dane))
    assert wynik["typ_identyfikatora"] == "N"
    assert wynik["identyfikator"] == NIP


def test_11_07_pit_36l_pit_36_i_danina_za_rok_2026() -> None:
    oczekiwane = {
        TytulWplaty.PIT_36L: ("PIT-36L", "26R"),
        TytulWplaty.PIT_36: ("PIT-36", "26R"),
        TytulWplaty.DANINA: ("DSF-1", "26R"),
    }
    for tytul, (symbol, okres) in oczekiwane.items():
        wynik = _wartosci(_wplata(_dane(tytul, Okres.rok(2026))))
        assert (wynik["symbol"], wynik["okres"]) == (symbol, okres)


def test_11_08_zaliczka_cit_i_cit_8_spolki_zoo() -> None:
    zaliczka = _dane(TytulWplaty.CIT_ZALICZKA, Okres.miesiac(2027, 3), osoba_fizyczna=False, podatnik_vat=True, nip=NIP)
    wynik = _wartosci(_wplata(zaliczka, SPOLKA_ZOO))
    assert (wynik["symbol"], wynik["okres"]) == ("CIT", "27M03")
    zeznanie = _dane(TytulWplaty.CIT_8, Okres.rok(2026), osoba_fizyczna=False, podatnik_vat=True, nip=NIP)
    wynik = _wartosci(_wplata(zeznanie, SPOLKA_ZOO))
    assert (wynik["symbol"], wynik["okres"]) == ("CIT-8", "26R")


def test_11_09_ryczalt_za_luty_2027_i_pit_28_za_2026() -> None:
    ryczalt = _dane(TytulWplaty.RYCZALT, Okres.miesiac(2027, 2))
    wynik = _wartosci(_wplata(ryczalt, JDG_RYCZALT))
    assert (wynik["symbol"], wynik["okres"]) == ("PPE", "27M02")
    zeznanie = _dane(TytulWplaty.PIT_28, Okres.rok(2026))
    wynik = _wartosci(_wplata(zeznanie, JDG_RYCZALT))
    assert (wynik["symbol"], wynik["okres"]) == ("PIT-28", "26R")


def test_11_10_zaplata_31_12_2026_brak_reguly() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2026, 12), zaplata=date(2026, 12, 31))
    with pytest.raises(Odmowa) as blad:
        _wplata(dane)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_11_10b_zaplata_1_01_2027_liczy() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2026, 12), zaplata=date(2027, 1, 1))
    assert _wartosci(_wplata(dane))["okres"] == "26M12"


def test_11_11_bez_vat_i_bez_pesel_odmowa_brak_pesel() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), pesel=None)
    with pytest.raises(Odmowa) as blad:
        _wplata(dane)
    assert blad.value.kod == "ordynacja.brak_pesel"
    assert blad.value.pole == "pesel"


def test_11_12_vat_bez_nip_odmowa_brak_nip() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), podatnik_vat=True, nip=None)
    with pytest.raises(Odmowa) as blad:
        _wplata(dane)
    assert blad.value.kod == "ordynacja.brak_nip"
    assert blad.value.pole == "nip"


def test_11_13_pesel_z_zla_cyfra_kontrolna_odmowa() -> None:
    dane = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), pesel="44051401358")
    with pytest.raises(Odmowa) as blad:
        _wplata(dane)
    assert blad.value.kod == "ordynacja.zly_identyfikator"
    assert blad.value.pole == "pesel"


def test_11_14_pit_36l_za_miesiac_odmowa_zly_okres() -> None:
    dane = _dane(TytulWplaty.PIT_36L, Okres.miesiac(2026, 12))
    with pytest.raises(Odmowa) as blad:
        _wplata(dane)
    assert blad.value.kod == "ordynacja.zly_okres_wplaty"
    assert blad.value.pole == "okres"


def test_11_15_jpk_v7m_za_miesiac_i_jpk_v7k_za_kwartal() -> None:
    v7m = _wartosci(_wplata(_dane(TytulWplaty.JPK_V7M, Okres.miesiac(2027, 1), podatnik_vat=True, nip=NIP)))
    assert (v7m["symbol"], v7m["okres"]) == ("JPK-V7M", "27M01")
    v7k = _wartosci(_wplata(_dane(TytulWplaty.JPK_V7K, Okres.kwartal(2027, 1), podatnik_vat=True, nip=NIP)))
    assert (v7k["symbol"], v7k["okres"]) == ("JPK-V7K", "27K01")


def test_11_17_wspolnik_bez_vat_daje_pesel_i_z_vat_daje_nip() -> None:
    bez_vat = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), podatnik_vat=False)
    wynik = _wartosci(_wplata(bez_vat, WSPOLNIK_SKALA))
    assert wynik["numer"] == _numer("27 1010 0071 2221 4405 1401 3590")
    assert wynik["typ_identyfikatora"] == "P"
    z_vat = _dane(TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), podatnik_vat=True, nip=NIP)
    wynik = _wartosci(_wplata(z_vat, WSPOLNIK_SKALA))
    assert wynik["typ_identyfikatora"] == "N"
    assert wynik["numer"] == _numer("77 1010 0071 2222 2134 5678 9000")


def test_11_18_symbol_platnika_pit_4r_ma_numer_jak_przy_zaliczce() -> None:
    dane = DaneWplatyZSymbolem(
        symbol="PIT-4R",
        okres=Okres.miesiac(2027, 1),
        zaplata=ZAPLATA,
        osoba_fizyczna=True,
        podatnik_vat=True,
        nierejestrowana_z_kasa=False,
        nip=NIP,
        pesel=None,
    )
    o = policz(WYBOR_WPLATA_Z_SYMBOLEM, dane, cechy=JDG_SKALA, na_dzien=ZAPLATA, przepisy=PRZEPISY)
    wynik = _wartosci(o)
    assert wynik["symbol"] == "PIT-4R"
    assert wynik["okres"] == "27M01"
    assert wynik["identyfikator"] == NIP
    assert wynik["numer"] == _numer("77 1010 0071 2222 2134 5678 9000")


def _podmien_wplate(monkeypatch: pytest.MonkeyPatch) -> None:
    # Karta bierze dane z usługi wpłaty, więc test karty podaje gotowy wynik zamiast bazy firmy.
    wplata = WplataDoUrzedu(
        numer="77101000712222213456789000",
        symbol="PIT",
        okres="27M01",
        typ_identyfikatora="N",
        identyfikator=NIP,
        tytul="PIT 27M01 / NIP 2134567890",
    )
    monkeypatch.setattr(usluga_wplata, "dane_wplaty", lambda *_: wplata)


def test_11_16_karta_z_kodem_qr_dla_kwoty_1011(monkeypatch: pytest.MonkeyPatch) -> None:
    _podmien_wplate(monkeypatch)
    karta = usluga_wplata.karta_wplaty(
        cast(Kontekst, None),
        PokazWplate(
            tytul=TytulWplaty.PIT_ZALICZKA_SKALA,
            okres=Okres.miesiac(2027, 1),
            zaplata=ZAPLATA,
            kwota=Decimal("1011"),
            wspolnik_id=None,
        ),
    )
    assert karta.tekst_qr == "|PL|77101000712222213456789000|101100|Urząd Skarbowy|PIT 27M01 / NIP 2134567890|||"
    assert karta.obraz_qr is not None


def test_11_16b_karta_bez_obrazu_dla_kwoty_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    _podmien_wplate(monkeypatch)
    karta = usluga_wplata.karta_wplaty(
        cast(Kontekst, None),
        PokazWplate(
            tytul=TytulWplaty.PIT_ZALICZKA_SKALA,
            okres=Okres.miesiac(2027, 1),
            zaplata=ZAPLATA,
            kwota=Decimal("0"),
            wspolnik_id=None,
        ),
    )
    assert karta.tekst_qr is None
    assert karta.obraz_qr is None


def _kontekst_ze_wspolnikiem() -> Kontekst:
    # Usługa czyta firmę i przepisy, a dane wspólnika i oświadczenia podmienia test, więc bazy tu nie ma.
    firma = Firma(
        id="spolka",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=WSPOLNIK_SKALA),),
        wspolnicy=(
            Wspolnik(
                id="1",
                nazwa="Wspólnik testowy",
                udzial_licznik=1,
                udzial_mianownik=2,
                opodatkowanie=Opodatkowanie.SKALA,
                okno=Okno(od=date(2026, 1, 1), do=None),
            ),
        ),
    )
    return cast(Kontekst, SimpleNamespace(firma=firma, przepisy=PRZEPISY))


def _podmien_wspolnika(monkeypatch: pytest.MonkeyPatch, odpowiedz: str | None) -> None:
    monkeypatch.setattr(usluga_osoby, "osoba_wspolnika", lambda *_: 7)
    monkeypatch.setattr(usluga_zapisy, "oswiadczenie_na_dzien", lambda *_: odpowiedz)
    monkeypatch.setattr(usluga_osoby, "osoba", lambda *_: SimpleNamespace(nip=NIP, pesel=PESEL))


def test_11_17_usluga_wspolnik_nie_daje_pesel(monkeypatch: pytest.MonkeyPatch) -> None:
    _podmien_wspolnika(monkeypatch, "nie")
    wynik = usluga_wplata.dane_wplaty(
        _kontekst_ze_wspolnikiem(), TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), ZAPLATA, "1"
    )
    assert wynik.numer == _numer("27 1010 0071 2221 4405 1401 3590")
    assert wynik.typ_identyfikatora == "P"


def test_11_17b_usluga_wspolnik_tak_daje_nip(monkeypatch: pytest.MonkeyPatch) -> None:
    _podmien_wspolnika(monkeypatch, "tak")
    wynik = usluga_wplata.dane_wplaty(
        _kontekst_ze_wspolnikiem(), TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), ZAPLATA, "1"
    )
    assert wynik.numer == _numer("77 1010 0071 2222 2134 5678 9000")
    assert wynik.typ_identyfikatora == "N"


def test_11_17c_wspolnik_bez_odpowiedzi_odmowa_brak_vat_wspolnika(monkeypatch: pytest.MonkeyPatch) -> None:
    _podmien_wspolnika(monkeypatch, None)
    with pytest.raises(Odmowa) as blad:
        usluga_wplata.dane_wplaty(
            _kontekst_ze_wspolnikiem(), TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), ZAPLATA, "1"
        )
    assert blad.value.kod == "ordynacja.brak_vat_wspolnika"
    assert blad.value.pole == "wspolnik_id"


def test_kazdy_tytul_ma_symbol_okres_i_tytul_do_32_znakow() -> None:
    # Każda wartość wyliczenia ma swój wiersz w tabeli symboli i okres dopuszczony dla tej wartości.
    dopuszczone: dict[TytulWplaty, Callable[[], Okres]] = {
        TytulWplaty.PIT_ZALICZKA_SKALA: lambda: Okres.miesiac(2027, 1),
        TytulWplaty.PIT_ZALICZKA_LINIOWY: lambda: Okres.miesiac(2027, 1),
        TytulWplaty.PIT_36: lambda: Okres.rok(2026),
        TytulWplaty.PIT_36L: lambda: Okres.rok(2026),
        TytulWplaty.DANINA: lambda: Okres.rok(2026),
        TytulWplaty.CIT_ZALICZKA: lambda: Okres.miesiac(2027, 3),
        TytulWplaty.CIT_8: lambda: Okres.rok(2026),
        TytulWplaty.RYCZALT: lambda: Okres.miesiac(2027, 2),
        TytulWplaty.PIT_28: lambda: Okres.rok(2026),
        TytulWplaty.JPK_V7M: lambda: Okres.miesiac(2027, 1),
        TytulWplaty.JPK_V7K: lambda: Okres.kwartal(2027, 1),
    }
    assert set(dopuszczone) == set(TytulWplaty)
    for tytul, okres in dopuszczone.items():
        wynik = _wartosci(_wplata(_dane(tytul, okres(), podatnik_vat=True, nip=NIP)))
        assert wynik["symbol"]
        assert len(wynik["tytul"]) <= 32


# Od 10 000 zł format kodu nie mieści kwoty (6 cyfr groszy): karta zostaje z danymi przelewu, bez QR, i mówi o limicie.
def test_karta_od_10000_zl_bez_qr_i_z_przyczyna(monkeypatch: pytest.MonkeyPatch) -> None:
    _podmien_wplate(monkeypatch)
    karta = usluga_wplata.karta_wplaty(
        cast(Kontekst, None),
        PokazWplate(
            tytul=TytulWplaty.JPK_V7M,
            okres=Okres.miesiac(2027, 1),
            zaplata=date(2027, 2, 25),
            kwota=Decimal("12000.00"),
            wspolnik_id=None,
        ),
    )
    assert karta.tekst_qr is None
    assert karta.obraz_qr is None
    assert karta.wplata.numer == "77101000712222213456789000"
    operacja = next(o for o in OPERACJE_WPLATA if o.klucz == "ordynacja.wplata_dane")
    assert isinstance(operacja.wynik, WynikKarta)
    assert "Kodu QR nie ma, bo format kodu mieści kwoty do 9999,99 zł." in operacja.wynik.zdanie(karta)


# Spółka cywilna nie płaci PIT: przelew na mikrorachunek spółki byłby dla innego podatnika, więc usługa odmawia.
def test_spolka_cywilna_podatek_dochodowy_bez_wspolnika_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_wplata.dane_wplaty(
            _kontekst_ze_wspolnikiem(), TytulWplaty.PIT_ZALICZKA_SKALA, Okres.miesiac(2027, 1), ZAPLATA, None
        )
    assert blad.value.kod == "ordynacja.wspolnik_platnik"
    assert blad.value.pole == "wspolnik_id"


# VAT płaci spółka, więc JPK ze wskazanym wspólnikiem daje odmowę zamiast mikrorachunku wspólnika.
def test_jpk_vat_ze_wspolnikiem_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_wplata.dane_wplaty(
            _kontekst_ze_wspolnikiem(), TytulWplaty.JPK_V7M, Okres.miesiac(2027, 1), ZAPLATA, "1"
        )
    assert blad.value.kod == "ordynacja.spolka_platnik_vat"


def _sklep_oswiadczen(monkeypatch: pytest.MonkeyPatch) -> list[Oswiadczenie]:
    # Pamięć zamiast bazy: czynne wpisy odpowiedzi wspólnika o VAT, bez dziennika i bez transakcji.
    wpisy: list[Oswiadczenie] = []

    def oswiadczenia(_k: object, rodzaj: str, okres: Okres) -> tuple[Oswiadczenie, ...]:
        return tuple(
            w
            for w in wpisy
            if w.rodzaj == rodzaj and w.od <= okres.do and (w.do is None or w.do >= okres.od)
        )

    def zapisz(
        _k: object,
        rodzaj: str,
        kod: str,
        okres: Okres,
        wartosc: str,
        data_oswiadczenia: date | None,
        osoba_id: int | None = None,
    ) -> int:
        nowy_id = max((w.id for w in wpisy), default=0) + 1
        wpisy.append(
            Oswiadczenie(
                id=nowy_id,
                rodzaj=rodzaj,
                kod=kod,
                od=okres.od,
                do=okres.do,
                osoba_id=osoba_id,
                wartosc=wartosc,
                data_oswiadczenia=data_oswiadczenia,
            )
        )
        return nowy_id

    def cofnij(_k: object, oswiadczenie_id: int, powod: str) -> None:
        wpisy[:] = [w for w in wpisy if w.id != oswiadczenie_id]

    monkeypatch.setattr(usluga_zapisy, "oswiadczenia", oswiadczenia)
    monkeypatch.setattr(usluga_zapisy, "zapisz_oswiadczenie", zapisz)
    monkeypatch.setattr(usluga_zapisy, "cofnij_oswiadczenie", cofnij)
    monkeypatch.setattr(usluga_osoby, "osoba_wspolnika", lambda *_: 7)
    monkeypatch.setattr(usluga_wplata, "transakcja", lambda _conn: nullcontext())
    return wpisy


def _odpowiedz_na(wpisy: list[Oswiadczenie], dzien: date) -> list[str]:
    return [w.wartosc for w in wpisy if w.od <= dzien and (w.do is None or w.do >= dzien)]


# Zmiana odpowiedzi od późniejszej daty: stara odpowiedź kończy się dzień przed nią, więc na żaden dzień nie ma dwóch.
def test_zmiana_odpowiedzi_wspolnika_od_pozniejszej_daty_nie_daje_dwoch(monkeypatch: pytest.MonkeyPatch) -> None:
    wpisy = _sklep_oswiadczen(monkeypatch)
    k = cast(Kontekst, SimpleNamespace(conn=None))
    usluga_wplata.zapisz_wspolnik_vat(k, ZapiszWspolnikVat(wspolnik_id="1", od=date(2027, 1, 1), tak=False))
    usluga_wplata.zapisz_wspolnik_vat(k, ZapiszWspolnikVat(wspolnik_id="1", od=date(2027, 6, 1), tak=True))
    assert _odpowiedz_na(wpisy, date(2026, 12, 31)) == []
    assert _odpowiedz_na(wpisy, date(2027, 2, 20)) == ["nie"]
    assert _odpowiedz_na(wpisy, date(2027, 5, 31)) == ["nie"]
    assert _odpowiedz_na(wpisy, date(2027, 7, 20)) == ["tak"]


# Odpowiedź wpisana z wcześniejszą datą, gdy późniejsza już jest, kończy się przed późniejszą i jej nie rusza.
def test_wczesniejsza_odpowiedz_wspolnika_konczy_sie_przed_pozniejsza(monkeypatch: pytest.MonkeyPatch) -> None:
    wpisy = _sklep_oswiadczen(monkeypatch)
    k = cast(Kontekst, SimpleNamespace(conn=None))
    usluga_wplata.zapisz_wspolnik_vat(k, ZapiszWspolnikVat(wspolnik_id="1", od=date(2027, 6, 1), tak=True))
    usluga_wplata.zapisz_wspolnik_vat(k, ZapiszWspolnikVat(wspolnik_id="1", od=date(2027, 1, 1), tak=False))
    assert _odpowiedz_na(wpisy, date(2027, 5, 31)) == ["nie"]
    assert _odpowiedz_na(wpisy, date(2027, 6, 1)) == ["tak"]
    assert len(wpisy) == 2
