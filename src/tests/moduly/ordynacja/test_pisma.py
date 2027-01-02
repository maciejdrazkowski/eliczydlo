"""Pisma organu: doręczenia, terminy odpowiedzi i zgoda w e-US. Oczekiwane wartości są z przykładów 4-01 do 4-34 w N11-2-4, nie z kodu."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga_pisma as usluga
from eliczydlo.moduly.ordynacja.dane_pisma import (
    DaneDoreczeniaElektronicznego,
    DaneDoreczeniaPapierowego,
    DaneTerminuOdpowiedzi,
    DaneZlozeniaEus,
    DowodOdpowiedzi,
    JednostkaTerminu,
    Nadawca,
    OdbierzPismo,
    SposobElektroniczny,
    SposobOdpowiedzi,
    SposobPapierowy,
    SposobPisma,
    StanPisma,
    StanZgody,
    WycofajPismo,
    WycofajZgode,
    ZapiszOdpowiedz,
    ZapiszPismo,
    ZapiszZgode,
)
from eliczydlo.moduly.ordynacja.operacje_pisma import OPERACJE_PISMA
from eliczydlo.moduly.ordynacja.podstawy_pisma import KAS_35D_1, KAS_35E_4_PKT_2, KAS_35E_10_PKT_1, OP_148_1
from eliczydlo.moduly.ordynacja.reguly_pisma import (
    DOREZENIE_ELEKTRONICZNE,
    DOREZENIE_PAPIEROWE,
    TERMIN_ODPOWIEDZI,
    ZLOZENIE_E_US,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, firma_testowa
from tests.atrapy.porty import atrapy_portow

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


def _d(dzien: str) -> date:
    """Data z przykładów w postaci `dd.mm.rrrr`."""
    dd, mm, rrrr = dzien.split(".")
    return date(int(rrrr), int(mm), int(dd))


def _doreczono(o: Obliczenie) -> date:
    return _data_ustalenia(o, "doreczono")


def _data_ustalenia(o: Obliczenie, klucz: str) -> date:
    wartosc = o.ustalenie(klucz).wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _flaga(o: Obliczenie, klucz: str) -> bool:
    wartosc = o.ustalenie(klucz).wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _e_dor(
    sposob: SposobElektroniczny,
    wplynelo: date,
    odebrano: date | None,
    *,
    zgoda: StanZgody = StanZgody.WCZESNIEJ,
    konto: bool = False,
    auto: bool = False,
    nadawca: Nadawca = Nadawca.KAS,
) -> Obliczenie:
    dane = DaneDoreczeniaElektronicznego(
        sposob=sposob,
        nadawca=nadawca,
        wplynelo=wplynelo,
        odebrano=odebrano,
        zgoda=zgoda,
        obowiazek_konta=konto,
        automatyczne=auto,
    )
    return policz(DOREZENIE_ELEKTRONICZNE, dane, cechy=JDG, na_dzien=wplynelo, przepisy=PRZEPISY)


def _papier(sposob: SposobPapierowy, zdarzenie: date, odebrano: date | None) -> Obliczenie:
    dane = DaneDoreczeniaPapierowego(sposob=sposob, zdarzenie=zdarzenie, odebrano=odebrano)
    return policz(DOREZENIE_PAPIEROWE, dane, cechy=JDG, na_dzien=zdarzenie, przepisy=PRZEPISY)


def _koniec_odpowiedzi(doreczono: date, jednostka: JednostkaTerminu, liczba: int) -> date:
    dane = DaneTerminuOdpowiedzi(doreczono=doreczono, jednostka=jednostka, liczba=liczba)
    o = policz(TERMIN_ODPOWIEDZI, dane, cechy=JDG, na_dzien=doreczono, przepisy=PRZEPISY)
    wartosc = o.ustalenie("odpowiedz_do").wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _w_terminie_e_us(zarejestrowano: date, termin: date) -> bool:
    dane = DaneZlozeniaEus(zarejestrowano=zarejestrowano, termin=termin, zgoda=StanZgody.WCZESNIEJ, obowiazek_konta=False)
    o = policz(ZLOZENIE_E_US, dane, cechy=JDG, na_dzien=zarejestrowano, przepisy=PRZEPISY)
    return _flaga(o, "w_terminie")


def _kod(fn: Callable[[], object]) -> str:
    """Kod odmowy, którą zgłasza funkcja. Brak odmowy to błąd testu."""
    try:
        fn()
    except Odmowa as odmowa:
        return odmowa.kod
    raise AssertionError("Odmowa nie została zgłoszona.")


# --- Reguły doręczeń (przykłady 4-01 do 4-20) ---


@pytest.mark.parametrize(
    ("odebrano", "oczekiwane"),
    [
        pytest.param("27.12.2026", "27.12.2026", id="4-01"),
        pytest.param("28.12.2026", "28.12.2026", id="4-02"),
        pytest.param("29.12.2026", "28.12.2026", id="4-04"),
    ],
)
def test_e_us_odbior_przed_lub_po_koncu(odebrano: str, oczekiwane: str) -> None:
    o = _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), _d(odebrano))
    assert _doreczono(o) == _d(oczekiwane)


def test_e_us_bez_odbioru_daje_koniec_okresu_i_zalozone() -> None:
    # 4-03: dzień 1 to 15.12, dzień 14 to 28.12.
    o = _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None)
    assert _doreczono(o) == _d("28.12.2026")
    assert _flaga(o, "zalozone") is True


def test_e_us_ostatni_dzien_fikcji_i_dzien_po_nim_z_faktu() -> None:
    # Liczbę dni czyta fakt ordynacja.e_us_dni: umieszczenie 14.12.2026, ostatni dzień fikcji 28.12.2026, dzień po nim 29.12.2026.
    ostatni = _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), _d("28.12.2026"))
    assert _data_ustalenia(ostatni, "fikcja") == _d("28.12.2026")
    assert _doreczono(ostatni) == _d("28.12.2026")
    po_fikcji = _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), _d("29.12.2026"))
    assert _data_ustalenia(po_fikcji, "fikcja") == _d("28.12.2026")
    assert _doreczono(po_fikcji) == _d("28.12.2026")


@pytest.mark.parametrize(
    ("odebrano", "oczekiwane"),
    [
        pytest.param("28.12.2026", "28.12.2026", id="4-06a"),
        pytest.param("29.12.2026", "29.12.2026", id="4-06b"),
        pytest.param("30.12.2026", "29.12.2026", id="4-06c"),
    ],
)
def test_e_doreczenie_kas_dzien_po_terminie(odebrano: str, oczekiwane: str) -> None:
    # 4-05 i 4-06: 14 dni mija 28.12, dzień następny to 29.12.
    o = _e_dor(SposobElektroniczny.E_DORECZENIE, _d("14.12.2026"), _d(odebrano))
    assert _doreczono(o) == _d(oczekiwane)


def test_e_doreczenie_bez_odbioru_daje_29_12() -> None:
    o = _e_dor(SposobElektroniczny.E_DORECZENIE, _d("14.12.2026"), None)
    assert _doreczono(o) == _d("29.12.2026")


@pytest.mark.parametrize(
    ("sposob", "odebrano", "oczekiwane"),
    [
        pytest.param(SposobElektroniczny.E_US, "28.12.2026", False, id="e-us-ostatni-dzien"),
        pytest.param(SposobElektroniczny.E_US, "29.12.2026", True, id="e-us-dzien-po"),
        pytest.param(SposobElektroniczny.E_DORECZENIE, "28.12.2026", False, id="e-doreczenie-ostatni-dzien"),
        pytest.param(SposobElektroniczny.E_DORECZENIE, "29.12.2026", True, id="e-doreczenie-dzien-po"),
    ],
)
def test_zalozone_przy_odbiorze_po_ostatnim_dniu_okresu(
    sposob: SposobElektroniczny, odebrano: str, oczekiwane: bool
) -> None:
    # Odbiór w ostatnim dniu okresu mieści się w nim, dzień po nim już nie: DU/2016/1947 art. 35e ust. 10 pkt 2.
    # Ustawa o doręczeniach elektronicznych (DU/2020/2320) do e-US nie ma zastosowania. Wynik z przykładów 004, 007 i 008.
    o = _e_dor(sposob, _d("14.12.2026"), _d(odebrano))
    assert _flaga(o, "zalozone") is oczekiwane


def test_e_doreczenie_inny_organ_daje_29_12() -> None:
    # 4-09.
    o = _e_dor(SposobElektroniczny.E_DORECZENIE, _d("14.12.2026"), None, nadawca=Nadawca.INNY_ORGAN)
    assert _doreczono(o) == _d("29.12.2026")


@pytest.mark.parametrize(
    ("wplynelo", "oczekiwane", "obowiazek"),
    [
        pytest.param("31.12.2024", "15.01.2025", False, id="4-07a"),
        pytest.param("1.01.2025", "16.01.2025", True, id="4-07b"),
    ],
)
def test_zus_granica_2025(wplynelo: str, oczekiwane: str, obowiazek: bool) -> None:
    # 4-07: data doręczenia liczona tak samo. Obowiązek ZUS z okresu ordynacja.e_doreczenia_zus (art. 155 ust. 3).
    o = _e_dor(SposobElektroniczny.E_DORECZENIE, _d(wplynelo), None, nadawca=Nadawca.ZUS)
    assert _doreczono(o) == _d(oczekiwane)
    assert o.ustalenie("obowiazek_elektroniczny").wartosc is obowiazek


@pytest.mark.parametrize(
    ("wplynelo", "oczekiwane", "obowiazek"),
    [
        pytest.param("31.12.2024", "15.01.2025", False, id="4-08a"),
        pytest.param("1.01.2025", "16.01.2025", True, id="4-08b"),
    ],
)
def test_kas_granica_2025(wplynelo: str, oczekiwane: str, obowiazek: bool) -> None:
    # 4-08: jak 4-07, dla KAS (art. 155 ust. 1, okres ordynacja.e_doreczenia_kas).
    o = _e_dor(SposobElektroniczny.E_DORECZENIE, _d(wplynelo), None, nadawca=Nadawca.KAS)
    assert _doreczono(o) == _d(oczekiwane)
    assert o.ustalenie("obowiazek_elektroniczny").wartosc is obowiazek


def test_e_us_brak_zgody_cytuje_art_35d_ust_1() -> None:
    with pytest.raises(Odmowa) as blad:
        _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.BRAK)
    assert blad.value.pole == "sposob"
    assert blad.value.przepisy == (KAS_35D_1,)


def test_e_us_przed_zgoda_cytuje_pkt_2_i_pole_wplynelo() -> None:
    with pytest.raises(Odmowa) as blad:
        _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.OD_TEGO_DNIA)
    assert blad.value.pole == "wplynelo"
    assert blad.value.przepisy == (KAS_35E_4_PKT_2,)


def test_e_us_odbior_przed_wplywem_cytuje_14_dni() -> None:
    with pytest.raises(Odmowa) as blad:
        _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), _d("13.12.2026"))
    assert blad.value.pole == "odebrano"
    assert blad.value.przepisy == (KAS_35E_10_PKT_1,)


def test_papier_do_rak_cytuje_art_148_par_1() -> None:
    # Przykład 001: wręczenie w dniu zdarzenia cytuje art. 148 § 1, a nie art. 153 § 2 (ten dotyczy odmowy).
    o = _papier(SposobPapierowy.DO_RAK, _d("14.12.2026"), None)
    assert o.ustalenie("doreczono").przepisy == (OP_148_1,)


def test_e_us_zgoda_brak_bez_konta_to_odmowa() -> None:
    # 4-10 i 4-12: bez zgody i bez obowiązku konta.
    kod = _kod(lambda: _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.BRAK))
    assert kod == "ordynacja.e_us_brak_zgody"


def test_e_us_zgoda_od_tego_dnia_bez_automatu_to_odmowa() -> None:
    # 4-10: OD_TEGO_DNIA, pismo nie automatyczne.
    kod = _kod(lambda: _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.OD_TEGO_DNIA))
    assert kod == "ordynacja.e_us_przed_zgoda"


def test_e_us_zgoda_wczesniej_daje_28_12() -> None:
    # 4-10: WCZESNIEJ.
    o = _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.WCZESNIEJ)
    assert _doreczono(o) == _d("28.12.2026")


def test_e_us_automatyczne_po_zgodzie_dnia_daje_28_12() -> None:
    # 4-11.
    o = _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.OD_TEGO_DNIA, auto=True)
    assert _doreczono(o) == _d("28.12.2026")


def test_e_us_automatyczne_bez_zgody_to_odmowa() -> None:
    # 4-12.
    kod = _kod(lambda: _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.BRAK, auto=True))
    assert kod == "ordynacja.e_us_brak_zgody"


def test_e_us_obowiazek_konta_pomija_zgode() -> None:
    # 4-13.
    o = _e_dor(SposobElektroniczny.E_US, _d("14.12.2026"), None, zgoda=StanZgody.BRAK, konto=True)
    assert _doreczono(o) == _d("28.12.2026")


@pytest.mark.parametrize(
    ("odebrano", "oczekiwane"),
    [
        pytest.param(None, "28.12.2026", id="4-14a"),
        pytest.param("27.12.2026", "27.12.2026", id="4-14b"),
        pytest.param("28.12.2026", "28.12.2026", id="4-14c"),
        pytest.param("29.12.2026", "28.12.2026", id="4-14d"),
    ],
)
def test_awizo_uplyw_14_dni(odebrano: str | None, oczekiwane: str) -> None:
    o = _papier(SposobPapierowy.AWIZO, _d("14.12.2026"), None if odebrano is None else _d(odebrano))
    assert _doreczono(o) == _d(oczekiwane)


@pytest.mark.parametrize(("odebrano", "oczekiwane"), [("28.12.2026", False), ("29.12.2026", True)])
def test_awizo_zalozone_przy_odbiorze_po_ostatnim_dniu_okresu(odebrano: str, oczekiwane: bool) -> None:
    # Art. 150 § 4 OP: niepodjęcie w 14 dniach od pierwszego zawiadomienia, doręczenie z upływem ostatniego dnia.
    o = _papier(SposobPapierowy.AWIZO, _d("14.12.2026"), _d(odebrano))
    assert _flaga(o, "zalozone") is oczekiwane


@pytest.mark.parametrize("sposob", [SposobPapierowy.DO_RAK, SposobPapierowy.ODMOWA_PRZYJECIA])
def test_do_rak_i_odmowa_daja_dzien_zdarzenia(sposob: SposobPapierowy) -> None:
    # 4-15.
    o = _papier(sposob, _d("14.12.2026"), None)
    assert _doreczono(o) == _d("14.12.2026")


def test_odebrano_przed_wplywem_to_odmowa() -> None:
    # 4-20: odbiór dzień przed wpływem.
    kod_e = _kod(lambda: _e_dor(SposobElektroniczny.E_DORECZENIE, _d("14.12.2026"), _d("13.12.2026")))
    kod_p = _kod(lambda: _papier(SposobPapierowy.AWIZO, _d("14.12.2026"), _d("13.12.2026")))
    assert kod_e == kod_p == "ordynacja.odebrano_przed_wplywem"


# --- Terminy odpowiedzi i zgoda w e-US (przykłady 4-16 do 4-19, 4-24) ---


@pytest.mark.parametrize(
    ("doreczono", "jednostka", "liczba", "oczekiwane"),
    [
        pytest.param("28.12.2026", JednostkaTerminu.DNI, 7, "4.01.2027", id="4-16"),
        pytest.param("28.12.2026", JednostkaTerminu.DNI, 5, "4.01.2027", id="4-17"),
        pytest.param("31.01.2027", JednostkaTerminu.MIESIACE, 1, "1.03.2027", id="4-18"),
    ],
)
def test_termin_odpowiedzi(doreczono: str, jednostka: JednostkaTerminu, liczba: int, oczekiwane: str) -> None:
    assert _koniec_odpowiedzi(_d(doreczono), jednostka, liczba) == _d(oczekiwane)


@pytest.mark.parametrize(
    ("zarejestrowano", "oczekiwane"),
    [
        pytest.param("3.01.2027", True, id="4-19a"),
        pytest.param("4.01.2027", True, id="4-19b"),
        pytest.param("5.01.2027", False, id="4-19c"),
    ],
)
def test_zlozenie_e_us_w_terminie(zarejestrowano: str, oczekiwane: bool) -> None:
    assert _w_terminie_e_us(_d(zarejestrowano), _d("4.01.2027")) is oczekiwane


def test_zlozenie_e_us_zgoda_brak_bez_konta_to_odmowa() -> None:
    # 4-24: bez konta i bez zgody.
    dane = DaneZlozeniaEus(zarejestrowano=_d("4.01.2027"), termin=_d("4.01.2027"), zgoda=StanZgody.BRAK, obowiazek_konta=False)
    kod = _kod(lambda: policz(ZLOZENIE_E_US, dane, cechy=JDG, na_dzien=_d("4.01.2027"), przepisy=PRZEPISY))
    assert kod == "ordynacja.e_us_brak_zgody"


def test_zlozenie_e_us_zgoda_brak_z_kontem_w_terminie() -> None:
    # 4-24: ten sam wpis z obowiązkiem konta.
    dane = DaneZlozeniaEus(zarejestrowano=_d("4.01.2027"), termin=_d("4.01.2027"), zgoda=StanZgody.BRAK, obowiazek_konta=True)
    o = policz(ZLOZENIE_E_US, dane, cechy=JDG, na_dzien=_d("4.01.2027"), przepisy=PRZEPISY)
    assert _flaga(o, "w_terminie") is True


# --- Usługa: zapis, odbiór, odpowiedź, podgląd (przykłady 4-21 do 4-34) ---


def _kontekst(sciezka: Path, dzis: datetime, *, zgoda: bool = False) -> Kontekst:
    """Kontekst z bazą w katalogu testu i zegarem ustawionym na `dzis`. Z `zgoda=True` zgoda na konto trwa od 1.01.2026."""
    conn = baza_testowa(sciezka)
    k = Kontekst(
        conn=conn,
        zegar=Zegar(dzis),
        przepisy=PRZEPISY,
        firma=firma_testowa(),
        wykonawca=Wykonawca(osoba="Osoba testowa", wejscie=Wejscie.CLI),
        porty=atrapy_portow(),
        config=Path("firma-testowa.toml"),
        katalog_plikow=Path("pliki-firmy-testowej"),
        zrodla_zobowiazan=(),
        zrodla_terminow=(),
        zrodla_spraw=(),
        id_polecenia=ID_POLECENIA_TESTOWY,
        potwierdzony_podglad=None,
    )
    if zgoda:
        usluga.zapisz_zgode(k, ZapiszZgode(od=date(2026, 1, 1)))
    return k


def _zapis(
    k: Kontekst,
    *,
    sposob: SposobPisma = SposobPisma.AWIZO,
    zdarzenie: date = date(2026, 12, 14),
    odebrano: date | None = None,
    termin: tuple[JednostkaTerminu, int] | None = None,
    organ: str = "Urząd Skarbowy",
    znak: str = "ZN-1",
) -> StanPisma:
    jednostka, liczba = (None, None) if termin is None else termin
    return usluga.zapisz_pismo(
        k,
        ZapiszPismo(
            nadawca=Nadawca.KAS,
            organ=organ,
            znak=znak,
            sposob=sposob,
            data_zdarzenia=zdarzenie,
            data_odebrania=odebrano,
            automatyczne=False,
            obowiazek_konta=False,
            termin_jednostka=jednostka,
            termin_liczba=liczba,
        ),
    )


def test_limit_terminu_366_dni_i_24_miesiace(tmp_path: Path) -> None:
    # 4-21: granice 1 i 366 przechodzą, 0 i 367 dają odmowę.
    k = _kontekst(tmp_path / "limit.sqlite", datetime(2026, 12, 31, 22, 30, tzinfo=UTC))

    def podglad(liczba: int) -> None:
        usluga.podglad_zapisz_pismo(
            k,
            ZapiszPismo(
                nadawca=Nadawca.KAS, organ="Urząd", znak="Z", sposob=SposobPisma.AWIZO, data_zdarzenia=date(2026, 12, 14),
                data_odebrania=None, automatyczne=False, obowiazek_konta=False,
                termin_jednostka=JednostkaTerminu.DNI, termin_liczba=liczba,
            ),
        )

    podglad(1)
    podglad(366)
    for liczba in (0, 367):
        with pytest.raises(Odmowa) as wyjatek:
            podglad(liczba)
        assert wyjatek.value.kod == "ordynacja.termin_poza_zakresem"


def test_druga_odpowiedz_to_odmowa(tmp_path: Path) -> None:
    # 4-22.
    k = _kontekst(tmp_path / "druga.sqlite", datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
    stan = _zapis(k, odebrano=date(2026, 12, 27))
    odpowiedz = ZapiszOdpowiedz(
        pismo_id=stan.id, sposob=SposobOdpowiedzi.POCZTA_POLSKA, znak="O-1",
        data_zdarzenia=date(2026, 12, 28), dotarlo=None, dowod_otrzymania=None,
    )
    usluga.zapisz_odpowiedz(k, odpowiedz)
    with pytest.raises(Odmowa) as wyjatek:
        usluga.zapisz_odpowiedz(k, odpowiedz)
    assert wyjatek.value.kod == "ordynacja.pismo_ma_odpowiedz"


def test_odbior_z_data_jutrzejsza_to_odmowa(tmp_path: Path) -> None:
    # 4-23: dziś 31.12.2026, odbiór 1.01.2027.
    k = _kontekst(tmp_path / "jutro.sqlite", datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
    stan = _zapis(k)
    with pytest.raises(Odmowa) as wyjatek:
        usluga.odbierz_pismo(k, OdbierzPismo(pismo_id=stan.id, dzien=date(2027, 1, 1)))
    assert wyjatek.value.kod == "ordynacja.data_z_przyszlosci"
    assert wyjatek.value.komunikat == "Ta data jeszcze nie nadeszła."
    assert wyjatek.value.co_dalej == "Popraw datę."


def test_brak_powodu_przy_wycofaniu_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "powod.sqlite", datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
    stan = _zapis(k)
    with pytest.raises(Odmowa) as wyjatek:
        usluga.wycofaj_pismo(k, WycofajPismo(id=stan.id, powod="   "))
    assert wyjatek.value.kod == "ordynacja.brak_powodu"


def test_dowod_bez_odpowiedzi_to_odmowa(tmp_path: Path) -> None:
    # 4-34.
    k = _kontekst(tmp_path / "dowod.sqlite", datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
    stan = _zapis(k)
    with pytest.raises(Odmowa) as wyjatek:
        usluga.dowod_odpowiedzi(k, DowodOdpowiedzi(pismo_id=stan.id, dowod_otrzymania=None, dotarlo=None))
    assert wyjatek.value.kod == "ordynacja.pismo_bez_odpowiedzi"


def test_dowod_przy_poczcie_to_odmowa(tmp_path: Path) -> None:
    # 4-30.
    k = _kontekst(tmp_path / "poczta.sqlite", datetime(2027, 1, 5, 22, 30, tzinfo=UTC))
    stan = _zapis(k, termin=(JednostkaTerminu.DNI, 7))
    with pytest.raises(Odmowa) as wyjatek:
        usluga.zapisz_odpowiedz(
            k,
            ZapiszOdpowiedz(
                pismo_id=stan.id, sposob=SposobOdpowiedzi.POCZTA_POLSKA, znak="O-1",
                data_zdarzenia=date(2027, 1, 4), dotarlo=None, dowod_otrzymania=date(2027, 1, 4),
            ),
        )
    assert wyjatek.value.kod == "ordynacja.dowod_nie_dotyczy"


@pytest.mark.parametrize(
    ("dzis", "doreczono", "zalozone"),
    [
        pytest.param(datetime(2026, 12, 15, 22, 30, tzinfo=UTC), None, False, id="4-25"),
        pytest.param(datetime(2026, 12, 28, 22, 30, tzinfo=UTC), date(2026, 12, 28), True, id="4-26a"),
        pytest.param(datetime(2026, 12, 29, 22, 30, tzinfo=UTC), date(2026, 12, 28), True, id="4-26b"),
    ],
)
def test_stan_pisma_e_us_bez_odbioru(tmp_path: Path, dzis: datetime, doreczono: date | None, zalozone: bool) -> None:
    # 4-25 i 4-26: przed fikcją pismo czeka na odbiór, od fikcji liczy się jako doręczone bez odbioru.
    k = _kontekst(tmp_path / f"stan-{dzis.day}.sqlite", dzis, zgoda=True)
    stan = _zapis(k, sposob=SposobPisma.E_US, zdarzenie=date(2026, 12, 14))
    assert stan.doreczono == doreczono
    assert stan.zalozone is zalozone
    assert stan.odpowiedz_do is None
    assert stan.doreczenie_najpozniej == date(2026, 12, 28)


def test_podglad_awizo_bez_odbioru(tmp_path: Path) -> None:
    # 4-31: awizo 14.12.2026, 7 dni, dziś 30.12.2026.
    k = _kontekst(tmp_path / "podglad.sqlite", datetime(2026, 12, 30, 22, 30, tzinfo=UTC))
    podglad = usluga.podglad_zapisz_pismo(
        k,
        ZapiszPismo(
            nadawca=Nadawca.KAS, organ="Urząd", znak="Z", sposob=SposobPisma.AWIZO, data_zdarzenia=date(2026, 12, 14),
            data_odebrania=None, automatyczne=False, obowiazek_konta=False,
            termin_jednostka=JednostkaTerminu.DNI, termin_liczba=7,
        ),
    )
    assert podglad.doreczono == date(2026, 12, 28)
    assert podglad.zalozone is True
    assert podglad.odpowiedz_do == date(2027, 1, 4)


@pytest.mark.parametrize(
    ("odebrano", "uwaga_pokazana"),
    [
        pytest.param(None, True, id="bez-odbioru"),
        pytest.param(date(2026, 12, 29), False, id="odbior-po-ostatnim-dniu"),
    ],
)
def test_uwaga_o_dniu_odbioru_tylko_bez_dnia_odbioru(
    tmp_path: Path, odebrano: date | None, uwaga_pokazana: bool
) -> None:
    # Odbiór 29.12.2026 jest po ostatnim dniu e-US (28.12.2026): doręczenie przyjęte bez odbioru, dzień podany.
    k = _kontekst(tmp_path / f"uwaga-{uwaga_pokazana}.sqlite", datetime(2027, 1, 2, 22, 30, tzinfo=UTC), zgoda=True)
    stan = _zapis(k, sposob=SposobPisma.E_US, zdarzenie=date(2026, 12, 14), odebrano=odebrano)
    assert stan.zalozone is True
    assert ("Podaj dzień odbioru" in stan.uwaga) is uwaga_pokazana


@pytest.mark.parametrize(
    ("sposob", "wyslano", "dotarlo", "oczekiwane"),
    [
        pytest.param(SposobOdpowiedzi.POCZTA_POLSKA, date(2027, 1, 4), None, True, id="4-27a"),
        pytest.param(SposobOdpowiedzi.POCZTA_POLSKA, date(2027, 1, 5), None, False, id="4-27b"),
        pytest.param(SposobOdpowiedzi.KURIER, date(2027, 1, 4), date(2027, 1, 4), True, id="4-28a"),
        pytest.param(SposobOdpowiedzi.KURIER, date(2027, 1, 4), date(2027, 1, 5), False, id="4-28b"),
        pytest.param(SposobOdpowiedzi.KURIER, date(2027, 1, 4), None, None, id="4-28c"),
    ],
)
def test_odpowiedz_w_terminie(
    tmp_path: Path, sposob: SposobOdpowiedzi, wyslano: date, dotarlo: date | None, oczekiwane: bool | None
) -> None:
    # Termin 4.01.2027: pismo z fikcją 28.12.2026 i 7 dniami.
    k = _kontekst(tmp_path / f"termin-{sposob.name}-{wyslano.day}-{dotarlo}.sqlite", datetime(2027, 1, 5, 22, 30, tzinfo=UTC))
    stan = _zapis(k, termin=(JednostkaTerminu.DNI, 7))
    wynik = usluga.zapisz_odpowiedz(
        k,
        ZapiszOdpowiedz(pismo_id=stan.id, sposob=sposob, znak="O-1", data_zdarzenia=wyslano, dotarlo=dotarlo, dowod_otrzymania=None),
    )
    assert wynik.w_terminie is oczekiwane


def test_e_doreczenia_dowod_po_odpowiedzi(tmp_path: Path) -> None:
    # 4-29: wysłane 4.01, dowód brak, potem dowód z 4.01.
    k = _kontekst(tmp_path / "edor.sqlite", datetime(2027, 1, 5, 22, 30, tzinfo=UTC))
    stan = _zapis(k, termin=(JednostkaTerminu.DNI, 7))
    bez_dowodu = usluga.zapisz_odpowiedz(
        k,
        ZapiszOdpowiedz(
            pismo_id=stan.id, sposob=SposobOdpowiedzi.E_DORECZENIA, znak="O-1",
            data_zdarzenia=date(2027, 1, 4), dotarlo=None, dowod_otrzymania=None,
        ),
    )
    assert bez_dowodu.w_terminie is None
    z_dowodem = usluga.dowod_odpowiedzi(k, DowodOdpowiedzi(pismo_id=stan.id, dowod_otrzymania=date(2027, 1, 4), dotarlo=None))
    assert z_dowodem.w_terminie is True


def test_podpowiedzi_organow_dwadziescia_bez_powtorek(tmp_path: Path) -> None:
    # 4-32: 25 różnych organów, jeden dwa razy z inną wielkością liter.
    k = _kontekst(tmp_path / "organy.sqlite", datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
    for numer in range(1, 26):
        _zapis(k, organ=f"Organ {numer:02d}", znak=f"Z-{numer}")
    _zapis(k, organ="organ 03", znak="Z-dup")
    podpowiedzi = usluga.podpowiedzi_organow(k)
    assert len(podpowiedzi) == 20
    assert len({nazwa.casefold() for nazwa in podpowiedzi}) == 20


def test_zgoda_wycofana_10_01_liczy_sie_11_01_nie(tmp_path: Path) -> None:
    # 4-33: zgoda wycofana 10.01.2027; pismo umieszczone 10.01 liczy się, 11.01 to odmowa.
    k = _kontekst(tmp_path / "zgoda.sqlite", datetime(2027, 1, 12, 22, 30, tzinfo=UTC))
    usluga.zapisz_zgode(k, ZapiszZgode(od=date(2026, 1, 1)))
    usluga.wycofaj_zgode(k, WycofajZgode(dzien=date(2027, 1, 10)))
    _zapis(k, sposob=SposobPisma.E_US, zdarzenie=date(2027, 1, 10))
    kod = _kod(lambda: _zapis(k, sposob=SposobPisma.E_US, zdarzenie=date(2027, 1, 11)))
    assert kod == "ordynacja.e_us_brak_zgody"


def test_operacje_pism_maja_kontrakt_nazw() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE_PISMA}
    assert klucze == {
        "ordynacja.pisma",
        "ordynacja.pismo_zapisz",
        "ordynacja.pismo_odpowiedz",
        "ordynacja.odpowiedz_dowod",
        "ordynacja.pismo_odbierz",
        "ordynacja.pismo_zalatw",
        "ordynacja.pismo_wycofaj",
        "ordynacja.zgoda_e_us_zapisz",
        "ordynacja.zgoda_e_us_wycofaj",
    }
