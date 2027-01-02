"""KRUS i ZUS-IWA: przypadki J-01 do J-11 i I-01 do I-09 z kroku N07-2-9, odmowy, potwierdzenie i zobowiązania.

Oczekiwane wartości są przepisane z tabel przykładów i kroku, a nie liczone funkcjami testowanymi.
Dane są fikcyjne. Zegar testowy to 31.12.2026, chyba że test ustawia inną datę.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.zus import operacje_krus_iwa, usluga, usluga_krus_iwa
from eliczydlo.moduly.zus.dane_krus_iwa import (
    CofnijPotwierdzenieIwa,
    DaneIwa,
    DaneKrus,
    PotwierdzIwa,
    SprawdzIwa,
    WynikIwa,
    WynikKrus,
)
from eliczydlo.moduly.zus.reguly_iwa import WYBOR_IWA
from eliczydlo.moduly.zus.reguly_krus import (
    POWOD_BRAK_OSWIADCZENIA,
    POWOD_BRAK_ROLNICTWA,
    POWOD_DZIALALNOSC_WYLACZONA,
    POWOD_EMERYTURA_LUB_RENTA,
    POWOD_OSWIADCZENIE_PO_TERMINIE,
    POWOD_PRACOWNIK,
    POWOD_ZA_KROTKI_STAZ,
    WYBOR_KRUS,
)
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

BAZOWY = DaneKrus(
    ubezpieczony_od=date(2015, 1, 1),
    start=date(2027, 2, 10),
    oswiadczenie=date(2027, 2, 15),
    prowadzi_rolnictwo=True,
    pracownik=False,
    emerytura_lub_renta=False,
    dzialalnosc_wylaczona=False,
    podatek_poprzedni=Decimal("1000"),
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "krus_iwa.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)
    conn.close()


def _o_dzien(k: Kontekst, dzien: date) -> Kontekst:
    return replace(k, zegar=Zegar(staly=datetime(dzien.year, dzien.month, dzien.day, 9, 0, tzinfo=UTC)))


def _krus(przepisy: ZbiorPrzepisow, d: DaneKrus, cechy: Cechy = JDG) -> Obliczenie:
    return policz(WYBOR_KRUS, d, cechy=cechy, na_dzien=d.start, przepisy=przepisy)


def _iwa(
    przepisy: ZbiorPrzepisow,
    podlegajacy: tuple[int, ...],
    *,
    caly: bool | None = True,
    styczen: bool | None = True,
    rok: int = 2026,
) -> Obliczenie:
    return policz(
        WYBOR_IWA,
        DaneIwa(rok=rok, podlegajacy=podlegajacy, zgloszony_caly_rok=caly, zgloszony_w_styczniu=styczen),
        cechy=JDG,
        na_dzien=date(rok, 12, 31),
        przepisy=przepisy,
    )


def _miesiace(suma: int, liczba: int = 12) -> tuple[int, ...]:
    # Suma rozkłada się równo po miesiącach, bo o obowiązku decyduje tylko średnia.
    baza, reszta = divmod(suma, liczba)
    return (baza + 1,) * reszta + (baza,) * (liczba - reszta)


def _ustalenie(obliczenie: Obliczenie, klucz: str) -> date | bool | str:
    return obliczenie.ustalenie(klucz).wartosc


# J-01 do J-11: kontynuacja KRUS ze startem 10.02.2027 i oświadczeniem 15.02.2027.


def test_j01_bez_zmian_krus_trwa_do_31_maja_2027(przepisy: ZbiorPrzepisow) -> None:
    wynik = _krus(przepisy, BAZOWY)
    assert _ustalenie(wynik, "krus_trwa") is True
    assert _ustalenie(wynik, "krus_powod") == ""
    assert _ustalenie(wynik, "zaswiadczenie_do") == date(2027, 5, 31)


def test_termin_oswiadczenia_to_14_dni_od_startu(przepisy: ZbiorPrzepisow) -> None:
    wynik = _krus(przepisy, BAZOWY)
    assert wynik.termin("zus.termin_oswiadczenia_krus") is not None
    assert wynik.termin("zus.termin_oswiadczenia_krus").dzien == date(2027, 2, 24)


@pytest.mark.parametrize(("dzien", "trwa"), [(23, True), (24, True), (25, False)])
def test_j02_oswiadczenie_do_ostatniego_dnia_terminu(przepisy: ZbiorPrzepisow, dzien: int, trwa: bool) -> None:
    wynik = _krus(przepisy, replace(BAZOWY, oswiadczenie=date(2027, 2, dzien)))
    assert _ustalenie(wynik, "krus_trwa") is trwa
    if not trwa:
        assert _ustalenie(wynik, "krus_powod") == POWOD_OSWIADCZENIE_PO_TERMINIE


@pytest.mark.parametrize(("podatek", "trwa"), [("4712", True), ("4713", True), ("4714", False)])
def test_j03_podatek_do_kwoty_granicznej_2026(przepisy: ZbiorPrzepisow, podatek: str, trwa: bool) -> None:
    wynik = _krus(przepisy, replace(BAZOWY, podatek_poprzedni=Decimal(podatek)))
    assert _ustalenie(wynik, "krus_trwa") is trwa


def test_j04_trzy_lata_ubezpieczenia_dokladnie_do_startu(przepisy: ZbiorPrzepisow) -> None:
    trwa = _krus(przepisy, replace(BAZOWY, ubezpieczony_od=date(2024, 2, 10)))
    assert _ustalenie(trwa, "krus_trwa") is True
    za_krotko = _krus(przepisy, replace(BAZOWY, ubezpieczony_od=date(2024, 2, 11)))
    assert _ustalenie(za_krotko, "krus_trwa") is False
    assert _ustalenie(za_krotko, "krus_powod") == POWOD_ZA_KROTKI_STAZ


def test_j05_brak_podatku_za_poprzedni_rok_nie_ogranicza(przepisy: ZbiorPrzepisow) -> None:
    wynik = _krus(przepisy, replace(BAZOWY, podatek_poprzedni=None))
    assert _ustalenie(wynik, "krus_trwa") is True


@pytest.mark.parametrize(
    ("zmiana", "powod"),
    [
        ({"prowadzi_rolnictwo": False}, POWOD_BRAK_ROLNICTWA),
        ({"pracownik": True}, POWOD_PRACOWNIK),
        ({"emerytura_lub_renta": True}, POWOD_EMERYTURA_LUB_RENTA),
        ({"dzialalnosc_wylaczona": True}, POWOD_DZIALALNOSC_WYLACZONA),
    ],
)
def test_j06_warunek_tak_nie_konczy_kontynuacje(
    przepisy: ZbiorPrzepisow, zmiana: dict[str, bool], powod: str
) -> None:
    wynik = _krus(przepisy, replace(BAZOWY, **zmiana))
    assert _ustalenie(wynik, "krus_trwa") is False
    assert _ustalenie(wynik, "krus_powod") == powod


def test_j07_brak_oswiadczenia_daje_powod_brak_oswiadczenia(przepisy: ZbiorPrzepisow) -> None:
    wynik = _krus(przepisy, replace(BAZOWY, oswiadczenie=None))
    assert _ustalenie(wynik, "krus_trwa") is False
    assert _ustalenie(wynik, "krus_powod") == POWOD_BRAK_OSWIADCZENIA


def test_j08_start_w_2026_bez_kwoty_za_2025_to_brak_wartosci(przepisy: ZbiorPrzepisow) -> None:
    d = replace(BAZOWY, start=date(2026, 2, 10), oswiadczenie=date(2026, 2, 15))
    with pytest.raises(Odmowa) as blad:
        _krus(przepisy, d)
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_j09_wspolnik_spolki_zoo_nie_ma_kontynuacji(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _krus(przepisy, BAZOWY, cechy=SPOLKA_ZOO)
    assert blad.value.kod == "zus.krus_nie_dla_spolki"


def test_j10_start_po_31_maja_nastepny_dokument_w_roku_kolejnym(przepisy: ZbiorPrzepisow) -> None:
    wynik = _krus(
        przepisy, replace(BAZOWY, start=date(2027, 6, 1), oswiadczenie=date(2027, 6, 10))
    )
    assert _ustalenie(wynik, "krus_trwa") is True
    assert _ustalenie(wynik, "zaswiadczenie_do") == date(2028, 5, 31)


def test_j11_start_31_maja_zaswiadczenie_tego_samego_dnia(przepisy: ZbiorPrzepisow) -> None:
    wynik = _krus(
        przepisy, replace(BAZOWY, start=date(2027, 5, 31), oswiadczenie=date(2027, 6, 10))
    )
    assert _ustalenie(wynik, "krus_trwa") is True
    assert _ustalenie(wynik, "zaswiadczenie_do") == date(2027, 5, 31)


def test_krus_sprawdz_dopisuje_termin_gdy_oswiadczenia_nie_ma(k: Kontekst) -> None:
    # Zegar 31.12.2026 jest przed terminem 24.02.2027, więc usługa dopisuje, że termin jeszcze trwa.
    wynik = usluga_krus_iwa.krus_sprawdz(k, replace(BAZOWY, oswiadczenie=None))
    assert wynik == WynikKrus(
        trwa=False,
        powod=POWOD_BRAK_OSWIADCZENIA,
        zaswiadczenie_do=date(2027, 5, 31),
        uwaga=usluga_krus_iwa.TEKST_TERMIN_TRWA,
    )


def test_krus_sprawdz_bez_uwagi_po_terminie(k: Kontekst) -> None:
    po_terminie = _o_dzien(k, date(2027, 3, 1))
    wynik = usluga_krus_iwa.krus_sprawdz(po_terminie, replace(BAZOWY, oswiadczenie=None))
    assert wynik.uwaga == ""


# I-01 do I-09: obowiązek ZUS-IWA za rok 2026, chyba że zaznaczono inaczej.


def test_i01_suma_108_srednia_9_nie_ma_obowiazku(przepisy: ZbiorPrzepisow) -> None:
    wynik = _iwa(przepisy, _miesiace(108))
    assert _ustalenie(wynik, "obowiazek") is False
    assert wynik.kwota("liczba").wartosc == Decimal(9)


def test_i02_srednia_9_4167_zaokragla_do_9(przepisy: ZbiorPrzepisow) -> None:
    wynik = _iwa(przepisy, _miesiace(113))
    assert _ustalenie(wynik, "obowiazek") is False
    assert wynik.kwota("liczba").wartosc == Decimal(9)


def test_i03_srednia_9_5_zaokragla_do_10_i_daje_terminy(przepisy: ZbiorPrzepisow) -> None:
    wynik = _iwa(przepisy, _miesiace(114))
    assert wynik.kwota("liczba").wartosc == Decimal(10)
    assert _ustalenie(wynik, "obowiazek") is True
    assert _ustalenie(wynik, "do_potwierdzenia") is False
    assert wynik.termin("zus.termin_iwa").dzien == date(2027, 1, 31)
    assert wynik.termin("zawiadomienie_do").dzien == date(2027, 4, 20)


@pytest.mark.parametrize("suma", [119, 120, 121])
def test_i04_srednia_od_9_92_do_10_08_daje_obowiazek(przepisy: ZbiorPrzepisow, suma: int) -> None:
    wynik = _iwa(przepisy, _miesiace(suma))
    assert wynik.kwota("liczba").wartosc == Decimal(10)
    assert _ustalenie(wynik, "obowiazek") is True


def test_i05_dwa_miesiace_suma_19_daje_obowiazek_po_dwoch_tak(przepisy: ZbiorPrzepisow) -> None:
    wynik = _iwa(przepisy, (10, 9))
    assert wynik.kwota("liczba").wartosc == Decimal(10)
    assert _ustalenie(wynik, "obowiazek") is True
    assert _ustalenie(wynik, "do_potwierdzenia") is False


@pytest.mark.parametrize(("caly", "styczen"), [(False, True), (True, False), (False, False)])
def test_i06_odpowiedz_nie_znosi_obowiazek(przepisy: ZbiorPrzepisow, caly: bool, styczen: bool) -> None:
    wynik = _iwa(przepisy, _miesiace(120), caly=caly, styczen=styczen)
    assert _ustalenie(wynik, "obowiazek") is False
    assert _ustalenie(wynik, "do_potwierdzenia") is False


def test_i07_rok_2025_termin_31_stycznia_2026(przepisy: ZbiorPrzepisow) -> None:
    wynik = _iwa(przepisy, _miesiace(120), rok=2025)
    assert _ustalenie(wynik, "obowiazek") is True
    assert wynik.termin("zus.termin_iwa").dzien == date(2026, 1, 31)


def test_i08_brak_odpowiedzi_zostaje_do_potwierdzenia(przepisy: ZbiorPrzepisow) -> None:
    wynik = _iwa(przepisy, _miesiace(120), caly=None)
    assert _ustalenie(wynik, "obowiazek") is True
    assert _ustalenie(wynik, "do_potwierdzenia") is True
    assert wynik.termin("zus.termin_iwa").dzien == date(2027, 1, 31)


def test_i09_brak_miesiecy_to_odmowa(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _iwa(przepisy, ())
    assert blad.value.kod == "zus.iwa_bez_zgloszen"
    assert blad.value.pole == "rok"


# Potwierdzenie, cofnięcie i zobowiązania ZUS-IWA.


def test_potwierdzenie_roku_trwajacego_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_krus_iwa.potwierdz_iwa(k, PotwierdzIwa(rok=2026, caly_rok=True, w_styczniu=True))
    assert blad.value.kod == "zus.iwa_rok_trwa"
    assert blad.value.pole == "rok"


def test_potwierdzenie_srednia_ponizej_10_to_odmowa(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_krus_iwa, "_podlegajacy", lambda _k, _rok: _miesiace(108))
    with pytest.raises(Odmowa) as blad:
        usluga_krus_iwa.potwierdz_iwa(
            _o_dzien(k, date(2027, 1, 1)), PotwierdzIwa(rok=2026, caly_rok=True, w_styczniu=True)
        )
    assert blad.value.kod == "zus.iwa_bez_pytania"


def test_potwierdzenie_zapisuje_i_cofa_obie_odpowiedzi(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_krus_iwa, "_podlegajacy", lambda _k, _rok: _miesiace(120))
    po_roku = _o_dzien(k, date(2027, 1, 1))
    wpis = usluga_krus_iwa.potwierdz_iwa(po_roku, PotwierdzIwa(rok=2026, caly_rok=True, w_styczniu=True))
    assert wpis > 0
    wynik = usluga_krus_iwa.iwa_sprawdz(po_roku, SprawdzIwa(rok=2026))
    assert wynik == WynikIwa(
        obowiazek=True, do_potwierdzenia=False, liczba=10, termin=date(2027, 1, 31)
    )

    usluga_krus_iwa.cofnij_potwierdzenie_iwa(
        po_roku, CofnijPotwierdzenieIwa(rok=2026, powod="Pomyłka w odpowiedzi.")
    )
    wynik = usluga_krus_iwa.iwa_sprawdz(po_roku, SprawdzIwa(rok=2026))
    assert wynik.do_potwierdzenia is True
    with pytest.raises(Odmowa) as blad:
        usluga_krus_iwa.cofnij_potwierdzenie_iwa(
            po_roku, CofnijPotwierdzenieIwa(rok=2026, powod="Drugi raz.")
        )
    assert blad.value.kod == "rdzen.wpisu_nie_ma"


def test_odpowiedz_nie_po_potwierdzeniu_znosi_pozycje(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_krus_iwa, "_podlegajacy", lambda _k, _rok: _miesiace(120))
    po_roku = _o_dzien(k, date(2027, 1, 1))
    usluga_krus_iwa.potwierdz_iwa(po_roku, PotwierdzIwa(rok=2026, caly_rok=False, w_styczniu=True))
    assert usluga_krus_iwa.iwa_sprawdz(po_roku, SprawdzIwa(rok=2026)).obowiazek is False
    assert usluga_krus_iwa.zobowiazania_iwa(po_roku, Okres.rok(2027)) == ()


def test_zobowiazanie_iwa_pokazuje_pytanie_po_1_stycznia(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usluga_krus_iwa, "_podlegajacy", lambda _k, _rok: _miesiace(120))
    # Przed końcem roku pozycji nie ma, bo obowiązek liczy się po roku.
    assert usluga_krus_iwa.zobowiazania_iwa(k, Okres.rok(2027)) == ()
    po_roku = _o_dzien(k, date(2027, 1, 1))
    pozycje = usluga_krus_iwa.zobowiazania_iwa(po_roku, Okres.rok(2027))
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.klucz == "zus.iwa"
    assert pozycja.nazwa == "ZUS-IWA: potwierdź, czy firma była zgłoszona cały rok i w styczniu"
    assert pozycja.kwota is None
    assert pozycja.termin.dzien == date(2027, 1, 31)
    assert (pozycja.encja, pozycja.encja_id) == ("rok", "2026")


def test_zobowiazanie_iwa_jest_w_sklejeniu_zus(k: Kontekst) -> None:
    assert usluga_krus_iwa.zobowiazania_iwa in usluga.CZESCI


def test_operacje_maja_wlasciwy_skutek_i_wykonuja_usluge(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    skutki = {operacja.klucz: operacja.skutek for operacja in operacje_krus_iwa.OPERACJE}
    assert skutki == {
        "zus.krus_sprawdz": Skutek.ODCZYT,
        "zus.iwa_sprawdz": Skutek.ODCZYT,
        "zus.iwa_potwierdz": Skutek.ZAPIS,
        "zus.iwa_potwierdzenie_cofnij": Skutek.ZAPIS,
    }
    monkeypatch.setattr(usluga_krus_iwa, "_podlegajacy", lambda _k, _rok: _miesiace(114))
    operacja = next(op for op in operacje_krus_iwa.OPERACJE if op.klucz == "zus.krus_sprawdz")
    assert operacja.wykonaj(k, BAZOWY).trwa is True
    operacja_iwa = next(op for op in operacje_krus_iwa.OPERACJE if op.klucz == "zus.iwa_sprawdz")
    assert operacja_iwa.wykonaj(k, SprawdzIwa(rok=2026)).termin == date(2027, 1, 31)
