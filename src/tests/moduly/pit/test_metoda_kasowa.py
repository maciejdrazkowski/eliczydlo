"""Metoda kasowa PIT: termin, limit, oświadczenie i rezygnacja wg tabeli przykładów M-01 do M-23.

Daty, kwoty i wyniki przepisano z przykładów. Wartości oczekiwane wpisano ręcznie, nie liczy ich testowana funkcja.
Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import operacje_kasowa, usluga_kasowa
from eliczydlo.moduly.pit.dane_kasowa import DaneMetodyKasowej, OdczytMetodyKasowej, ZapiszMetodeKasowa
from eliczydlo.moduly.pit.podstawy import RYC_6_1G
from eliczydlo.moduly.pit.reguly_kasowa import METODA_KASOWA
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG_KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
JDG_KSIEGI = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)

KLUCZ_WYBORU = "pit.kasowa_wybor"
KLUCZ_WYBORU_START = "pit.kasowa_wybor_start"
KLUCZ_WYBORU_GRUDZIEN = "pit.kasowa_wybor_grudzien"


def _dane(
    przychod: str | None,
    *,
    rozpoczecie: date | None = None,
    oswiadczenie: date | None = None,
    wybor_z_lat: bool = False,
    rezygnacja: date | None = None,
) -> DaneMetodyKasowej:
    return DaneMetodyKasowej(
        przychod_poprzedni=None if przychod is None else Decimal(przychod),
        rozpoczecie=rozpoczecie,
        data_oswiadczenia=oswiadczenie,
        wybor_z_lat=wybor_z_lat,
        data_rezygnacji=rezygnacja,
    )


def _licz(przepisy: Przepisy, cechy: Cechy, dane: DaneMetodyKasowej, dzien: date) -> Obliczenie:
    return policz(METODA_KASOWA, dane, cechy=cechy, na_dzien=dzien, przepisy=przepisy)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


# M-01 do M-16, M-23: wynik reguły z tabeli przykładów. Kolumny: numer, cechy, dzień, dane, klucz terminu,
# dzień terminu, limit zachowany, stosuje.
PRZYPADKI = [
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("1999999", oswiadczenie=date(2026, 2, 19)),
        KLUCZ_WYBORU, date(2026, 2, 20), True, True, id="M-01",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("2000000", oswiadczenie=date(2026, 2, 20)),
        KLUCZ_WYBORU, date(2026, 2, 20), True, True, id="M-02",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("2000001", oswiadczenie=date(2026, 2, 20)),
        KLUCZ_WYBORU, date(2026, 2, 20), False, False, id="M-03",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("100000", oswiadczenie=date(2026, 2, 21)),
        KLUCZ_WYBORU, date(2026, 2, 20), True, False, id="M-04",
    ),
    pytest.param(
        JDG_KPIR, date(2025, 1, 1), _dane("1000000", oswiadczenie=date(2025, 2, 20)),
        KLUCZ_WYBORU, date(2025, 2, 20), True, True, id="M-05",
    ),
    pytest.param(
        JDG_KPIR, date(2025, 1, 1), _dane("1000001", oswiadczenie=date(2025, 2, 20)),
        KLUCZ_WYBORU, date(2025, 2, 20), False, False, id="M-06",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("1000001", oswiadczenie=date(2026, 2, 20)),
        KLUCZ_WYBORU, date(2026, 2, 20), True, True, id="M-07",
    ),
    pytest.param(
        JDG_KPIR, date(2027, 1, 1), _dane("100000", oswiadczenie=date(2027, 2, 22)),
        KLUCZ_WYBORU, date(2027, 2, 22), True, True, id="M-08",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 3, 10), _dane(None, rozpoczecie=date(2026, 3, 10), oswiadczenie=date(2026, 4, 20)),
        KLUCZ_WYBORU_START, date(2026, 4, 20), True, True, id="M-09",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 3, 10), _dane(None, rozpoczecie=date(2026, 3, 10), oswiadczenie=date(2026, 4, 21)),
        KLUCZ_WYBORU_START, date(2026, 4, 20), True, False, id="M-10",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 12, 5), _dane(None, rozpoczecie=date(2026, 12, 5), oswiadczenie=date(2026, 12, 31)),
        KLUCZ_WYBORU_GRUDZIEN, date(2026, 12, 31), True, True, id="M-11",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 12, 5), _dane(None, rozpoczecie=date(2026, 12, 5), oswiadczenie=date(2027, 1, 1)),
        KLUCZ_WYBORU_GRUDZIEN, date(2026, 12, 31), True, False, id="M-12",
    ),
    # 31.12.2028 to niedziela, 1.01 to dzień wolny, więc oświadczenie do końca roku przechodzi na 2.01.2029 (art. 12 § 5).
    pytest.param(
        JDG_KPIR, date(2028, 12, 5), _dane(None, rozpoczecie=date(2028, 12, 5), oswiadczenie=date(2029, 1, 2)),
        KLUCZ_WYBORU_GRUDZIEN, date(2029, 1, 2), True, True, id="M-24",
    ),
    pytest.param(
        JDG_KPIR, date(2028, 12, 5), _dane(None, rozpoczecie=date(2028, 12, 5), oswiadczenie=date(2029, 1, 3)),
        KLUCZ_WYBORU_GRUDZIEN, date(2029, 1, 2), True, False, id="M-25",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("100000", wybor_z_lat=True),
        KLUCZ_WYBORU, date(2026, 2, 20), True, True, id="M-13",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("100000", wybor_z_lat=True, rezygnacja=date(2026, 2, 20)),
        KLUCZ_WYBORU, date(2026, 2, 20), True, False, id="M-14",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("100000", wybor_z_lat=True, rezygnacja=date(2026, 2, 21)),
        KLUCZ_WYBORU, date(2026, 2, 20), True, True, id="M-15",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("100000"),
        KLUCZ_WYBORU, date(2026, 2, 20), True, False, id="M-16",
    ),
    pytest.param(
        JDG_KPIR, date(2026, 1, 1), _dane("100000", wybor_z_lat=True, rezygnacja=date(2026, 2, 19)),
        KLUCZ_WYBORU, date(2026, 2, 20), True, False, id="M-23",
    ),
]


@pytest.mark.parametrize(("cechy", "dzien", "dane", "klucz", "termin", "limit", "stosuje"), PRZYPADKI)
def test_regula_wyniki_z_tabeli(
    przepisy: Przepisy,
    cechy: Cechy,
    dzien: date,
    dane: DaneMetodyKasowej,
    klucz: str,
    termin: date,
    limit: bool,
    stosuje: bool,
) -> None:
    obliczenie = _licz(przepisy, cechy, dane, dzien)
    assert obliczenie.ustalenie(klucz).wartosc == termin
    assert obliczenie.ustalenie("limit_zachowany").wartosc is limit
    assert obliczenie.ustalenie("stosuje").wartosc is stosuje


def test_m17_brak_przychodu_bez_rozpoczecia_w_roku(przepisy: Przepisy) -> None:
    # Działalność zaczęta przed tym rokiem nie ma dnia rozpoczęcia w roku, więc brak przychodu to odmowa.
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, JDG_KPIR, _dane(None), date(2026, 1, 1))
    assert blad.value.kod == "pit.kasowa_brak_przychodu"


def test_m18_ryczalt_ma_podstawe_z_ustawy_o_ryczalcie(przepisy: Przepisy) -> None:
    obliczenie = _licz(przepisy, JDG_RYCZALT, _dane("100000", oswiadczenie=date(2026, 2, 20)), date(2026, 1, 1))
    stosuje = obliczenie.ustalenie("stosuje")
    assert stosuje.wartosc is True
    assert RYC_6_1G in stosuje.przepisy


def test_m19_ksiegi_rachunkowe_odmawiaja_kodem(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, JDG_KSIEGI, _dane("100000", oswiadczenie=date(2026, 2, 20)), date(2026, 1, 1))
    assert blad.value.kod == "pit.kasowa_ksiegi"


def test_m20_spolka_cywilna_odmawia_kodem(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, SPOLKA_CYWILNA, _dane("100000", oswiadczenie=date(2026, 2, 20)), date(2026, 1, 1))
    assert blad.value.kod == "pit.kasowa_tylko_samodzielna"


def test_m21_spolka_zoo_odmawia_kodem(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, SPOLKA_ZOO, _dane("100000", oswiadczenie=date(2026, 2, 20)), date(2026, 1, 1))
    assert blad.value.kod == "pit.podatnik_nie_osoba"


def test_m22_przed_1_stycznia_2025_brak_reguly(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, JDG_KPIR, _dane("100000", oswiadczenie=date(2024, 2, 20)), date(2024, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy, monkeypatch: pytest.MonkeyPatch) -> Iterator[Kontekst]:
    # Działalność zaczęta w 2019 roku, więc w testach lat 2025 i 2026 nie ma dnia rozpoczęcia w roku.
    monkeypatch.setattr(usluga_kasowa, "poczatek_dzialalnosci", lambda _k: date(2019, 5, 1))
    conn = baza_testowa(tmp_path / "metoda_kasowa.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy, firma=_firma(JDG_KPIR))
    conn.close()


def _firma(cechy: Cechy) -> Firma:
    # Firma obowiązuje od 2019 roku bez końca, żeby testy lat 2024 i 2025 trafiały w jej okres.
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2019, 1, 1), do=None), cechy=cechy),),
    )


def _zapisz(k: Kontekst, rok: int, stosuje: bool, data: date | None, przychod: str | None) -> None:
    usluga_kasowa.zapisz_metode_kasowa(
        k,
        ZapiszMetodeKasowa(
            rok=rok,
            stosuje=stosuje,
            data_pisma=data,
            przychod_poprzedni=None if przychod is None else Decimal(przychod),
        ),
    )


def test_bez_wpisu_odczyt_bez_odpowiedzi_odmawia(k: Kontekst) -> None:
    assert usluga_kasowa.metoda_kasowa(k, 2026) is None
    with pytest.raises(Odmowa) as blad:
        usluga_kasowa.odczyt_metody(k, OdczytMetodyKasowej(rok=2026))
    assert blad.value.kod == "pit.kasowa_brak_odpowiedzi"


def test_przed_2025_metoda_nie_stosuje_sie(k: Kontekst) -> None:
    assert usluga_kasowa.metoda_kasowa(k, 2024) is False


def test_spolka_cywilna_i_ksiegi_daja_nie(k: Kontekst) -> None:
    spolka = replace(k, firma=_firma(SPOLKA_CYWILNA))
    ksiegi = replace(k, firma=_firma(JDG_KSIEGI))
    assert usluga_kasowa.metoda_kasowa(spolka, 2026) is False
    assert usluga_kasowa.metoda_kasowa(ksiegi, 2026) is False


def test_zapis_stosuje_bez_daty_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, True, None, "1000")
    assert blad.value.kod == "pit.kasowa_brak_daty"
    assert usluga_kasowa.metoda_kasowa(k, 2026) is None


def test_zapis_stosuje_przy_przychodzie_powyzej_limitu_odmawia(k: Kontekst) -> None:
    # Przychód 2 000 001 zł przekracza limit 2026 roku (2 000 000 zł), więc warunki nie są spełnione.
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, True, date(2026, 2, 20), "2000001")
    assert blad.value.kod == "pit.kasowa_warunki"


def test_zapis_stosuje_zapisuje_odpowiedz_i_przychod(k: Kontekst) -> None:
    wynik = usluga_kasowa.zapisz_metode_kasowa(
        k,
        ZapiszMetodeKasowa(
            rok=2026, stosuje=True, data_pisma=date(2026, 2, 19), przychod_poprzedni=Decimal("1999999")
        ),
    )
    assert wynik.stosuje is True
    assert usluga_kasowa.metoda_kasowa(k, 2026) is True
    assert usluga_zapisy.kwota_wpisana(k, "pit.przychod_kasowej", "rok", Okres.rok(2025)) == Decimal("1999999")


def test_zapis_po_dacie_rozpoczecia_w_roku(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_kasowa, "poczatek_dzialalnosci", lambda _k: date(2026, 3, 10))
    wynik = usluga_kasowa.zapisz_metode_kasowa(
        k, ZapiszMetodeKasowa(rok=2026, stosuje=True, data_pisma=date(2026, 4, 20), przychod_poprzedni=None)
    )
    assert wynik.stosuje is True
    assert usluga_kasowa.metoda_kasowa(k, 2026) is True


def test_firma_zalozona_po_roku_nie_ma_metody_za_ten_rok(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Firma od 4.01.2027 nie ma wyboru za 2026, więc łańcuch lat wstecz nie może odmówić przez brak cech z 1.01.2026.
    monkeypatch.setattr(usluga_kasowa, "poczatek_dzialalnosci", lambda _k: date(2027, 1, 4))
    assert usluga_kasowa.metoda_kasowa(k, 2026) is False
    wynik = usluga_kasowa.zapisz_metode_kasowa(
        k, ZapiszMetodeKasowa(rok=2027, stosuje=True, data_pisma=date(2027, 1, 20), przychod_poprzedni=None)
    )
    assert wynik.stosuje is True
    assert usluga_kasowa.metoda_kasowa(k, 2027) is True


def test_dzien_zapisu_w_roku_rozpoczecia_lezy_w_zyciu_firmy() -> None:
    # Dzień operacji zapisu wypada w roku wyboru, nie 1 stycznia, bo 1 stycznia firma w roku rozpoczęcia jeszcze nie istnieje.
    wybor = ZapiszMetodeKasowa(rok=2025, stosuje=True, data_pisma=date(2025, 6, 20), przychod_poprzedni=None)
    assert operacje_kasowa._dzien_zapisu(wybor) == date(2025, 12, 31)


def _wybor_2025(k: Kontekst) -> None:
    # Wybór na 2025 rok z przychodem za 2024 rok, żeby wybór obowiązywał z lat poprzednich w 2026 roku.
    _zapisz(k, 2025, True, date(2025, 2, 20), "100000")


def test_rezygnacja_po_terminie_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    _wybor_2025(k)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, False, date(2026, 2, 21), "100000")
    assert blad.value.kod == "pit.kasowa_rezygnacja_po_terminie"
    assert usluga_kasowa.metoda_kasowa(k, 2026) is None


def test_rezygnacja_w_terminie_wylacza_metode(k: Kontekst) -> None:
    _wybor_2025(k)
    _zapisz(k, 2026, False, date(2026, 2, 20), "100000")
    assert usluga_kasowa.metoda_kasowa(k, 2026) is False


def test_wybor_z_lat_bez_daty_przy_nie_stosuje_odmawia(k: Kontekst) -> None:
    _wybor_2025(k)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, False, None, "100000")
    assert blad.value.kod == "pit.kasowa_brak_daty"


def test_wybor_z_lat_obowiazuje_bez_oswiadczenia_za_kwote_poprzedniego_roku(k: Kontekst) -> None:
    _wybor_2025(k)
    # Kwota za 2025 rok to przychód, od którego zależy limit 2026 roku, a brak wpisu za 2026 bierze wybór z lat.
    usluga_zapisy.wpisz_kwote(k, "pit.przychod_kasowej", "rok", Okres.rok(2025), Decimal("100000"), "uzytkownik")
    assert usluga_kasowa.metoda_kasowa(k, 2026) is True


def test_odczyt_zwraca_wynik_z_wpisu(k: Kontekst) -> None:
    _zapisz(k, 2026, False, None, None)
    wynik = usluga_kasowa.odczyt_metody(k, OdczytMetodyKasowej(rok=2026))
    assert wynik.stosuje is False
    assert wynik.obliczenie is None
