"""Kwoty deklaracji OSS i IOSS: przykłady 11.1–11.14 z opisu N04-4-11, kurs i korekty za złożone okresy."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_odczyt as faktury_odczyt
from eliczydlo.moduly.faktury.dane_oss import SprzedazOss, WysylkaOss
from eliczydlo.moduly.rdzen import usluga as rdzen_usluga
from eliczydlo.moduly.rdzen import usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.vat import usluga_oss_kwoty
from eliczydlo.moduly.vat.dane_oss_kwoty import DaneOss, KorektaOss, WpiszKursOss
from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.moduly.vat.podstawy import VAT_130C_4A
from eliczydlo.moduly.vat.reguly_oss_kwoty import WYBOR_OSS_KWOT
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

PRZEPISY = wczytaj()
Q1 = Okres.kwartal(2027, 1)
Q2 = Okres.kwartal(2027, 2)
STYCZEN_2027 = Okres.miesiac(2027, 1)
SIERPIEN_2026 = Okres.miesiac(2026, 8)


def _oss(
    okres: Okres = Q1,
    sprzedaz: tuple[SprzedazOss, ...] = (),
    kurs: Decimal | None = None,
    korekty: tuple[KorektaOss, ...] = (),
    procedura: Procedura = Procedura.OSS,
    wysylki: tuple[WysylkaOss, ...] = (),
) -> DaneOss:
    return DaneOss(
        procedura=procedura, okres=okres, sprzedaz=sprzedaz, kurs=kurs, korekty=korekty, wysylki=wysylki
    )


def _wysylka_w_okresie(monkeypatch: pytest.MonkeyPatch, okres: Okres, wysylka: WysylkaOss) -> None:
    # Kraj wysyłki czyta się z bazy faktur, więc w teście podstawiamy jedną sprzedaż w jednym okresie.
    def wysylki_okresu(_k: Kontekst, okres_zapytania: Okres) -> tuple[WysylkaOss, ...]:
        return (wysylka,) if okres_zapytania == okres else ()

    monkeypatch.setattr(faktury_odczyt, "wysylki_wsto_oss", wysylki_okresu)


def _licz(dane: DaneOss) -> Obliczenie:
    return policz(
        WYBOR_OSS_KWOT,
        dane,
        cechy=firma_testowa().na_dzien(dane.okres.do),
        na_dzien=dane.okres.do,
        przepisy=PRZEPISY,
    )


def test_11_1_zlote_przeliczone_i_zaokraglone_po_sumie() -> None:
    wynik = _licz(_oss(sprzedaz=(SprzedazOss("DE", Decimal("19"), "PLN", Decimal("1000"), Decimal("190")),),
                       kurs=Decimal("4.3")))
    assert wynik.kwota("wiersz.podstawa.DE.19").wartosc == Decimal("232.56")
    assert wynik.kwota("wiersz.podatek.DE.19").wartosc == Decimal("44.19")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("44.19")
    assert wynik.termin("termin").dzien == date(2027, 4, 30)


def test_11_2_przeliczenie_po_sumie_a_nie_dwa_razy_po_zaokragleniu() -> None:
    # Dwie sprzedaże po 95 zł to jedna pozycja 190 zł: 44,19 euro, a nie 2 × 22,09 = 44,18.
    wynik = _licz(_oss(sprzedaz=(SprzedazOss("DE", Decimal("19"), "PLN", Decimal("1000"), Decimal("190")),),
                       kurs=Decimal("4.3")))
    assert wynik.kwota("wiersz.podatek.DE.19").wartosc == Decimal("44.19")


def test_11_3_dwa_wiersze_do_zaplaty_sa_suma() -> None:
    wynik = _licz(_oss(
        sprzedaz=(
            SprzedazOss("DE", Decimal("19"), "PLN", Decimal("1000"), Decimal("190")),
            SprzedazOss("FR", Decimal("20"), "PLN", Decimal("430"), Decimal("86")),
        ),
        kurs=Decimal("4.3"),
    ))
    assert wynik.kwota("wiersz.podatek.DE.19").wartosc == Decimal("44.19")
    assert wynik.kwota("wiersz.podatek.FR.20").wartosc == Decimal("20.00")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("64.19")


def test_11_4_ioss_w_euro_bez_przeliczenia() -> None:
    wynik = _licz(_oss(
        okres=STYCZEN_2027,
        sprzedaz=(SprzedazOss("FR", Decimal("20"), "EUR", Decimal("100"), Decimal("20")),),
        procedura=Procedura.IOSS,
    ))
    assert wynik.kwota("wiersz.podstawa.FR.20").wartosc == Decimal("100.00")
    assert wynik.kwota("wiersz.podatek.FR.20").wartosc == Decimal("20.00")
    assert wynik.termin("termin").dzien == date(2027, 2, 28)


def test_11_5_zlote_bez_kursu_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_oss(sprzedaz=(SprzedazOss("DE", Decimal("19"), "PLN", Decimal("1000"), Decimal("190")),)))
    assert blad.value.kod == "vat.oss_brak_kursu"
    assert blad.value.pole == "kurs"


def test_11_6_waluta_inna_niz_zloty_i_euro_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_oss(
            okres=STYCZEN_2027,
            sprzedaz=(SprzedazOss("FR", Decimal("20"), "USD", Decimal("100"), Decimal("20")),),
            procedura=Procedura.IOSS,
        ))
    assert blad.value.kod == "vat.oss_waluta"


def test_11_9_korekta_za_poprzedni_kwartal_idzie_do_biezacej_deklaracji() -> None:
    korekta = KorektaOss(okres=Q1, panstwo="DE", podatek_teraz=Decimal("46.51"), podatek_zlozony=Decimal("44.19"))
    wynik = _licz(_oss(okres=Q2, korekty=(korekta,)))
    assert wynik.kwota("roznica.2027-01-01.DE").wartosc == Decimal("2.32")
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("2.32")


def test_11_12_kwartal_bez_sprzedazy_ma_zero_i_termin() -> None:
    wynik = _licz(_oss(okres=Q2))
    assert wynik.kwota("do_zaplaty").wartosc == Decimal("0")
    assert wynik.termin("termin").dzien == date(2027, 7, 31)


def test_11_14_ioss_najstarszy_okres_ma_termin_2026() -> None:
    wynik = _licz(_oss(
        okres=SIERPIEN_2026,
        sprzedaz=(SprzedazOss("FR", Decimal("20"), "EUR", Decimal("10"), Decimal("2")),),
        procedura=Procedura.IOSS,
    ))
    assert wynik.kwota("wiersz.podstawa.FR.20").wartosc == Decimal("10.00")
    assert wynik.kwota("wiersz.podatek.FR.20").wartosc == Decimal("2.00")
    assert wynik.termin("termin").dzien == date(2026, 9, 30)


def test_11_13_wysylka_z_niemiec_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_oss(wysylki=(WysylkaOss(pozycja_id=1, numer="FV/1/2027", kraj_wysylki="DE"),)))
    assert blad.value.kod == "vat.oss_inne_panstwo_wysylki"
    assert blad.value.pole == "wysylki.0.kraj_wysylki"
    assert blad.value.przepisy == (VAT_130C_4A,)


def test_sprzedaz_z_polski_przechodzi_do_deklaracji() -> None:
    wynik = _licz(_oss(
        sprzedaz=(SprzedazOss("DE", Decimal("19"), "PLN", Decimal("1000"), Decimal("190")),),
        kurs=Decimal("4.3"),
        wysylki=(WysylkaOss(pozycja_id=1, numer="FV/1/2027", kraj_wysylki="PL"),),
    ))
    assert wynik.kwota("wiersz.podatek.DE.19").wartosc == Decimal("44.19")


def test_brak_kraju_wysylki_to_brak_pola_a_nie_polska() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_oss(wysylki=(WysylkaOss(pozycja_id=1, numer="FV/1/2027", kraj_wysylki=None),)))
    assert blad.value.kod == "vat.oss_brak_kraju_wysylki"
    assert blad.value.pole == "wysylki.0.kraj_wysylki"


def test_wysylka_z_innego_kraju_w_biezacym_okresie_nie_daje_deklaracji(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wysylka_w_okresie(monkeypatch, Q1, WysylkaOss(pozycja_id=1, numer="FV/1/2027", kraj_wysylki="DE"))
    with pytest.raises(Odmowa) as blad:
        usluga_oss_kwoty.dane_deklaracji_oss(k, Procedura.OSS, Q1)
    assert blad.value.kod == "vat.oss_inne_panstwo_wysylki"


def test_wysylka_z_innego_kraju_w_poprzednim_okresie_zostawia_uwage(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Złożony I kwartał ma sprzedaż z Niemiec: bieąca deklaracja za II kwartał liczy się dalej, bez korekty I kwartału.
    _zlozono_pierwszy_kwartal(k)
    _wysylka_w_okresie(monkeypatch, Q1, WysylkaOss(pozycja_id=1, numer="FV/1/2027", kraj_wysylki="DE"))
    deklaracja = usluga_oss_kwoty.dane_deklaracji_oss(k, Procedura.OSS, Q2)
    assert deklaracja.korekty == ()
    assert deklaracja.do_zaplaty_eur == Decimal("0")
    assert len(deklaracja.uwagi) == 1
    assert "od 01.01.2027 do 31.03.2027" in deklaracja.uwagi[0]
    assert "FV/1/2027" in deklaracja.uwagi[0]


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "oss_kwoty.sqlite")
    yield replace(
        kontekst_testowy(conn),
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 2, 10, 12, 0, tzinfo=WARSZAWA)),
    )
    conn.close()


def test_11_7_kurs_z_pierwszego_dnia_publikacji_przyjety(k: Kontekst) -> None:
    usluga_oss_kwoty.wpisz_kurs_oss(k, WpiszKursOss(STYCZEN_2027, date(2027, 2, 1), Decimal("4.3")))
    kurs = rdzen_usluga.kurs_oss(k, STYCZEN_2027)
    assert kurs is not None
    assert kurs.data_kursu == date(2027, 2, 1)


def test_11_8_kurs_sprzed_konca_okresu_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_oss_kwoty.wpisz_kurs_oss(k, WpiszKursOss(STYCZEN_2027, date(2027, 1, 29), Decimal("4.3")))
    assert blad.value.kod == "vat.oss_kurs_zly_dzien"


def _zlozono_pierwszy_kwartal(k: Kontekst) -> None:
    # Złożenie z kwotą DE 44,19 euro, jaką zapisuje złożenie deklaracji z sprzedażą (11.1).
    usluga_zlozenia.zapisz_zlozenie(k, NoweZlozenie(
        kanal=KanalZlozenia.URZAD,
        rodzaj="VIU-DO",
        okres="2027-K1",
        zlozono=datetime(2027, 4, 30, 12, tzinfo=UTC),
        status=StatusZlozenia.WYSLANE,
        zrodlo=ZrodloZlozenia.RECZNIE,
        identyfikator=None,
    ))
    usluga_zapisy.wpisz_kwote(k, usluga_oss_kwoty.RODZAJ_KWOT_ZLOZONE, "OSS:DE", Q1, Decimal("44.19"), "test")


def test_11_10_korekta_w_terminie_3_lat_przyjeta(k: Kontekst) -> None:
    _zlozono_pierwszy_kwartal(k)
    w_terminie = replace(k, zegar=Zegar(datetime(2030, 4, 30, 12, tzinfo=WARSZAWA)))
    deklaracja = usluga_oss_kwoty.dane_deklaracji_oss(w_terminie, Procedura.OSS, Okres.kwartal(2030, 1))
    assert [(korekta.okres, korekta.panstwo) for korekta in deklaracja.korekty] == [(Q1, "DE")]


def test_11_11_korekta_po_3_latach_to_odmowa(k: Kontekst) -> None:
    _zlozono_pierwszy_kwartal(k)
    po_terminie = replace(k, zegar=Zegar(datetime(2030, 5, 1, 12, tzinfo=WARSZAWA)))
    with pytest.raises(Odmowa) as blad:
        usluga_oss_kwoty.dane_deklaracji_oss(po_terminie, Procedura.OSS, Okres.kwartal(2030, 1))
    assert blad.value.kod == "vat.oss_korekta_za_pozno"
