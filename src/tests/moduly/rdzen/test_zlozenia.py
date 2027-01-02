"""Zdarzenia, złożenia, deklaracje i lista zobowiązań rdzenia.

Wartości są z opisu kroku N10-1-9. Krok nie ma osobnego punktu „Przyjęcie”, więc każda zasada z opisu ma swój test.
Odmowy bazy sprawdzają się na schemacie z migracjami programu.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje_zlozenia, usluga_zlozenia, usluga_zobowiazania
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    FormaUmowy,
    KanalZlozenia,
    NoweZdarzenie,
    NoweZlozenie,
    OdnotujZlozenie,
    PokazZdarzenia,
    PokazZlozenia,
    RodzajZdarzenia,
    StatusZlozenia,
    WydanieDeklaracji,
    ZmienStatusZlozenia,
    ZrodloZlozenia,
)
from eliczydlo.moduly.rdzen.usluga_zlozenia import ZAPIS_RAZEM_Z_INNYM
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zegar import WARSZAWA
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, kontekst_testowy

ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
# Zegar testowy to 31.12.2026 23:30 w Warszawie, więc dziś jest 31.12.2026.
CHWILA = "2026-12-31T22:30:00.000Z"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zlozenia.sqlite")
    katalog = tmp_path / "pliki"
    katalog.mkdir()
    yield replace(kontekst_testowy(conn), katalog_plikow=katalog)
    conn.close()


def _umowa(data: date = date(2026, 3, 1)) -> NoweZdarzenie:
    return NoweZdarzenie(
        rodzaj=RodzajZdarzenia.UMOWA_SPOLKI,
        data=data,
        forma=FormaUmowy.NOTARIALNA,
        kapital=Decimal("5000.00"),
        udzial=Decimal("5000.00"),
    )


def _zlozenie(
    status: StatusZlozenia = StatusZlozenia.WYSLANE,
    rodzaj: str = "CIT-8",
    okres: str | None = "2026",
    deklaracja_id: int | None = None,
) -> NoweZlozenie:
    return NoweZlozenie(
        kanal=KanalZlozenia.URZAD,
        rodzaj=rodzaj,
        okres=okres,
        zlozono=datetime(2026, 12, 20, 0, 0, tzinfo=WARSZAWA),
        status=status,
        zrodlo=ZrodloZlozenia.PROGRAM,
        deklaracja_id=deklaracja_id,
    )


def _odnotuj(rodzaj: str = "CIT-8", dzien: date = date(2026, 12, 20)) -> OdnotujZlozenie:
    return OdnotujZlozenie(
        kanal=KanalZlozenia.URZAD,
        rodzaj=rodzaj,
        okres="2026",
        dzien=dzien,
        status=StatusZlozenia.PRZYJETE,
        identyfikator=None,
        wspolnik_id=None,
        uwagi=None,
    )


def _obliczenie_przeniesione(k: Kontekst) -> int:
    """Obliczenie bez śladu, jak po przeniesieniu: deklaracja wskazuje je numerem."""
    kursor = k.conn.execute(
        'INSERT INTO obliczenie_zapisane (rodzaj, od, "do", osoba_id, wspolnik_id, pochodzenie, slad_json, utworzono) '
        "VALUES ('CIT-8', '2026-01-01', '2026-12-31', NULL, NULL, 'przeniesione', NULL, ?)",
        (CHWILA,),
    )
    k.conn.commit()
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _wydanie(obliczenie_id: int, koryguje_id: int | None = None, powod: str | None = None) -> WydanieDeklaracji:
    return WydanieDeklaracji(
        rodzaj="CIT-8",
        okres=ROK_2026,
        osoba_id=None,
        schemat="CIT-8 testowy",
        nazwa_pliku="cit8.xml",
        tresc=b"<deklaracja/>",
        obliczenie=None,
        koryguje_id=koryguje_id,
        powod_korekty=powod,
        obliczenie_id=obliczenie_id,
    )


# Zdarzenia: pola, zależności, wycofanie i lista


def test_umowa_s24_bez_oplat_odmawia_z_polem(k: Kontekst) -> None:
    zdarzenie = replace(_umowa(), forma=FormaUmowy.S24)
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zapisz_zdarzenie(k, zdarzenie)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.zdarzenie_brak_danych", "oplaty")
    assert usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI) == ()


def test_umowa_notarialna_bez_oplat_sie_zapisuje(k: Kontekst) -> None:
    zdarzenie_id = usluga_zlozenia.zapisz_zdarzenie(k, _umowa())
    wpis = usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI)
    assert [z.id for z in wpis] == [zdarzenie_id]
    assert wpis[0].kapital == Decimal("5000.00")


def test_uchwala_bez_bilansu_odmawia(k: Kontekst) -> None:
    zdarzenie = NoweZdarzenie(rodzaj=RodzajZdarzenia.UCHWALA_ZATWIERDZENIA, data=date(2026, 6, 30))
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zapisz_zdarzenie(k, zdarzenie)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.zdarzenie_brak_danych", "bilans")


def test_pole_obce_rodzajowi_odmawia(k: Kontekst) -> None:
    zdarzenie = NoweZdarzenie(rodzaj=RodzajZdarzenia.WYKRESLENIE, data=date(2026, 6, 30), bilans=date(2025, 12, 31))
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zapisz_zdarzenie(k, zdarzenie)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.zdarzenie_zbedne_dane", "bilans")


def test_zapis_zdarzenia_idzie_do_dziennika(k: Kontekst) -> None:
    usluga_zlozenia.zapisz_zdarzenie(k, _umowa())
    wpisy = wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY)
    assert [(w.operacja, w.tabela) for w in wpisy] == [("rdzen.zapisz_zdarzenie", "zdarzenie_podmiotu")]


def test_cofniecie_umowy_blokuje_wpis_krs(k: Kontekst) -> None:
    umowa_id = usluga_zlozenia.zapisz_zdarzenie(k, _umowa())
    wpis_id = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.WPIS_KRS, data=date(2026, 3, 10))
    )
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.cofnij_zdarzenie(k, umowa_id, "Błędna data")
    assert blad.value.kod == "rdzen.zdarzenie_ma_nastepne"
    assert blad.value.komunikat == "Od tego zdarzenia zależy: Wpis do KRS z 10.03.2026."
    assert blad.value.co_dalej == "Najpierw cofnij: Wpis do KRS."

    usluga_zlozenia.cofnij_zdarzenie(k, wpis_id, "Błędna data")
    usluga_zlozenia.cofnij_zdarzenie(k, umowa_id, "Błędna data")
    assert usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI) == ()


def test_wpis_krs_blokuje_pozniejsze_zdarzenie_w_liscie(k: Kontekst) -> None:
    wpis_id = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.WPIS_KRS, data=date(2026, 3, 10))
    )
    wykreslenie_id = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.WYKRESLENIE, data=date(2026, 6, 30))
    )
    wiersze = {w.id: w for w in usluga_zlozenia.lista_zdarzen(k, PokazZdarzenia()).wiersze}
    assert wiersze[wpis_id].wolno_wycofac is False
    assert wiersze[wpis_id].powod_blokady == "Od tego zdarzenia zależy: Koniec działalności z 30.06.2026."
    # Koniec działalności powstaje razem z wykreśleniem, więc cofa go tylko operacja wykreślenia.
    assert wiersze[wykreslenie_id].powod_blokady == ZAPIS_RAZEM_Z_INNYM
    assert wiersze[wykreslenie_id].wolno_wycofac is False


def test_otwarcie_likwidacji_zalezy_od_ogloszenia(k: Kontekst) -> None:
    otwarcie_id = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.OTWARCIE_LIKWIDACJI, data=date(2026, 2, 1))
    )
    usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.OGLOSZENIE_LIKWIDACJI, data=date(2026, 2, 10))
    )
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.cofnij_zdarzenie(k, otwarcie_id, "Błędna data")
    assert blad.value.komunikat == "Od tego zdarzenia zależy: Ogłoszenie likwidacji z 10.02.2026."


def test_zmiana_krs_bez_kapitalu_da_sie_wycofac_a_z_kapitalem_nie(k: Kontekst) -> None:
    bez_kapitalu = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.ZMIANA_KRS, data=date(2026, 4, 1))
    )
    z_kapitalem = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.ZMIANA_KRS, data=date(2026, 5, 1), kapital=Decimal("6000.00"))
    )
    wiersze = {w.id: w for w in usluga_zlozenia.lista_zdarzen(k, PokazZdarzenia()).wiersze}
    assert wiersze[bez_kapitalu].wolno_wycofac is True
    assert wiersze[z_kapitalem].wolno_wycofac is False
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zdarzenie_do_wycofania(k, z_kapitalem)
    assert (blad.value.kod, blad.value.co_dalej) == ("rdzen.zdarzenie_z_zapisu", "Cofnij zmianę kapitału.")


def test_wykreslenie_cofa_tylko_operacja_wykreslenia(k: Kontekst) -> None:
    wykreslenie_id = usluga_zlozenia.zapisz_zdarzenie(
        k, NoweZdarzenie(rodzaj=RodzajZdarzenia.WYKRESLENIE, data=date(2026, 6, 30))
    )
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zdarzenie_do_wycofania(k, wykreslenie_id)
    assert (blad.value.kod, blad.value.co_dalej) == ("rdzen.zdarzenie_z_zapisu", "Cofnij koniec działalności.")


# Złożenia: okres, status, cofnięcie i zapis ręczny


@pytest.mark.parametrize("okres", ["2026", "2026-12", "2026-12-31", "pit:5"])
def test_okres_w_dozwolonych_postaciach_sie_zapisuje(k: Kontekst, okres: str) -> None:
    # Postacie okresu dla zwykłego rodzaju. CIT-8 ma własną regułę niżej.
    usluga_zlozenia.zapisz_zlozenie(k, _zlozenie(rodzaj="PIT-36", okres=okres))
    assert len(usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "PIT-36", okres)) == 1


@pytest.mark.parametrize("okres", ["2026-13", "2026-02-30", "26", "pit:"])
def test_zly_okres_odmawia(k: Kontekst, okres: str) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zapisz_zlozenie(k, _zlozenie(rodzaj="PIT-36", okres=okres))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.zlozenie_okres", "okres")


@pytest.mark.parametrize("okres", ["2026-12-31", "2026-12", "pit:5"])
def test_cit8_bez_samego_roku_odmawia(k: Kontekst, okres: str) -> None:
    # Przeniesienie zapisuje CIT-8 rokiem, a odczyt CIT szuka po roku. Dzień końca roku byłby drugim zapisem tego samego złożenia.
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zapisz_zlozenie(k, _zlozenie(okres=okres))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.zlozenie_okres", "okres")
    assert usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", None) == ()


def test_cit8_zapisuje_sie_rokiem(k: Kontekst) -> None:
    usluga_zlozenia.zapisz_zlozenie(k, _zlozenie(okres="2026"))
    assert len(usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", "2026")) == 1


def test_zlozenie_z_przeniesienia_czyta_sie_w_warszawie(k: Kontekst) -> None:
    # Przeniesienie zapisuje czas jak każdy zapis: UTC z `Z`. 8:00 UTC to 9:00 w Warszawie zimą.
    k.conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, utworzono) "
        "VALUES ('urzad', 'CIT-8', '2026', 'UPO-7', '2027-01-02T08:00:00.000Z', 'przyjete', 'program', ?)",
        (CHWILA,),
    )
    k.conn.commit()
    [zlozenie] = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", "2026")
    assert zlozenie.zlozono.date() == date(2027, 1, 2)
    assert zlozenie.zlozono.utcoffset() == timedelta(hours=1)


def test_zmiana_statusu_zostawia_historie(k: Kontekst) -> None:
    pierwsze = usluga_zlozenia.zapisz_zlozenie(k, _zlozenie(status=StatusZlozenia.WYSLANE))
    nowe = usluga_zlozenia.zmien_status_zlozenia(
        k, ZmienStatusZlozenia(zlozenie_id=pierwsze, status=StatusZlozenia.PRZYJETE)
    )
    czynne = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", "2026")
    assert [(z.id, z.status) for z in czynne] == [(nowe, StatusZlozenia.PRZYJETE)]
    liczba = k.conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0]
    assert liczba == 3
    operacje = [w.operacja for w in wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY)]
    assert "rdzen.cofnij_zlozenie" in operacje
    assert "rdzen.zmien_status_zlozenia" in operacje


def test_odrzucone_zostaje_w_wyniku(k: Kontekst) -> None:
    usluga_zlozenia.zapisz_zlozenie(k, _zlozenie(status=StatusZlozenia.ODRZUCONE))
    czynne = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", None)
    assert [z.status for z in czynne] == [StatusZlozenia.ODRZUCONE]


def test_cofniete_zlozenie_znika_z_listy(k: Kontekst) -> None:
    zlozenie_id = usluga_zlozenia.zapisz_zlozenie(k, _zlozenie())
    usluga_zlozenia.cofnij_zlozenie(k, zlozenie_id, "Pomyłka w dacie")
    assert usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", None) == ()
    assert usluga_zlozenia.lista_zlozen(k, PokazZlozenia(rok=2026)).wiersze == ()


def test_odnotuj_zapisuje_o_polnocy_recznie(k: Kontekst) -> None:
    wynik = operacje_zlozenia._odnotuj(k, _odnotuj(dzien=date(2026, 12, 20)))
    zlozenie = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", None)[0]
    assert zlozenie.id == wynik.id
    assert zlozenie.zlozono.astimezone(WARSZAWA) == datetime(2026, 12, 20, 0, 0, tzinfo=WARSZAWA)
    assert zlozenie.zrodlo is ZrodloZlozenia.RECZNIE


def test_odnotuj_dra_odmawia_w_ręcznej_drodze(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        operacje_zlozenia._odnotuj(k, _odnotuj(rodzaj="DRA"))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.zlozenie_w_placach", "rodzaj")
    assert usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "DRA", None) == ()


# Zima czas polski to UTC+1, lato UTC+2. Zapis w bazie jest w UTC, więc północ dnia wypada dzień wcześniej w UTC.
@pytest.mark.parametrize(
    ("dzien", "zapis_utc", "przesuniecie"),
    [
        (date(2026, 12, 31), "2026-12-30T23:00:00.000Z", timedelta(hours=1)),
        (date(2026, 7, 1), "2026-06-30T22:00:00.000Z", timedelta(hours=2)),
    ],
)
def test_reczne_zlozenie_o_polnocy_stoi_pod_swoim_dniem(
    k: Kontekst, dzien: date, zapis_utc: str, przesuniecie: timedelta
) -> None:
    # Przypadek z recenzji: lista pokazywała dzień wcześniej, bo chwila zostawała w UTC.
    wynik = operacje_zlozenia._odnotuj(k, _odnotuj(dzien=dzien))
    assert k.conn.execute("SELECT zlozono FROM zlozenie WHERE id = ?", (wynik.id,)).fetchone() == (zapis_utc,)
    zlozenie = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", None)[0]
    assert zlozenie.zlozono.date() == dzien
    assert zlozenie.zlozono.utcoffset() == przesuniecie


@pytest.mark.parametrize(
    ("chwila", "zapis_utc", "przesuniecie"),
    [
        (datetime(2026, 12, 31, 0, 5, tzinfo=WARSZAWA), "2026-12-30T23:05:00.000Z", timedelta(hours=1)),
        (datetime(2026, 7, 1, 0, 5, tzinfo=WARSZAWA), "2026-06-30T22:05:00.000Z", timedelta(hours=2)),
    ],
)
def test_zlozenie_tuz_po_polnocy_ma_dzien_polski(
    k: Kontekst, chwila: datetime, zapis_utc: str, przesuniecie: timedelta
) -> None:
    zlozenie_id = usluga_zlozenia.zapisz_zlozenie(k, replace(_zlozenie(), zlozono=chwila))
    assert k.conn.execute("SELECT zlozono FROM zlozenie WHERE id = ?", (zlozenie_id,)).fetchone() == (zapis_utc,)
    zlozenie = usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, "CIT-8", None)[0]
    assert zlozenie.zlozono.date() == chwila.date()
    assert zlozenie.zlozono.utcoffset() == przesuniecie


def test_odnotuj_z_przyszlosci_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        operacje_zlozenia._odnotuj(k, _odnotuj(dzien=date(2027, 1, 1)))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.zlozenie_z_przyszlosci", "dzien")


def test_lista_zlozen_bierze_rok_dnia_zlozenia(k: Kontekst) -> None:
    usluga_zlozenia.zapisz_zlozenie(k, _zlozenie())
    assert len(usluga_zlozenia.lista_zlozen(k, PokazZlozenia(rok=2026)).wiersze) == 1
    assert usluga_zlozenia.lista_zlozen(k, PokazZlozenia(rok=2025)).wiersze == ()


# Deklaracje: wydanie, korekta i dzień złożenia


def test_wydanie_bez_korekty_ma_numer_zero_i_zatwierdzenie(k: Kontekst) -> None:
    obliczenie_id = _obliczenie_przeniesione(k)
    deklaracja_id = usluga_zlozenia.wydaj_deklaracje(k, _wydanie(obliczenie_id))
    wydane = usluga_zlozenia.deklaracje(k, "CIT-8", ROK_2026, None)
    assert [d.id for d in wydane] == [deklaracja_id]
    assert wydane[0].numer_korekty == 0
    assert wydane[0].zatwierdzono is not None
    assert wydane[0].plik_id is not None
    assert wydane[0].zlozono is None
    assert wpisy_polecenia(k.conn, ID_POLECENIA_TESTOWY)[-1].operacja == "rdzen.wydaj_deklaracje"


def test_wydanie_ze_swiezym_numerem_polecenia_bez_wczesniejszego_wpisu(k: Kontekst) -> None:
    # Plik powstaje przed wpisem dziennika, a ten numer polecenia nie ma jeszcze żadnego wpisu.
    swieze = "f" * 32
    obliczenie_id = _obliczenie_przeniesione(k)
    assert wpisy_polecenia(k.conn, swieze) == ()
    wydanie_k = replace(k, id_polecenia=swieze)
    deklaracja_id = usluga_zlozenia.wydaj_deklaracje(wydanie_k, _wydanie(obliczenie_id))
    assert [w.operacja for w in wpisy_polecenia(k.conn, swieze)] == ["rdzen.wydaj_deklaracje"]
    assert [d.id for d in usluga_zlozenia.deklaracje(k, "CIT-8", ROK_2026, None)] == [deklaracja_id]
    assert k.conn.execute("SELECT COUNT(*) FROM plik_oczekujacy").fetchone() == (0,)


def test_korekta_bez_powodu_odmawia(k: Kontekst) -> None:
    obliczenie_id = _obliczenie_przeniesione(k)
    pierwsza = usluga_zlozenia.wydaj_deklaracje(k, _wydanie(obliczenie_id))
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.wydaj_deklaracje(k, _wydanie(obliczenie_id, koryguje_id=pierwsza, powod=None))
    assert (blad.value.kod, blad.value.pole) == ("rdzen.korekta_bez_powodu", "powod_korekty")


def test_korekta_dostaje_numer_o_jeden_wiekszy(k: Kontekst) -> None:
    obliczenie_id = _obliczenie_przeniesione(k)
    pierwsza = usluga_zlozenia.wydaj_deklaracje(k, _wydanie(obliczenie_id))
    druga = usluga_zlozenia.wydaj_deklaracje(
        k, _wydanie(obliczenie_id, koryguje_id=pierwsza, powod="Zmiana kwoty")
    )
    wydane = usluga_zlozenia.deklaracje(k, "CIT-8", ROK_2026, None)
    assert [(d.id, d.numer_korekty) for d in wydane] == [(pierwsza, 0), (druga, 1)]


def test_zlozono_deklaracji_z_czynnego_zlozenia(k: Kontekst) -> None:
    obliczenie_id = _obliczenie_przeniesione(k)
    deklaracja_id = usluga_zlozenia.wydaj_deklaracje(k, _wydanie(obliczenie_id))
    usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj="CIT-8",
            okres="2026",
            zlozono=datetime(2027, 3, 31, 0, 0, tzinfo=WARSZAWA),
            status=StatusZlozenia.PRZYJETE,
            zrodlo=ZrodloZlozenia.PROGRAM,
            deklaracja_id=deklaracja_id,
        ),
    )
    assert usluga_zlozenia.deklaracje(k, "CIT-8", ROK_2026, None)[0].zlozono == date(2027, 3, 31)


def test_odrzucone_zlozenie_nie_daje_dnia_deklaracji(k: Kontekst) -> None:
    obliczenie_id = _obliczenie_przeniesione(k)
    deklaracja_id = usluga_zlozenia.wydaj_deklaracje(k, _wydanie(obliczenie_id))
    usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj="CIT-8",
            okres="2026",
            zlozono=datetime(2027, 3, 31, 0, 0, tzinfo=WARSZAWA),
            status=StatusZlozenia.ODRZUCONE,
            zrodlo=ZrodloZlozenia.PROGRAM,
            deklaracja_id=deklaracja_id,
        ),
    )
    assert usluga_zlozenia.deklaracje(k, "CIT-8", ROK_2026, None)[0].zlozono is None


# Zobowiązania


def test_zobowiazania_rdzenia_sa_puste_bez_czesci(k: Kontekst) -> None:
    assert usluga_zobowiazania.zobowiazania(k, ROK_2026) == ()
