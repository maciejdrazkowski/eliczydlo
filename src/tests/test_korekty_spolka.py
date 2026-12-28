"""Korekty ZAL i ROZ w księgach spółki: storno dekretu i nowy dekret wg stanu po korekcie.

Każda liczba oczekiwana jest policzona ręcznie w docstringu testu, a nie odczytana z funkcji
testowanej. Stawka 23%. Podatek zaliczki K_P = Z_B × 23 / 123, zaokrąglony do grosza.

Saldo konta to suma `Wn` minus suma `Ma` z tabeli `zapis`, ze znakiem kwoty. Ta sama arytmetyka
liczy równość Wn = Ma (`ksiegi.rozrachunki._wklad`), więc storno wchodzi do sald tak jak zapis.

Faktury wychodzą ONLINE przez `httpx.MockTransport` (`_KSeF` z testów korekty KPiR): korekta
wskazuje fakturę przyjętą w KSeF, a offline takiej nie ma. Żadnego ruchu sieciowego.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal

import httpx
import pytest
from lxml import etree

from eliczydlo.bank import dopasowanie as bank_dopasowanie
from eliczydlo.bank import reguly as bank_reguly
from eliczydlo.bledy import BankError, FakturyError, KsiegiError
from eliczydlo.faktury import numeracja, wizualizacja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, PozycjaFaktury
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.ksiegi import rozrachunki
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.uslugi import diagnostyka
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import kontekst_testowy
from tests.test_faktury_korekta import _KSeF
from tests.test_zaliczki_spolka import (
    _KONTO_ODBIORCY,
    _NABYWCA,
    _NIP_ODBIORCY,
    _POZYCJE,
    _SPRZEDAWCA,
    _TERMIN,
    _roz,
    _zal,
    spolka,
)

_NS = {"f": "http://crd.gov.pl/wzor/2025/06/25/13775/"}

#: Numery KSeF kolejnych wysyłek. Każdy test zaczyna od indeksu 0 (fixture `ksef` jest nowa dla testu):
#: test korekty ZAL: ZAL=0, korekta=1; test korekty ROZ: ZAL=0, ROZ=1, korekta=2; korekta ROZ po zerowej
#: zaliczce: ZAL=0, korekta ZAL=1, ROZ=2, korekta ROZ=3.
#: Test porównania dróg KOR_ROZ wystawia po trzy dokumenty w każdym z dwóch przebiegów (ZAL, ROZ, korekta), czyli sześć
#: numerów. Atrapa zdejmuje jeden numer na każdą sesję wystawienia, więc krótsza lista kończy się wyjątkiem.
_KSEF_NUMERY = [
    "1122003017-20270320-1A2B3C400001-11",
    "1122003017-20270410-1A2B3C400002-12",
    "1122003017-20270405-1A2B3C400003-13",
    "1122003017-20270410-1A2B3C400004-14",
    "1122003017-20270410-1A2B3C400005-15",
    "1122003017-20270410-1A2B3C400006-16",
]
#: Data korekty, wspólna dla obu testów (po dacie faktur, typ 2).
_DATA_KOREKTY = date(2027, 4, 10)


@pytest.fixture
def ksef():
    with httpx.Client(transport=httpx.MockTransport(_KSeF(_KSEF_NUMERY))) as client:
        yield client


def _saldo(conn: sqlite3.Connection, konto: str) -> Decimal:
    """Saldo konta: suma Wn minus suma Ma, w złotych."""
    grosze = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze ELSE -kwota_grosze END), 0) "
        "FROM zapis WHERE konto_numer = ?",
        (konto,),
    ).fetchone()[0]
    return Decimal(grosze) / 100


def _wiersz_rejestru_vat(conn: sqlite3.Connection, faktura_id: int) -> tuple[str, Decimal, Decimal]:
    """Wiersz `rejestr_vat_sprzedaz` faktury: okres, netto i VAT stawki 23 % (k_19, k_20). Faktura ma jeden wiersz."""
    wiersze = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchall()
    assert len(wiersze) == 1, wiersze
    okres, netto, vat = wiersze[0]
    return okres, Decimal(str(netto)), Decimal(str(vat))


def _wn_rowna_ma(conn: sqlite3.Connection) -> None:
    """Suma po wszystkich zapisach (Wn minus Ma) to zero: każdy dekret i każde storno się bilansuje."""
    suma = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze ELSE -kwota_grosze END), 0) "
        "FROM zapis"
    ).fetchone()[0]
    assert suma == 0


def _sprawdz_bilans(conn: sqlite3.Connection) -> None:
    _wn_rowna_ma(conn)
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.obroty_i_salda(conn, okres_id=okres.id).sprawdz()


def _wystaw_zal(cfg, conn, ksef, kwota: str):
    return ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _zal(numer, kwota),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=None,
        tryb="online",
        seria="ZAL",
        konta={"srodki_pieniezne": "130"},
        http=ksef,
    )


def _fv_spolki(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False,
        gv=False,
        numer=numer,
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=_POZYCJE,
    )


def test_korekta_typ_1_w_spolce_zostaje_w_okresie_faktury_pierwotnej(spolka, ksef) -> None:
    """FV 1000,00 zł netto z 10.03.2027 (VAT 230,00), korekta TypKorekty=1 z 10.04.2027 na 1100,00 zł netto.

    Ręcznie, 23 %: różnica netto 1100 - 1000 = +100,00; VAT +23,00.
    Typ 1 ujmuje skutek w okresie faktury pierwotnej, więc wiersz rejestru korekty ma okres 2027-03,
    a nie 2027-04 (tak by było przy typie 2). Podwyżka wymaga terminu płatności (jak w FV). Obniżenie z TypKorekty=1
    program odmawia (art. 29a ust. 13), więc test go nie używa. Oba wiersze rejestru leżą w marcu, a księgi się bilansują.
    """
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    assert fv.wystawienie.nr_ksef == _KSEF_NUMERY[0]
    assert _wiersz_rejestru_vat(conn, fv.wystawienie.faktura_id) == ("2027-03", Decimal("1000.00"), Decimal("230.00"))

    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("1100.00")},
        przyczyna="zwiększenie zamówienia",
        typ_korekty=1,
        data_wystawienia=date(2027, 4, 10),
        termin_platnosci=_TERMIN,
        dzisiaj=date(2027, 4, 10),
        http=ksef,
        przyczyna_od_wystawienia=True,
    )
    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[1]
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == ("2027-03", Decimal("100.00"), Decimal("23.00"))
    _sprawdz_bilans(conn)


def _korekta_typ_1_podwyzka(cfg, conn, ksef, *, przyczyna_od_wystawienia, data_przyczyny=None):
    """FV 1000,00 zł netto z 10.03.2027, korekta TypKorekty=1 z 10.04.2027 na 1100,00 zł netto (podwyżka +100,00)."""
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    return ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("1100.00")},
        przyczyna="zwiększenie zamówienia",
        typ_korekty=1,
        data_wystawienia=date(2027, 4, 10),
        termin_platnosci=_TERMIN,
        dzisiaj=date(2027, 4, 10),
        http=ksef,
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
    )


@pytest.mark.parametrize(
    ("przyczyna_od_wystawienia", "data_przyczyny", "fragment"),
    [
        (None, None, "Program nie zgaduje, kiedy powstała przyczyna"),
        (False, None, "Podaj datę, w której przyczyna"),
        (False, date(2027, 4, 5), "TypKorekty=1 ujmuje podwyższenie tylko w okresie obowiązku, a ta przyczyna powstała później. Użyj TypKorekty=2 (podwyższenie w miesiącu korekty)."),
    ],
)
def test_typ_1_w_innym_miesiacu_pyta_o_przyczyne_i_odmawia(
    spolka, ksef, przyczyna_od_wystawienia, data_przyczyny, fragment
) -> None:
    """Podwyżka TypKorekty=1 w miesiącu innym niż obowiązek pyta o przyczynę, tak jak TypKorekty=2. Każda
    odmowa zapada przed numerem: w bazie nie ma żadnej faktury FK."""
    cfg, conn = spolka
    with pytest.raises(FakturyError) as blad:
        _korekta_typ_1_podwyzka(
            cfg, conn, ksef, przyczyna_od_wystawienia=przyczyna_od_wystawienia, data_przyczyny=data_przyczyny
        )
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert fragment in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'FK'").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("przyczyna_od_wystawienia", "data_przyczyny"),
    [(True, None), (False, date(2027, 3, 20))],
)
def test_typ_1_z_przyczyna_w_miesiacu_obowiazku_przechodzi_do_okresu_faktury(
    spolka, ksef, przyczyna_od_wystawienia, data_przyczyny
) -> None:
    """Przyczyna od wystawienia albo powstała w miesiącu obowiązku przechodzi: wiersz rejestru korekty ma okres 2027-03."""
    cfg, conn = spolka
    korekta = _korekta_typ_1_podwyzka(
        cfg, conn, ksef, przyczyna_od_wystawienia=przyczyna_od_wystawienia, data_przyczyny=data_przyczyny
    )
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == ("2027-03", Decimal("100.00"), Decimal("23.00"))
    _sprawdz_bilans(conn)


def _przypisz_pozycje_do_faktury_sprzedazy(conn: sqlite3.Connection, pozycja_id: int, faktura_id: int) -> None:
    """Bank przypisuje pozycję wyciągu do faktury sprzedaży (FV albo jej korekty), jak `zatwierdz_dopasowanie`."""
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )
    conn.commit()


def test_wplata_na_fakture_pierwotna_po_korekcie_domyka_rozrachunek_korekty(spolka, ksef) -> None:
    """FV 1000,00 zł netto (1230,00 zł), korekta na 900,00 zł netto (1107,00 zł). Wpłata 1107,00 zł z wyciągu przypisana do
    FV, czyli do faktury pierwotnej. Rozrachunek ma korekta, a nie FV, więc domknięcie ma go znaleźć po korzeniu faktury.
    Ręcznie: korekta to 900 + 207 VAT = 1107,00 zł, więc wpłata zdejmuje cały rozrachunek. Drugie domknięcie nic nie dodaje.
    Bez poprawki FV nie ma aktywnego dekretu, więc pozycja trafia do pominiętych z radą zadekretowania FV."""
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("900.00")},
        przyczyna="zmniejszenie zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="1107.00", data=date(2027, 4, 12), hash_pozycji="wplata-fv-po-korekcie")
    _przypisz_pozycje_do_faktury_sprzedazy(conn, pozycja_id, fv.wystawienie.faktura_id)

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie po korekcie"))

    assert wynik.pominiete == ()
    assert [(d.pozycja_id, d.faktura_id, d.kwota) for d in wynik.domkniete] == [
        (pozycja_id, fv.wystawienie.faktura_id, Decimal("1107.00"))
    ]
    assert ksiegi_rozrachunki.rozrachunek(conn, korekta.rozrachunek_id).rozliczony
    drugie = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie ponowne"))
    assert drugie.domkniete == ()
    assert drugie.pominiete == ()


def test_wplata_roznicy_przypisana_do_korekty_domyka_rozrachunek_korekty(spolka, ksef) -> None:
    """FV 1000,00 zł netto, korekta w górę na 1100,00 zł netto (1353,00 zł brutto, rozrachunek korekty). Z wyciągu przychodzi
    sama różnica 123,00 zł i jest przypisana do korekty (FK). Domknięcie ma znaleźć rozrachunek korekty i zdjąć 123,00 zł.
    Ręcznie: 1353,00 − 123,00 = 1230,00 zł zostaje w rozrachunku. Wynik niesie id FV jako fakturę pierwotną."""
    cfg, conn = spolka
    korekta = _korekta_typ_1_podwyzka(cfg, conn, ksef, przyczyna_od_wystawienia=True)
    fk_id = korekta.wystawienie.faktura_id
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="123.00", data=date(2027, 4, 12), hash_pozycji="wplata-roznicy-na-fk")
    _przypisz_pozycje_do_faktury_sprzedazy(conn, pozycja_id, fk_id)
    fv_id = conn.execute("SELECT koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (fk_id,)).fetchone()[0]

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie różnicy"))

    assert wynik.pominiete == ()
    assert [(d.pozycja_id, d.faktura_id, d.kwota) for d in wynik.domkniete] == [(pozycja_id, fv_id, Decimal("123.00"))]
    assert ksiegi_rozrachunki.rozrachunek(conn, korekta.rozrachunek_id).pozostalo == Decimal("1230.00")


def test_przydzial_wplaty_na_fv_i_korekte_zamyka_rozrachunek_korekty(spolka, ksef) -> None:
    """FV 1000,00 zł netto (1230,00 zł), korekta w górę na 1100,00 zł netto (1353,00 zł). Jedna wpłata 1353,00 zł rozdzielona
    przydziałem 1230,00 zł na FV i 123,00 zł na korektę. Oba przydziały to jedna należność, więc domknięcie księguje je
    razem na rozrachunku korekty. Ręcznie: 1230,00 + 123,00 = 1353,00 zł, rozrachunek zostaje z 0,00 zł.
    Bez poprawki przydział na FV nie ma rozrachunku, a przydział na korektę zdjąłby tylko 123,00 zł."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("1100.00")},
        przyczyna="zwiększenie zamówienia",
        typ_korekty=1,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
        przyczyna_od_wystawienia=True,
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="1353.00", data=date(2027, 4, 12), hash_pozycji="wplata-przydzial-fv-fk")
    bank_dopasowanie.rozdziel_wplate(
        conn,
        pozycja_id,
        przydzialy=[(fv.wystawienie.faktura_id, Decimal("1230.00")), (korekta.wystawienie.faktura_id, Decimal("123.00"))],
    )

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie przydziału"))

    assert wynik.pominiete == ()
    assert [(d.pozycja_id, d.kwota) for d in wynik.domkniete] == [(pozycja_id, Decimal("1353.00"))]
    assert ksiegi_rozrachunki.rozrachunek(conn, korekta.rozrachunek_id).pozostalo == Decimal("0.00")


def _przychody_groszy(conn: sqlite3.Connection, od: str, do: str) -> int:
    """Przychody spółki (Ma minus Wn konta 700) z dekretów o dacie operacji w przedziale [od, do), w groszach.
    Storna wliczają się same: ich zapisy są przeciwne do zapisów dekretów, które odwracają."""
    return int(
        conn.execute(
            "SELECT COALESCE(SUM(CASE z.strona WHEN 'Ma' THEN z.kwota_grosze ELSE -z.kwota_grosze END), 0) "
            "FROM zapis AS z JOIN dekret AS d ON d.id = z.dekret_id "
            "WHERE z.konto_numer = '700' AND d.data_operacji >= ? AND d.data_operacji < ?",
            (od, do),
        ).fetchone()[0]
    )


def test_wplata_przypisana_do_korekty_bez_dekretu_czeka_na_dokonczenie(spolka, ksef, monkeypatch) -> None:
    """FV 1000,00 zł netto (1230,00 zł), korekta TypKorekty=1 na 1100,00 zł netto (1353,00 zł). Storno pada w transakcji,
    więc korekta jest w KSeF bez dekretu, a FV ma nadal czynny rozrachunek 1230,00 zł. Wpłata 123,00 zł z wyciągu
    przypisana do korekty nie może zdjąć długu z rozrachunku FV, bo korekta może go jeszcze zmienić. Pozycja czeka
    w pominiętych z poleceniem dokończenia korekty.
    Ręcznie: zero dekretów i zero rozliczeń po domknięciu. Bez poprawki wpłata zdejmuje 123,00 zł z rozrachunku FV,
    więc asercja na zero rozliczeń pada, a pozycja nie trafia do pominiętych."""
    cfg, conn = spolka

    def storno_pada(*_a, **_k):
        raise sqlite3.OperationalError("baza zablokowana")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dokument", storno_pada)
    korekta = _korekta_typ_1_podwyzka(cfg, conn, ksef, przyczyna_od_wystawienia=True)
    monkeypatch.undo()
    assert korekta.dekret_id is None
    assert korekta.nie_dokonczono is not None
    fk_id = korekta.wystawienie.faktura_id
    pozycja_id = _wstaw_pozycje_wyciagu(
        conn, kwota="123.00", data=date(2027, 4, 12), hash_pozycji="wplata-na-korekte-bez-dekretu"
    )
    _przypisz_pozycje_do_faktury_sprzedazy(conn, pozycja_id, fk_id)
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie przed dokończeniem korekty")
    )

    assert wynik.domkniete == ()
    assert [d.pozycja_id for d in wynik.pominiete] == [pozycja_id]
    assert "dokoncz-ksiegowanie" in wynik.pominiete[0].powod
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 0


def test_wplata_zapisana_pod_korekta_wraca_po_cofnieciu_rozliczenia_bez_drugiego_dekretu(spolka, ksef) -> None:
    """FV 1000,00 zł netto (1230,00 zł), korekta TypKorekty=2 na 900,00 zł netto (1107,00 zł). Wpłata 1107,00 zł
    zdjęła rozrachunek korekty. Wiersz wpłaty zapisano pod id korekty (wiersz sprzed zmiany korzenia), potem rozliczenie
    cofnięto, więc dug wrócił na rozrachunek. Ponowne domknięcie ma użyć tego samego zapisu wpłaty, bez nowego dekretu.
    Ręcznie: 1230,00 - 123,00 = 1107,00 zdjęte raz, drugi raz zero.
    Bez poprawki wiersz pod korektą nie pasuje do korzenia FV, więc pozycja trafia do pominiętych z powódem obcego dekretu."""
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("900.00")},
        przyczyna="zmniejszenie zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="1107.00", data=date(2027, 4, 12), hash_pozycji="wplata-cofnieta-pod-korekta")
    _przypisz_pozycje_do_faktury_sprzedazy(conn, pozycja_id, korekta.wystawienie.faktura_id)
    pierwsze = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("pierwsze domknięcie"))
    assert [d.pozycja_id for d in pierwsze.domkniete] == [pozycja_id]

    # Wiersz wpłaty zapisany przed zmianą korzenia: id korekty zamiast FV.
    conn.execute(
        "UPDATE wyciag_pozycja_dekret_wplaty SET faktura_id = ? WHERE pozycja_id = ?",
        (korekta.wystawienie.faktura_id, pozycja_id),
    )
    conn.commit()
    rozliczenie_id = conn.execute(
        "SELECT id FROM rozliczenie_rozrachunku WHERE wyciag_pozycja_id = ?", (pozycja_id,)
    ).fetchone()[0]
    rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("ponowne domknięcie"))

    assert wynik.pominiete == ()
    assert [d.pozycja_id for d in wynik.domkniete] == [pozycja_id]
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_korekta_z_przelomu_roku_eksportuje_oba_lata(spolka, ksef, monkeypatch) -> None:
    """FV 1000,00 zł netto z 10.03.2027, korekta TypKorekty=1 z 15.01.2028 na 1100,00 zł netto. Storno i nowy dekret
    księgują się w miesiącu faktury pierwotnej (2027), a korekta jest wystawiona w 2028. Eksport po zmianie ma objąć
    oba lata, bo plik za 2027 zmienia się razem z korektą. Oczekiwane: `(2027, 2028)`.
    Bez poprawki eksport dostaje tylko rok wystawienia `(2028,)`, a plik za 2027 zostaje ze starym stanem."""
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    wywolania: list[tuple[int, ...]] = []
    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", lambda _cfg, _conn, *lata: wywolania.append(lata) or [])

    ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("1100.00")},
        przyczyna="zwiększenie zamówienia",
        typ_korekty=1,
        data_wystawienia=date(2028, 1, 15),
        termin_platnosci=date(2028, 2, 14),
        dzisiaj=date(2028, 1, 15),
        http=ksef,
        przyczyna_od_wystawienia=True,
    )

    assert wywolania == [(2027, 2028)]


def test_korekta_typ_2_ujmuje_skutek_w_miesiacu_korekty(spolka, ksef) -> None:
    """FV 1000,00 zł netto z 10.03.2027, korekta TypKorekty=2 z 10.04.2027 na 900,00 zł netto (spadek o 100,00).

    Ręcznie: storno FV i nowy dekret na 900,00 noszą datę operacji korekty, 10.04.2027. Marzec niesie tylko pierwotne
    1000,00 zł (100000 gr). Kwiecień: storno −1000,00 i nowy dekret +900,00, razem −100,00 (−10000 gr).
    Bez poprawki storno dziedziczy datę marca, więc marzec wynosi 0, a kwiecień 90000 gr, i asercje padają.
    """
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("900.00")},
        przyczyna="zmniejszenie zamówienia",
        typ_korekty=2,
        data_wystawienia=date(2027, 4, 10),
        termin_platnosci=_TERMIN,
        dzisiaj=date(2027, 4, 10),
        http=ksef,
    )

    assert _przychody_groszy(conn, "2027-03-01", "2027-04-01") == 100000
    assert _przychody_groszy(conn, "2027-04-01", "2027-05-01") == -10000
    _sprawdz_bilans(conn)


def test_korekta_typ_1_ujmuje_skutek_w_miesiacu_faktury(spolka, ksef) -> None:
    """FV 1000,00 zł netto z 10.03.2027, korekta TypKorekty=1 z 10.04.2027 na 1100,00 zł netto (+100,00).

    Ręcznie: storno dziedziczy datę operacji faktury (10.03.2027), a nowy dekret na 1100,00 też tam leży. Marzec:
    1000 − 1000 + 1100 = 1100,00 zł (110000 gr). Kwiecień: 0.
    Bez poprawki nowy dekret datuje się 10.04.2027, więc marzec daje 0 gr, a kwiecień 110000 gr, i asercje padają.
    """
    cfg, conn = spolka
    _korekta_typ_1_podwyzka(cfg, conn, ksef, przyczyna_od_wystawienia=True)

    assert _przychody_groszy(conn, "2027-03-01", "2027-04-01") == 110000
    assert _przychody_groszy(conn, "2027-04-01", "2027-05-01") == 0
    _sprawdz_bilans(conn)


def test_korekta_zal_storno_i_nowa_wplata_wedlug_stanu_po_korekcie(spolka, ksef) -> None:
    """ZAL 1230,00 zł brutto, potem korekta na 615,00 zł (TypKorekty=2, 10.04.2027).

    Ręcznie, ZAL 1230: wpłata Wn 130 1230 / Ma 201 1230; faktura Wn 201 230 / Ma 221 230.
      Salda: 130 = +1230; 201 = −1000; 221 = −230.
    Ręcznie, korekta na 615: K_P = 615 × 23 / 123 = 115,00; netto zaliczki = 500,00.
      Korekta rusza tylko fakturę zaliczkową: storno Ma 201 230 / Wn 221 230, nowy dekret
      Wn 201 115 / Ma 221 115. Wpłata 130 / 201 1230 zostaje, bo pieniądze są na rachunku.
      Przychód 700 nie rusza się (zaliczka nie jest przychodem).
    Salda po korekcie: 130 = +1230; 201 = −1115 (netto zaliczki 500 i nadpłata 615,
      czyli zobowiązanie wobec nabywcy do czasu zwrotu z wyciągu); 221 = −115; 700 = 0.
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    assert zal.wystawienie.nr_ksef == _KSEF_NUMERY[0]
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1000.00")
    assert _saldo(conn, "221") == Decimal("-230.00")

    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("615.00"),
        przyczyna="zmniejszenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )

    assert korekta.wystawienie.numer.startswith("FK/2027/")
    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[1]
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1115.00")
    assert _saldo(conn, "221") == Decimal("-115.00")
    assert _saldo(conn, "700") == Decimal("0")
    assert korekta.dekrety_dodatkowe == ()
    # Rejestr VAT: korekta niesie różnicę. Ręcznie, 23 %: netto 1000,00 − 500,00 = −500,00; VAT 230,00 − 115,00 = −115,00;
    # okres to miesiąc wystawienia korekty (TypKorekty=2): 2027-04.
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == ("2027-04", Decimal("-500.00"), Decimal("-115.00"))
    _sprawdz_bilans(conn)

    xml = korekta.wystawienie.sciezka_xml.read_bytes()
    assert etree.fromstring(xml).findtext(".//f:RodzajFaktury", namespaces=_NS) == "KOR_ZAL"
    # XML korekty niesie numer KSeF korygowanej ZAL (nie numer własny korekty, którego przed wysyłką nie ma).
    assert etree.fromstring(xml).findtext(".//f:NrKSeFFaKorygowanej", namespaces=_NS) == _KSEF_NUMERY[0]


def test_korekta_roz_storno_domyka_rozrachunek_i_otwiera_nowy(spolka, ksef) -> None:
    """ZAL 615,00 zł brutto (K_P 115,00, netto 500,00), ROZ na 1000,00 zł netto (termin 20.04.2027),
    potem korekta ROZ na 900,00 zł netto (TypKorekty=2, 10.04.2027).

    Ręcznie, ROZ 1000 przed korektą: dekret Wn 200.NIP 1115 (615 dopłaty + 500 netto zaliczki) /
      Ma 700 1000 / Ma 221 115; rozliczenie Wn 201 500 / Ma 200.NIP 500.
      Salda: 130 = +615; 201 = 0; 221 = −230; 700 = −1000; 200.NIP = +615.
    Ręcznie, korekta na 900 netto: zamówienie brutto 900 × 1,23 = 1107,00; minus brutto zaliczki
      615,00 = 492,00 do zapłaty; VAT = 492 × 23 / 123 = 92,00; netto do zapłaty = 400,00.
      Storno zdejmuje ROZ i jego rozliczenie w całości, nowe dekrety niosą stan po korekcie:
      dekret Wn 200.NIP 992 (492 dopłaty + 500 netto zaliczki) / Ma 700 900 (400 + 500) / Ma 221 92;
      rozliczenie Wn 201 500 / Ma 200.NIP 500.
    Salda po korekcie: 130 = +615; 201 = 0; 221 = −207 (115 ZAL + 92 ROZ = VAT zamówienia 207);
      700 = −900; 200.NIP = +492 (kwota do zapłaty z korekty). Razem zero.
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    zal_id = zal.wystawienie.faktura_id

    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )
    assert roz.wystawienie.nr_ksef == _KSEF_NUMERY[1]
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("0")
    assert _saldo(conn, "221") == Decimal("-230.00")
    assert _saldo(conn, "700") == Decimal("-1000.00")
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("615.00")

    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ROZ"),
        numer_korygowanej=roz.wystawienie.numer,
        nowe_netto={1: Decimal("900.00")},
        przyczyna="zmniejszenie zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        http=ksef,
    )

    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[2]
    assert korekta.dekret_id != roz.dekret_id
    assert korekta.rozrachunek_id is not None
    # Stary rozrachunek ROZ ma zostać domknięty przez storno dokumentu. Same salda kont tego nie pokazują: bez tej asercji
    # storno zrobione zwykłym czerwonym zapisem też przechodziłoby, a rozrachunek 615 zł zostałby otwarty.
    assert ksiegi_rozrachunki.rozrachunek(conn, roz.rozrachunek_id).rozliczony
    ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_DATA_KOREKTY, konto_syntetyczne="200").sprawdz()  # rzuca przy niezgodności
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("0")
    assert _saldo(conn, "221") == Decimal("-207.00")
    assert _saldo(conn, "700") == Decimal("-900.00")
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("492.00")
    # Rejestr VAT: ręcznie, 23 %: netto 1000,00 − 900,00 = −100,00; VAT 230,00 − 207,00 = −23,00; okres 2027-04.
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == ("2027-04", Decimal("-100.00"), Decimal("-23.00"))
    # Stary rozrachunek zostaje zamknięty po stornie obu dekretów: otwarte jest tylko 492 z korekty.
    assert [(r.id, r.pozostalo) for r in rozrachunki.rozrachunki(conn, tylko_otwarte=True)] == [
        (korekta.rozrachunek_id, Decimal("492.00"))
    ]
    _sprawdz_bilans(conn)

    xml = korekta.wystawienie.sciezka_xml.read_bytes()
    assert etree.fromstring(xml).findtext(".//f:RodzajFaktury", namespaces=_NS) == "KOR_ROZ"
    assert etree.fromstring(xml).findtext(".//f:NrKSeFFaKorygowanej", namespaces=_NS) == _KSEF_NUMERY[1]


def test_korekta_roz_czesciowo_oplacony_odmawia_bez_wysylki(spolka, ksef) -> None:
    """R093#5: ROZ 615,00 zł na rozrachunku 200.NIP z częściową wpłatą 300,00 zł. Korekta zamieniłaby rozrachunek na
    nowy, a program wpłat nie przenosi, więc `ksiegi.korekta_rozliczona` odmawia przed numerem FK: bez szkicu, bez
    dekretu i bez wysyłki (licznik żądań w mocku KSeF). Ręcznie: 615,00 − 300,00 = 315,00 zł pozostało."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    zal_id = zal.wystawienie.faktura_id
    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )
    wplata = ksiegi_dekretacja.zadekretuj(
        conn,
        wzor=ksiegi_dekretacja.schemat("wplata_od_odbiorcy"),
        kwoty=ksiegi_dekretacja.KwotyDokumentu(
            netto=Decimal("0"), vat=Decimal("0"), brutto=Decimal("300.00")
        ),
        data_operacji=_DATA_KOREKTY,
        data_zaksiegowania=_DATA_KOREKTY,
        opis="Częściowa wpłata na ROZ",
        nip=_NIP_ODBIORCY,
        dokument_id=None,
    )
    assert wplata.zapis_rozrachunkowy_id is not None
    ksiegi_rozrachunki.rozlicz(
        conn,
        rozrachunek_id=roz.rozrachunek_id,
        zapis_id=wplata.zapis_rozrachunkowy_id,
        kwota=Decimal("300.00"),
    )
    assert ksiegi_rozrachunki.rozrachunek(conn, roz.rozrachunek_id).pozostalo == Decimal("315.00")

    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    wysylki: list[httpx.Request] = []
    odpowiedz = _KSeF(_KSEF_NUMERY)

    def _licznik(request: httpx.Request) -> httpx.Response:
        wysylki.append(request)
        return odpowiedz(request)

    with httpx.Client(transport=httpx.MockTransport(_licznik)) as licznik:
        with pytest.raises(KsiegiError) as blad:
            ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
                cfg,
                conn,
                kontekst=kontekst_testowy("korekta ROZ"),
                numer_korygowanej=roz.wystawienie.numer,
                nowe_netto={1: Decimal("900.00")},
                przyczyna="zmniejszenie zamówienia",
                typ_korekty=2,
                data_wystawienia=_DATA_KOREKTY,
                dzisiaj=_DATA_KOREKTY,
                termin_platnosci=_TERMIN,
                http=licznik,
            )
    assert blad.value.kod == "ksiegi.korekta_rozliczona"
    assert numeracja.niedokonczony_szkic(conn, 2027, "FK") is None
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert wysylki == []


def test_korekta_roz_zdejmuje_rozliczenie_zaliczki_przed_glownym(spolka, ksef) -> None:
    """KOR_ROZ: storno pomocniczego (rozliczenie zaliczki) idzie przed głównym, jak w dosyłce. Bez tego
    storno głównego domyka jego rozrachunek, a rozliczenie 500,00 netto zaliczki zostaje osierocone obok
    rozliczenia nowej korekty.

    Ręcznie, ZAL 615,00 zł brutto, ROZ 1000,00 zł netto: jedno rozliczenie zaliczki (500,00) na rozrachunku
    głównego dekretu ROZ, który wynosi 1230,00 - 615,00 + 500,00 = 1115,00. Korekta na 900,00 zł netto: storno
    pomocniczego usuwa rozliczenie zaliczki, a storno głównego domyka stary rozrachunek swoim zapisem na pełne
    1115,00. Gdyby rozliczenie zaliczki zostało, storno domknęłoby tylko 615,00. Nowy dekret (1107,00 - 615,00 +
    500,00 = 992,00) niesie jedno nowe rozliczenie 500,00. Otwarte należności odbiorcy: 992,00 - 500,00 = 492,00.
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    zal_id = zal.wystawienie.faktura_id
    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 1

    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ROZ"),
        numer_korygowanej=roz.wystawienie.numer,
        nowe_netto={1: Decimal("900.00")},
        przyczyna="zmniejszenie zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        http=ksef,
    )

    # Bez wyniku „nie dokończono”: wycofana transakcja też zostawia jedno rozliczenie na starym rozrachunku.
    assert korekta.nie_dokonczono is None

    def rozliczenia(rozrachunek_id: int | None) -> list[tuple[int, int | None]]:
        """Kwota w groszach i dekret, którego storno jest źródłem rozliczenia (`None`: zwykły dekret)."""
        return [
            (int(w[0]), w[1])
            for w in conn.execute(
                "SELECT rr.kwota_grosze, d.storno_do_dekretu_id FROM rozliczenie_rozrachunku AS rr "
                "JOIN zapis AS z ON z.id = rr.zapis_id JOIN dekret AS d ON d.id = z.dekret_id "
                "WHERE rr.rozrachunek_id = ?",
                (rozrachunek_id,),
            )
        ]

    assert rozliczenia(roz.rozrachunek_id) == [(111500, roz.dekret_id)]
    assert rozliczenia(korekta.rozrachunek_id) == [(50000, None)]
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == 2
    zgodnosc = ksiegi_rozrachunki.zgodnosc_z_ksiega(conn, na_dzien=_DATA_KOREKTY, konto_syntetyczne="200")
    assert zgodnosc.saldo_ksiegi == zgodnosc.suma_rozrachunkow == Decimal("492.00")
    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[2]


def test_korekta_roz_bez_terminu_odmawia_przed_numerem(spolka, ksef) -> None:
    """Nowy rozrachunek ROZ wymaga terminu. Brak terminu to odmowa przed numerem i wysyłką:
    nie powstaje ani faktura FK, ani dekret, ani rezerwacja numeru."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    zal_id = zal.wystawienie.faktura_id
    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )
    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta ROZ"),
            numer_korygowanej=roz.wystawienie.numer,
            nowe_netto={1: Decimal("900.00")},
            przyczyna="zmniejszenie zamówienia",
            typ_korekty=2,
            data_wystawienia=_DATA_KOREKTY,
            dzisiaj=_DATA_KOREKTY,
            termin_platnosci=None,
            http=ksef,
        )

    assert blad.value.kod == "ksiegi.termin_niewskazany"
    assert numeracja.niedokonczony_szkic(conn, 2027, "FK") is None
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_korekta_odmawia_przed_numerem_gdy_okres_stornowanego_dekretu_zamkniety(spolka, ksef) -> None:
    """C196#7 i C195#5, korekta: storno zachowuje datę operacji dekretu stornowanego, więc okres tego
    dekretu musi być otwarty PRZED numerem FK. ZAL 615,00 zł wystawiona w 2027, potem okres 2027 zamknięty,
    korekta 10.04.2027 na 500,00 zł. Odmowa `ksiegi.okres_zamkniety` bez rezerwacji numeru i bez KSeF.
    Dotąd numer FK był zużyty, a storno odmawiało dopiero po wysyłce."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=date(2027, 1, 1),
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie"), okres_id=okres.id)
    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta ZAL"),
            numer_korygowanej=zal.wystawienie.numer,
            nowa_kwota_zaplaty=Decimal("500.00"),
            przyczyna="zmniejszenie zaliczki",
            typ_korekty=2,
            data_wystawienia=_DATA_KOREKTY,
            dzisiaj=_DATA_KOREKTY,
            http=ksef,
        )

    assert blad.value.kod == "ksiegi.okres_zamkniety"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert numeracja.niedokonczony_szkic(conn, 2027, "FK") is None


#: Rachunek własny, z którego idą pozycje wyciągu w tych testach (ten sam numer co rachunek VAT w teście dopłaty).
#: Scena spółki zakłada tylko rachunek PL27, więc ten rachunek zakłada helper.
_RACHUNEK_WYCIAGU = "PL61109010140000071219812874"


def _wstaw_pozycje_wyciagu(
    conn, *, kwota: str, data: date, hash_pozycji: str, waluta: str | None = "PLN"
) -> int:
    """Pozycja wyciągu bez dopasowania. Zwrot albo dopłata zaliczki wiąże ją dopiero
    `ksieguj_ruch_zaliczki_z_wyciagu`, więc bank nie ma tu nic do zrobienia. Zwrot i dopłata księgują złote,
    a rachunek bez wpisu w kartotece ma walutę nieznaną (odmowa), więc helper zakłada rachunek z walutą
    (albo ją ustawia). `None` to waluta nieznana: kartoteka nie przyjmuje PLN domyślnie."""
    ma_rachunek = conn.execute(
        "SELECT 1 FROM rachunek_bankowy WHERE iban = ?", (_RACHUNEK_WYCIAGU,)
    ).fetchone()
    if ma_rachunek is None:
        conn.execute(
            "INSERT INTO rachunek_bankowy "
            "(wlasciciel_typ, wlasciciel_nazwa, iban, zrodlo, aktywny, domyslny, waluta) "
            "VALUES ('wlasny', 'Testowa sp. z o.o.', ?, 'recznie', 1, 0, ?)",
            (_RACHUNEK_WYCIAGU, waluta),
        )
    else:
        conn.execute("UPDATE rachunek_bankowy SET waluta = ? WHERE iban = ?", (waluta, _RACHUNEK_WYCIAGU))
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji
        ) VALUES (?, ?, ?, 'Ruch zaliczki', 'wyciag.mt940', 'mt940', ?)
        """,
        (_RACHUNEK_WYCIAGU, data.isoformat(), kwota, hash_pozycji),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def test_zwrot_nadplaty_zaliczki_z_wyciagu_po_korekcie(spolka, ksef) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł: wpłata 1230 - stan 615 = nadpłata 615,00 zł do zwrotu.
    Przed zwrotem: 130 = +1230; 201 = -1115; 221 = -115 (jak w test_korekta_zal_storno_i_nowa_wplata...).
    Zwrot z wyciągu (wypłata -615,00, 12.04.2027): Wn 201 615 / Ma 130 615.
    Po zwrocie: 130 = +615; 201 = -500 (netto zaliczki czeka na ROZ); 221 = -115.
    Kolejny zwrot 0,01 zł odmawia: nadpłata 0,00, kod ksiegi.zaliczka_zwrot_ponad_nadplate, zero nowych dekretów.
    Korekta (KOR_ZAL) wskazuje tę samą zaliczkę przez łańcuch: zwrot wpisuje się na korzeń ZAL."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("615.00"),
        przyczyna="zmniejszenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji="zwrot-615")

    ruch = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zwrot zaliczki"),
        pozycja_id=pozycja_id,
        faktura_id=zal.wystawienie.faktura_id,
    )

    assert ruch.rodzaj == "zwrot"
    assert ruch.kwota == Decimal("615.00")
    assert ruch.faktura_id == zal.wystawienie.faktura_id
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("-500.00")
    assert _saldo(conn, "221") == Decimal("-115.00")
    _sprawdz_bilans(conn)

    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    drugi = _wstaw_pozycje_wyciagu(conn, kwota="-0.01", data=date(2027, 4, 12), hash_pozycji="zwrot-001")
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwrot zaliczki"),
            pozycja_id=drugi,
            faktura_id=korekta.wystawienie.faktura_id,
        )
    assert blad.value.kod == "ksiegi.zaliczka_zwrot_ponad_nadplate"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert _saldo(conn, "130") == Decimal("615.00")


def test_doplata_z_wyciagu_nie_jest_wplata_bez_faktury_po_zaksiegowaniu(spolka, ksef) -> None:
    """Dopłata 615,00 zł z wyciągu (12.04.2027), zaksięgowana ruchem zaliczki, nie zostaje na liście wpłat bez faktury
    ani wśród pozycji bez faktury dla propozycji. Przed zaksięgowaniem obie listy ją pokazują, więc asercja nie jest pusta."""
    from eliczydlo.bank import reguly, rozrachunki

    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("1230.00"),
        przyczyna="podwyższenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        przyczyna_od_wystawienia=False,
        data_przyczyny=_DATA_KOREKTY,
        http=ksef,
    )
    dzien = date(2027, 4, 12)
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="615.00", data=dzien, hash_pozycji="doplata-lista-615")

    def wplaty_bez_faktury_raportu() -> set[int]:
        return {w.pozycja_id for w in rozrachunki.zbuduj_raport(conn, dzien).wplaty_bez_faktury}

    def pozycje_bez_faktury_propozycji() -> set[int]:
        return {int(w["id"]) for w in reguly._pozycje_bez_faktury(conn, okres=None)}

    assert pozycja_id in wplaty_bez_faktury_raportu()
    assert pozycja_id in pozycje_bez_faktury_propozycji()

    ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dopłata zaliczki"),
        pozycja_id=pozycja_id,
        faktura_id=korekta.wystawienie.faktura_id,
    )

    assert pozycja_id not in wplaty_bez_faktury_raportu()
    assert pozycja_id not in pozycje_bez_faktury_propozycji()


def test_doplata_do_zaliczki_z_wyciagu_po_podwyzszeniu_korekta(spolka, ksef) -> None:
    """ZAL 615,00 zł (wpłata 615, 201 = -500, 221 = -115). Korekta podwyższa zaliczkę do 1230,00 zł
    (VAT 230,00): storno 221 115 i nowe 221 230, 201 = -385 (wpłata 615 minus VAT 230), 130 = +615.
    Niedopłata 1230 - 615 = 615,00 zł. Dopłata z wyciągu (wpływ +615,00, 12.04.2027): Wn 130 615 / Ma 201 615.
    Po dopłacie: 130 = +1230; 201 = -1000 (netto); 221 = -230. Kolejny wpływ 0,01 zł odmawia
    (ksiegi.zaliczka_doplata_ponad_niedoplate): niedopłaty nie ma."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("1230.00"),
        przyczyna="podwyższenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        przyczyna_od_wystawienia=False,
        data_przyczyny=_DATA_KOREKTY,
        http=ksef,
    )
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("-385.00")
    assert _saldo(conn, "221") == Decimal("-230.00")

    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="615.00", data=date(2027, 4, 12), hash_pozycji="doplata-615")
    ruch = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dopłata zaliczki"),
        pozycja_id=pozycja_id,
        faktura_id=korekta.wystawienie.faktura_id,
    )

    assert ruch.rodzaj == "doplata"
    assert ruch.kwota == Decimal("615.00")
    assert ruch.faktura_id == zal.wystawienie.faktura_id
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1000.00")
    assert _saldo(conn, "221") == Decimal("-230.00")
    _sprawdz_bilans(conn)

    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    drugi = _wstaw_pozycje_wyciagu(conn, kwota="0.01", data=date(2027, 4, 12), hash_pozycji="doplata-001")
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg,
            conn,
            kontekst=kontekst_testowy("dopłata zaliczki"),
            pozycja_id=drugi,
            faktura_id=zal.wystawienie.faktura_id,
        )
    assert blad.value.kod == "ksiegi.zaliczka_doplata_ponad_niedoplate"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert _saldo(conn, "130") == Decimal("1230.00")


def test_korekta_zal_do_zera_zwraca_cala_zaliczke_bez_nowego_dekretu(spolka, ksef) -> None:
    """ZAL 1230,00 zł brutto (netto 1000,00, K_P 230,00), korekta KOR_ZAL do 0,00 zł (TypKorekty=2, 10.04.2027).

    Ręcznie: wpłata Wn 130 1230 / Ma 201 1230 zostaje, bo pieniądze są na rachunku. Storno faktury zaliczkowej
      Ma 201 230 / Wn 221 230 zdejmuje ją w całości. Nowego dekretu nie ma: zaliczka 0,00 nie niesie zapisów.
    Salda po korekcie: 130 = +1230; 201 = −1230 (cała wpłata to zobowiązanie wobec nabywcy do zwrotu z wyciągu);
      221 = 0; 700 = 0.
    Rejestr VAT: korekta niesie różnicę 0 − 1230: netto −1000,00, VAT −230,00, okres 2027-04.
    XML: P_15ZK = 1230,00 (kwota przed korektą), P_15 = −1230,00 (różnica brutto).
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    assert _saldo(conn, "221") == Decimal("-230.00")

    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL do zera"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("0.00"),
        przyczyna="odstąpienie od zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )

    assert korekta.wystawienie.numer.startswith("FK/2027/")
    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[1]
    assert korekta.dekret_id is None
    assert korekta.rozrachunek_id is None
    assert korekta.dekrety_dodatkowe == ()
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1230.00")
    assert _saldo(conn, "221") == Decimal("0")
    assert _saldo(conn, "700") == Decimal("0")
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == (
        "2027-04", Decimal("-1000.00"), Decimal("-230.00"),
    )
    _sprawdz_bilans(conn)

    xml = korekta.wystawienie.sciezka_xml.read_bytes()
    assert etree.fromstring(xml).findtext(".//f:RodzajFaktury", namespaces=_NS) == "KOR_ZAL"
    assert etree.fromstring(xml).findtext(".//f:P_15ZK", namespaces=_NS) == "1230.00"
    assert etree.fromstring(xml).findtext(".//f:P_15", namespaces=_NS) == "-1230.00"


def test_roz_po_zerowej_zaliczce_bez_dekretu_rozliczenia(spolka, ksef) -> None:
    """ZAL 1230,00 zł skorygowana do 0,00 zł, potem ROZ na 1000,00 zł netto z terminem 20.04.2027.

    Ręcznie: zamówienie 1000 netto, VAT 230, brutto 1230. Zaliczka 0,00 nie ma netto do odjęcia, więc ROZ
      ma do zapłaty 1230,00 zł. Dekret sprzedaży Wn 200.NIP 1230 / Ma 700 1000 / Ma 221 230. Dekretu rozliczenia
      zaliczki nie ma, bo zero nie niesie zapisów, a rozrachunek 1230 zostaje otwarty.
    Salda po ROZ: 130 = +1230 (wpłata zostaje); 201 = −1230 (zobowiązanie wobec nabywcy); 221 = −230;
      700 = −1000; 200.NIP = +1230. Razem zero.
    Rejestr VAT ROZ: netto 1000,00, VAT 230,00, okres 2027-04 (data wystawienia ROZ 05.04.2027).
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    zal_id = zal.wystawienie.faktura_id
    ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL do zera"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("0.00"),
        przyczyna="odstąpienie od zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )

    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )

    assert roz.wystawienie.nr_ksef == _KSEF_NUMERY[2]
    assert roz.dekret_id is not None
    assert roz.rozrachunek_id is not None
    assert roz.dekrety_dodatkowe == ()
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1230.00")
    assert _saldo(conn, "221") == Decimal("-230.00")
    assert _saldo(conn, "700") == Decimal("-1000.00")
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("1230.00")
    assert ksiegi_rozrachunki.rozrachunek(conn, roz.rozrachunek_id).pozostalo == Decimal("1230.00")
    assert _wiersz_rejestru_vat(conn, roz.wystawienie.faktura_id) == (
        "2027-04", Decimal("1000.00"), Decimal("230.00"),
    )
    _sprawdz_bilans(conn)


def test_korekta_roz_po_zerowej_zaliczce_bez_dekretu_pomocniczego(spolka, ksef) -> None:
    """ZAL 1230,00 zł skorygowana do 0,00 zł, ROZ na 1000,00 zł netto (termin 20.04.2027), potem korekta ROZ
    na 900,00 zł netto (TypKorekty=2, 10.04.2027).

    Ręcznie: korekta ROZ bez zaliczki do odjęcia. Zamówienie 900 netto, VAT 207, brutto 1107.
      Storno odwraca dekret ROZ w całości (Ma 700 1000, Ma 221 230, Wn 200.NIP 1230). Nowy dekret:
      Wn 200.NIP 1107 / Ma 700 900 / Ma 221 207. Dekretu rozliczenia nie było przed ani nie ma po korekcie.
    Salda po korekcie: 130 = +1230; 201 = −1230; 221 = −207; 700 = −900; 200.NIP = +1107. Razem zero.
    Rejestr VAT korekty: netto 900 − 1000 = −100,00; VAT 207 − 230 = −23,00; okres 2027-04.
    Brak dekretu pomocniczego przy zerowej zaliczce to prawidłowy stan, nie zgubiony dekret.
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    zal_id = zal.wystawienie.faktura_id
    ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL do zera"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("0.00"),
        przyczyna="odstąpienie od zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )

    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ROZ"),
        numer_korygowanej=roz.wystawienie.numer,
        nowe_netto={1: Decimal("900.00")},
        przyczyna="zmniejszenie zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        http=ksef,
    )

    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[3]
    assert korekta.dekret_id is not None
    assert korekta.dekret_id != roz.dekret_id
    assert korekta.rozrachunek_id is not None
    assert korekta.dekrety_dodatkowe == ()
    assert ksiegi_rozrachunki.rozrachunek(conn, roz.rozrachunek_id).rozliczony
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1230.00")
    assert _saldo(conn, "221") == Decimal("-207.00")
    assert _saldo(conn, "700") == Decimal("-900.00")
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("1107.00")
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == (
        "2027-04", Decimal("-100.00"), Decimal("-23.00"),
    )
    _sprawdz_bilans(conn)


def _ustal_polityke(conn) -> None:
    """Polityka rachunkowości potrzebna, by okres dało się zamknąć (te same wartości co w teście zamknięcia)."""
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=date(2027, 1, 1),
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )


def test_faktura_po_zwyklej_korekcie_nie_jest_niezaksiegowana_i_nie_blokuje_zamkniecia(spolka, ksef) -> None:
    """Zwykła korekta stornuje dekret faktury i księguje nowy na dokumencie korekty. Faktura pierwotna ma wtedy tylko
    dekret stornowany, a to nie jest brak dekretu: stan po korekcie niesie dekret korekty.

    FV 1000,00 zł netto z 10.03.2027, korekta z 10.04.2027 na 900,00 zł (TypKorekty=2). Lista niezaksięgowanych
    jest pusta, więc zamknięcie okresu przechodzi.
    """
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("900.00")},
        przyczyna="rabat",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    assert korekta.dekret_id is not None
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []

    _ustal_polityke(conn)
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie"), okres_id=okres.id)
    assert uslugi_ksiegi.okresy(conn)[0].status == "zamkniety"


def test_korekta_zal_do_zera_nie_jest_niezaksiegowana_i_nie_blokuje_zamkniecia(spolka, ksef) -> None:
    """F1: korekta ZAL do 0,00 nie ma dekretu z definicji, więc ani ona, ani zaliczka nie są brakiem dekretu.

    ZAL 1230,00 zł z 10.03.2027, korekta do 0,00 z 10.04.2027. Dekret zaliczki stornowany, rejestr VAT korekty
    niesie różnicę (netto −1000,00, VAT −230,00). Lista niezaksięgowanych jest pusta, więc zamknięcie roku,
    które odmawia przy takim wpisie, przechodzi.
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL do zera"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("0.00"),
        przyczyna="odstąpienie od zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    assert korekta.dekret_id is None
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == (
        "2027-04", Decimal("-1000.00"), Decimal("-230.00"),
    )
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []

    _ustal_polityke(conn)
    okres = uslugi_ksiegi.okresy(conn)[0]
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie"), okres_id=okres.id)
    assert uslugi_ksiegi.okresy(conn)[0].status == "zamkniety"


def test_reczne_dekretowanie_korekty_zaliczki_do_zera_odmawia_bez_zapisu(spolka, ksef) -> None:
    """F1: `ksiegi dekret sprzedaz` na korekcie ZAL do 0,00 to odmowa przed zapisem. Dekret takiej FK
    kwotowałby to samo drugi raz (storno zaliczki i wiersz rejestru już to ujmują)."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL do zera"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("0.00"),
        przyczyna="odstąpienie od zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    zapisy_przed = conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("ręczne dekretowanie korekty"),
            faktura_id=korekta.wystawienie.faktura_id,
            termin=_TERMIN,
        )

    assert blad.value.kod == "ksiegi.korekta_do_zera"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == zapisy_przed
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []


def test_zwykla_faktura_bez_dekretu_zostaje_na_liscie_niezaksiegowanych(spolka, ksef) -> None:
    """F1, wyjątek jest wąski: zwykła FV bez dekretu i bez wiersza rejestru ma brak dekretu i brak rejestru,
    więc dalej jest na liście i blokuje zamknięcie. Wystawiona samym `faktury_wystaw.wystaw`, bez kroku dekretacji."""
    cfg, conn = spolka
    fv = faktury_wystaw.wystaw(
        cfg, conn, _fv_spolki, rok=2027, nabywca_nip=_NIP_ODBIORCY, http=ksef,
    )
    [brak] = [f for f in ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) if f.faktura_id == fv.faktura_id]
    assert (brak.brak_kpir, brak.brak_rejestru_vat) == (True, True)


def test_korekta_fv_do_zera_zwraca_cala_fakture_bez_nowego_dekretu(spolka, ksef) -> None:
    """F5: korekta FV do 0,00 w spółce zwraca całą fakturę: storno dekretu, bez nowego dekretu i bez wpisu na liście.
    Dotąd zrywała się dopiero po wysyłce do KSeF (`ksiegi.dekret_pusty`), bo pusty dekret nie przechodził przez pre-check.

    Ręcznie: FV 1000,00 zł netto, VAT 230,00, brutto 1230,00 z 10.03.2027. Dekret Wn 200.NIP 1230 / Ma 700 1000 / Ma 221 230.
    Korekta do 0,00 z 10.04.2027 (TypKorekty=2): storno tego dekretu, nowego nie ma.
    Salda po korekcie: 200.NIP = 0; 700 = 0; 221 = 0. Rejestr VAT korekty: netto 0 − 1000 = −1000,00, VAT −230,00, 2027-04.
    """
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("1230.00")

    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV do zera"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("0.00")},
        przyczyna="odstąpienie od umowy",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )

    assert korekta.dekret_id is None
    assert korekta.rozrachunek_id is None
    assert korekta.dekrety_dodatkowe == ()
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("0")
    assert _saldo(conn, "700") == Decimal("0")
    assert _saldo(conn, "221") == Decimal("0")
    assert _wiersz_rejestru_vat(conn, korekta.wystawienie.faktura_id) == (
        "2027-04", Decimal("-1000.00"), Decimal("-230.00"),
    )
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []
    _sprawdz_bilans(conn)


def test_korekta_roz_do_zera_odmawia_przed_numerem(spolka, ksef) -> None:
    """F5, druga gałąź: korekta ROZ do 0,00 nie ma wyjścia w księgach, bo po odjęciu zaliczek nic nie zostaje do zapłaty.
    Zaliczka 615,00 zł z zamówienia 1230,00 zł, więc sam ROZ (615,00 zł) powstaje, a odmowa korekty pada w budowie treści,
    przed rezerwacją numeru i wysyłką do KSeF, i nic nie zostaje zapisane."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    zal_id = zal.wystawienie.faktura_id
    roz = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )
    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(FakturyError) as blad:
        ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta ROZ do zera"),
            numer_korygowanej=roz.wystawienie.numer,
            nowe_netto={1: Decimal("0.00")},
            przyczyna="odstąpienie od umowy",
            typ_korekty=2,
            data_wystawienia=_DATA_KOREKTY,
            termin_platnosci=_TERMIN,
            dzisiaj=_DATA_KOREKTY,
            http=ksef,
        )

    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def _roz_z_zaliczka_1107(cfg, conn, ksef):
    """ZAL 1107,00 zł brutto (900,00 zł netto) z zamówienia 1230,00 zł brutto, a ROZ na pozostałe 123,00 zł."""
    zal = _wystaw_zal(cfg, conn, ksef, "1107.00")
    zal_id = zal.wystawienie.faktura_id
    return ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
        kontekst=kontekst_testowy("wystawienie ROZ"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
        http=ksef,
    )


def test_korekta_roz_z_rabatem_wiekszym_niz_reszta_mowi_co_zrobic(spolka, ksef) -> None:
    """ROZ 123,00 zł przy zaliczce 1107,00 zł brutto. Korekta na 800,00 zł netto daje 984,00 zł brutto, więc
    zaliczka jest o 123,00 zł większa od zamówienia po korekcie. Odmowa ma wskazać korektę w KSeF poza programem
    i zwrot 123,00 zł. Nic nie zostaje zapisane, numer FK się nie zużywa."""
    cfg, conn = spolka
    roz = _roz_z_zaliczka_1107(cfg, conn, ksef)
    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]

    with pytest.raises(FakturyError) as blad:
        ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta ROZ z rabatem"),
            numer_korygowanej=roz.wystawienie.numer,
            nowe_netto={1: Decimal("800.00")},
            przyczyna="rabat po ustaleniu ceny",
            typ_korekty=2,
            data_wystawienia=_DATA_KOREKTY,
            termin_platnosci=_TERMIN,
            dzisiaj=_DATA_KOREKTY,
            http=ksef,
        )

    komunikat = str(blad.value)
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "w KSeF poza programem" in komunikat
    assert "123,00 zł brutto" in komunikat
    assert "zwróć nabywcy" in komunikat
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed


def test_korekta_roz_do_zera_bez_nadplaty_mowi_droge_bez_zwrotu(spolka, ksef) -> None:
    """ROZ 123,00 zł przy zaliczce 1107,00 zł brutto. Korekta na 900,00 zł netto daje 1107,00 zł brutto, reszta 0,00.
    Odmowa ma drogę przez KSeF, ale nie mówi o zwrocie zaliczki, bo zaliczka równa się zamówieniu po korekcie."""
    cfg, conn = spolka
    roz = _roz_z_zaliczka_1107(cfg, conn, ksef)

    with pytest.raises(FakturyError) as blad:
        ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            kontekst=kontekst_testowy("korekta ROZ do zera bez nadpłaty"),
            numer_korygowanej=roz.wystawienie.numer,
            nowe_netto={1: Decimal("900.00")},
            przyczyna="rabat po ustaleniu ceny",
            typ_korekty=2,
            data_wystawienia=_DATA_KOREKTY,
            termin_platnosci=_TERMIN,
            dzisiaj=_DATA_KOREKTY,
            http=ksef,
        )

    komunikat = str(blad.value)
    assert blad.value.kod == "faktury.korekta_niedozwolona"
    assert "w KSeF poza programem" in komunikat
    assert "zwróć nabywcy" not in komunikat


def test_zwrot_nadplaty_zaliczki_mpp_liczy_cala_wplate(spolka, ksef) -> None:
    """ZAL 1230,00 zł wpłacona w MPP: Wn 131 230 (VAT) i Wn 130 1000 (reszta), Ma 201 1230. Korekta na 615,00 zł
    daje nadpłatę 615,00 zł. Zwrot 615,00 zł z rachunku bieżącego odchodzi, bo nadpłatę liczy się z całej
    wpłaty, a nie z samej części na 130. Bez ujęcia 131 w `nadplata_zaliczki` nadpłata wyszłaby 1000 - 615 = 385
    i zwrot by odmawia.

    Ręcznie po zwrocie: 130 = 1000 - 615 = 385; 131 = 230; 201 = -1115 + 615 = -500; 221 = -115.
    """
    cfg, conn = spolka
    zal = klienci_polecenia.wystaw_zaliczke_lub_rozliczenie(
        cfg,
        conn,
        lambda numer: _zal(numer, "1230.00"),
        kontekst=kontekst_testowy("wystawienie ZAL"),
        rodzaj="ZAL",
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        zaliczka=_zal("X", "1230.00").zaliczka,
        forma_zaplaty="mpp",
        tryb="online",
        http=ksef,
    )
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("615.00"),
        przyczyna="zmniejszenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji="zwrot-mpp-615")

    ruch = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zwrot zaliczki"),
        pozycja_id=pozycja_id,
        faktura_id=korekta.wystawienie.faktura_id,
    )

    assert ruch.rodzaj == "zwrot"
    assert _saldo(conn, "130") == Decimal("385.00")
    assert _saldo(conn, "131") == Decimal("230.00")
    assert _saldo(conn, "201") == Decimal("-500.00")
    assert _saldo(conn, "221") == Decimal("-115.00")
    _sprawdz_bilans(conn)


def test_doplata_z_wyciagu_na_rachunku_vat_ksieguje_131(spolka, ksef) -> None:
    """Wyciąg z rachunku, który wniosek o przekazanie środków z rachunku VAT podał jako rachunek VAT, księguje
    dopłatę na konto 131, a nie na 130. Numer w kartotece jest w innej postaci (spacje, prefiks PL), więc
    test sprawdza też normalizację.

    Ręcznie: ZAL 615,00 wpłacona na 130 (130 = +615, 201 = -500, 221 = -115). Korekta na 1230,00 zostawia
    niedopłatę 615,00 (201 = -385, 221 = -230). Dopłata 615,00 z wyciągu rachunku VAT: Wn 131 615 / Ma 201 615.
    Po dopłacie: 130 = +615, 131 = +615, 201 = -1000, 221 = -230.
    Bez poprawki dopłata idzie na 130, więc 131 = 0 i test pada.
    """
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("1230.00"),
        przyczyna="podwyższenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        przyczyna_od_wystawienia=False,
        data_przyczyny=_DATA_KOREKTY,
        http=ksef,
    )
    conn.execute(
        "INSERT INTO wniosek_rachunek_vat (rachunek_vat, rachunek_docelowy, kwota, data_zlozenia) VALUES (?, ?, ?, ?)",
        ("61 1090 1014 0000 0712 1981 2874", "PL27114020040000300201355387", "615.00", "2027-04-01"),
    )
    conn.commit()

    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="615.00", data=date(2027, 4, 12), hash_pozycji="doplata-vat-615")
    ruch = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dopłata zaliczki z rachunku VAT"),
        pozycja_id=pozycja_id,
        faktura_id=korekta.wystawienie.faktura_id,
    )

    assert ruch.rodzaj == "doplata"
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "131") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("-1000.00")
    _sprawdz_bilans(conn)


def test_doplata_z_rachunku_oznaczonego_w_kartotece_ksieguje_131_bez_wniosku(spolka, ksef) -> None:
    """Ten sam ruch co wyżej, ale rachunek jest oznaczony jako rachunek VAT w kartotece i nie ma żadnego wniosku o
    przekazanie środków. Flaga z kartoteki wystarcza, żeby dopłata poszła na 131.

    Ręcznie: ZAL 615,00 na 130, korekta na 1230,00 zostawia niedopłatę 615,00. Dopłata 615,00 z wyciągu:
    Wn 131 615 / Ma 201 615. Po dopłacie: 130 = +615, 131 = +615, 201 = -1000, 221 = -230.
    Bez poprawki flaga nie jest czytana, dopłata idzie na 130 i 131 = 0."""
    from eliczydlo.bank import rachunki as bank_rachunki

    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "615.00")
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("1230.00"),
        przyczyna="podwyzszenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        przyczyna_od_wystawienia=False,
        data_przyczyny=_DATA_KOREKTY,
        http=ksef,
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="615.00", data=date(2027, 4, 12), hash_pozycji="doplata-flaga-vat-615")
    rachunek_id = conn.execute("SELECT id FROM rachunek_bankowy WHERE iban = ?", (_RACHUNEK_WYCIAGU,)).fetchone()[0]
    bank_rachunki.ustaw_rachunek_vat(conn, rachunek_id, True)

    ruch = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dopłata zaliczki z rachunku oznaczonego VAT"),
        pozycja_id=pozycja_id,
        faktura_id=korekta.wystawienie.faktura_id,
    )

    assert ruch.rodzaj == "doplata"
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "131") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("-1000.00")
    _sprawdz_bilans(conn)


def _korekta_do_615(cfg, conn, http, zal):
    return ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta ZAL"),
        numer_korygowanej=zal.wystawienie.numer,
        nowa_kwota_zaplaty=Decimal("615.00"),
        przyczyna="zmniejszenie zaliczki",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        dzisiaj=_DATA_KOREKTY,
        http=http,
    )


@pytest.mark.parametrize("waluta", ["EUR", None])
def test_zwrot_z_rachunku_bez_zlotych_odmawia_i_niczego_nie_zapisuje(spolka, ksef, waluta) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł: nadpłata 615,00 zł, więc zwrot 615,00 by się zmieścił. Rachunek
    w EUR (albo waluta nieznana w kartotece) daje kwotę, której program nie umie księgować jako złote. Odmowa
    przed dekretem: 130 = +1230 bez zmian, zero nowych dekretów i wierszy `zaliczka_ruch_wyciagu`.
    Bez poprawki zwrot przechodzi, więc test jest czerwony."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    _korekta_do_615(cfg, conn, ksef, zal)
    pozycja_id = _wstaw_pozycje_wyciagu(
        conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji=f"zwrot-waluta-{waluta}", waluta=waluta
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwrot zaliczki z waluty"),
            pozycja_id=pozycja_id,
            faktura_id=zal.wystawienie.faktura_id,
        )

    assert blad.value.kod == "ksiegi.zaliczka_waluta_nie_pln"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_ruch_wyciagu").fetchone()[0] == 0
    assert _saldo(conn, "130") == Decimal("1230.00")


@pytest.mark.parametrize("droga", ["uslugi", "dziennik"])
def test_storno_zwrotu_zdejmuje_wiersz_i_pozycja_idzie_do_innej_zaliczki(spolka, droga) -> None:
    """Ten sam zwrot na dwie zaliczki. ZAL 1 1230,00 zł, korekta na 615,00 zł: nadpłata 615,00. Zwrot -615,00 z
    wyciągu (12.04.2027): 130 = +615, 201 = -500, nadpłata ZAL 1 = 0.
    Storno dekretu zwrotu idzie jedną z dwóch dróg: `uslugi.ksiegi.stornuj_dekret` (CLI, okno, strona) albo
    najniższa warstwa `ksiegi.dziennik.stornuj_czerwonym`. Obie zdejmują wiersz `zaliczka_ruch_wyciagu` i zostawiają
    ślad w dzienniku. Wtedy 130 = +1230, 201 = -1115, nadpłata ZAL 1 = 615,00, a pozycja jest wolna.
    ZAL 2 1230,00 zł z korektą na 615,00 zł ma nadpłatę 615,00; ta sama pozycja zwraca 615,00 na ZAL 2:
    nadpłata ZAL 2 = 0, ZAL 1 = 615,00. Bez zdjęcia wiersza drugie przypisanie pada na `ksiegi.pozycja_uzyta`."""
    cfg, conn = spolka
    with httpx.Client(transport=httpx.MockTransport(_KSeF(_KSEF_NUMERY))) as ksef4:
        zal1 = _wystaw_zal(cfg, conn, ksef4, "1230.00")
        _korekta_do_615(cfg, conn, ksef4, zal1)
        pozycja_id = _wstaw_pozycje_wyciagu(
            conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji="zwrot-storno-615"
        )
        zwrot = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwrot zaliczki"),
            pozycja_id=pozycja_id,
            faktura_id=zal1.wystawienie.faktura_id,
        )
        assert zwrot.rodzaj == "zwrot"

        if droga == "uslugi":
            uslugi_ksiegi.stornuj_dekret(
                conn,
                kontekst=kontekst_testowy("storno zwrotu zaliczki"),
                dekret_id=zwrot.dekret_id,
                data_zaksiegowania=date(2027, 4, 13),
                opis="Storno zwrotu zaliczki z wyciągu",
            )
        else:
            ksiegi_dziennik.stornuj_czerwonym(
                conn,
                dekret_id=zwrot.dekret_id,
                data_zaksiegowania=date(2027, 4, 13),
                opis="Storno zwrotu zaliczki z wyciągu",
            )

        assert conn.execute("SELECT COUNT(*) FROM zaliczka_ruch_wyciagu").fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zaliczka_ruch_wyciagu_storno'"
            ).fetchone()[0]
            == 1
        )
        assert ksiegi_dokumenty.nadplata_zaliczki(conn, zal1.wystawienie.faktura_id) == Decimal("615.00")
        assert _saldo(conn, "130") == Decimal("1230.00")
        assert _saldo(conn, "201") == Decimal("-1115.00")

        zal2 = _wystaw_zal(cfg, conn, ksef4, "1230.00")
        _korekta_do_615(cfg, conn, ksef4, zal2)
        drugi = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwrot zaliczki do innej"),
            pozycja_id=pozycja_id,
            faktura_id=zal2.wystawienie.faktura_id,
        )

        assert drugi.faktura_id == zal2.wystawienie.faktura_id
        assert drugi.kwota == Decimal("615.00")
        assert ksiegi_dokumenty.nadplata_zaliczki(conn, zal2.wystawienie.faktura_id) == Decimal("0.00")
        assert ksiegi_dokumenty.nadplata_zaliczki(conn, zal1.wystawienie.faktura_id) == Decimal("615.00")
        _sprawdz_bilans(conn)


def test_ruch_po_stornie_zastepuje_stary_wiersz_i_nie_liczy_go_dwa_razy(spolka, ksef) -> None:
    """E-1: ZAL 1230,00 zł, korekta na 615,00 zł. Zwrot -615,00 z wyciągu (12.04.2027): nadpłata 0, 130 = +615, 201 = -500.
    Storno zwrotu zdejmuje wiersz: nadpłata 615,00, 130 = +1230, 201 = -1115.
    Wiersz z dekretem stornowanym zostaje w bazie tak, jak zostawiał go storno sprzed zdjęcia ruchu w `1ec57cb9e`
    (wstawiony tu ręcznie po stornie). Taki wiersz nie liczy się do nadpłaty, ale zajmuje klucz pozycji. Ponowny zwrot
    z tej samej pozycji zastępuje go: nadpłata 0, 130 = +615, 201 = -500, jeden wiersz z nowym dekretem i jeden wpis
    `zaliczka_ruch_wyciagu_zastapienie` z dekretem starego wiersza. Bez zastąpienia ponowny zwrot pada IntegrityError."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    _korekta_do_615(cfg, conn, ksef, zal)
    faktura_id = zal.wystawienie.faktura_id
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji="zwrot-zastap-615")
    zwrot = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("zwrot zaliczki"), pozycja_id=pozycja_id, faktura_id=faktura_id
    )
    assert ksiegi_dokumenty.nadplata_zaliczki(conn, faktura_id) == Decimal("0")
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("-500.00")

    ksiegi_dziennik.stornuj_czerwonym(
        conn, dekret_id=zwrot.dekret_id, data_zaksiegowania=date(2027, 4, 13), opis="Storno zwrotu zaliczki z wyciągu"
    )
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_ruch_wyciagu").fetchone()[0] == 0
    assert ksiegi_dokumenty.nadplata_zaliczki(conn, faktura_id) == Decimal("615.00")
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1115.00")

    conn.execute(
        "INSERT INTO zaliczka_ruch_wyciagu (pozycja_id, dekret_id, faktura_id, rodzaj, kwota_grosze) "
        "VALUES (?, ?, ?, 'zwrot', 61500)",
        (pozycja_id, zwrot.dekret_id, faktura_id),
    )
    assert ksiegi_dokumenty.nadplata_zaliczki(conn, faktura_id) == Decimal("615.00")

    ponowny = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("zwrot zaliczki ponownie"), pozycja_id=pozycja_id, faktura_id=faktura_id
    )
    assert ponowny.rodzaj == "zwrot"
    assert ponowny.dekret_id != zwrot.dekret_id
    assert ksiegi_dokumenty.nadplata_zaliczki(conn, faktura_id) == Decimal("0")
    assert _saldo(conn, "130") == Decimal("615.00")
    assert _saldo(conn, "201") == Decimal("-500.00")
    _wn_rowna_ma(conn)
    assert [tuple(w) for w in conn.execute("SELECT pozycja_id, dekret_id FROM zaliczka_ruch_wyciagu")] == [
        (pozycja_id, ponowny.dekret_id)
    ]
    wpisy = conn.execute(
        "SELECT encja_id, dane_przed FROM dziennik_zdarzen WHERE operacja = 'zaliczka_ruch_wyciagu_zastapienie'"
    ).fetchall()
    assert len(wpisy) == 1
    assert wpisy[0][0] == pozycja_id
    assert json.loads(wpisy[0][1])["dekret_id"] == zwrot.dekret_id


def test_ponowny_ruch_przy_czynnym_dekrecie_odmawia_i_nic_nie_zmienia(spolka, ksef) -> None:
    """E-1, druga połowa: zwrot z czynnym dekretem nie księguje się drugi raz z tej samej pozycji. Odmowa
    `ksiegi.pozycja_uzyta` pada przed dekretem: jeden wiersz z tym samym dekretem, zero nowych dekretów, zero wpisów
    zastąpienia, nadpłata nadal 0."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    _korekta_do_615(cfg, conn, ksef, zal)
    faktura_id = zal.wystawienie.faktura_id
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji="zwrot-odmowa-615")
    zwrot = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("zwrot zaliczki"), pozycja_id=pozycja_id, faktura_id=faktura_id
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg, conn, kontekst=kontekst_testowy("zwrot zaliczki drugi raz"), pozycja_id=pozycja_id, faktura_id=faktura_id
        )

    assert blad.value.kod == "ksiegi.pozycja_uzyta"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
    assert [tuple(w) for w in conn.execute("SELECT pozycja_id, dekret_id FROM zaliczka_ruch_wyciagu")] == [
        (pozycja_id, zwrot.dekret_id)
    ]
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'zaliczka_ruch_wyciagu_zastapienie'"
        ).fetchone()[0]
        == 0
    )
    assert ksiegi_dokumenty.nadplata_zaliczki(conn, faktura_id) == Decimal("0")


def test_ruch_zaliczki_blokuje_przypisanie_do_faktury_do_storna(spolka, ksef) -> None:
    """E-3: ZAL 1230,00 zł, korekta na 615,00 zł, zwrot -615,00 z wyciągu (12.04.2027) z czynnym dekretem. Przypisanie tej
    pozycji do faktury odmawia `bank.pozycja_juz_rozstrzygnieta` przed zapisem: bez przypisania, bez wiersza
    przydziału, jeden wiersz ruchu. Po stornie dekretu zwrotu wiersz ruchu znika i `sprawdz_niezajeta`, czyli ta sama
    blokada, którą przechodzi każde rozstrzygnięcie, przestaje odmawiać."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    _korekta_do_615(cfg, conn, ksef, zal)
    faktura_id = zal.wystawienie.faktura_id
    pozycja_id = _wstaw_pozycje_wyciagu(
        conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji="zwrot-blokuje-przypisanie"
    )
    zwrot = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("zwrot zaliczki"), pozycja_id=pozycja_id, faktura_id=faktura_id
    )

    with pytest.raises(BankError) as blad:
        bank_dopasowanie.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ="sprzedaz")

    assert blad.value.kod == "bank.pozycja_juz_rozstrzygnieta"
    assert "ruch zaliczki" in str(blad.value)
    assert tuple(
        conn.execute(
            "SELECT faktura_sprzedazy_id, faktura_zakupu_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
        ).fetchone()
    ) == (None, None)
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie").fetchone()[0] == 0
    assert [tuple(w) for w in conn.execute("SELECT pozycja_id, dekret_id FROM zaliczka_ruch_wyciagu")] == [
        (pozycja_id, zwrot.dekret_id)
    ]

    ksiegi_dziennik.stornuj_czerwonym(
        conn, dekret_id=zwrot.dekret_id, data_zaksiegowania=date(2027, 4, 13), opis="Storno zwrotu zaliczki z wyciągu"
    )
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_ruch_wyciagu").fetchone()[0] == 0
    assert bank_dopasowanie.sprawdz_niezajeta(conn, pozycja_id) is None


@pytest.mark.parametrize("decyzja", ["zatwierdzona", "odrzucona"])
def test_zwrot_zaliczki_z_decyzja_banku_podatku_rozstrzyga_pozycje_i_odmawia_tylko_zatwierdzonej(
    spolka, ksef, decyzja
) -> None:
    """Przelew -615,00 zł zatwierdzony w banku jako podatek to wpłata podatku, a nie zwrot zaliczki: zwrot odmawia
    `ksiegi.pozycja_uzyta` przed dekretem. Decyzja odrzucona nie zajmuje pozycji, więc zwrot się księguje.
    Ręcznie: 130 = +615, 201 = -500 po zwrocie, nadpłata ZAL = 0."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    _korekta_do_615(cfg, conn, ksef, zal)
    faktura_id = zal.wystawienie.faktura_id
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="-615.00", data=date(2027, 4, 12), hash_pozycji=f"zwrot-decyzja-{decyzja}")
    bank_reguly.zapisz_decyzje(
        conn,
        pozycja_id,
        decyzja=decyzja,
        rodzaj="podatek",
        okres=None,
        data_wplaty=None,
    )
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    if decyzja == "zatwierdzona":
        with pytest.raises(KsiegiError) as blad:
            ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
                cfg, conn, kontekst=kontekst_testowy("zwrot zaliczki po decyzji"), pozycja_id=pozycja_id, faktura_id=faktura_id
            )
        assert blad.value.kod == "ksiegi.pozycja_uzyta"
        assert "bank propozycje cofnij --pozycja" in str(blad.value)
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed
        assert conn.execute("SELECT COUNT(*) FROM zaliczka_ruch_wyciagu").fetchone()[0] == 0
    else:
        zwrot = ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg, conn, kontekst=kontekst_testowy("zwrot zaliczki po odrzuconej decyzji"), pozycja_id=pozycja_id, faktura_id=faktura_id
        )
        assert zwrot.rodzaj == "zwrot"
        assert ksiegi_dokumenty.nadplata_zaliczki(conn, faktura_id) == Decimal("0")


def test_zwrot_z_zaliczki_odrzuconej_w_ksef_odmawia(spolka, ksef) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł: nadpłata 615,00 zł jest. Korzeń ZAL ma status 'odrzucona'
    (KSeF jej nie przyjął): wpłata nie ma faktury, na którą zwrot by się opierał, więc zwrot 100,00 zł odmawia
    kodem `ksiegi.zaliczka_nie_w_ksef`, zanim sprawdzi nadpłatę. Zero nowych dekretów."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
    _korekta_do_615(cfg, conn, ksef, zal)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona' WHERE id = ?", (zal.wystawienie.faktura_id,))
    conn.commit()
    pozycja_id = _wstaw_pozycje_wyciagu(conn, kwota="-100.00", data=date(2027, 4, 12), hash_pozycji="zwrot-odrzucona")
    dekrety_przed = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.ksieguj_ruch_zaliczki_z_wyciagu(
            cfg,
            conn,
            kontekst=kontekst_testowy("zwrot zaliczki odrzuconej"),
            pozycja_id=pozycja_id,
            faktura_id=zal.wystawienie.faktura_id,
        )

    assert blad.value.kod == "ksiegi.zaliczka_nie_w_ksef"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


def test_korekta_spolki_blad_pdf_po_ksef_wraca_numerem_ksef(spolka, ksef, monkeypatch) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł: FK przyjęta w KSeF (numer `_KSEF_NUMERY[1]`), a zapis PDF pada.
    Transakcja storna i dekretu korekty przeszła, więc wynik niesie numer KSeF i dekret, a nie wyjątek. Stan
    ksiąg jak po korekcie: 130 = +1230, 201 = -1115, 221 = -115. Bez poprawki PDF wyjmuje wyjątek z funkcji."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")

    def pdf_nie_powstaje(*_a, **_k):
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(wizualizacja, "generuj_pdf", pdf_nie_powstaje)
    korekta = _korekta_do_615(cfg, conn, ksef, zal)

    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[1]
    assert korekta.dekret_id is not None
    assert korekta.sciezka_pdf is None
    assert korekta.nie_dokonczono is not None
    assert _KSEF_NUMERY[1] in korekta.nie_dokonczono
    assert "NIE WYSTAWIAJ" in korekta.nie_dokonczono
    assert "faktury dokoncz-ksiegowanie" in korekta.nie_dokonczono
    assert _saldo(conn, "201") == Decimal("-1115.00")
    assert _saldo(conn, "221") == Decimal("-115.00")


def test_korekta_spolki_blad_przed_zapisem_wskazuje_dokonczenie(spolka, ksef, monkeypatch) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł: FK przyjęta w KSeF, a storno faktury pierwotnej pada w transakcji.
    Transakcja wycofuje się w całości: faktura pierwotna zostaje z dekretem (201 = -1000, 221 = -230, jak przed
    korektą), korekta nie ma dekretu. Wynik niesie numer KSeF i zakaz ponownego wysłania, a komunikat wskazuje
    `faktury dokoncz-ksiegowanie`, które zapisuje storno i nowy dekret korekty razem."""
    cfg, conn = spolka
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")

    def storno_pada(*_a, **_k):
        raise sqlite3.OperationalError("baza zablokowana")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dokument", storno_pada)
    korekta = _korekta_do_615(cfg, conn, ksef, zal)

    assert korekta.wystawienie.nr_ksef == _KSEF_NUMERY[1]
    assert korekta.dekret_id is None
    assert korekta.nie_dokonczono is not None
    assert _KSEF_NUMERY[1] in korekta.nie_dokonczono
    assert "NIE WYSTAWIAJ" in korekta.nie_dokonczono
    assert "faktury dokoncz-ksiegowanie" in korekta.nie_dokonczono
    assert _saldo(conn, "201") == Decimal("-1000.00")
    assert _saldo(conn, "221") == Decimal("-230.00")


def _zal_korekta_bez_dekretu(cfg, conn, ksef, monkeypatch) -> int:
    """ZAL 1230,00 zł, korekta na 615,00 zł, której storno pada w transakcji: FK jest w KSeF, bez dekretu i bez
    wiersza rejestru VAT. Atrapa zdjęta po korekcie, więc dokończenie idzie na prawdziwym storno. Zwraca id FK."""
    zal = _wystaw_zal(cfg, conn, ksef, "1230.00")

    def storno_pada(*_a, **_k):
        raise sqlite3.OperationalError("baza zablokowana")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dokument", storno_pada)
    korekta = _korekta_do_615(cfg, conn, ksef, zal)
    monkeypatch.undo()
    assert korekta.dekret_id is None
    assert korekta.nie_dokonczono is not None
    return korekta.wystawienie.faktura_id


def _dokoncz(cfg, conn, faktura_id: int, *, termin: date = _TERMIN):
    return ksiegi_dokumenty.dokoncz_dekretacje(
        cfg, conn, faktura_id, kontekst=kontekst_testowy("dokończenie korekty"), termin=termin
    )


@pytest.mark.parametrize("droga", ["bez_awarii", "dokonczona"])
def test_korekta_zal_dokonczona_daje_stan_jak_bez_awarii(spolka, ksef, monkeypatch, droga) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł (10.04.2027). Ręcznie: wpłata 130 Wn 1230 / 201 Ma 1230 zostaje;
    ZAL przed korektą 201 Wn 230 / 221 Ma 230; storno 201 Ma 230 / 221 Wn 230; nowy dekret korekty 201 Wn 115 / 221 Ma 115.
    Salda: 130 = +1230; 201 = -1115; 221 = -115. Wiersz rejestru korekty: netto -500,00, VAT -115,00, okres 2027-04.
    Droga dokończona (storno padło w transakcji, potem `dokoncz_dekretacje`) ma dać te same salda i ten sam wiersz
    rejestru, nie zostawia korekty bez dekretu i nie zostawia nieudanej operacji w diagnostyce."""
    cfg, conn = spolka
    if droga == "bez_awarii":
        zal = _wystaw_zal(cfg, conn, ksef, "1230.00")
        korekta = _korekta_do_615(cfg, conn, ksef, zal)
        assert korekta.dekret_id is not None
        fk_id = korekta.wystawienie.faktura_id
    else:
        fk_id = _zal_korekta_bez_dekretu(cfg, conn, ksef, monkeypatch)
        wynik = _dokoncz(cfg, conn, fk_id)
        assert wynik.nie_dokonczono is None
        assert wynik.dekret_id is not None
        assert wynik.rejestr_vat_id is not None
        assert diagnostyka.nieudane_operacje(conn) == ()
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1115.00")
    assert _saldo(conn, "221") == Decimal("-115.00")
    assert _saldo(conn, "700") == Decimal("0")
    assert _wiersz_rejestru_vat(conn, fk_id) == ("2027-04", Decimal("-500.00"), Decimal("-115.00"))
    assert [f.faktura_id for f in ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)] == []
    _sprawdz_bilans(conn)


def test_ponowne_dokonczenie_korekty_nie_ksieguje_drugi_raz(spolka, ksef, monkeypatch) -> None:
    """Druga próba dokończenia tej samej korekty nie ma czego księgować: odmowa `faktury.brak_niedokonczonej_dekretacji`,
    zero nowych dekretów, zapisów i wierszy rejestru VAT. Salda po pierwszym dokończeniu bez zmian:
    201 = -1115 (= -1230 + 115), 221 = -115."""
    cfg, conn = spolka
    fk_id = _zal_korekta_bez_dekretu(cfg, conn, ksef, monkeypatch)
    _dokoncz(cfg, conn, fk_id)
    dekrety = conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]
    zapisy = conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0]
    wiersze = conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0]

    with pytest.raises(FakturyError) as blad:
        _dokoncz(cfg, conn, fk_id)

    assert blad.value.kod == "faktury.brak_niedokonczonej_dekretacji"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety
    assert conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == zapisy
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == wiersze
    assert _saldo(conn, "201") == Decimal("-1115.00")
    assert _saldo(conn, "221") == Decimal("-115.00")


def test_dokonczenie_korekty_odmowa_po_wysylce_wraca_wynikiem(spolka, ksef, monkeypatch) -> None:
    """FV 1000,00 zł netto z 10.03.2027 (VAT 230,00), korekta TypKorekty=1 z 10.04.2027 na 1100,00 zł netto.
    Storno pada w transakcji, więc FK jest w KSeF bez dekretu. Dokończenie z terminem 01.03.2027, przed datą
    sprzedaży, odmawia już po wysyłce: wynik niesie numer KSeF, dekretu ani wiersza rejestru nie ma, a salda są jak
    przed korektą (700 = -1000, 221 = -230, 200.NIP = +1230). Odmowa nie jest wyjątkiem. Ponowne dokończenie z
    terminem 20.04.2027 księguje korektę: storno 1230 i nowy dekret 1353 (1100 netto + 253 VAT), wiersz rejestru 2027-03
    z +100,00 i +23,00 (TypKorekty=1 ujmuje w miesiącu faktury pierwotnej)."""
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )

    def storno_pada(*_a, **_k):
        raise sqlite3.OperationalError("baza zablokowana")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dokument", storno_pada)
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("1100.00")},
        przyczyna="zwiększenie zamówienia",
        typ_korekty=1,
        data_wystawienia=date(2027, 4, 10),
        termin_platnosci=_TERMIN,
        dzisiaj=date(2027, 4, 10),
        http=ksef,
        przyczyna_od_wystawienia=True,
    )
    monkeypatch.undo()
    fk_id = korekta.wystawienie.faktura_id
    assert korekta.dekret_id is None
    assert _saldo(conn, "700") == Decimal("-1000.00")
    assert _saldo(conn, "221") == Decimal("-230.00")

    odmowa = _dokoncz(cfg, conn, fk_id, termin=date(2027, 3, 1))
    assert odmowa.dekret_id is None
    assert odmowa.rejestr_vat_id is None
    assert odmowa.nie_dokonczono is not None
    assert _KSEF_NUMERY[1] in odmowa.nie_dokonczono
    assert f"faktury dokoncz-ksiegowanie --faktura {fk_id} --termin RRRR-MM-DD" in odmowa.nie_dokonczono
    assert _saldo(conn, "700") == Decimal("-1000.00")
    assert _saldo(conn, "221") == Decimal("-230.00")
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("1230.00")

    ponowne = _dokoncz(cfg, conn, fk_id, termin=_TERMIN)
    assert ponowne.nie_dokonczono is None
    assert ponowne.dekret_id is not None
    assert _saldo(conn, "700") == Decimal("-1100.00")
    assert _saldo(conn, "221") == Decimal("-253.00")
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("1353.00")
    assert _wiersz_rejestru_vat(conn, fk_id) == ("2027-03", Decimal("100.00"), Decimal("23.00"))
    _sprawdz_bilans(conn)


def _korekta_do_porownania(cfg, conn, ksef, monkeypatch, scenariusz: str, droga: str) -> int:
    """Korekta KOR (FV 1000,00 zł po TypKorekty=1 na 1100,00 zł) albo KOR_ROZ (ROZ 1000,00 zł po ZAL 615,00 zł,
    korekta ROZ na 900,00 zł). Droga `dokonczona` zrywa storno w transakcji i dokańcza potem. Zwraca id FK."""
    if scenariusz == "KOR":
        pierwotna = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            _fv_spolki,
            kontekst=kontekst_testowy("wystawienie FV"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=_TERMIN,
            tryb="online",
            seria="FV",
            http=ksef,
        )
        argumenty = dict(
            nowe_netto={1: Decimal("1100.00")},
            przyczyna="zwiększenie zamówienia",
            typ_korekty=1,
            data_wystawienia=date(2027, 4, 10),
            dzisiaj=date(2027, 4, 10),
            przyczyna_od_wystawienia=True,
        )
    else:
        zal = _wystaw_zal(cfg, conn, ksef, "615.00")
        zal_id = zal.wystawienie.faktura_id
        pierwotna = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            lambda numer: _roz(numer, uslugi_faktury.zaliczki_do_rozliczenia(conn, (zal_id,))),
            kontekst=kontekst_testowy("wystawienie ROZ"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=_TERMIN,
            tryb="online",
            seria="ROZ",
            zaliczki_ids=(zal_id,),
            http=ksef,
        )
        argumenty = dict(
            nowe_netto={1: Decimal("900.00")},
            przyczyna="zmniejszenie zamówienia",
            typ_korekty=2,
            data_wystawienia=_DATA_KOREKTY,
            dzisiaj=_DATA_KOREKTY,
        )
    if droga == "dokonczona":

        def storno_pada(*_a, **_k):
            raise sqlite3.OperationalError("baza zablokowana")

        monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dokument", storno_pada)
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta"),
        numer_korygowanej=pierwotna.wystawienie.numer,
        termin_platnosci=_TERMIN,
        http=ksef,
        **argumenty,
    )
    monkeypatch.undo()
    if droga == "dokonczona":
        assert korekta.dekret_id is None
        _dokoncz(cfg, conn, korekta.wystawienie.faktura_id)
    else:
        assert korekta.dekret_id is not None
    return korekta.wystawienie.faktura_id


#: Salda po korekcie, ręcznie. KOR (FV 1000 + 230 → 1100 + 253): 200.NIP = 1230 − 1230 + 1353; 700 = −1000 + 1000 − 1100;
#: 221 = −230 + 230 − 253. KOR_ROZ (ta sama liczba co w teście korekty ROZ): 130 = +615, 201 = 0, 221 = −207, 700 = −900,
#: 200.NIP = +492.
_SALDA_PO_KOREKCIE = {
    "KOR": {_KONTO_ODBIORCY: "1353.00", "700": "-1100.00", "221": "-253.00"},
    "KOR_ROZ": {"130": "615.00", "201": "0", "221": "-207.00", "700": "-900.00", _KONTO_ODBIORCY: "492.00"},
}


@pytest.mark.parametrize("scenariusz", ["KOR", "KOR_ROZ"])
@pytest.mark.parametrize("droga", ["bez_awarii", "dokonczona"])
def test_dekret_korekty_po_dokonczeniu_jak_przy_wystawieniu(spolka, ksef, monkeypatch, scenariusz, droga) -> None:
    """Stan księgi po korekcie jest ten sam, czy dekret powstał przy wystawieniu, czy w dokończeniu z XML. Dekret z
    XML (`odtworz_z_bazy`) ma dać te same pozycje co dekret ze stanu z pamięci (`zbuduj_dane`), więc salda kont
    i wiersz rejestru są jednakowe na obu drogach."""
    cfg, conn = spolka
    fk_id = _korekta_do_porownania(cfg, conn, ksef, monkeypatch, scenariusz, droga)
    for konto, wartosc in _SALDA_PO_KOREKCIE[scenariusz].items():
        assert _saldo(conn, konto) == Decimal(wartosc), konto
    if scenariusz == "KOR":
        assert _wiersz_rejestru_vat(conn, fk_id) == ("2027-03", Decimal("100.00"), Decimal("23.00"))
    else:
        assert _wiersz_rejestru_vat(conn, fk_id) == ("2027-04", Decimal("-100.00"), Decimal("-23.00"))
    assert [f.faktura_id for f in ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)] == []
    _sprawdz_bilans(conn)


def test_dokonczenie_korekty_blad_eksportu_podaje_polecenie_z_terminem(spolka, ksef, monkeypatch) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł: storno pada, więc FK jest w KSeF bez dekretu. Dokończenie zapisuje dekret,
    a eksport po nim pada. Wynik niesie dekret i numer KSeF, a podane polecenie ma `--termin`, bo bez niego CLI je
    odrzuca (reguła 5). Salda jak po korekcie ZAL: 130 = +1230, 201 = -1115, 221 = -115.

    Na starym kodzie polecenie kończy się na `--faktura N`, więc asercja o `--termin` pada."""
    cfg, conn = spolka
    fk_id = _zal_korekta_bez_dekretu(cfg, conn, ksef, monkeypatch)

    def eksport_pada(*_a, **_k):
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(ksiegi_dokumenty, "eksportuj_po_zmianie", eksport_pada)
    wynik = _dokoncz(cfg, conn, fk_id)

    assert wynik.dekret_id is not None
    assert wynik.nie_dokonczono is not None
    assert _KSEF_NUMERY[1] in wynik.nie_dokonczono
    assert f"faktury dokoncz-ksiegowanie --faktura {fk_id} --termin RRRR-MM-DD" in wynik.nie_dokonczono
    assert _saldo(conn, "201") == Decimal("-1115.00")
    assert _saldo(conn, "221") == Decimal("-115.00")


@pytest.mark.parametrize("droga", ["bez_awarii", "dokonczona"])
def test_korekta_fv_do_zera_po_awarii_dokonczona_jak_bez_awarii(spolka, ksef, monkeypatch, droga) -> None:
    """FV 1000,00 zł netto, VAT 230,00, brutto 1230,00 z 10.03.2027. Korekta do 0,00 z 10.04.2027 niesie storno dekretu
    FV i wiersz rejestru: netto 0 − 1000 = −1000,00, VAT 0 − 230 = −230,00, okres 2027-04. Nowego dekretu nie ma.

    Ręcznie, po korekcie: 200.NIP = 0, 700 = 0, 221 = 0. Przy awarii storna FK zostaje w KSeF bez dekretu i bez wiersza
    rejestru. Dopóki dokończenie nie zadziała, ręczne „Zadekretuj” odsyła do dokończenia. Po zapisie, także w drodze
    bez awarii, odmawia z komunikatem „już ją ujmują”.

    Stary kod przy zerowej korekcie zawsze pisał „już ją ujmują” i przy awarii nie dawał polecenia, więc asercje o
    `faktury dokoncz-ksiegowanie` i o braku „już ją ujmują” padają."""
    cfg, conn = spolka
    fv = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_spolki,
        kontekst=kontekst_testowy("wystawienie FV"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    if droga == "dokonczona":

        def storno_pada(*_a, **_k):
            raise sqlite3.OperationalError("baza zablokowana")

        monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dokument", storno_pada)
    korekta = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV do zera"),
        numer_korygowanej=fv.wystawienie.numer,
        nowe_netto={1: Decimal("0.00")},
        przyczyna="odstąpienie od umowy",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        http=ksef,
    )
    monkeypatch.undo()
    fk_id = korekta.wystawienie.faktura_id
    assert korekta.dekret_id is None

    if droga == "dokonczona":
        assert korekta.nie_dokonczono is not None
        assert f"faktury dokoncz-ksiegowanie --faktura {fk_id} --termin RRRR-MM-DD" in korekta.nie_dokonczono
        with pytest.raises(KsiegiError) as blad:
            ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
                cfg,
                conn,
                kontekst=kontekst_testowy("ręczne dekretowanie korekty do zera"),
                faktura_id=fk_id,
                termin=_TERMIN,
            )
        assert blad.value.kod == "ksiegi.korekta_do_zera"
        assert "faktury dokoncz-ksiegowanie" in str(blad.value)
        assert "już ją ujmują" not in str(blad.value)
        assert _saldo(conn, "221") == Decimal("-230.00")
        dokonczenie = _dokoncz(cfg, conn, fk_id)
        assert dokonczenie.nie_dokonczono is None
        assert dokonczenie.dekret_id is None
    else:
        assert korekta.nie_dokonczono is None

    with pytest.raises(KsiegiError) as blad:
        ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
            cfg,
            conn,
            kontekst=kontekst_testowy("ręczne dekretowanie korekty do zera po zapisie"),
            faktura_id=fk_id,
            termin=_TERMIN,
        )
    assert blad.value.kod == "ksiegi.korekta_do_zera"
    assert "już ją ujmują" in str(blad.value)
    assert "faktury dokoncz-ksiegowanie" not in str(blad.value)
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("0")
    assert _saldo(conn, "700") == Decimal("0")
    assert _saldo(conn, "221") == Decimal("0")
    assert _wiersz_rejestru_vat(conn, fk_id) == ("2027-04", Decimal("-1000.00"), Decimal("-230.00"))
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []
    _sprawdz_bilans(conn)


def _liczniki_ksiag(conn: sqlite3.Connection) -> tuple[int, int, int]:
    """Liczba dekretów, zapisów i wierszy rejestru VAT sprzedaży w bazie."""
    return (
        conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0],
        conn.execute("SELECT COUNT(*) FROM zapis").fetchone()[0],
        conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0],
    )


def test_drugie_dokonczenie_po_pierwszym_nie_zostawia_bledu(spolka, ksef, monkeypatch) -> None:
    """ZAL 1230,00 zł, korekta na 615,00 zł: storno pada, FK jest w KSeF bez dekretu. Dwa dokończenia tej samej FK
    mijają się: drugie czyta listę przed zapisem pierwszego, a dopiero w blokadzie zapisu widzi, że korekta jest już
    zaksięgowana. Odmowa `faktury.brak_niedokonczonej_dekretacji` pada bez zapisu i bez wpisu `.nieudana`, więc po
    sukcesie pierwszego nie zostaje żaden incydent. Salda po pierwszym dokończeniu: 201 = −1115, 221 = −115.

    Stary kod sprawdzał listę poza transakcją, więc drugie dokończenie zapisywało `.nieudana` i odmawiało z innym
    komunikatem; asercje o kodzie odmowy i o pustej liście incydentów padają."""
    cfg, conn = spolka
    fk_id = _zal_korekta_bez_dekretu(cfg, conn, ksef, monkeypatch)
    przed = _liczniki_ksiag(conn)
    prawdziwa = ksiegi_dokumenty.niezaksiegowane_w_ksiegach
    pierwsze_zrobione: list[bool] = []
    po_pierwszym: list[tuple[int, int, int]] = []

    def lista_sprzed_zapisu_pierwszego(conn_: sqlite3.Connection):
        # Lista zwrócona przed zapisem pierwszego dokończenia. Pierwsze dokończenie wykonuje się w tym wywołaniu,
        # a liczniki bierze się dopiero po nim, bo przed nim drugie wywołanie nie ma czego porównać.
        wynik = prawdziwa(conn_)
        if not pierwsze_zrobione:
            pierwsze_zrobione.append(True)
            _dokoncz(cfg, conn, fk_id)
            po_pierwszym.append(_liczniki_ksiag(conn))
        return wynik

    monkeypatch.setattr(ksiegi_dokumenty, "niezaksiegowane_w_ksiegach", lista_sprzed_zapisu_pierwszego)

    with pytest.raises(FakturyError) as blad:
        _dokoncz(cfg, conn, fk_id)

    assert blad.value.kod == "faktury.brak_niedokonczonej_dekretacji"
    assert po_pierwszym and po_pierwszym[0] != przed, "pierwsze dokończenie nic nie zapisało"
    assert _liczniki_ksiag(conn) == po_pierwszym[0]
    assert diagnostyka.nieudane_operacje(conn) == ()
    assert _saldo(conn, "201") == Decimal("-1115.00")
    assert _saldo(conn, "221") == Decimal("-115.00")


def test_incydent_zamyka_tylko_dokonczenie_tej_faktury(spolka, ksef, monkeypatch) -> None:
    """Incydent korekty niesie numer faktury (`encja_id`), więc zamyka go dopiero dokończenie tej samej faktury.
    Udana korekta innej faktury (ZAL 2) go nie zamyka. Dokończenie FK 1 zamyka, a lista incydentów jest pusta.

    Stary kod zapisywał `encja_id` NULL i w parze zamykającej porównywał NULL z NULL, więc asercje o numerze faktury
    w incydencie i o tym, że udana korekta ZAL 2 nie zamyka incydentu, padają."""
    cfg, conn = spolka
    fk_1 = _zal_korekta_bez_dekretu(cfg, conn, ksef, monkeypatch)
    incydenty = diagnostyka.nieudane_operacje(conn)
    assert [(w["operacja"], w["encja_id"]) for w in incydenty] == [
        ("faktura_korygujaca_zaksiegowanie.nieudana", fk_1),
    ]

    zal_2 = _wystaw_zal(cfg, conn, ksef, "1230.00")
    udana = _korekta_do_615(cfg, conn, ksef, zal_2)
    assert udana.dekret_id is not None
    assert [w["encja_id"] for w in diagnostyka.nieudane_operacje(conn)] == [fk_1]

    _dokoncz(cfg, conn, fk_1)
    assert diagnostyka.nieudane_operacje(conn) == ()


_POZYCJE_TRZY = (
    PozycjaFaktury(nazwa="Usługa A", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"),
    PozycjaFaktury(nazwa="Usługa B", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("2000.00"), stawka_vat="23"),
    PozycjaFaktury(nazwa="Usługa C", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("3000.00"), stawka_vat="23"),
)


def _fv_trzy_pozycje(numer: str) -> DaneFaktury:
    return replace(_fv_spolki(numer), pozycje=_POZYCJE_TRZY)


def _zamien_numery(wartosc: object, zamienniki: dict[str, str]) -> object:
    """Numery faktur i KSeF różnią się między dwiema fakturami w jednym teście, więc porównanie zamienia je na znaczniki."""
    if not isinstance(wartosc, str):
        return wartosc
    for zrodlo, znacznik in zamienniki.items():
        wartosc = wartosc.replace(zrodlo, znacznik)
    return wartosc


def _zapisy_pary(conn: sqlite3.Connection, fv_id: int, fk_id: int) -> list[tuple[object, ...]]:
    """Wszystkie zapisy dekretów obu faktur (także stornowane) jako posortowana lista."""
    etykiety = {fv_id: "FV", fk_id: "FK"}
    wiersze = conn.execute(
        """
        SELECT dk.encja_id, z.konto_numer, z.strona, z.kwota_grosze, d.data_operacji,
               d.data_zaksiegowania, d.storno_do_dekretu_id IS NOT NULL
          FROM zapis AS z
          JOIN dekret AS d ON d.id = z.dekret_id
          JOIN dokument AS dk ON dk.id = d.dokument_id
         WHERE dk.encja_typ = 'faktura_sprzedazy' AND dk.encja_id IN (?, ?)
        """,
        (fv_id, fk_id),
    ).fetchall()
    return sorted(
        (etykiety[id_], konto, strona, grosze, operacja, zaksiegowanie, storno)
        for id_, konto, strona, grosze, operacja, zaksiegowanie, storno in wiersze
    )


def _rozrachunki_pary(conn: sqlite3.Connection, fv_id: int, fk_id: int) -> list[tuple[str, str, str]]:
    """Rozrachunki dekretów obu faktur: termin, kwota i rozliczono, posortowane."""
    dekrety = {
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT d.id FROM dekret AS d JOIN dokument AS dk ON dk.id = d.dokument_id "
            "WHERE dk.encja_typ = 'faktura_sprzedazy' AND dk.encja_id IN (?, ?)",
            (fv_id, fk_id),
        ).fetchall()
    }
    return sorted(
        (r.termin.isoformat(), str(r.kwota), str(r.rozliczono))
        for r in rozrachunki.rozrachunki(conn, tylko_otwarte=False)
        if r.dekret_id in dekrety
    )


def _wiersz_rejestru_pary(
    conn: sqlite3.Connection, faktura_id: int, zamienniki: dict[str, str]
) -> dict[str, object]:
    """Cały wiersz rejestru VAT korekty bez id i znaczników czasu, z numerami zamienionymi na znaczniki."""
    kursor = conn.execute("SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,))
    nazwy = [opis[0] for opis in kursor.description]
    [wartosci] = kursor.fetchall()
    wiersz = {
        nazwa: _zamien_numery(wartosc, zamienniki)
        for nazwa, wartosc in zip(nazwy, wartosci)
        if nazwa not in ("id", "faktura_sprzedazy_id") and not nazwa.endswith("_ts")
    }
    return wiersz


def test_korekta_trzech_pozycji_zapis_i_dokonczenie_daja_te_same_wiersze(spolka, ksef, monkeypatch) -> None:
    """Dwie identyczne FV po trzy pozycje (1000, 2000 i 3000 zł netto, VAT 23 %, 10.03.2027). Ręcznie: netto 6000,
    VAT 230 + 460 + 690 = 1380, brutto 7380. Korekta TypKorekty=2 z 10.04.2027 zmienia drugą pozycję na 2500,00 zł i
    trzecią na 2800,00 zł. Netto po korekcie 1000 + 2500 + 2800 = 6300, VAT 230 + 575 + 644 = 1449, brutto 7749.
    Różnica rejestru: netto +300,00 (500 − 200), VAT +69,00 (115 − 46), okres 2027-04.

    Korekta A idzie zwykłą drogą, korekta B traci storno w transakcji i dokańcza się po awarii. Zapisy dekretów
    (konto, strona, kwota, daty operacji i zaksięgowania, storno), terminy i kwoty rozrachunków oraz cały wiersz
    rejestru VAT mają być takie same w obu. Zmiana drugiej i trzeciej pozycji sprawdza dopasowanie pozycji z XML.

    Ręcznie, saldo po obu korektach: 200.NIP = 2 × 7749 = 15498; 700 = −2 × 6300 = −12600; 221 = −2 × 1449 = −2898.
    Suma zero. Stary kod nie dawał dokończenia, więc korekta B pada w pierwszym `dokoncz`."""
    cfg, conn = spolka
    fv_a = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_trzy_pozycje,
        kontekst=kontekst_testowy("wystawienie FV A"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )
    korekta_a = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV A"),
        numer_korygowanej=fv_a.wystawienie.numer,
        nowe_netto={2: Decimal("2500.00"), 3: Decimal("2800.00")},
        przyczyna="zmiana zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        # Zmiana zamówienia powstała 10.04.2027, czyli w miesiącu korekty, a nie przy wystawieniu FV (marzec).
        przyczyna_od_wystawienia=False,
        data_przyczyny=_DATA_KOREKTY,
        http=ksef,
    )
    assert korekta_a.dekret_id is not None

    fv_b = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        _fv_trzy_pozycje,
        kontekst=kontekst_testowy("wystawienie FV B"),
        rok=2027,
        nabywca_nip=_NIP_ODBIORCY,
        termin=_TERMIN,
        tryb="online",
        seria="FV",
        http=ksef,
    )

    def storno_pada(*_a, **_k):
        raise sqlite3.OperationalError("baza zablokowana")

    monkeypatch.setattr(ksiegi_dekretacja, "stornuj_dokument", storno_pada)
    korekta_b = ksiegi_dokumenty.koryguj_zadekretuj_i_zasil_rejestr(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta FV B"),
        numer_korygowanej=fv_b.wystawienie.numer,
        nowe_netto={2: Decimal("2500.00"), 3: Decimal("2800.00")},
        przyczyna="zmiana zamówienia",
        typ_korekty=2,
        data_wystawienia=_DATA_KOREKTY,
        termin_platnosci=_TERMIN,
        dzisiaj=_DATA_KOREKTY,
        # Zmiana zamówienia powstała 10.04.2027, czyli w miesiącu korekty, a nie przy wystawieniu FV (marzec).
        przyczyna_od_wystawienia=False,
        data_przyczyny=_DATA_KOREKTY,
        http=ksef,
    )
    monkeypatch.undo()
    assert korekta_b.dekret_id is None
    assert korekta_b.nie_dokonczono is not None
    dokonczenie = _dokoncz(cfg, conn, korekta_b.wystawienie.faktura_id)
    assert dokonczenie.nie_dokonczono is None
    assert dokonczenie.dekret_id is not None

    zamienniki_a = {
        fv_a.wystawienie.numer: "FV",
        korekta_a.wystawienie.numer: "FK",
        str(fv_a.wystawienie.nr_ksef): "KSEF-FV",
        str(korekta_a.wystawienie.nr_ksef): "KSEF-FK",
    }
    zamienniki_b = {
        fv_b.wystawienie.numer: "FV",
        korekta_b.wystawienie.numer: "FK",
        str(fv_b.wystawienie.nr_ksef): "KSEF-FV",
        str(korekta_b.wystawienie.nr_ksef): "KSEF-FK",
    }
    stan_a = (
        _zapisy_pary(conn, fv_a.wystawienie.faktura_id, korekta_a.wystawienie.faktura_id),
        _rozrachunki_pary(conn, fv_a.wystawienie.faktura_id, korekta_a.wystawienie.faktura_id),
        _wiersz_rejestru_pary(conn, korekta_a.wystawienie.faktura_id, zamienniki_a),
    )
    stan_b = (
        _zapisy_pary(conn, fv_b.wystawienie.faktura_id, korekta_b.wystawienie.faktura_id),
        _rozrachunki_pary(conn, fv_b.wystawienie.faktura_id, korekta_b.wystawienie.faktura_id),
        _wiersz_rejestru_pary(conn, korekta_b.wystawienie.faktura_id, zamienniki_b),
    )
    assert stan_a == stan_b

    # Ręcznie: trzy zapisy FK, czyli Wn 200.NIP brutto 7749,00, Ma 700 netto 6300,00 i Ma 221 VAT 1449,00, z datą
    # operacji i zaksięgowania 10.04.2027 (dzień wystawienia korekty).
    zapisy_fk = [w for w in stan_a[0] if w[0] == "FK" and w[6] == 0]
    assert zapisy_fk == [
        ("FK", f"200.{_NIP_ODBIORCY}", "Wn", 774900, "2027-04-10", "2027-04-10", 0),
        ("FK", "221", "Ma", 144900, "2027-04-10", "2027-04-10", 0),
        ("FK", "700", "Ma", 630000, "2027-04-10", "2027-04-10", 0),
    ]
    assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("15498.00")
    assert _saldo(conn, "700") == Decimal("-12600.00")
    assert _saldo(conn, "221") == Decimal("-2898.00")
    assert _wiersz_rejestru_vat(conn, korekta_a.wystawienie.faktura_id) == (
        "2027-04", Decimal("300.00"), Decimal("69.00"),
    )
    assert _wiersz_rejestru_vat(conn, korekta_b.wystawienie.faktura_id) == (
        "2027-04", Decimal("300.00"), Decimal("69.00"),
    )
    assert ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn) == []
    _sprawdz_bilans(conn)


def _korygowana_id(conn: sqlite3.Connection, fk_id: int) -> int:
    return int(conn.execute("SELECT koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (fk_id,)).fetchone()[0])


def _zamienniki_pary(conn: sqlite3.Connection, fv_id: int, fk_id: int) -> dict[str, str]:
    """Numery i numery KSeF obu faktur na znaczniki, żeby dwie pary w jednej bazie dawały równe wiersze."""
    etykiety = {fv_id: "FV", fk_id: "FK"}
    zamienniki: dict[str, str] = {}
    for id_, numer, nr_ksef in conn.execute(
        "SELECT id, numer, nr_ksef FROM faktura_sprzedazy WHERE id IN (?, ?)", (fv_id, fk_id)
    ).fetchall():
        zamienniki[str(numer)] = etykiety[id_]
        if nr_ksef:
            zamienniki[str(nr_ksef)] = f"KSEF-{etykiety[id_]}"
    return zamienniki


@pytest.mark.parametrize("scenariusz", ["KOR", "KOR_ROZ"])
def test_bez_awarii_i_dokonczona_zapisuja_te_same_pary_wierszy(spolka, ksef, monkeypatch, scenariusz) -> None:
    """Na jednej bazie dwie korekty tego samego scenariusza: pierwsza zapisana w jednym przebiegu, druga z awarią
    storna i dokończona. Po zamianie numerów na znaczniki mają być jednakowe: zapisy dekretów (konto, strona, kwota
    w groszach, data operacji i zaksięgowania, storno), terminy i kwoty rozrachunków oraz cały wiersz rejestru VAT
    korekty. Salda się nie porównują, bo obie pary dzielą konta.

    Kwoty pary są te same co w `_SALDA_PO_KOREKCIE`: KOR (FV 1000 + 230 → 1100 + 253), KOR_ROZ (ROZ 1000 po ZAL 615,
    korekta na 900). Stary kod nie kończył drugiej pary, więc pada w `_korekta_do_porownania` przy dokończeniu."""
    cfg, conn = spolka
    fk_bez = _korekta_do_porownania(cfg, conn, ksef, monkeypatch, scenariusz, "bez_awarii")
    fk_dok = _korekta_do_porownania(cfg, conn, ksef, monkeypatch, scenariusz, "dokonczona")
    fv_bez = _korygowana_id(conn, fk_bez)
    fv_dok = _korygowana_id(conn, fk_dok)

    assert _zapisy_pary(conn, fv_bez, fk_bez) == _zapisy_pary(conn, fv_dok, fk_dok)
    assert _rozrachunki_pary(conn, fv_bez, fk_bez) == _rozrachunki_pary(conn, fv_dok, fk_dok)
    assert _wiersz_rejestru_pary(conn, fk_bez, _zamienniki_pary(conn, fv_bez, fk_bez)) == _wiersz_rejestru_pary(
        conn, fk_dok, _zamienniki_pary(conn, fv_dok, fk_dok)
    )


def _wystaw_bez_dekretu(cfg, conn, ksef, seria: str) -> int:
    """Faktura w KSeF bez kroku dekretacji: stan, w którym dokończenie ma coś do zapisania (dekret i rejestr)."""
    if seria == "FV":
        wynik = faktury_wystaw.wystaw(cfg, conn, _fv_spolki, rok=2027, nabywca_nip=_NIP_ODBIORCY, http=ksef)
    else:
        wynik = faktury_wystaw.wystaw(
            cfg, conn, lambda numer: _zal(numer, "1230.00"), rok=2027, nabywca_nip=_NIP_ODBIORCY,
            tryb="online", seria="ZAL", http=ksef,
        )
    return wynik.faktura_id


def _dokoncz_zwykla(cfg, conn, faktura_id: int, seria: str):
    """ZAL w księgach spółki wymaga formy zapłaty; FV jej nie ma."""
    return ksiegi_dokumenty.dokoncz_dekretacje(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy("dokończenie zwykłej faktury"),
        termin=_TERMIN,
        forma_zaplaty="rachunek" if seria == "ZAL" else None,
    )


@pytest.mark.parametrize("seria", ["FV", "ZAL"])
def test_przeplot_dokonczen_zwyklej_faktury_drugie_odmawia_bez_zapisu(spolka, ksef, monkeypatch, seria) -> None:
    """FV 1000,00 zł netto, VAT 230,00 (brutto 1230,00) albo ZAL 1230,00 zł, obie bez dekretu i w KSeF. Dwa dokończenia
    mijają się: drugie czyta listę przed zapisem pierwszego i dopiero w transakcji widzi, że dekret już jest. Ma
    odmówić kodem `faktury.brak_niedokonczonej_dekretacji` bez nowego dekretu, zapisu i wpisu `.nieudana`.

    Ręcznie po pierwszym dokończeniu FV: 200.NIP = 1230 Wn, 700 = 1000 Ma, 221 = 230 Ma; stan po drugim jest taki sam.
    Ręcznie po pierwszym dokończeniu ZAL: 130 = 1230 Wn, 201 = 1230 Ma (zaliczka do rozliczenia); to samo po drugim.

    Stary kod sprawdzał listę tylko przed transakcją: drugie dokończenie szło dalej, a odmowa z zadekretowanego
    dokumentu padała innym kodem i zostawiała `.nieudana` po sukcesie pierwszego, więc asercja o kodzie padała."""
    cfg, conn = spolka
    faktura_id = _wystaw_bez_dekretu(cfg, conn, ksef, seria)
    przed = _liczniki_ksiag(conn)
    prawdziwa = ksiegi_dokumenty.niezaksiegowane_w_ksiegach
    pierwsze_zrobione: list[bool] = []
    po_pierwszym: list[tuple[int, int, int]] = []

    def lista_sprzed_zapisu_pierwszego(conn_: sqlite3.Connection):
        wynik = prawdziwa(conn_)
        if not pierwsze_zrobione:
            pierwsze_zrobione.append(True)
            _dokoncz_zwykla(cfg, conn, faktura_id, seria)
            po_pierwszym.append(_liczniki_ksiag(conn))
        return wynik

    monkeypatch.setattr(ksiegi_dokumenty, "niezaksiegowane_w_ksiegach", lista_sprzed_zapisu_pierwszego)

    with pytest.raises(FakturyError) as blad:
        _dokoncz_zwykla(cfg, conn, faktura_id, seria)

    assert blad.value.kod == "faktury.brak_niedokonczonej_dekretacji"
    assert po_pierwszym and po_pierwszym[0] != przed, "pierwsze dokończenie nic nie zapisało"
    assert _liczniki_ksiag(conn) == po_pierwszym[0]
    assert diagnostyka.nieudane_operacje(conn) == ()
    if seria == "FV":
        assert _saldo(conn, _KONTO_ODBIORCY) == Decimal("1230.00")
        assert _saldo(conn, "700") == Decimal("-1000.00")
        assert _saldo(conn, "221") == Decimal("-230.00")
    else:
        assert _saldo(conn, "130") == Decimal("1230.00")
