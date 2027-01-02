"""Pojazdy VAT: przykłady P-01 do P-19 z opisu kroku N04-2-6, kartoteka, zakup i zmiana przeznaczenia."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from sqlite3 import Connection

import pytest

from eliczydlo.moduly.vat import usluga_pojazd as usluga
from eliczydlo.moduly.vat import usluga_wpis
from eliczydlo.moduly.vat.dane_pojazd import (
    DaneKorektyPojazdu,
    PodstawaPelnego,
    PytanieOPojazd,
    StatusPojazdu,
    WycofajPojazd,
    WycofajZmiane,
    ZapiszPojazd,
    ZapiszVat26,
    ZmienPrzeznaczenie,
    Zmiana,
)
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, PrawoOdliczenia, RodzajWpisu
from eliczydlo.moduly.vat.podstawy import VAT_86A_5_1, VAT_86A_5_2A, VAT_86A_5_2B
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.moduly.faktury import fabryka_faktur as fab

# Ewidencja przebiegu obejmuje cały rok 2026, więc każdy dzień testu ma ewidencję.
EWIDENCJA_OD = date(2026, 1, 1)
DZIEN_STATUSU = date(2026, 9, 1)


def _cechy(vat: StatusVat) -> Cechy:
    return Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=vat)


def _firma(*okresy: OkresCech) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy)


def _czynna_od_2025() -> Firma:
    return _firma(OkresCech(okno=Okno(od=date(2025, 1, 1), do=None), cechy=_cechy(StatusVat.CZYNNY)))


def _zwolniona_od_2026() -> Firma:
    # P-15: w 2025 firma była czynna, od 2026 jest zwolniona z VAT.
    return _firma(
        OkresCech(okno=Okno(od=date(2025, 1, 1), do=date(2025, 12, 31)), cechy=_cechy(StatusVat.CZYNNY)),
        OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=_cechy(StatusVat.ZWOLNIONY)),
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), firma=_czynna_od_2025(), przepisy=wczytaj())
    conn.close()


def _pojazd(
    k: Kontekst,
    *,
    podstawa: PodstawaPelnego = PodstawaPelnego.BRAK,
    pierwszy: date | None = None,
    nr: str = "WA00001",
) -> int:
    polecenie = ZapiszPojazd(
        nr_rejestracyjny=nr,
        nazwa="Skoda Octavia",
        prywatny=False,
        podstawa=podstawa,
        pierwszy_wydatek=pierwszy,
    )
    return usluga.zapisz_pojazd(k, polecenie)


def _odliczenie(k: Kontekst, pojazd_id: int, dzien: date) -> Decimal:
    # Ewidencja obejmuje cały 2026 rok, więc odmowa z powodu ewidencji nie wchodzi w grę.
    wynik = usluga.odliczenie_pojazd(
        k,
        PytanieOPojazd(pojazd_id=pojazd_id, dzien=dzien, ewidencja_od=EWIDENCJA_OD, ewidencja_do=None),
    )
    return wynik.kwota("udzial").wartosc


def _wyslij_jpk(
    k: Kontekst, okres: Okres, wyslano: date, *, srodowisko: str = "prod", rodzaj: str = "JPK_V7M"
) -> None:
    # Przyjęta wysyłka JPK za okres, zapisana tak jak robi to moduł wysyłek.
    k.conn.execute(
        'INSERT INTO deklaracja (rodzaj, od, "do", numer_korekty, utworzono) VALUES (?, ?, ?, 0, ?)',
        (rodzaj, okres.od.isoformat(), okres.do.isoformat(), "2026-10-01T00:00:00Z"),
    )
    deklaracja_id: int = k.conn.execute("SELECT MAX(id) FROM deklaracja").fetchone()[0]
    k.conn.execute(
        "INSERT INTO wysylka (id_polecenia, kanal, srodowisko, deklaracja_id, rozpoczeto, wyslano, "
        "numer_referencyjny, zakonczono, wynik, utworzono) VALUES (?, 'JPK', ?, ?, ?, ?, 'REF', ?, 'przyjete', ?)",
        (
            uuid.uuid4().hex,
            srodowisko,
            deklaracja_id,
            "2026-10-01T00:00:00Z",
            wyslano.isoformat(),
            wyslano.isoformat(),
            "2026-10-01T00:00:00Z",
        ),
    )


def _korekta(
    k: Kontekst,
    zmiana: Zmiana,
    podatek: Decimal,
    wartosc: Decimal,
    nabycie: Okres,
    zmiana_w: Okres,
    *,
    proporcja: Decimal = Decimal(1),
    udzial_przed: Decimal = Decimal("0.5"),
) -> Decimal:
    dane = DaneKorektyPojazdu(
        zmiana=zmiana,
        podatek=podatek,
        wartosc_poczatkowa=wartosc,
        miesiac_nabycia=nabycie,
        miesiac_zmiany=zmiana_w,
        udzial_przed=udzial_przed,
        proporcja=proporcja,
    )
    return usluga.policz_korekte_pojazdu(k, dane).kwota("korekta").wartosc


def _status(k: Kontekst, pojazd_id: int, dzien: date) -> StatusPojazdu:
    return usluga.status_pojazdu(
        k, PytanieOPojazd(pojazd_id=pojazd_id, dzien=dzien, ewidencja_od=None, ewidencja_do=None)
    )


# P-01 do P-07: odliczenie i VAT-26.


def test_p01_bez_podstawy_daje_pol_udzialu(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    assert _odliczenie(k, pojazd, date(2026, 9, 1)) == Decimal("0.5")


@pytest.mark.parametrize(
    "podstawa",
    [PodstawaPelnego.KONSTRUKCJA, PodstawaPelnego.DZIESIEC_OSOB, PodstawaPelnego.ODPRZEDAZ_NAJEM],
)
def test_p02_konstrukcja_dziesiec_osob_odprzedaz_daja_pelne(k: Kontekst, podstawa: PodstawaPelnego) -> None:
    pojazd = _pojazd(k, podstawa=podstawa)
    assert _odliczenie(k, pojazd, date(2026, 9, 1)) == Decimal(1)


def test_p03_zlozenie_w_terminie_daje_pelne(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 8, 10))
    # Termin to 25.09.2026 (piątek), więc złożenie 25.08.2026 jest w terminie.
    assert usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=pojazd, dzien=date(2026, 8, 25))) is False
    assert _odliczenie(k, pojazd, date(2026, 9, 1)) == Decimal(1)


@pytest.mark.parametrize(
    ("vat26", "dzien", "oczekiwany"),
    [
        # P-04: 25.10.2026 to niedziela, więc termin przechodzi na 26.10.2026.
        (date(2026, 10, 25), date(2026, 10, 26), Decimal(1)),
        (date(2026, 10, 26), date(2026, 10, 26), Decimal(1)),
        # Po terminie: 0,50 do końca września, od 1.10.2026 pełne.
        (date(2026, 10, 27), date(2026, 9, 30), Decimal("0.5")),
        (date(2026, 10, 27), date(2026, 10, 1), Decimal(1)),
    ],
)
def test_p04_niedziela_przesuwa_termin_a_spoznienie_liczy_od_miesiaca(
    k: Kontekst, vat26: date, dzien: date, oczekiwany: Decimal
) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 9, 10))
    usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=pojazd, dzien=vat26))
    assert _odliczenie(k, pojazd, dzien) == oczekiwany


def test_p05_przyjety_jpk_przesuwa_termin_na_dzien_przeslania(k: Kontekst) -> None:
    _wyslij_jpk(k, Okres.miesiac(2026, 9), date(2026, 10, 20))
    spozniony = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 9, 10), nr="WA00001")
    w_terminie = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 9, 10), nr="WA00002")
    # Termin to 20.10 (przesłanie JPK), nie 26.10.
    assert usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=w_terminie, dzien=date(2026, 10, 20))) is False
    assert usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=spozniony, dzien=date(2026, 10, 21))) is True
    assert _odliczenie(k, w_terminie, date(2026, 9, 15)) == Decimal(1)
    assert _odliczenie(k, spozniony, date(2026, 9, 15)) == Decimal("0.5")
    assert _odliczenie(k, spozniony, date(2026, 10, 1)) == Decimal(1)


def test_p05_jpk_w_srodowisku_testowym_nie_przesuwa_terminu(k: Kontekst) -> None:
    # Próba testowa nie liczy się jako przesłanie: termin zostaje 26.10, więc 21.10 jest w terminie.
    _wyslij_jpk(k, Okres.miesiac(2026, 9), date(2026, 10, 20), srodowisko="test")
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 9, 10))
    assert usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=pojazd, dzien=date(2026, 10, 21))) is False
    assert _odliczenie(k, pojazd, date(2026, 9, 15)) == Decimal(1)


def test_p06_bez_vat26_daje_pol_udzialu(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 8, 10))
    assert _odliczenie(k, pojazd, date(2026, 9, 1)) == Decimal("0.5")


def test_p07_ewidencja_pusta_odmawia(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 8, 10))
    with pytest.raises(Odmowa) as blad:
        usluga.odliczenie_pojazd(
            k, PytanieOPojazd(pojazd_id=pojazd, dzien=date(2026, 9, 1), ewidencja_od=None, ewidencja_do=None)
        )
    assert blad.value.kod == "vat.pojazd_bez_ewidencji"


def test_p07_pierwszy_wydatek_pusty_odmawia(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=None)
    with pytest.raises(Odmowa) as blad:
        _odliczenie(k, pojazd, date(2026, 9, 1))
    assert blad.value.kod == "vat.pierwszy_wydatek_nieznany"


# P-08 do P-16: korekta po zmianie przeznaczenia. Nabycie 01.2026, podatek 12 000, wartość 80 000, gdy nie podano inaczej.


def test_p08_na_mieszane_w_siodmym_miesiacu(k: Kontekst) -> None:
    wynik = _korekta(
        k,
        Zmiana.NA_MIESZANE,
        Decimal("12000"),
        Decimal("80000"),
        Okres.miesiac(2026, 1),
        Okres.miesiac(2026, 7),
        udzial_przed=Decimal(1),
    )
    assert wynik == Decimal("-5400.00")


def test_na_mieszane_przy_udziale_50_procent_nie_ma_korekty(k: Kontekst) -> None:
    # Pojazd już w 50 % użytku mieszanym: po zmianie zostaje tyle samo, więc różnica i korekta to zero.
    wynik = _korekta(
        k,
        Zmiana.NA_MIESZANE,
        Decimal("12000"),
        Decimal("80000"),
        Okres.miesiac(2026, 1),
        Okres.miesiac(2026, 7),
    )
    assert wynik == Decimal("0.00")


@pytest.mark.parametrize("zmiana", [Zmiana.NA_FIRMOWE, Zmiana.SPRZEDAZ])
def test_p09_i_p14_na_firmowe_i_sprzedaz_daja_zwiekszenie(k: Kontekst, zmiana: Zmiana) -> None:
    wynik = _korekta(k, zmiana, Decimal("12000"), Decimal("80000"), Okres.miesiac(2026, 1), Okres.miesiac(2026, 7))
    assert wynik == Decimal("5400.00")


def test_p10_granica_60_miesiecy(k: Kontekst) -> None:
    # Zmiana 12.2030 to n = 60: zostaje 1 miesiąc. Zmiana 01.2031 to n = 61: korekty nie ma.
    nabycie = Okres.miesiac(2026, 1)
    assert _korekta(
        k, Zmiana.NA_FIRMOWE, Decimal("12000"), Decimal("80000"), nabycie, Okres.miesiac(2030, 12)
    ) == Decimal("100.00")
    assert _korekta(
        k, Zmiana.NA_FIRMOWE, Decimal("12000"), Decimal("80000"), nabycie, Okres.miesiac(2031, 1)
    ) == Decimal("0")


@pytest.mark.parametrize(
    ("wartosc", "oczekiwany"),
    [(Decimal("14999"), Decimal("0")), (Decimal("15000"), Decimal("0")), (Decimal("15001"), Decimal("1200.00"))],
)
def test_p11_prog_15000_zlotych(k: Kontekst, wartosc: Decimal, oczekiwany: Decimal) -> None:
    # Zmiana 01.2027 to n = 13: korekta tylko dla pojazdu powyżej 15 000 zł.
    wynik = _korekta(
        k, Zmiana.NA_FIRMOWE, Decimal("3000"), wartosc, Okres.miesiac(2026, 1), Okres.miesiac(2027, 1)
    )
    assert wynik == oczekiwany


def test_p12_maly_pojazd_mieszane_i_firmowe(k: Kontekst) -> None:
    nabycie = Okres.miesiac(2026, 1)
    zmiana = Okres.miesiac(2026, 7)
    assert _korekta(
        k, Zmiana.NA_MIESZANE, Decimal("2300"), Decimal("10000"), nabycie, zmiana, udzial_przed=Decimal(1)
    ) == Decimal("-1035.00")
    # Art. 90b ust. 1 pkt 2 i ust. 4: różnica udziału 0,5 z podatku 2300 zł to 1150 zł, razy 54 z 60 miesięcy okresu korekty.
    assert _korekta(k, Zmiana.NA_FIRMOWE, Decimal("2300"), Decimal("10000"), nabycie, zmiana) == Decimal("1035.00")


def test_p13_proporcja_080(k: Kontekst) -> None:
    wynik = _korekta(
        k,
        Zmiana.NA_MIESZANE,
        Decimal("12000"),
        Decimal("80000"),
        Okres.miesiac(2026, 1),
        Okres.miesiac(2026, 7),
        proporcja=Decimal("0.8"),
        udzial_przed=Decimal(1),
    )
    assert wynik == Decimal("-4320.00")


def test_p16_zmiana_po_spoznionym_vat26_zostaje_59_miesiecy(k: Kontekst) -> None:
    _wyslij_jpk(k, Okres.miesiac(2026, 9), date(2026, 10, 20))
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 9, 10))
    # VAT-26 21.10 po terminie 20.10: usługa zgłasza to, żeby doradca zaproponował zmianę od miesiąca złożenia.
    assert usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=pojazd, dzien=date(2026, 10, 21))) is True
    wynik = _korekta(
        k, Zmiana.NA_FIRMOWE, Decimal("12000"), Decimal("80000"), Okres.miesiac(2026, 9), Okres.miesiac(2026, 10)
    )
    assert wynik == Decimal("5900.00")


# P-15, P-17 do P-19 i pozostałe gałęzie usługi.


def test_p15_zwolniony_odmawia_a_czynny_w_2025_daje_pol(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    zwolniony = replace(k, firma=_zwolniona_od_2026())
    with pytest.raises(Odmowa) as blad:
        usluga.odliczenie_pojazd(
            zwolniony, PytanieOPojazd(pojazd_id=pojazd, dzien=date(2026, 6, 1), ewidencja_od=None, ewidencja_do=None)
        )
    assert blad.value.kod == "vat.tylko_czynny"
    assert _odliczenie(k, pojazd, date(2025, 1, 15)) == Decimal("0.5")


def test_p17_status_zwolniony_ewidencja_pelne_i_konstrukcja(k: Kontekst) -> None:
    zwolniony = replace(k, firma=_zwolniona_od_2026())
    ewidencja = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 8, 10), nr="WA00001")
    usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=ewidencja, dzien=date(2026, 8, 25)))
    konstrukcja = _pojazd(k, podstawa=PodstawaPelnego.KONSTRUKCJA, nr="WA00002")

    zwolniony_status = _status(zwolniony, ewidencja, date(2026, 6, 1))
    assert zwolniony_status.ewidencja_wymagana is False
    assert zwolniony_status.podstawa_braku_ewidencji == VAT_86A_5_2B
    assert zwolniony_status.prawo_do_pelnego is False

    ewidencja_status = _status(k, ewidencja, DZIEN_STATUSU)
    assert ewidencja_status.ewidencja_wymagana is True
    assert ewidencja_status.podstawa_braku_ewidencji is None
    assert ewidencja_status.prawo_do_pelnego is True

    konstrukcja_status = _status(k, konstrukcja, DZIEN_STATUSU)
    assert konstrukcja_status.ewidencja_wymagana is False
    assert konstrukcja_status.podstawa_braku_ewidencji == VAT_86A_5_1
    assert konstrukcja_status.prawo_do_pelnego is True


def test_status_bez_podstawy_ma_jednostke_z_art_86a_pkt_2_lit_a(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    status = _status(k, pojazd, DZIEN_STATUSU)
    assert status.ewidencja_wymagana is False
    assert status.podstawa_braku_ewidencji == VAT_86A_5_2A
    assert status.podstawa_braku_ewidencji is not None
    assert status.podstawa_braku_ewidencji.jednostka == "art. 86a ust. 5 pkt 2 lit. a"
    assert status.prawo_do_pelnego is False


def test_p18_pojazdy_bez_podstawy_ewidencja_i_wycofany(k: Kontekst) -> None:
    bez_podstawy = _pojazd(k, podstawa=PodstawaPelnego.BRAK, nr="WA00001")
    ewidencja = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 8, 10), nr="WA00002")
    usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=ewidencja, dzien=date(2026, 8, 25)))
    wycofany = _pojazd(k, podstawa=PodstawaPelnego.BRAK, nr="WA00003")
    k.conn.execute("UPDATE vat_pojazd SET wycofano = ? WHERE id = ?", ("2026-08-01T00:00:00Z", wycofany))

    lista = {pozycja.id: pozycja for pozycja in usluga.pojazdy(k, DZIEN_STATUSU)}

    assert set(lista) == {bez_podstawy, ewidencja}
    assert lista[bez_podstawy].udzial == Decimal("0.5")
    assert lista[bez_podstawy].pod_warunkiem_ewidencji is False
    assert lista[ewidencja].udzial == Decimal(1)
    assert lista[ewidencja].pod_warunkiem_ewidencji is True


def test_pojazdy_ewidencja_bez_pierwszego_wydatku_daje_pol_udzialu(k: Kontekst) -> None:
    # Bez pierwszego wydatku nie ma terminu VAT-26, więc lista nie przerywa się, tylko pokazuje 0,50.
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=None)
    lista = {pozycja.id: pozycja for pozycja in usluga.pojazdy(k, DZIEN_STATUSU)}
    assert lista[pojazd].udzial == Decimal("0.5")
    assert lista[pojazd].pod_warunkiem_ewidencji is True


def _liczby_zmiany(conn: Connection) -> tuple[int, int]:
    zmiany: int = conn.execute("SELECT COUNT(*) FROM vat_zmiana_przeznaczenia").fetchone()[0]
    wpisy: int = conn.execute("SELECT COUNT(*) FROM vat_wpis").fetchone()[0]
    return zmiany, wpisy


def test_p19_policz_korekte_nie_zapisuje_nic(k: Kontekst) -> None:
    przed = _liczby_zmiany(k.conn)
    wynik = _korekta(
        k,
        Zmiana.NA_MIESZANE,
        Decimal("12000"),
        Decimal("80000"),
        Okres.miesiac(2026, 1),
        Okres.miesiac(2026, 7),
        udzial_przed=Decimal(1),
    )
    assert wynik == Decimal("-5400.00")
    assert _liczby_zmiany(k.conn) == przed


def test_zapis_pojazdu_odmawia_zajetego_numeru(k: Kontekst) -> None:
    _pojazd(k, nr="WA00001")
    with pytest.raises(Odmowa) as blad:
        _pojazd(k, nr="WA00001")
    assert blad.value.kod == "vat.pojazd_numer_zajety"


def test_zapis_pojazdu_odmawia_pustego_numeru(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _pojazd(k, nr="   ")
    assert blad.value.kod == "vat.pojazd_bez_numeru"


def _zakup(k: Kontekst, pojazd: int, okres: Okres, podatek: Decimal, udzial: Decimal = Decimal("0.5")) -> None:
    # Prawdziwa faktura zakupu z fabryki: FK z `vat_wpis` wymaga istniejącego wiersza z id zwróconym przez bazę.
    faktura = fab.zakup(k.conn, numer="FV-1", data_wystawienia=okres.od)
    k.conn.execute(
        "INSERT INTO vat_pojazd_faktura (pojazd_id, faktura_zakupu_id, rodzaj_wiersza, udzial, utworzono) "
        "VALUES (?, ?, 'nabycie', ?, ?)",
        (pojazd, faktura, str(udzial), "2026-01-15T00:00:00Z"),
    )
    wpis = NowyWpis(
        rodzaj=RodzajWpisu.ZAKUP,
        okres=okres,
        dowod="FV-1",
        data_wystawienia=okres.od,
        data_sprzedazy=None,
        data_obowiazku=okres.od,
        data_wplywu=None,
        nr_ksef=None,
        off=False,
        bfk=False,
        typ_dokumentu=None,
        faktura_sprzedazy_id=None,
        faktura_zakupu_id=faktura,
        kraj=None,
        nr_kontrahenta=None,
        nazwa_kontrahenta=None,
        waluta="PLN",
        kwota_wal=None,
        kurs=None,
        tabela_nbp=None,
        stawka=Decimal("0.23"),
        wartosc=Decimal("80000.00"),
        ilosc=None,
        opis=None,
        prawo_do_odliczenia=PrawoOdliczenia.PELNE,
        proporcja=None,
        srodek_trwaly=True,
        podatek_dokumentu=podatek,
        udzial_pojazdu=udzial,
        kasowa=False,
        nabywca_czynny=None,
        tp=False,
        powod_braku_vat=None,
        data_powrotu=None,
        call_off_id=None,
        wylaczenie_id=None,
        # Zakup środka trwałego: K_40 to netto, K_41 to podatek naliczony przysługujący do odliczenia (podatek * udział).
        kwoty=(
            KwotaPola("K_40", Decimal("80000.00")),
            KwotaPola("K_41", (podatek * udzial).quantize(Decimal("0.01"))),
        ),
        oznaczenia=(),
    )
    with transakcja(k.conn):
        usluga_wpis.dodaj_wpis(k, wpis)


def test_zmiana_przeznaczenia_zapisuje_decyzje_i_korekte_k44(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    _zakup(k, pojazd, Okres.miesiac(2026, 1), Decimal("12000"), udzial=Decimal(1))

    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(
            pojazd_id=pojazd,
            zmiana=Zmiana.NA_MIESZANE,
            dzien=date(2026, 7, 15),
            wartosc_poczatkowa=Decimal("80000"),
        ),
    )

    zmiany: int = k.conn.execute("SELECT COUNT(*) FROM vat_zmiana_przeznaczenia").fetchone()[0]
    korekty: int = k.conn.execute(
        "SELECT COUNT(*) FROM vat_wpis WHERE rodzaj = 'korekta_naliczonego'"
    ).fetchone()[0]
    kwota_gr: int = k.conn.execute("SELECT kwota_gr FROM vat_wpis_kwota WHERE pole = 'K_44'").fetchone()[0]
    prawo: str = k.conn.execute("SELECT prawo_do_odliczenia FROM vat_zmiana_przeznaczenia").fetchone()[0]
    assert (zmiany, korekty) == (1, 1)
    assert kwota_gr == -540000
    assert prawo == "czesciowe"


def test_zmiana_bez_zakupu_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    przed = _liczby_zmiany(k.conn)
    with pytest.raises(Odmowa) as blad:
        usluga.zmien_przeznaczenie(
            k,
            ZmienPrzeznaczenie(
                pojazd_id=pojazd,
                zmiana=Zmiana.NA_MIESZANE,
                dzien=date(2026, 7, 15),
                wartosc_poczatkowa=Decimal("80000"),
            ),
        )
    assert blad.value.kod == "vat.pojazd_bez_zakupu"
    assert _liczby_zmiany(k.conn) == przed


def test_zmiana_przed_nabyciem_odmawia_a_po_nabyciu_liczy_korekte(k: Kontekst) -> None:
    # Przykład z recenzji: zakup 05.2027. Zmiana z 30.09.2026 to odmowa z polem daty; 30.09.2027 daje 10 733,33 zł.
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    _zakup(k, pojazd, Okres.miesiac(2027, 5), Decimal("23000"))
    with pytest.raises(Odmowa) as blad:
        usluga.zmien_przeznaczenie(
            k,
            ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_FIRMOWE, dzien=date(2026, 9, 30), wartosc_poczatkowa=Decimal("80000")),
        )
    assert blad.value.kod == "vat.zmiana_przed_nabyciem"
    assert blad.value.pole == "dzien"
    assert _k44(k.conn) == []
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_FIRMOWE, dzien=date(2027, 9, 30), wartosc_poczatkowa=Decimal("80000")),
    )
    assert _k44(k.conn) == [1073333]


def test_zmiana_firmowe_potem_sprzedaz_liczy_udzial_po_pierwszej_zmianie(k: Kontekst) -> None:
    # Przykład z recenzji (r098 W3): zakup 01.2027 za 27 600 zł, NA_FIRMOWE 10.07.2027 daje 12 420 zł,
    # a sprzedaż 05.09.2027 ma dopisać 0, bo udział już wynosi 1.
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    _zakup(k, pojazd, Okres.miesiac(2027, 1), Decimal("27600"))
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_FIRMOWE, dzien=date(2027, 7, 10), wartosc_poczatkowa=Decimal("80000")),
    )
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.SPRZEDAZ, dzien=date(2027, 9, 5), wartosc_poczatkowa=Decimal("80000")),
    )
    assert _k44(k.conn) == [1242000]


def test_starszy_samochod_bez_wersji_terminu_nie_blokuje_listy_ani_zapisu(k: Kontekst) -> None:
    # Wydatek z 10.05.2023 jest sprzed wersji terminu VAT-26 (od 26.08.2026). Bez złożenia termin nie jest potrzebny.
    stary = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2023, 5, 10), nr="WA00001")
    nowy = _pojazd(k, podstawa=PodstawaPelnego.BRAK, nr="WA00002")
    udzialy = {pozycja.id: pozycja.udzial for pozycja in usluga.pojazdy(k, date(2027, 1, 2))}
    assert udzialy == {stary: Decimal("0.5"), nowy: Decimal("0.5")}
    # Zapis VAT-26 nie odmawia: termin dla tego wydatku nieznany, więc nie ma oceny spóźnienia.
    assert usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=stary, dzien=date(2027, 1, 20))) is None
    assert k.conn.execute("SELECT data_vat26 FROM vat_pojazd WHERE id = ?", (stary,)).fetchone()[0] == "2027-01-20"


def _k44(conn: Connection) -> list[int]:
    # Kwoty K_44 w groszach, w kolejności wpisów, tak jak je zapisała korekta i jej storno.
    return [wiersz[0] for wiersz in conn.execute("SELECT kwota_gr FROM vat_wpis_kwota WHERE pole = 'K_44' ORDER BY wpis_id")]


def test_druga_zmiana_liczy_sie_od_udzialu_po_pierwszej_firmowe_potem_sprzedaz(k: Kontekst) -> None:
    # Przykład z recenzji: zakup 09.2026 za 23 000 zł z udziałem 0,5. Na firmowe 10.09.2027 daje +9 200 zł,
    # a sprzedaż 10.09.2028 nie zmienia udziału (już 1), więc nic nie dopisuje.
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    _zakup(k, pojazd, Okres.miesiac(2026, 9), Decimal("23000"))
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_FIRMOWE, dzien=date(2027, 9, 10), wartosc_poczatkowa=Decimal("80000")),
    )
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.SPRZEDAZ, dzien=date(2028, 9, 10), wartosc_poczatkowa=Decimal("80000")),
    )
    assert _k44(k.conn) == [920000]


def test_druga_zmiana_na_mieszane_po_firmowym_cofa_udzial_od_jedynki(k: Kontekst) -> None:
    # Ta sama kolejność co w recenzji, odwrotnie: +9 200 zł na firmowe, potem na mieszane 10.09.2028 daje
    # -6 900 zł: (0,50 - 1) * 23 000 zł * 36/60. Zero zamiast minus 6 900 zł było błędem.
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.BRAK)
    _zakup(k, pojazd, Okres.miesiac(2026, 9), Decimal("23000"))
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_FIRMOWE, dzien=date(2027, 9, 10), wartosc_poczatkowa=Decimal("80000")),
    )
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_MIESZANE, dzien=date(2028, 9, 10), wartosc_poczatkowa=Decimal("80000")),
    )
    assert _k44(k.conn) == [920000, -690000]


def test_zmiana_na_mieszane_zmienia_udzial_pojazdu_na_liscie(k: Kontekst) -> None:
    # Przykład z recenzji: ewidencja, pierwszy wydatek 10.09.2026, VAT-26 w terminie, zmiana na mieszane 15.03.2027.
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2026, 9, 10))
    usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=pojazd, dzien=date(2026, 9, 20)))
    _zakup(k, pojazd, Okres.miesiac(2026, 9), Decimal("23000"), udzial=Decimal(1))
    usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_MIESZANE, dzien=date(2027, 3, 15), wartosc_poczatkowa=Decimal("80000")),
    )
    udzialy = {pozycja.id: pozycja.udzial for pozycja in usluga.pojazdy(k, date(2027, 4, 1))}
    assert udzialy[pojazd] == Decimal("0.5")


def test_wycofany_pojazd_znika_z_listy_i_zwalnia_numer(k: Kontekst) -> None:
    # Samochód wpisany omyłkowo jako konstrukcyjny zostaje w ewidencji, ale numer wraca do wolnych.
    pomylka = _pojazd(k, podstawa=PodstawaPelnego.KONSTRUKCJA, nr="WA00001")
    usluga.wycofaj_pojazd(k, WycofajPojazd(pojazd_id=pomylka))
    assert [pozycja.id for pozycja in usluga.pojazdy(k, DZIEN_STATUSU)] == []
    nowy = _pojazd(k, podstawa=PodstawaPelnego.BRAK, nr="WA00001")
    assert nowy != pomylka


def test_cofniecie_zmiany_zdejmuje_korekte_i_przywraca_udzial(k: Kontekst) -> None:
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.KONSTRUKCJA)
    _zakup(k, pojazd, Okres.miesiac(2026, 1), Decimal("12000"), udzial=Decimal(1))
    zmiana = usluga.zmien_przeznaczenie(
        k,
        ZmienPrzeznaczenie(pojazd_id=pojazd, zmiana=Zmiana.NA_MIESZANE, dzien=date(2026, 7, 15), wartosc_poczatkowa=Decimal("80000")),
    )
    usluga.cofnij_zmiane(k, WycofajZmiane(zmiana_id=zmiana, powod="Pomyłka w dacie"))
    assert sum(_k44(k.conn)) == 0
    assert {pozycja.id: pozycja.udzial for pozycja in usluga.pojazdy(k, DZIEN_STATUSU)}[pojazd] == Decimal(1)


def test_jpk_v7k_za_miesiac_przesuwa_termin_vat26_jak_v7m(k: Kontekst) -> None:
    # Pierwszy wydatek 08.01.2027, JPK_V7K za styczeń przyjęty 10.02.2027: termin 10.02, więc VAT-26 z 20.02 jest po terminie.
    _wyslij_jpk(k, Okres.miesiac(2027, 1), date(2027, 2, 10), rodzaj="JPK_V7K")
    pojazd = _pojazd(k, podstawa=PodstawaPelnego.EWIDENCJA, pierwszy=date(2027, 1, 8))
    assert usluga.zapisz_vat26(k, ZapiszVat26(pojazd_id=pojazd, dzien=date(2027, 2, 20))) is True
    assert _odliczenie(k, pojazd, date(2027, 1, 15)) == Decimal("0.5")


def test_podstawy_pojazdu_maja_eli_dla_ustawy_o_vat() -> None:
    assert VAT_86A_5_1.eli == "DU/2004/535"
    assert VAT_86A_5_2B.jednostka == "art. 86a ust. 5 pkt 2 lit. b"
